"""The WebSockets of the providers' transport, against a server of the test's own on this computer."""
import base64
import hashlib
import json
import socket as network
import struct
import sys
import threading
import time
import unittest
from unittest import mock

from src.providers import ProviderError, RequestCancelled, sockets
from src.providers.transport import ANSWER, CONNECTION, PROTOCOL, STATUS, TIMEOUT

from gi.repository import Gio, GLib, Soup

SECONDS = 10  # the most any wait of a test takes
SOON = 2  # what is to happen at once has happened by then; every time limit it could be taken for is longer
SECRET = 'eyJhbGciOiJub25lIn0.a-secret-of-the-test.0123456789'
MEGABYTES = 4 * 1024 * 1024


def setUpModule():
    sys.stderr.write(f'libsoup {Soup.get_major_version()}.{Soup.get_minor_version()}.{Soup.get_micro_version()}\n')


def until(done, words):
    end = time.monotonic() + SECONDS
    while not done():
        if time.monotonic() > end:
            raise AssertionError(f'{words} within {SECONDS} seconds')
        time.sleep(.01)


def threads():
    return [thread for thread in threading.enumerate() if thread.name == sockets.THREAD]


class Server:
    """libsoup's server, on a thread and a main context of its own. `/ws` is a WebSocket, whose messages `answer` is
    called with; `/status/N` refuses with N; `/silent` never answers."""

    def __init__(self):
        self.context = GLib.MainContext()
        self.ending = False
        self.connections = []
        self.closed = 0
        self.received = []
        self.headers = []
        self.asked = []
        self.pongs = 0
        self.answer = lambda connection, text: None
        self.greet = lambda connection: None
        ready = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(ready,), name='TestSocketServer', daemon=True)
        self.thread.start()
        if not ready.wait(SECONDS):
            raise AssertionError('the server did not start')

    def _run(self, ready):
        self.context.push_thread_default()
        self.server = Soup.Server()
        self.server.add_handler('/', self._asked)
        self.server.add_websocket_handler('/ws', None, None, self._opened)
        self.server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
        self.address = f'ws://127.0.0.1:{self.server.get_uris()[0].get_port()}'
        ready.set()
        while not self.ending:
            self.context.iteration(True)
        self.server.disconnect()
        self.context.pop_thread_default()

    def do(self, work):
        """`work()` on the server's thread, waited for."""
        done, found = threading.Event(), []

        def called(*_args):
            try:
                found.append(work())
            finally:
                done.set()
            return False
        source = GLib.idle_source_new()
        source.set_callback(called)
        source.attach(self.context)
        if not done.wait(SECONDS):
            raise AssertionError('the server did not take its work')
        return found[0]

    def _asked(self, _server, message, path, *_args):
        self.asked.append(path)
        self.headers.append(message.get_request_headers().get_one('Authorization'))
        if path.startswith('/status/'):
            status = int(path.rpartition('/')[2])
            message.set_status(status, None)
            if status == 302:
                message.get_response_headers().append('Location', '/ws')
            body = {'error': {'code': 'refused_' + SECRET, 'message': f'No\nfor {SECRET}, café'}}
            message.get_response_headers().append('x-request-id', 'request-1')
            message.set_response('application/json', Soup.MemoryUse.COPY, json.dumps(body, indent=1).encode())
        elif path == '/plain':
            message.set_status(503, None)
            message.set_response('text/plain', Soup.MemoryUse.COPY, b'busy')
        else:
            message.pause()

    def _opened(self, _server, message, _path, connection, *_args):
        connection.set_max_incoming_payload_size(2 * MEGABYTES)
        if connection.find_property('max-total-message-size'):  # libsoup 3.8 bounds a server's messages as a whole
            connection.set_property('max-total-message-size', 2 * MEGABYTES)
        connection.connect('message', self._message)
        connection.connect('closed', self._gone)
        connection.connect('pong', self._pong)
        self.headers.append(message.get_request_headers().get_one('Authorization'))
        self.connections.append(connection)
        self.greet(connection)

    def _message(self, connection, _kind, data):
        text = data.get_data().decode()
        self.received.append(text)
        self.answer(connection, text)

    def _gone(self, _connection):
        self.closed += 1

    def _pong(self, *_args):
        self.pongs += 1

    @property
    def open(self):
        return len(self.connections) - self.closed

    def end(self):
        self.ending = True
        self.context.wakeup()
        self.thread.join(SECONDS)


class Bare:
    """A server of plain bytes, for what libsoup's cannot do: it accepts one connection's handshake and gives the
    stream to `script`."""

    def __init__(self, script):
        self.script = script
        self.listener = network.create_server(('127.0.0.1', 0))
        self.listener.settimeout(SECONDS)
        self.address = f'ws://127.0.0.1:{self.listener.getsockname()[1]}/ws'
        self.thread = threading.Thread(target=self._run, name='TestBareServer', daemon=True)
        self.thread.start()

    def _run(self):
        with self.listener:
            try:
                stream, _address = self.listener.accept()
            except OSError:
                return
            with stream:
                stream.settimeout(SECONDS)
                asked = b''
                while b'\r\n\r\n' not in asked:
                    asked += stream.recv(4096)
                key = next(line.split(b':')[1].strip() for line in asked.split(b'\r\n')
                           if line.lower().startswith(b'sec-websocket-key:'))
                accept = base64.b64encode(hashlib.sha1(key + b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11').digest())
                stream.sendall(b'HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                               b'Sec-WebSocket-Accept: ' + accept + b'\r\n\r\n')
                self.script(stream)

    @staticmethod
    def exactly(stream, count):
        data = b''
        while len(data) < count:
            piece = stream.recv(count - len(data))
            if not piece:
                raise EOFError
            data += piece
        return data

    @classmethod
    def frame(cls, stream):
        """The opcode of the next frame of the client's, all of which are short here."""
        first, second = cls.exactly(stream, 2)
        cls.exactly(stream, 4 + (second & 127))
        return first & 15

    def end(self):
        self.thread.join(SECONDS)


class SocketTests(unittest.TestCase):
    def setUp(self):
        self.server = Server()
        self.addCleanup(self.server.end)
        self.sockets = sockets.Sockets()
        self.addCleanup(self.sockets.shut_down)

    def tearDown(self):
        # Before `shut_down`: each test has ended its connections itself, and nothing may be left by that alone.
        until(lambda: not threads(), 'the thread did not end')
        until(lambda: self.server.open == 0, 'the server still has a connection')

    def opened(self, path='/ws', **more):
        return self.sockets.open(self.server.address + path, SECONDS, **more)

    def raises(self, kind, call):
        with self.assertRaises(ProviderError) as caught:
            call()
        self.assertNotIsInstance(caught.exception, RequestCancelled)
        self.assertEqual(caught.exception.kind, kind, caught.exception)
        for said in (str(caught.exception), caught.exception.code, caught.exception.diagnostics):
            self.assertNotIn(SECRET, str(said))
        return caught.exception

    def stopped(self, call):
        began = time.monotonic()
        with self.assertRaisesRegex(RequestCancelled, 'Request stopped'):
            call()
        self.assertLess(time.monotonic() - began, SOON)

    def aside(self, call):
        """`call()` on a thread of its own: a function that waits for it and gives its result or raises its error."""
        found = []

        def run():
            try:
                found.append((call(), None))
            except BaseException as error:
                found.append((None, error))
        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def result():
            thread.join(SECONDS)
            self.assertFalse(thread.is_alive())
            value, error = found[0]
            if error is not None:
                raise error
            return value
        return result

    @staticmethod
    def signed(message, _cancellable):
        message.get_request_headers().replace('Authorization', 'Bearer ' + SECRET)
        return SECRET

    @staticmethod
    def numbered(connection, text):
        """Answers `{"name": …, "count": n}` with n events that carry the name, and one that ends them."""
        asked = json.loads(text)
        for number in range(asked['count']):
            connection.send_text(json.dumps({'name': asked['name'], 'number': number}))
        connection.send_text('{"type": "done"}')

    def reply(self, socket, **more):
        """The events of one reply, to its end."""
        found = []
        for event in socket.events(SECONDS, decode=json.loads, **more):
            if event.get('type') == 'done':
                return found
            found.append(event)

    # The opening.

    def test_an_opening_refused_with_a_status(self):
        for status in (401, 403, 503, 302):
            with self.subTest(status=status):
                error = self.raises(STATUS, lambda: self.opened(f'/status/{status}', prepare=self.signed))
                self.assertEqual(error.status, status)
                self.assertEqual(str(error), 'No\nfor [redacted], café')
                self.assertEqual(error.code, 'refused_[redacted]')
                self.assertEqual(self.server.headers[-1], 'Bearer ' + SECRET)
        self.assertNotIn('/ws', self.server.asked)
        self.assertEqual(self.server.connections, [])  # the redirect was not followed
        error = self.raises(STATUS, lambda: self.opened('/plain'))
        self.assertEqual((error.status, str(error)), (503, 'HTTP Error 503: Service Unavailable'))

    def test_a_refusal_is_given_to_the_provider_decoded(self):
        given, messages = [], []

        def failure(status, decoded):
            given.append((status, decoded))
            return ProviderError('In words, ' + SECRET, status, STATUS, 'code', {'said': [SECRET, 1]})

        def prepare(message, cancellable):
            messages.append(message)
            return self.signed(message, cancellable)
        error = self.raises(STATUS, lambda: self.opened('/status/403', prepare=prepare, failure=failure))
        self.assertEqual(given[0][0], 403)
        self.assertEqual(given[0][1]['error']['message'], f'No\nfor {SECRET}, café')
        self.assertEqual(error.diagnostics, {'said': ['[redacted]', 1]})
        self.assertEqual(messages[0].get_response_headers().get_one('x-request-id'), 'request-1')
        self.raises(STATUS, lambda: self.opened('/plain', prepare=self.signed, failure=failure))
        self.assertEqual(given[1], (503, None))

    def test_an_address_not_reached_or_not_valid(self):
        with network.create_server(('127.0.0.1', 0)) as free:
            port = free.getsockname()[1]
        self.raises(CONNECTION, lambda: self.sockets.open(f'ws://127.0.0.1:{port}/ws', SECONDS))
        for url in ('http://127.0.0.1/', 'ws:///path', 'wss://host/?a=b', 'ws://host/#part', 'ws://host:port/', '', None):
            with self.subTest(url=url), self.assertRaisesRegex(ProviderError, 'Enter a valid'):
                self.sockets.open(url, SECONDS)
        self.assertEqual(sockets.socket_url('WSS://host/v1/'), 'wss://host/v1')

    def test_silence_at_the_opening(self):
        self.raises(TIMEOUT, lambda: self.sockets.open(self.server.address + '/silent', .3))

    # Silence and loss.

    def test_silence_in_a_reply_closes_the_connection(self):
        self.server.answer = lambda connection, _text: connection.send_text('{"number": 1}')
        socket = self.opened()
        socket.send({})
        events = socket.events(.5, decode=json.loads)
        self.assertEqual(next(events), {'number': 1})
        self.raises(TIMEOUT, lambda: next(events))
        self.assertFalse(socket.open)
        self.raises(CONNECTION, lambda: socket.send({}))

    def test_closed_by_the_server_at_rest(self):
        socket = self.opened(prepare=self.signed)
        self.assertTrue(socket.open)
        self.server.do(lambda: self.server.connections[0].close(4001, 'rest over'))
        until(lambda: not socket.open, 'the close was not seen')
        self.raises(CONNECTION, lambda: socket.send({}))
        self.raises(CONNECTION, lambda: next(socket.events(SECONDS)))
        self.assertEqual((socket.close_code, socket.close_words, socket.sent), (4001, 'rest over', 0))
        until(lambda: not threads(), 'the connection did not end')
        with mock.patch.object(sockets.time, 'clock_gettime', return_value=time.clock_gettime(time.CLOCK_BOOTTIME) + 3600):
            self.assertLess(socket.age, SECONDS)  # its age when it was over, an hour later too
        self.assertEqual(self.server.received, [])

    def test_a_close_that_came_is_seen_before_a_message_is_sent(self):
        """The close waits to be read while the thread is busy, and the message is handed over behind it."""
        socket = self.opened()
        busy, go = threading.Event(), threading.Event()
        socket._loop.post(lambda: (busy.set(), go.wait(SECONDS)))
        self.assertTrue(busy.wait(SECONDS))
        self.server.do(lambda: self.server.connections[0].close(1000, None))
        self.server.do(lambda: None)  # its turn comes after the close is written
        sending = self.aside(lambda: socket.send({}))
        time.sleep(.1)  # for the message to be handed over, which no condition says; handed over later, it is refused too
        go.set()
        self.raises(CONNECTION, sending)
        self.assertEqual(socket.sent, 0)

    def test_the_words_of_a_close_hold_no_part_of_the_secret(self):
        socket = self.opened(prepare=self.signed)
        self.server.do(lambda: self.server.connections[0].close(4001, 'no: ' + SECRET[5:30]))
        until(lambda: not socket.open, 'the close was not seen')
        self.assertEqual(socket.close_words, '[redacted]')

    def test_a_loss_during_a_reply_and_after_one(self):
        def drop(connection, _text):
            connection.send_text('{"number": 1}')
            connection.send_text('{"number": 2}')
            connection.close(1011, 'broken')
        self.server.answer = drop
        socket = self.opened()
        socket.send({})
        events = socket.events(SECONDS, decode=json.loads)
        self.assertEqual([next(events), next(events)], [{'number': 1}, {'number': 2}])
        self.assertEqual(str(self.raises(CONNECTION, lambda: next(events))), 'The server closed the connection.')
        self.assertEqual(socket.close_code, 1011)

        self.server.answer = self.numbered
        socket = self.opened()
        socket.send({'name': 'a', 'count': 2})
        self.assertEqual(len(self.reply(socket)), 2)
        self.server.do(lambda: self.server.connections[1].get_io_stream().close(None))  # with no word of it
        until(lambda: not socket.open, 'the loss was not seen')
        self.raises(CONNECTION, lambda: socket.send({}))
        self.assertIsNone(socket.close_code)

    # Cancel and close.

    def test_a_cancel_at_the_opening(self):
        cancel = Gio.Cancellable()
        opening = self.aside(lambda: self.opened('/silent', cancellable=cancel))
        until(lambda: self.server.asked, 'the server was not asked')
        cancel.cancel()
        self.stopped(opening)
        self.stopped(lambda: self.opened(cancellable=cancel))
        self.assertEqual(self.server.connections, [])

    def test_a_cancel_while_reading(self):
        self.server.answer = lambda connection, _text: connection.send_text('{}')
        for whose in ('the connection', 'the reading'):
            with self.subTest(whose=whose):
                own, reading, first = Gio.Cancellable(), Gio.Cancellable(), threading.Event()
                socket = self.opened(cancellable=own)

                def read():
                    for _event in socket.events(30, reading):
                        first.set()
                socket.send({})
                reader = self.aside(read)
                self.assertTrue(first.wait(SECONDS))
                (own if whose == 'the connection' else reading).cancel()
                self.stopped(reader)
                self.assertFalse(socket.open)
                self.stopped(lambda: socket.send({}))

    def test_a_cancel_at_rest(self):
        cancel = Gio.Cancellable()
        socket = self.opened(cancellable=cancel)
        cancel.cancel()
        self.assertFalse(socket.open)
        self.stopped(lambda: socket.send({}))
        self.stopped(lambda: next(socket.events(30)))
        self.assertEqual(self.server.received, [])
        # One already cancelled, given to a reading.
        socket = self.opened()
        self.stopped(lambda: next(socket.events(30, cancel)))
        self.assertFalse(socket.open)

    def test_closed_by_this_side(self):
        socket = self.opened()
        socket.close()
        socket.close()
        self.assertFalse(socket.open)
        self.assertEqual(socket.close_code, 1000)
        self.raises(CONNECTION, lambda: socket.send({}))  # nobody pressed Stop: another may be opened
        socket = self.opened()
        reader = self.aside(lambda: next(socket.events(30)))
        until(lambda: socket._reading, 'nobody reads')
        socket.close()
        self.stopped(reader)

    def test_a_server_that_never_answers_a_close(self):
        ended = threading.Event()

        def script(stream):
            try:
                while True:
                    Bare.frame(stream)
            except (EOFError, OSError):
                ended.set()
        bare = Bare(script)
        self.addCleanup(bare.end)
        with mock.patch.object(sockets, 'CLOSE_SECONDS', .3):
            socket = self.sockets.open(bare.address, SECONDS)
            began = time.monotonic()
            socket.close()
        self.assertLess(time.monotonic() - began, SOON)
        self.assertTrue(ended.wait(SECONDS), 'the stream was not ended')

    # What a message may be.

    def test_a_message_over_the_bound(self):
        self.server.answer = lambda connection, _text: connection.send_text('x' * 2001)
        with mock.patch.object(sockets, 'MESSAGE_BYTES', 2000):
            socket = self.opened()
            socket.send({})
            self.raises(PROTOCOL, lambda: next(socket.events(SECONDS)))
        self.assertFalse(socket.open)

    def test_a_message_over_the_bound_in_pieces(self):
        def script(stream):
            for first, count in ((0x01, 1500), (0x80, 1500)):  # a text not yet whole, and its last piece
                stream.sendall(struct.pack('>BBH', first, 126, count) + b'x' * count)
            try:
                while True:
                    Bare.frame(stream)
            except (EOFError, OSError):
                pass
        bare = Bare(script)
        self.addCleanup(bare.end)
        with mock.patch.object(sockets, 'MESSAGE_BYTES', 2000), mock.patch.object(sockets, 'CLOSE_SECONDS', .3):
            socket = self.sockets.open(bare.address, SECONDS)
            self.raises(PROTOCOL, lambda: next(socket.events(SECONDS)))
            until(lambda: not threads(), 'the connection did not end')

    def test_a_message_of_megabytes_both_ways(self):
        self.server.answer = lambda connection, text: connection.send_text(text)
        socket = self.opened()
        socket.send('x' * MEGABYTES)
        came = next(socket.events(SECONDS))
        self.assertEqual(len(came), MEGABYTES + 2)
        self.assertEqual(came.replace(b'x', b''), b'""')
        socket.close()

    def test_a_message_that_is_no_text(self):
        self.server.answer = lambda connection, _text: connection.send_message(Soup.WebsocketDataType.BINARY,
                                                                               GLib.Bytes.new(b'{}'))
        socket = self.opened()
        socket.send({})
        self.raises(PROTOCOL, lambda: next(socket.events(SECONDS)))
        self.assertFalse(socket.open)

    def test_what_nobody_reads_is_bounded(self):
        self.server.answer = self.numbered
        with mock.patch.object(sockets, 'UNREAD_MESSAGES', 5):
            socket = self.opened()
            socket.send({'name': 'a', 'count': 20})
            until(lambda: not socket.open, 'it took more than its bound')
        events = socket.events(SECONDS, decode=json.loads)
        self.assertEqual([next(events)['number'] for _turn in range(5)], list(range(5)))
        self.raises(PROTOCOL, lambda: next(events))

    def test_many_messages_in_order_and_one_that_decode_refuses(self):
        self.server.answer = self.numbered
        self.server.greet = lambda connection: connection.send_text('{"type": "done"}')  # with the handshake's answer
        socket = self.opened(prepare=self.signed)
        self.assertEqual(self.reply(socket), [])
        socket.send({'name': 'a', 'count': 3000})
        self.assertEqual([event['number'] for event in self.reply(socket)], list(range(3000)))

        def refuse(raw):
            event = json.loads(raw)
            if event.get('number') == 1:
                raise ProviderError('The host says ' + SECRET, 429, ANSWER, SECRET)
            return event
        socket.send({'name': 'b', 'count': 2})
        events = socket.events(SECONDS, decode=refuse)
        self.assertEqual(next(events)['number'], 0)
        error = self.raises(ANSWER, lambda: next(events))
        self.assertEqual((error.status, error.code), (429, '[redacted]'))
        self.assertTrue(socket.open)  # an error the host says ends its reply, not the connection
        self.assertEqual(self.reply(socket), [])
        self.server.answer = lambda connection, _text: connection.send_text('not JSON')
        socket.send({})
        self.raises(PROTOCOL, lambda: next(socket.events(SECONDS, decode=json.loads)))
        self.assertEqual(socket.sent, 3)
        socket.close()

    def test_one_reader_at_a_time(self):
        self.server.answer = self.numbered
        socket = self.opened()
        socket.send({'name': 'a', 'count': 2})
        events = socket.events(SECONDS)
        next(events)
        with self.assertRaisesRegex(RuntimeError, 'being read already'):
            next(socket.events(SECONDS))
        events.close()
        self.assertEqual(len(self.reply(socket)), 1)
        socket.close()

    # At rest, and side by side.

    def test_pings_are_answered_and_sent_while_nobody_reads(self):
        self.server.answer = self.numbered
        pings = []

        def script(stream):
            try:
                while True:
                    if Bare.frame(stream) == 9:
                        pings.append(time.monotonic())
            except (EOFError, OSError):
                pass
        bare = Bare(script)
        self.addCleanup(bare.end)
        with mock.patch.object(sockets, 'KEEPALIVE_SECONDS', 1), mock.patch.object(sockets, 'CLOSE_SECONDS', .3):
            socket, pinging = self.opened(), self.sockets.open(bare.address, SECONDS)
            self.server.do(lambda: self.server.connections[0].set_keepalive_interval(1))
            until(lambda: self.server.pongs >= 2, 'the server had no pong')
            until(lambda: len(pings) >= 2, 'the server had no ping')
            self.assertGreater(socket.age, 1)
            socket.send({'name': 'a', 'count': 2})
            self.assertEqual(len(self.reply(socket)), 2)
            socket.close()
            pinging.close()

    def test_two_connections_at_once(self):
        self.server.answer = self.numbered
        both = threading.Barrier(2)

        def ask(name):
            socket = self.opened()
            both.wait(SECONDS)
            found = []
            for _turn in range(5):
                socket.send({'name': name, 'count': 200})
                found.append(self.reply(socket))
            self.assertEqual(len(threads()), 1)
            both.wait(SECONDS)
            socket.close()
            return found
        asked = {name: self.aside(lambda name=name: ask(name)) for name in ('a', 'b')}
        for name, result in asked.items():
            self.assertEqual(result(), [[{'name': name, 'number': number} for number in range(200)]] * 5)

    def test_the_thread_ends_with_the_last_connection_and_starts_again(self):
        self.assertEqual(threads(), [])
        first, second = self.opened(), self.opened()
        thread, = threads()
        first.close()
        self.assertTrue(second.open)
        self.assertEqual(threads(), [thread])
        second.close()
        until(lambda: not thread.is_alive(), 'the thread did not end')
        third = self.opened()
        self.assertEqual(len(threads()), 1)
        self.assertNotEqual(threads(), [thread])
        third.close()

    def test_shut_down(self):
        rest, reading = self.opened(), self.opened()
        reader = self.aside(lambda: next(reading.events(30)))
        opening = self.aside(lambda: self.opened('/silent'))
        until(lambda: reading._reading and self.server.asked, 'nobody reads and opens')
        self.sockets.shut_down()
        self.stopped(reader)
        self.stopped(opening)
        self.assertEqual(threads(), [])
        self.assertFalse(rest.open)
        self.stopped(lambda: rest.send({}))
        self.stopped(self.opened)
        self.assertEqual(threads(), [])


if __name__ == '__main__':
    unittest.main()
