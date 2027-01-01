"""The timeline widget: a session drawn as a list view over the reader, the newest part first, filled backwards,
keeping its place. Sessions are written straight into a temporary store, played through a real engine with the
scripted kind, or fed to a `SessionReader` by hand. Needs a display. Timings are printed, not asserted.

Broadway with no browser attached draws about one frame a second, so a test waits for frames as little as it can.
"""
from gettext import gettext as _
import json
import random
import sys
import tempfile
import threading
import time
import unittest
import uuid
from unittest.mock import patch

from gi.repository import Gdk, Gio, GLib, GObject, Graphene, Gtk

from engine_kind import Gate, safe_point, until
import walkthroughs as walks
from src import too_long
from src.artifact_ids import artifact_url
from src.engine import events as ev
from src.engine import reader as rd
from src.engine import records as rec
from src.engine.errors import EngineError
from src.engine.reader import Added, Changed, SessionReader
from src.run_store import RUN_COLUMNS
from src.runtime import Runtime
from src.widgets import timeline as tl
from src.widgets.approval_card import CompactToolRow
from test_engine import EngineCase, answer, finishing
from test_reader import answered, broken, call_for_approval, half_message, snapshot, thinking_and_tools, turn, two_models
from test_ui import pump_until

DISPLAY = Gdk.Display.get_default()
WAIT = 30  # seconds for anything that needs frames
REQUEST = {'kind': 'tool', 'name': 'echo'}
ROW_OF = {rd.REASONING: tl.REASONING, rd.TOOL_CALL: tl.TOOL, rd.STEP: tl.STEP, rd.SUBAGENT: tl.SUBAGENT,
          rd.INTERRUPT: tl.INTERRUPT, rd.ACTIVITY: tl.NOTE, rd.CUSTOM: tl.NOTE}


def expected_rows(tree):
    """The rows a reader's tree should make, said again here from the rule: each item a row, a step or a subagent
    a heading before its items, a stretch that stopped, failed or was cut off a row after its items, a run the
    reader gave up on a row after everything. The note of the session's plan is one only where it had not the whole."""
    rows = []

    def walk(item):
        kind, fields = item['kind'], item['fields']
        if kind == rd.MESSAGE:
            rows.append((item['id'], tl.USER if fields['role'] == 'user' else tl.ASSISTANT))
        elif kind in ROW_OF and (fields.get('name') != ev.PLAN_GIVEN or fields['value']['document'].get('sent') in ('part', 'none')):
            rows.append((item['id'], ROW_OF[kind]))
        for child in item['children']:
            walk(child)
        if kind == rd.STRETCH and (fields['truncated'] or fields['state'] in (rd.CANCELLED, rd.FAILED)):
            rows.append((f"end:{item['id']}", tl.ENDING))
        if kind == rd.RUN and fields['fault']:
            rows.append((f"fault:{item['id']}", tl.FAULT))
    walk(tree)
    return rows


def shown(case, widget, width=900, height=700):
    window = Gtk.Window(default_width=width, default_height=height)
    window.set_child(widget)
    window.present()
    case.addCleanup(window.destroy)
    pump_until(widget.get_mapped, WAIT)
    return window


class Frames:
    """The window's frames: how many, the work of each, and something to look at after each."""

    def __init__(self, case, window):
        clock = window.get_frame_clock()
        self.clock = clock
        self.count, self.work, self.watch = 0, [], None
        self._began = 0.0
        handlers = [clock.connect('before-paint', self._before), clock.connect('after-paint', self._after)]
        case.addCleanup(lambda: [clock.disconnect(handler) for handler in handlers])

    def _before(self, _clock):
        self._began = time.perf_counter()

    def _after(self, _clock):
        self.count += 1
        self.work.append(time.perf_counter() - self._began)
        if self.watch is not None:
            self.watch()

    def wait(self, frames=1):
        target = self.count + frames
        pump_until(lambda: self.count >= target, WAIT)


def y_of(timeline, row_id):
    widget = timeline.row_widget(row_id)
    if widget is None or not widget.get_mapped():
        return None
    found, point = widget.compute_point(timeline.scrolled, Graphene.Point())
    return point.y if found else None


def texts(widget):
    """The text of every label inside a widget, in order."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.Label) and child.get_visible():
            found.append(child.get_text())
        found += texts(child)
        child = child.get_next_sibling()
    return found


# Sessions written straight into the store: fast, and as the engine would have left them.

WORDS = ('the of and to in is that it was for on are as with his they at be this from have or one had by word but '
         'not what all were we when your can said there use an each which she do how their if will up other about '
         'out many then them these so some her would make like him into time has look two more write go see number '
         'scattered sunlight molecule wavelength atmosphere because shorter longer horizon').split()


def words(rng, low, high):
    want, out, size = rng.randint(low, high), [], 0
    while size < want:
        word = rng.choice(WORDS)
        out.append(word)
        size += len(word) + 1
    return ' '.join(out)


def markdownish(rng, low, high):
    """D16's replies: paragraphs, and now and then a list, a heading or a code block."""
    want, parts, size = rng.randint(low, high), [], 0
    while size < want:
        roll = rng.random()
        if roll < 0.15:
            part = '\n'.join('- ' + words(rng, 20, 80) for _ in range(rng.randint(2, 4)))
        elif roll < 0.22:
            part = '```\n' + '\n'.join(words(rng, 20, 60) for _ in range(rng.randint(2, 5))) + '\n```'
        elif roll < 0.32:
            part = '## ' + words(rng, 10, 40)
        else:
            part = words(rng, 80, 500)
        parts.append(part)
        size += len(part) + 2
    return '\n\n'.join(parts)


def _templates(session_id):
    """One run's events with stand-ins for its ids and texts, made by the event constructors once."""
    def run_events(with_tool):
        events = [(ev.run_started(session_id, '@S', ev.run_input(session_id, '@S', '@T', REQUEST,
                                                                  [ev.user_message('@U', '@Q')])), None)]
        if with_tool:
            events += [(ev.text_message_start('@B'), '@b'), (ev.text_message_end('@B'), None),
                       (ev.tool_call_start('@C', 'search_collection', '@B'), '@a'), (ev.tool_call_end('@C'), None),
                       (ev.tool_call_result('@R', '@C', '@r'), None)]
        events += [(ev.text_message_start('@A'), '@x'), (ev.text_message_end('@A'), None),
                   (ev.run_finished(session_id, '@S', ev.success()), None)]
        return [(event['type'], json.dumps(event), content) for event, content in events]
    return run_events(False), run_events(True)


def bulk_session(runs, session_id, count, seed=24):
    """A session of `count` finished runs, written in one transaction: about one in four with a tool call.

    Returns the number of rows the timeline should show."""
    rng = random.Random(seed)
    runs.create_session(session_id, 'chat', 'A long session')
    plain, tool = _templates(session_id)
    run_rows, event_rows, rows = [], [], 0
    at = time.time()
    for ordinal in range(1, count + 1):
        with_tool = rng.random() < 0.25
        ids = {'@T': f'run-{ordinal}', '@S': f'stretch-{ordinal}', '@U': f'u-{ordinal}', '@A': f'a-{ordinal}',
               '@B': f'b-{ordinal}', '@C': f'c-{ordinal}', '@R': f'r-{ordinal}'}
        values = {'@Q': words(rng, 40, 300), '@x': markdownish(rng, 200, 3000), '@b': words(rng, 0, 120) or 'Looking.',
                  '@a': json.dumps({'query': words(rng, 20, 80)}), '@r': words(rng, 500, 4000)}
        run_rows.append((ids['@T'], session_id, ordinal, 'tool', rec.COMPLETED, None, 2, 0, json.dumps(REQUEST), None,
                         at, at, at))
        for sequence, (kind, text, content) in enumerate(tool if with_tool else plain, 1):
            for key, value in ids.items():
                text = text.replace(key, value)
            for key in ('@Q', '@r'):
                text = text.replace(key, json.dumps(values[key])[1:-1])
            event_rows.append((session_id, ordinal, sequence, ids['@S'], kind, at, text,
                               values[content] if content else None))
        rows += 4 if with_tool else 2
    with runs._get_conn() as conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.executemany(f'INSERT INTO runs({RUN_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', run_rows)
        conn.executemany('INSERT INTO run_events(session_id,ordinal,sequence,stretch_id,type,at,event,content) '
                         'VALUES (?,?,?,?,?,?,?,?)', event_rows)
        conn.commit()
    return rows


class Held:
    """Pieces the loader hands to the timeline, after the first, held until the test lets each go: the loader has
    read and folded the next piece by then, and waits until it is taken."""

    def __init__(self, deliver):
        self.deliver, self.pieces, self.free = deliver, [], 1

    def __call__(self, piece):
        if self.free:
            self.free -= 1
            self.deliver(piece)
        else:
            self.pieces.append(piece)

    def release(self):
        if self.pieces:
            self.deliver(self.pieces.pop(0))
        else:
            self.free += 1

    def release_all(self):
        self.free = 10 ** 6
        while self.pieces:
            self.deliver(self.pieces.pop(0))


class MemoryStore:
    """A run store in memory, as the timeline and a follower use one: sessions of runs (`Log.run`), each run
    given its ordinal; each `read_events` noted with the thread it ran on."""

    def __init__(self, sessions):
        self.sessions, self.reads = sessions, []
        for session_id, runs in sessions.items():
            for ordinal, run in enumerate(runs, 1):
                run.update(ordinal=ordinal, session_id=session_id)

    def read_session(self, session_id, limit=None, before=None):
        runs = [run for run in self.sessions[session_id] if before is None or run['ordinal'] < before]
        page = runs[-limit:] if limit else runs
        older = page[0]['ordinal'] if page and len(page) < len(runs) else None
        return [dict(run, events=list(run['events'])) for run in page], older

    def get_run(self, run_id):
        return next((dict(run) for runs in self.sessions.values() for run in runs if run['id'] == run_id), None)

    def read_events(self, run_id, after=0):
        run = self.get_run(run_id)
        rows = [row for row in run['events'] if row['sequence'] > after] if run else []
        self.reads.append((run_id, after, len(rows), threading.current_thread() is threading.main_thread()))
        return rows


class MemoryEngine:
    """Enough of an engine to follow runs: its subscriptions are noted, or `subscribe` raises."""

    def __init__(self, store, subscribe=None):
        self.run_store, self.subscriptions, self.left, self._subscribe = store, [], [], subscribe

    def read_session(self, params):
        runs, before = self.run_store.read_session(params['contextId'], params.get('limit'), params.get('before'))
        return {'runs': runs, 'before': before}

    def read_events(self, params):
        return self.run_store.read_events(params['taskId'], params.get('after') or 0)

    def get_run(self, params):
        return self.run_store.get_run(params['taskId'])

    def subscribe_events(self, params, deliver, closed):
        if self._subscribe is not None:
            self._subscribe(params)
        self.subscriptions.append(params)
        return len(self.subscriptions)

    def unsubscribe(self, subscription):
        self.left.append(subscription)

    def get_task(self, params):
        return {'id': params['id'], 'status': {'state': rec.FAILED}}


class Spying:
    """A real engine, with its store's `read_events` noted with the thread it ran on."""

    def __init__(self, engine):
        self._engine, self.reads = engine, []

    def read_events(self, params):
        rows = self._engine.read_events(params)
        self.reads.append((params['taskId'], params.get('after') or 0, len(rows),
                           threading.current_thread() is threading.main_thread()))
        return rows

    def __getattr__(self, name):
        return getattr(self._engine, name)


# Runs fed to a reader by hand.

class Log:
    """A run's stored rows, numbered as written; `content` is a start's whole text."""

    def __init__(self, task_id, session_id):
        self.task_id, self.session_id, self.rows, self.stretches = task_id, session_id, [], 0

    def add(self, event, content=None):
        self.rows.append({'sequence': len(self.rows) + 1, 'type': event['type'], 'event': event, 'content': content})
        return self

    def start(self, *messages, resume=None):
        self.stretches += 1
        stretch = f'{self.task_id}-s{self.stretches}'
        return self.add(ev.run_started(self.session_id, stretch, ev.run_input(
            self.session_id, stretch, self.task_id, REQUEST, list(messages), resume=resume)))

    def stretch(self):
        return f'{self.task_id}-s{self.stretches}'

    def finish(self, outcome=None):
        return self.add(ev.run_finished(self.session_id, self.stretch(), outcome or ev.success()))

    def text(self, message_id, text, **fields):
        return self.add(ev.text_message_start(message_id, **fields), text).add(ev.text_message_end(message_id))

    def run(self, state=rec.COMPLETED):
        return {'id': self.task_id, 'state': state, 'events': self.rows}


def short_runs(session_id, count, tall_last=0, prefix='short'):
    runs = []
    for number in range(count):
        log = Log(f'{prefix}-{number}', session_id).start(ev.user_message(f'su-{number}', f'Question {number}'))
        reply = f'Answer {number}.' if number < count - 1 or not tall_last else '\n\n'.join(
            f'Line {line} of a reply taller than the view.' for line in range(tall_last))
        runs.append(log.text(f'sa-{number}', reply).finish().run())
    return runs


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class FillTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-timeline-')
        self.addCleanup(temp.cleanup)
        self.runtime = Runtime(temp.name).start()
        self.addCleanup(self.runtime.stop)
        self.runs = self.runtime.context.storage.db.runs

    def test_fill_2000_turns_and_the_place_does_not_move(self):
        """Two openings of one session of 2,000 turns: scrolled to the very top of the first page, each older
        piece goes in directly above the first row; and at the end, following, each goes in far above. The row
        watched (the first; the last) is where it was, to the pixel, on every frame through every piece."""
        session_id = str(uuid.uuid4())
        began = time.perf_counter()
        expected = bulk_session(self.runs, session_id, 2000)
        made = time.perf_counter() - began
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        deliver = timeline._piece_arrived
        window = shown(self, timeline)
        frames = Frames(self, window)
        adjustment = timeline.scrolled.get_vadjustment()
        pieces = timeline.stats['pieces']
        report = []
        for case in ('top', 'end'):
            held = timeline._piece_arrived = Held(deliver)
            first: list = []
            work: list = []   # (pieces in, the frame's work)
            seen: list = []   # each frame from the watch on: (pieces in, the watched row's y, at the end)
            watched: list = []

            def look():
                work.append((len(pieces), frames.work[-1]))
                if timeline.store.get_n_items() and not first:
                    first.append(time.perf_counter())
                if watched:
                    seen.append((len(pieces), y_of(timeline, watched[0]), timeline.at_end()))
            frames.watch = look
            opened = time.perf_counter()
            timeline.open(MemoryEngine(self.runs), session_id)
            pump_until(lambda: len(pieces) == 1 and timeline.at_end() and not timeline.going_to_end, WAIT)
            at_end = time.perf_counter()
            frames_to_end = timeline.stats['end_frames'][-1]
            self.assertEqual(timeline.rows()[-1], ('run-2000/message:a-2000', tl.ASSISTANT))
            self.assertTrue(timeline.following)
            self.assertFalse(timeline.jump_button.get_visible())
            if case == 'top':  # the person went up to the first row loaded, where the older ones go in
                adjustment.set_value(0)
                frames.wait(1)
                self.assertFalse(timeline.following)
                self.assertTrue(timeline.jump_button.get_visible())
                row = timeline.store.get_item(0)
            else:
                row = timeline.store.get_item(timeline.store.get_n_items() - 1)
            y_watched = y_of(timeline, row.id)
            self.assertIsNotNone(y_watched)
            watched.append(row.id)
            frames.wait(1)  # a frame with the first piece alone, looked at
            held.release_all()
            pump_until(lambda: timeline.complete and not timeline.busy, WAIT)
            frames.wait(1)
            done = time.perf_counter()
            frames.watch = None
            self.assertEqual([piece['runs'] for piece in pieces], [30, 500, 500, 500, 470])
            self.assertEqual(sorted({count for count, _y, _end in seen}), [1, 2, 3, 4, 5],
                             'a piece went in on a frame not looked at')
            moved = [(count, y) for count, y, _end in seen if y != y_watched]
            self.assertEqual(moved, [], f'{case}: the watched row at {y_watched} moved (pieces in, its y)')
            if case == 'top':
                self.assertEqual(adjustment.get_value() > 0, True)
                self.assertFalse(timeline.following)
            else:
                self.assertEqual([count for count, _y, end in seen if not end], [], 'left the end')
                self.assertTrue(timeline.following)
            self.assertEqual(timeline.store.get_n_items(), expected)
            self.assertEqual(timeline.rows(), expected_rows(timeline.session.tree()))
            self.assertLess(done - opened, 120)
            inserted = [max(w for n, w in work if n == count) for count in range(1, 6)]
            report.append(
                f'\n  {case}: watched {row.id} at y {y_watched:.1f} on {len(seen)} frames; first frame with rows '
                f'{(first[0] - opened) * 1000:.0f} ms; at the end {(at_end - opened) * 1000:.0f} ms '
                f'({frames_to_end} frames going there); all pieces in {done - opened:.2f} s'
                '\n    pieces (runs: read, fold on the worker; put in on the main loop; the work of its frame):'
                + ''.join(f"\n      {p['runs']}: {p['read'] * 1000:.0f} ms, {p['fold'] * 1000:.0f} ms; "
                          f"{p['insert'] * 1000:.0f} ms; {w * 1000:.0f} ms" for p, w in zip(pieces, inserted))
                + f'\n    frame work, most: {max(w for _n, w in work) * 1000:.0f} ms')
        built = timeline.stats['built']
        sys.stderr.write(
            f'\ntimeline, 2000 turns ({expected} rows), session written in {made:.2f} s; each opening waits on '
            f'Broadway, about a frame a second, for each piece:' + ''.join(report)
            + f'\n  list items set up {timeline.stats["setups"]}, binds {timeline.stats["binds"]}, row widgets '
            f'{sum(built.values())} {built}\n')


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class StreamTests(EngineCase):
    def test_streamed_text_is_drawn_once_a_frame_and_the_view_follows_or_keeps_still(self):
        context_id = str(uuid.uuid4())
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        window = shown(self, timeline, height=500)
        frames = Frames(self, window)
        timeline.open(self.engine, context_id)
        pump_until(lambda: timeline.complete, WAIT)
        first, many, more, most = Gate(), Gate(), Gate(), Gate()

        def write(context):
            message = context.text(message_id='m-stream')
            message.write('Hello. ')
            first(context)
            for number in range(60):
                message.write(f'Line {number}.\n\n')
            many(context)
            for number in range(20):
                message.write(f'More {number}.\n\n')
            more(context)
            for number in range(20):
                message.write(f'Most {number}.\n\n')
            most(context)
            message.end()
        task_id = self.start([[write, finishing]], context_id=context_id)['id']
        timeline.follow(task_id)
        row_id = f'{task_id}/message:m-stream'
        pump_until(lambda: first.reached.is_set() and timeline.row_widget(row_id) is not None
                   and 'Hello.' in ' '.join(texts(timeline.row_widget(row_id))), WAIT)
        widget = timeline.row_widget(row_id)
        row = widget.row
        self.assertTrue(timeline.following)
        # Sixty pieces between two frames are drawn once: the draws at a frame, not a bind's.
        changed_on = []
        row.connect('changed', lambda _row: changed_on.append(frames.clock.get_frame_counter()))
        frames.wait(1)
        before = widget.ticks
        first.open()
        pump_until(lambda: many.reached.is_set() and 'Line 59.' in row.fields['text'], WAIT)
        frames.wait(1)
        spanned, pieces, drawn = len(set(changed_on)), len(changed_on), widget.ticks - before
        self.assertGreaterEqual(pieces, 60)
        self.assertGreaterEqual(drawn, 1)
        self.assertLessEqual(drawn, spanned)
        self.assertIn('Line 59.', ' '.join(texts(widget)))
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        self.assertTrue(timeline.following)
        adjustment = timeline.scrolled.get_vadjustment()

        def moved_away_while_going(move):
            """The view goes to the end; the person moves it up as `move` does: it stays where they put it."""
            timeline.go_to_end()
            self.assertTrue(timeline.going_to_end)
            move()
            self.assertFalse(timeline.going_to_end)
            self.assertFalse(timeline.following)
            frames.wait(1)
            self.assertFalse(timeline.following)
            self.assertTrue(timeline.jump_button.get_visible())
            return adjustment.get_value(), y_of(timeline, row_id)
        # A scrollbar dragged up, as the adjustment sees it, while going to the end: nothing pulls it back.
        place = moved_away_while_going(lambda: adjustment.set_value(adjustment.get_value() - 200))
        many.open()
        pump_until(lambda: more.reached.is_set() and 'More 19.' in row.fields['text'], WAIT)
        frames.wait(1)
        self.assertIn('More 19.', ' '.join(texts(widget)))
        self.assertEqual((adjustment.get_value(), y_of(timeline, row_id)), place)
        self.assertTrue(timeline.jump_button.get_visible())
        timeline.jump_button.emit('clicked')
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        self.assertTrue(timeline.following)
        self.assertFalse(timeline.jump_button.get_visible())

        # Page Up while going to the end; the list view moves its focus up a page.
        def page_up():
            timeline.keys.emit('key-pressed', Gdk.KEY_Page_Up, 0, Gdk.ModifierType(0))
            adjustment.set_value(adjustment.get_value() - adjustment.get_page_size())
        place = moved_away_while_going(page_up)
        more.open()
        pump_until(lambda: most.reached.is_set() and 'Most 19.' in row.fields['text'], WAIT)
        frames.wait(1)
        self.assertEqual((adjustment.get_value(), y_of(timeline, row_id)), place)
        timeline.jump_button.emit('clicked')
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        self.assertTrue(timeline.following)
        most.open()
        pump_until(lambda: not timeline.busy and self.state(task_id) == rec.COMPLETED, WAIT)
        sys.stderr.write(f'\nstreaming: {pieces} pieces arriving on {spanned} frame(s) drawn at {drawn} frame(s)\n')


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class ModelTests(unittest.TestCase):
    """How the reader's changes reach the model, with no display needed."""

    def assertRows(self, timeline, session):
        self.assertEqual(timeline.rows(), expected_rows(session.tree()))

    def test_a_piece_of_text_is_no_insertion_and_an_item_is_one_insertion_in_place(self):
        for walk in walks.all_walks(artifact_url):
            with self.subTest(walk=walk.name):
                session = SessionReader(walk.thread_id)
                timeline = tl.Timeline()
                notices = []
                timeline.store.connect('items-changed', lambda _s, *notice: notices.append(notice))
                run, changes = session.add_run(walk.task_id)
                timeline.apply(changes)
                for sequence, event in walk.events:
                    count = len(notices)
                    changes = run.feed(sequence, event)
                    timeline.apply(changes)
                    self.assertRows(timeline, session)
                    made = notices[count:]
                    if all(isinstance(change, Changed) for change in changes) and sequence is None:
                        self.assertEqual(made, [], f'{event["type"]} changed the model')
                    leaves = [change for change in changes if isinstance(change, Added)
                              and change.item['kind'] in (rd.MESSAGE, rd.REASONING, rd.TOOL_CALL, rd.INTERRUPT)]
                    if len(leaves) == 1 and len(changes) == 1:
                        place = [row_id for row_id, _kind in timeline.rows()].index(leaves[0].item['id'])
                        self.assertEqual(made, [(place, 0, 1)])
                    self.assertTrue(all(removed == 0 for _p, removed, _a in made))
                replayed = SessionReader(walk.thread_id)
                again = tl.Timeline()
                rows, _open = snapshot(walk.events, len(walk.events))
                state = rec.WORKING if run.stretch_open else rec.COMPLETED  # walk 8 ends with its run still working
                again.apply(replayed.add_page([{'id': walk.task_id, 'state': state, 'events': rows}], None))
                self.assertEqual(again.rows(), timeline.rows())
                self.assertTrue(again.complete)

    def test_a_text_piece_changes_one_row_and_a_page_is_one_splice(self):
        session = SessionReader('s')
        timeline = tl.Timeline()
        notices = []
        timeline.store.connect('items-changed', lambda _s, *notice: notices.append(notice))
        timeline.apply(session.add_page(short_runs('s', 5), 1))
        self.assertEqual(notices, [(0, 0, 10)])
        timeline.apply(session.add_page(short_runs('s', 8)[5:], None))
        self.assertEqual(notices[1:], [(0, 0, 6)])
        run, changes = session.add_run('live')
        timeline.apply(changes)
        log = Log('live', 's').start(ev.user_message('lu', 'Go'))
        log.add(ev.text_message_start('la'))
        for row in log.rows:
            timeline.apply(run.feed(row['sequence'], row['event']))
        self.assertEqual(notices[2:], [(16, 0, 1), (17, 0, 1)])
        row = timeline.store.get_item(17)
        changed = []
        row.connect('changed', lambda _row: changed.append(row.fields['text']))
        for piece in ('One', ' two', ' three.'):
            timeline.apply(run.feed(None, ev.text_message_content('la', piece)))
        self.assertEqual(len(notices), 4)
        self.assertEqual(changed, ['One', 'One two', 'One two three.'])
        self.assertEqual(timeline.store.get_item(17), row)

    def test_a_reader_fault_shows_the_same_live_and_replayed(self):
        log = Log('broken', 's').start(ev.user_message('bu', 'Go')).add(ev.step_started('one'))
        log.add({'type': ev.STEP_FINISHED, 'stepName': 7})
        live_session, replayed_session = SessionReader('s'), SessionReader('s')
        live, replayed = tl.Timeline(), tl.Timeline()
        run, changes = live_session.add_run('broken')
        live.apply(changes)
        for row in log.rows:
            live.apply(run.feed(row['sequence'], row['event']))
        replayed.apply(replayed_session.add_page([log.run(rec.WORKING)], None))
        self.assertEqual(live.rows(), replayed.rows())
        self.assertEqual(live.rows()[-1], ('fault:run:broken', tl.FAULT))
        self.assertRows(live, live_session)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class LiveAndReplayedTests(EngineCase):
    """Runs through a real engine: the rows of a timeline that followed the run live are the rows of one that
    opened the session after it ended."""

    def play(self, stretches, during=None):
        context_id = str(uuid.uuid4())
        live = tl.Timeline()
        self.addCleanup(live.close)
        live.open(self.engine, context_id)
        pump_until(lambda: live.complete, WAIT)
        first = Gate()
        task_id = self.start([[first, *stretches[0]], *stretches[1:]], context_id=context_id)['id']
        live.follow(task_id)
        first.open()
        if during is not None:
            during(task_id, live)
        pump_until(lambda: self.state(task_id) in rec.TERMINAL and not live.busy, WAIT)
        replayed = tl.Timeline()
        self.addCleanup(replayed.close)
        replayed.open(self.engine, context_id)
        pump_until(lambda: replayed.complete and not replayed.busy, WAIT)
        self.assertEqual(live.rows(), replayed.rows())
        self.assertEqual(live.rows(), expected_rows(replayed.session.tree()))
        return task_id, live

    def answer_when_asked(self, payload=None):
        def during(task_id, timeline):
            pump_until(lambda: self.state(task_id) in rec.WAITING and any(
                row.kind == tl.INTERRUPT and row.fields['state'] == rd.OPEN for row in timeline.store), WAIT)
            asked = [row for row in timeline.store if row.kind == tl.INTERRUPT and row.fields['state'] == rd.OPEN]
            self.engine.send(answer(task_id, [ev.resume_entry(asked[0].fields['interruptId'], payload=payload)]))
        return during

    def test_scripted_runs_give_the_same_rows_live_and_replayed(self):
        pausing, cancelling = Gate(), Gate()

        def pause(task_id, timeline):
            pump_until(pausing.reached.is_set, WAIT)
            self.engine.pause({'taskId': task_id})
            pausing.open()
            self.answer_when_asked()(task_id, timeline)

        def cancel(task_id, _timeline):
            pump_until(cancelling.reached.is_set, WAIT)
            self.engine.cancel_task({'id': task_id})

        cases = {
            'text, reasoning, tool calls with results, a step': ([[thinking_and_tools]], None, None),
            'a subagent each, one failing': ([[two_models, finishing]], None, None),
            'an ask answered': ([[call_for_approval], [answered, finishing]],
                                self.answer_when_asked({'optionId': 'allow_once'}), None),
            'a pause': ([[turn(1), pausing, turn(2), safe_point, turn(3), finishing], [turn(4), finishing]], pause, None),
            'a cancel mid-message': ([[half_message(cancelling), finishing]], cancel, tl.ENDING),
            'a failure': ([[broken]], None, tl.ENDING),
        }
        for name, (stretches, during, last) in cases.items():
            with self.subTest(run=name):
                _task_id, timeline = self.play(stretches, during)
                kinds = [kind for _id, kind in timeline.rows()]
                if last is not None:
                    self.assertEqual(kinds[-1], last)
                if name == 'an ask answered':
                    self.assertIn(tl.INTERRUPT, kinds)
                if name.startswith('a subagent'):
                    self.assertEqual(kinds.count(tl.SUBAGENT), 2)
        self.db.settings.set('approval.wait_seconds', 1)
        _task_id, timeline = self.play([[call_for_approval], [answered, finishing]])
        asked = [row for row in timeline.store if row.kind == tl.INTERRUPT]
        self.assertEqual(asked[0].fields['state'], ev.CANCELLED)

    def test_a_refused_run_ends_with_its_refusal_live_and_replayed(self):
        context_id = str(uuid.uuid4())
        live = tl.Timeline()
        self.addCleanup(live.close)
        live.open(self.engine, context_id)
        pump_until(lambda: live.complete, WAIT)
        with patch.object(self.kinds['tool'], 'refuse', lambda record, settings: 'Not here (a test).'):
            task = self.start([[finishing]], context_id=context_id)
        self.assertEqual(task['status']['state'], rec.REJECTED)
        live.follow(task['id'])
        pump_until(lambda: not live.busy and task['id'] not in live._followers, WAIT)
        replayed = tl.Timeline()
        self.addCleanup(replayed.close)
        replayed.open(self.engine, context_id)
        pump_until(lambda: replayed.complete and not replayed.busy, WAIT)
        for timeline in (live, replayed):
            drawn = EndedTests.drawn(timeline)
            self.assertEqual([kind for _id, kind, _text, _copy in drawn], [tl.ENDING])
            self.assertIn(_('Failed'), drawn[0][2])
            self.assertIn('Not here (a test).', drawn[0][2])
            self.assertEqual(timeline.store.get_item(0).fields['reason'], 'rejected')

    def test_a_plan_document_written_twice_is_one_row_live_and_replayed(self):
        def write(context):
            for version in (1, 2):
                context.emit(ev.activity_snapshot('planDocument', 'planDocument', {
                    'version': version, 'size': 9, 'title': 'Tidy', 'callId': f'c{version}'}))
        _task_id, live = self.play([[write, finishing]])
        written = [row for row in live.store if row.fields.get('activityType') == 'planDocument']
        self.assertEqual([(row.kind, row.fields['content']['version']) for row in written], [(tl.NOTE, 2)])

    def test_a_plan_that_did_not_fit_has_a_row_and_one_that_did_has_none(self):
        """WP-477: of the session's plan a run was given, a person is told what the agent was not."""
        def given(context):
            for sent in ({}, {'sent': 'line'}, {'sent': 'part'}, {'sent': 'none'}):
                context.emit(ev.custom(ev.PLAN_GIVEN, {'document': {'version': 1, 'title': 'T', 'start': 0, **sent}, 'content': '<b>Words</b>'}))
        _task_id, live = self.play([[given, finishing]])
        rows = [row for row in live.store if row.fields.get('name') == ev.PLAN_GIVEN]
        self.assertEqual([row.fields['value']['document']['sent'] for row in rows], ['part', 'none'])
        timeline = tl.Timeline()  # held: the row keeps it weakly
        for row, said in zip(rows, (_('The plan is too long to be given to this model whole. The agent was given a part of it.'),
                                    _('The plan did not fit this model’s context. The agent was given none of it.'))):
            note = tl.NoteRow(timeline)
            note.bind(row)
            self.assertEqual((note.title.get_text(), note.content.get_text(), note.expander.get_visible()), (_('Plan'), said, False))

    def test_a_run_cut_off_shows_the_same_live_and_replayed(self):
        writer = self.runtime.context.storage.writer
        context_id = str(uuid.uuid4())
        live = tl.Timeline()
        self.addCleanup(live.close)
        live.open(self.engine, context_id)
        pump_until(lambda: live.complete, WAIT)
        gate = Gate()
        task_id = self.start([[half_message(gate), finishing]], context_id=context_id)['id']
        live.follow(task_id)
        pump_until(lambda: gate.reached.is_set() and task_id in live._followers
                   and live._followers[task_id].reader.last >= 3, WAIT)
        tries: list = []

        def foreign():  # another store's job that fails once, as a full disk would
            tries.append(1)
            if len(tries) == 1:
                raise OSError('The disk is full (a test)')
        writer.submit(foreign)
        pump_until(lambda: writer.error is not None, WAIT)
        self.addCleanup(lambda: (writer.retry(), until(lambda: writer.idle)))
        from src.engine import engine as engine_module
        with self.assertLogs(engine_module.log, 'WARNING') as stopped:  # said as it stops, and tested here
            self.engine.stop()
        self.assertEqual(stopped.output, [f'WARNING:{engine_module.log.name}:The storage is not taking writes; '
                                          'the runs still working are closed when Tureen starts'])
        pump_until(lambda: not live.busy, WAIT)
        replayed = tl.Timeline()
        self.addCleanup(replayed.close)
        # Opened with the engine stopped, the run left working cannot be followed: it is said, and cut off.
        with self.assertLogs(tl.log, 'WARNING') as said:
            replayed.open(self.engine, context_id)
            pump_until(lambda: replayed.complete and not replayed.busy, WAIT)
        self.assertEqual(said.output, [f'WARNING:{tl.log.name}:The timeline cannot follow run {task_id}: '
                                       'The engine is not running'])
        self.assertEqual(live.rows(), replayed.rows())
        ending = live.store.get_item(live.store.get_n_items() - 1)
        self.assertEqual((ending.kind, ending.fields['reason'], ending.fields['taskState']),
                         (tl.ENDING, 'truncated', rec.WORKING))
        writer.retry()
        until(lambda: writer.idle)


def every_kind(session_id):
    """Runs holding every kind of row, fed by hand: (runs, the ids that matter)."""
    image = str(uuid.uuid4())
    url = artifact_url(image)
    options = walks.OPTIONS
    shown_run = Log('kinds', session_id).start(ev.user_message('k-u', [ev.text_part('Look at this'),
                                                                        ev.media_part('image', url, 'image/png')]))
    shown_run.add(ev.reasoning_start('k-r')).add(ev.reasoning_message_start('k-r'), 'Thinking it over.')
    shown_run.add(ev.reasoning_message_end('k-r')).add(ev.reasoning_end('k-r'))
    shown_run.text('k-a', 'Here is **bold** text.')
    shown_run.add(ev.step_started('look'))
    shown_run.add(ev.tool_call_start('k-c1', 'shell'), '{"command": "ls"}').add(ev.tool_call_end('k-c1'))
    shown_run.add(ev.tool_call_result('k-c1r', 'k-c1', 'a b'))
    shown_run.add(ev.step_finished('look'))
    shown_run.add(ev.tool_call_start('k-c2', 'generate_image'), '{}').add(ev.tool_call_end('k-c2'))
    shown_run.add(ev.tool_call_result('k-c2r', 'k-c2', [ev.text_part('Here.'), ev.media_part('image', url, 'image/png')]))
    shown_run.add(ev.subagent_started('k-s1', 'Local / qwen')).text('k-sm', 'Corn', subagent_run_id='k-s1')
    shown_run.add(ev.subagent_finished('k-s1'))
    shown_run.add(ev.subagent_started('k-s2', 'Remote / gemma')).add(ev.subagent_error('k-s2', 'Connection refused'))
    shown_run.add(ev.activity_snapshot('k-act', 'checklist', {'steps': ['look', 'answer']}))
    shown_run.finish()
    asking = Log('asking', session_id).start(ev.user_message('q-u', 'Push?'))
    asking.add(ev.tool_call_start('q-c', 'shell'), '{"command": "git push"}').add(ev.tool_call_end('q-c'))
    asking.finish(ev.interrupted([ev.interrupt('q-i', ev.APPROVAL, 'Run git push?', 'q-c', ev.approval_schema(options),
                                               options=options, risk='network')]))
    answered_run = Log('answered', session_id).start(ev.user_message('d-u', 'Push now?'))
    answered_run.add(ev.tool_call_start('d-c', 'shell'), '{}').add(ev.tool_call_end('d-c'))
    answered_run.finish(ev.interrupted([ev.interrupt('d-i', ev.APPROVAL, 'Run it?', 'd-c', ev.approval_schema(options),
                                                     options=options)]))
    answered_run.start(resume=[ev.resume_entry('d-i', payload={'optionId': 'allow_once'})])
    answered_run.add(ev.tool_call_result('d-cr', 'd-c', 'Pushed.')).finish()
    question = Log('question', session_id).start(ev.user_message('n-u', 'Paint it'))
    schema = {'type': 'object', 'required': ['answer'], 'properties': {'answer': {'type': 'string'}}}
    question.finish(ev.interrupted([ev.interrupt('n-i', ev.QUESTION, 'Which colour?', response_schema=schema)]))
    paused = Log('paused', session_id).start(ev.user_message('p-u', 'Wait')).finish(
        ev.interrupted([ev.interrupt('p-i', ev.PAUSED)]))
    failed = Log('failed', session_id).start(ev.user_message('f-u', 'Big')).add(ev.run_error('Out of memory', 'oom'))
    stopped = Log('stopped', session_id).start(ev.user_message('c-u', 'Stop me')).finish(ev.cancelled())
    cut = Log('cut', session_id).start(ev.user_message('t-u', 'Cut')).add(ev.text_message_start('t-a'), 'Half')
    broken_run = Log('broken', session_id).start(ev.user_message('b-u', 'Break'))
    broken_run.add({'type': ev.STEP_STARTED, 'stepName': 7})
    runs = [shown_run.run(), asking.run(rec.AUTH_REQUIRED), answered_run.run(), question.run(rec.INPUT_REQUIRED),
            paused.run(rec.INPUT_REQUIRED), failed.run(rec.FAILED), stopped.run(rec.CANCELED), cut.run(rec.FAILED),
            broken_run.run(rec.FAILED)]
    return runs, image


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class RowTests(unittest.TestCase):
    def test_each_kind_of_row_shows_its_content_and_its_buttons_answer_by_signal(self):
        session = SessionReader('kinds-session')
        rendered = []
        timeline = tl.Timeline(renderers={'generate_image': lambda fields: rendered.append(fields['result'])
                                          or Gtk.Label(label='Rendered by the owner')})
        runs, image = every_kind('kinds-session')
        timeline.apply(session.add_page(runs, None))
        self.assertEqual(timeline.rows(), expected_rows(session.tree()))
        shown(self, timeline, height=900)
        signals = []
        timeline.connect('answer', lambda _t, *args: signals.append(('answer', *args)))
        timeline.connect('stop', lambda _t, *args: signals.append(('stop', *args)))
        pump_until(lambda: all(timeline.row_widget(row_id) is not None for row_id, _kind in timeline.rows()), WAIT)

        def widget(row_id):
            return timeline.row_widget(row_id)
        user = widget('kinds/message:k-u')
        self.assertEqual(user.label.get_text(), 'Look at this')
        chips = texts(user.attachments)
        self.assertEqual(chips, [_('Attachment {0}').format('image')])
        reasoning = widget('kinds/reasoning:k-r')
        self.assertEqual((reasoning.expander.get_label(), reasoning.expander.get_expanded()), (_('Thinking'), False))
        self.assertEqual(reasoning.label.get_text(), 'Thinking it over.')
        self.assertIn('bold', ' '.join(texts(widget('kinds/message:k-a').view)))
        step = widget(next(row_id for row_id, kind in timeline.rows() if kind == tl.STEP))
        self.assertEqual(step.name.get_text(), 'look')
        shell = widget('kinds/tool_call:k-c1')
        self.assertEqual((shell.name.get_text(), shell.state.get_text(), shell.get_margin_start()),
                         ('shell', _('Done'), tl.INDENT))
        self.assertFalse(shell.arguments.get_expanded())
        self.assertIn('a b', texts(shell.result))
        shell.arguments.set_expanded(True)
        buffer = shell.code.get_buffer()
        self.assertEqual(buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True), '{"command": "ls"}')
        self.assertTrue(timeline.store.get_item(timeline.rows().index(('kinds/tool_call:k-c1', tl.TOOL))).ui['expanded'])
        self.assertIn('Rendered by the owner', texts(widget('kinds/tool_call:k-c2').result))
        self.assertEqual(rendered[0][1]['source']['value'], artifact_url(image))
        subagents = [widget(row_id) for row_id, kind in timeline.rows() if kind == tl.SUBAGENT]
        self.assertEqual([(w.name.get_text(), w.state.get_text(), w.error.get_text()) for w in subagents],
                         [('Local / qwen', _('Done'), ''), ('Remote / gemma', _('Failed'), 'Connection refused')])
        self.assertEqual(widget('kinds/message:k-sm').get_margin_start(), tl.INDENT)
        note = widget(next(row_id for row_id, kind in timeline.rows() if kind == tl.NOTE))
        self.assertEqual(note.title.get_text(), 'checklist')
        # An approval: each option a button, and Stop; each says so by signal.
        asking = widget('asking/interrupt:asking-s1:q-i')
        self.assertEqual(asking.title.get_text(), _('Approval needed'))
        self.assertEqual([button.get_label() for button in asking.buttons],
                         [option['name'] for option in walks.OPTIONS] + [_('Stop')])
        asking.buttons[0].emit('clicked')
        asking.buttons[-1].emit('clicked')
        self.assertEqual(signals, [('answer', 'asking', 'q-i', {'optionId': 'allow_once'}), ('stop', 'asking')])
        self.assertEqual(widget('asking/tool_call:q-c').state.get_text(), _('Waiting for approval'))
        # Answered: how, and no buttons.
        done = widget('answered/interrupt:answered-s1:d-i')
        self.assertEqual(done.buttons, [])
        self.assertFalse(done.actions.get_visible())
        self.assertEqual(done.answered.get_text(), _('Answered: {0}').format('Allow once'))
        # A question takes typed text; a pause carries on.
        question = widget('question/interrupt:question-s1:n-i')
        self.assertTrue(question.entry.get_visible())
        question.entry.set_text('blue')
        question.buttons[0].emit('clicked')
        widget('paused/interrupt:paused-s1:p-i').buttons[0].emit('clicked')
        self.assertEqual(signals[2:], [('answer', 'question', 'n-i', {'answer': 'blue'}),
                                       ('answer', 'paused', 'p-i', None)])
        # What is typed stays with the question when its card is drawn for another row and back.
        asked = question.row
        question.entry.set_text('gre')
        self.assertEqual(asked.ui['draft'], 'gre')
        question.unbind()
        question.bind(tl.Row('other/interrupt:other-s1:o-i', tl.INTERRUPT, 'other', dict(asked.fields, interruptId='o-i')))
        self.assertEqual(question.entry.get_text(), '')
        question.unbind()
        question.bind(asked)
        self.assertEqual(question.entry.get_text(), 'gre')
        if hasattr(Gtk, 'test_accessible_has_property'):
            self.assertTrue(Gtk.test_accessible_has_property(question.entry, Gtk.AccessibleProperty.LABEL))
        asked.update({'state': ev.RESOLVED, 'payload': {'answer': 'green'}})
        question.refresh()
        self.assertNotIn('draft', asked.ui)
        self.assertEqual(question.entry.get_text(), '')
        self.assertFalse(question.entry.get_visible())
        self.assertEqual(question.answered.get_text(), _('Answered: {0}').format('{"answer": "green"}'))
        # How runs ended.
        self.assertEqual(texts(widget('end:failed/stretch:failed-s1')),
                         [_('Failed'), 'Out of memory\n' + _('Code: {0}').format('oom')])
        self.assertEqual(texts(widget('end:stopped/stretch:stopped-s1')), [_('Stopped')])
        self.assertEqual(texts(widget('end:cut/stretch:cut-s1')),
                         [_('The engine stopped before this run ended.'), _('State: {0}').format(rec.FAILED)])
        fault = texts(widget('fault:run:broken'))
        self.assertEqual(fault[0], _('This run could not be read.'))
        self.assertIn('stepName', fault[1])

    def test_going_to_the_end_when_the_last_row_is_taller_than_the_view(self):
        session = SessionReader('tall')
        timeline = tl.Timeline()
        timeline.apply(session.add_page(short_runs('tall', 40, tall_last=120), None))
        shown(self, timeline, height=500)
        began = time.perf_counter()
        timeline.go_to_end()
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        last = timeline.row_widget('short-39/message:sa-39')
        self.assertGreater(last.get_height(), timeline.scrolled.get_vadjustment().get_page_size())
        frames = timeline.stats['end_frames'][-1]
        self.assertIsNotNone(frames)
        self.assertLessEqual(frames, tl.END_FRAMES)
        sys.stderr.write(f'\ngoing to the end, last row {last.get_height()} px in a {timeline.scrolled.get_height()} '
                         f'px view: {frames} frames, the adjustment set {timeline.stats["end_by_adjustment"]} times, '
                         f'{time.perf_counter() - began:.1f} s on Broadway\n')

    def test_a_long_result_shows_its_start_and_the_whole_when_opened(self):
        text = ''.join(f'Line {number} of a long result, with some words to wrap.\n' for number in range(19000))
        self.assertGreater(len(text), 1_000_000)
        timeline = tl.Timeline()
        fields = {'name': 'search', 'arguments': '{}', 'state': rd.CALL_ANSWERED, 'resultId': 'r', 'result': text}

        def bound(**limits):
            with patch.multiple(tl, **limits):
                widget = tl.ToolRow(timeline)
                began = time.perf_counter()
                widget.bind(tl.Row('t/tool_call:c', tl.TOOL, 't', dict(fields)))
                widget.measure(Gtk.Orientation.VERTICAL, 860)
                return widget, time.perf_counter() - began
        widget, after = bound(RESULT_CHARS=tl.RESULT_CHARS, RESULT_LINES=tl.RESULT_LINES)
        long_text = widget.result.get_last_child().get_first_child()
        self.assertIsInstance(long_text, tl.LongText)
        self.assertLessEqual(len(long_text.preview.get_text()), tl.RESULT_CHARS + 1)
        self.assertLessEqual(long_text.preview.get_text().count('\n'), tl.RESULT_LINES)
        self.assertIsNone(long_text.view)
        began = time.perf_counter()
        long_text.expander.set_expanded(True)
        opened = time.perf_counter() - began
        self.assertEqual(long_text.view.get_buffer().get_char_count(), len(text))
        self.assertEqual(long_text.expander.get_label(), _('Show less'))
        self.assertFalse(long_text.preview.get_visible())
        note = tl.NoteRow(timeline)
        note.bind(tl.Row('t/custom:n', tl.NOTE, 't', {'name': 'log', 'value': {'lines': text}}))
        self.assertLessEqual(len(note.content.get_text()), tl.RESULT_CHARS)
        # The suggestion of the other edit format (WP-181) shows its words, not its name and its record.
        edit_format = tl.NoteRow(timeline)
        edit_format.bind(tl.Row('t/custom:e', tl.NOTE, 't', {'name': ev.EDIT_FORMAT, 'value': {
            'form': 'tool', 'suggested': 'block', 'text': 'It may do better with search/replace blocks.'}}))
        self.assertEqual((edit_format.title.get_text(), edit_format.content.get_text()),
                         (_('Edit Format'), 'It may do better with search/replace blocks.'))
        # Laid out whole, as before: 1 MB took 112 s here (Raspberry Pi), so 50 kB stands for it.
        fields['result'] = text[:50_000]
        _whole, before = bound(RESULT_CHARS=len(text) + 1, RESULT_LINES=len(text))
        sys.stderr.write(f'\na result bound and measured: {after * 1000:.0f} ms for {len(text) / 1e6:.1f} MB as its '
                         f'start; laid out whole {before * 1000:.0f} ms for 50 kB; opened, the whole {len(text) / 1e6:.1f} '
                         f'MB put in a text view in {opened * 1000:.0f} ms\n')

    def test_a_plan_document_written_is_one_line_its_version_and_title(self):
        timeline = tl.Timeline()  # held: the row keeps it weakly
        note = tl.NoteRow(timeline)

        def fields(version, title):
            return {'activityType': 'planDocument', 'content': {'version': version, 'size': 9, 'title': title, 'callId': 'c'}}
        note.bind(tl.Row('t/activity:planDocument', tl.NOTE, 't', fields(1, 'Tidy <b>the</b> notes')))
        self.assertEqual(note.title.get_text(), _('Plan written, version {0}: {1}').format(1, 'Tidy <b>the</b> notes'))
        self.assertEqual((note.content.get_visible(), note.expander.get_visible()), (False, False))
        # Open, which asks for the plan's window at that version (WP-332); none on another row, nor where it was cleared.
        asked: list = []
        timeline.connect('open-plan', lambda _timeline, version: asked.append(version))
        self.assertEqual((note.open.get_visible(), note.open.get_label()), (True, _('Open')))
        note.open.emit('clicked')
        self.assertEqual(asked, [1])
        for others in ({'activityType': 'checklist', 'content': {'version': 1}},
                       {'activityType': 'planDocument', 'content': {'version': 3, 'size': 0, 'title': '', 'callId': 'c'}}):
            note.draw(others)
            self.assertFalse(note.open.get_visible())
        note.draw(fields(2, 'Go\u202e on'))
        self.assertTrue(note.title.get_text().startswith(_('Plan written, version {0}: {1}').format(2, 'Go')))
        self.assertNotIn('\u202e', note.title.get_text())

    def test_a_change_of_a_project_s_plan_is_one_line_that_opens_its_document(self):
        """WP-466; and of a diagram of it (WP-468); each with Open, at the version it names, and where tasks changed at the newest, but not where a diagram was removed (WP-469)."""
        timeline, opened = tl.Timeline(), []  # held: the row keeps it weakly
        for signal in ('open-project-plan', 'open-project-diagram'):
            timeline.connect(signal, lambda _timeline, *given: opened.append(given))
        note = tl.NoteRow(timeline)
        name = '<b>A</b> & B\u202e'
        for kind, content, words, opens in (
                ('projectPlanDocument', {'version': 5, 'size': 9}, _('Project plan “{0}”, version {1}').format('<b>A</b> & B', 5), ('x', 5)),
                ('projectPlanDocument', {'version': None, 'size': 0}, _('Project plan “{0}” made').format('<b>A</b> & B'), ('x', 0)),
                ('projectPlanTasks', {'done': 5, 'count': 9}, _('Tasks of “{0}”: {1} done').format('<b>A</b> & B', 5), ('x', 0)),
                ('projectDiagram', {'version': 2, 'size': 9, 'title': name, 'diagram': 'd'}, _('Project diagram drawn, version {0}: {1}').format(2, '<b>A</b> & B'), ('d', name, 2)),
                ('projectDiagram', {'version': 3, 'size': 0, 'title': name, 'diagram': 'd'}, _('Project diagram removed: {0}').format('<b>A</b> & B'), None)):
            note.bind(tl.Row(f't/activity:{kind}-1', tl.NOTE, 't', {'activityType': kind, 'content': {'plan': 'x', 'number': 1, 'name': name, **content}}))
            self.assertEqual(note.title.get_text().replace('⟨U+202E⟩', ''), words)
            self.assertIn('⟨U+202E⟩', note.title.get_text())
            self.assertEqual((note.content.get_visible(), note.expander.get_visible(), note.open.get_visible()), (False, False, opens is not None))
            opened.clear()
            if opens is not None:
                note.open.emit('clicked')
                self.assertEqual(opened, [opens])

    def test_a_row_above_changing_height_moves_nothing(self):
        """A tool result arrives on a call above the view: following, the view stays at the end; scrolled up,
        the row watched does not move. Each looked at on every frame."""
        session = SessionReader('above')
        calls = []
        for name in ('one', 'two'):
            log = Log(name, 'above').start(ev.user_message(f'{name}-u', 'Search'))
            log.add(ev.tool_call_start(f'{name}-c', 'search'), '{}').add(ev.tool_call_end(f'{name}-c'))
            calls.append(log)
        tall = Log('tall', 'above').start(ev.user_message('tall-u', 'Write a lot'))
        tall.text('tall-a', '\n\n'.join(f'Line {number} of a long reply.' for number in range(60))).finish()
        timeline = tl.Timeline()
        timeline.apply(session.add_page(short_runs('above', 20, prefix='above') + [log.run(rec.WORKING) for log in calls]
                                        + [tall.run()], None))
        window = shown(self, timeline, height=500)
        frames = Frames(self, window)
        timeline.go_to_end()
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        watched = 'tall/message:tall-a'
        seen = []
        frames.watch = lambda: seen.append((y_of(timeline, watched), timeline.at_end()))
        adjustment = timeline.scrolled.get_vadjustment()
        bound = []

        def result_for(log, lines, frames_after):
            bound.append(timeline.row_widget(f'{log.task_id}/tool_call:{log.task_id}-c') is not None)
            reader = session.runs[log.task_id]
            timeline.apply(reader.feed(len(log.rows) + 1, ev.tool_call_result(
                f'{log.task_id}-r', f'{log.task_id}-c', '\n'.join(f'Found {n}.' for n in range(lines)))))
            frames.wait(frames_after)  # its draw, and going to the end after it when following
        y_end = y_of(timeline, watched)
        result_for(calls[0], 8, 2)
        self.assertTrue(seen)
        self.assertEqual([(y, end) for y, end in seen if (y, end) != (y_end, True)], [], 'following: moved')
        adjustment.set_value(adjustment.get_value() - 150)
        frames.wait(1)
        self.assertFalse(timeline.following)
        y_up, seen[:] = y_of(timeline, watched), []
        result_for(calls[1], 12, 1)
        self.assertEqual([y for y, _end in seen if y != y_up], [], 'scrolled up: moved')
        self.assertFalse(timeline.following)
        sys.stderr.write(f'\na result arriving above the view: the row watched still on {len(seen)} frames; the call\'s '
                         f'row bound then (following, scrolled up): {bound}\n')

    def test_rows_are_recycled_and_an_unbound_row_reaches_no_widget(self):
        session = SessionReader('long')
        timeline = tl.Timeline()
        timeline.apply(session.add_page(short_runs('long', 300), None))
        window = shown(self, timeline, height=700)
        frames = Frames(self, window)
        first = timeline.store.get_item(timeline.store.get_n_items() - 30)
        pump_until(lambda: timeline.row_widget(first.id) is not None, WAIT)
        adjustment = timeline.scrolled.get_vadjustment()
        for share in (0.5, 0.25, 0.0):
            adjustment.set_value((adjustment.get_upper() - adjustment.get_page_size()) * share)
            frames.wait(1)
        self.assertNotIn(first, timeline._bound)
        signal = GObject.signal_lookup('changed', tl.Row)
        self.assertFalse(GObject.signal_has_handler_pending(first, signal, 0, True))
        updates = timeline.stats['updates']
        first.update({'text': 'Changed while nobody shows it'})
        frames.wait(1)
        self.assertEqual(timeline.stats['updates'], updates)
        setups, alive = timeline.stats['setups'], len(timeline.widgets())
        self.assertLessEqual(setups, 300)
        self.assertLessEqual(alive, setups * 2)
        for widget in timeline.widgets():
            if widget.row is None:
                self.assertEqual(widget._handler, 0)
        sys.stderr.write(f'\nrecycling, {timeline.store.get_n_items()} rows: list items set up {setups}, binds '
                         f'{timeline.stats["binds"]}, row widgets alive {alive} {timeline.stats["built"]}\n')


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class OwnerTests(unittest.TestCase):
    """What an owner adds: the labels of its rows, a signal for each run changed by more than text, and a row
    brought into view."""

    def test_an_event_that_arrives_with_no_object_is_left_alone(self):
        timeline = tl.Timeline()
        controller = Gtk.EventControllerLegacy()
        self.assertFalse(timeline._event(controller, None))
        self.assertFalse(timeline._pressed)

    def test_labels_name_rows_and_a_run_changed_is_said_once_a_batch(self):
        said = []

        def labels(row):
            said.append(row.id)
            if row.kind == tl.STEP:
                return {'heading': 'Round one'}
            ours = (row.fields.get('metadata') or {}).get(ev.TUREEN) or {}
            return {'heading': 'Model A · one', 'footer': f"Generated: {ours['count']} tokens"} if ours else None
        session = SessionReader('owned')
        timeline = tl.Timeline(labels=labels)
        changed = []
        timeline.connect('run-changed', lambda _t, task_id: changed.append(task_id))
        run, changes = session.add_run('talk')
        timeline.apply(changes)
        self.assertEqual(changed, ['talk'])
        timeline.apply(run.feed(1, ev.run_started('owned', 'talk-s1', ev.run_input(
            'owned', 'talk-s1', 'talk', REQUEST, [ev.user_message('t-u', 'Talk')]))))
        timeline.apply(run.feed(2, ev.step_started('turn-1')))
        timeline.apply(run.feed(3, ev.text_message_start('t-a', name='A')))
        self.assertEqual(changed, ['talk'] * 4)  # a message's coming is said too
        # A piece of text changes no run; an end does, and a batch of changes is said once.
        timeline.apply(run.feed(None, ev.text_message_content('t-a', 'Spring.')))
        self.assertEqual(len(changed), 4)
        timeline.apply(run.feed(4, ev.text_message_end('t-a', metadata=ev.tureen_metadata(count=3))))
        timeline.apply(run.feed(5, ev.step_finished('turn-1')) + run.feed(6, ev.run_finished('owned', 'talk-s1', ev.success())))
        self.assertEqual(changed, ['talk'] * 6)
        shown(self, timeline)
        pump_until(lambda: all(timeline.row_widget(row_id) is not None for row_id, _kind in timeline.rows()), WAIT)
        step = timeline.row_widget(next(row_id for row_id, kind in timeline.rows() if kind == tl.STEP))
        self.assertEqual(step.name.get_text(), 'Round one')
        reply = timeline.row_widget('talk/message:t-a')
        self.assertEqual((reply.header.get_text(), reply.footer.get_text(), reply.footer.get_visible()),
                         ('Model A · one', 'Generated: 3 tokens', True))
        # Without labels, a row is named by its own fields.
        timeline.labels = None
        reply.refresh()
        step.refresh()
        self.assertEqual((reply.header.get_text(), reply.footer.get_visible(), step.name.get_text()), ('A', False, 'turn-1'))
        self.assertIn('talk/message:t-a', said)

    def test_a_tool_call_coming_and_changing_state_is_said_once_a_batch(self):
        session = SessionReader('calls')
        timeline = tl.Timeline()
        changed = []
        timeline.connect('run-changed', lambda _t, task_id: changed.append(task_id))
        run, changes = session.add_run('call')
        timeline.apply(changes)
        timeline.apply(run.feed(1, ev.run_started('calls', 'call-s1', ev.run_input(
            'calls', 'call-s1', 'call', REQUEST, [ev.user_message('c-u', 'Look')]))))
        before = len(changed)
        timeline.apply(run.feed(2, ev.tool_call_start('c-1', 'look')))
        self.assertEqual(len(changed), before + 1)
        timeline.apply(run.feed(None, ev.tool_call_args('c-1', '{}')))
        self.assertEqual(len(changed), before + 1)  # its arguments' text changes no run
        timeline.apply(run.feed(3, ev.tool_call_end('c-1')))
        self.assertEqual(len(changed), before + 2)  # its state did
        timeline.apply(run.feed(4, ev.tool_call_result('c-r', 'c-1', 'found')) +
                       run.feed(5, ev.run_finished('calls', 'call-s1', ev.success())))
        self.assertEqual(len(changed), before + 3)

    def test_an_owner_draws_a_kind_with_its_own_widget_and_hides_rows(self):
        class Plain(tl.RowWidget):
            KIND = tl.ASSISTANT

            def __init__(self, timeline):
                super().__init__(timeline)
                self.label = Gtk.Label()
                self.append(self.label)

            def draw(self, fields):
                self.label.set_text('Plain: ' + (fields.get('text') or ''))
        hidden = {'flag': True}
        timeline = tl.Timeline(row_widgets={tl.ASSISTANT: Plain},
                               hide=lambda row: hidden['flag'] and row.kind == tl.USER)
        session = SessionReader('own')
        run, changes = session.add_run('own')
        timeline.apply(changes)
        timeline.apply(run.feed(1, ev.run_started('own', 'own-s1', ev.run_input(
            'own', 'own-s1', 'own', REQUEST, [ev.user_message('o-u', 'Hidden')]))))
        timeline.apply(run.feed(2, ev.text_message_start('o-a')) + run.feed(None, ev.text_message_content('o-a', 'Hi'))
                       + run.feed(3, ev.text_message_end('o-a')))
        # The hidden row stays in the model, in its place; the view shows the rest.
        self.assertEqual([row.kind for row in timeline.store][:2], [tl.USER, tl.ASSISTANT])
        self.assertNotIn(tl.USER, [kind for _id, kind in timeline.rows()])
        shown(self, timeline)
        pump_until(lambda: timeline.row_widget('own/message:o-a') is not None, WAIT)
        widget = timeline.row_widget('own/message:o-a')
        self.assertIsInstance(widget, Plain)
        pump_until(lambda: widget.label.get_text() == 'Plain: Hi', WAIT)
        # Asked again: the row comes back where it was.
        hidden['flag'] = False
        timeline.refilter()
        self.assertEqual([kind for _id, kind in timeline.rows()][:2], [tl.USER, tl.ASSISTANT])
        pump_until(lambda: isinstance(timeline.row_widget(timeline.rows()[0][0]), tl.UserRow), WAIT)
        # A hide that raises shows the row.
        timeline.hide = lambda row: 1 / 0
        with self.assertLogs(tl.log, 'ERROR'):
            timeline.refilter()
            self.assertEqual(len(timeline.rows()), timeline.store.get_n_items())

    def test_a_row_shown_is_brought_into_view_and_following_stops(self):
        session = SessionReader('far')
        timeline = tl.Timeline()
        timeline.apply(session.add_page(short_runs('far', 60), None))
        shown(self, timeline, height=400)
        timeline.go_to_end()
        pump_until(lambda: timeline.at_end() and not timeline.going_to_end, WAIT)
        self.assertTrue(timeline.show_row('short-2/message:sa-2'))
        self.assertFalse(timeline.following)
        pump_until(lambda: y_of(timeline, 'short-2/message:sa-2') is not None, WAIT)
        # Far from the end, which is out of view now: the view offers to jump back.
        pump_until(lambda: timeline.jump_button.get_visible(), WAIT)
        self.assertFalse(timeline.show_row('short-2/message:nothing'))
        # Asked to, the row takes the focus as well: a search's hit is read out where it is.
        root = timeline.get_root()
        self.assertTrue(timeline.show_row('short-1/message:sa-1', focus=True))
        def focused():
            widget, focus = timeline.row_widget('short-1/message:sa-1'), root.get_focus()
            return widget is not None and focus is not None and (widget.is_ancestor(focus) or focus is widget
                                                                 or focus.is_ancestor(widget))
        pump_until(focused, WAIT)



def compact_calls(session_id):
    """Runs of calls of one tool, `look`, as the executor ends them, fed by hand: (runs, the call ids by how each
    ended). One run waits for approval of a call, one works on a call, and one was stopped with a call open."""
    ended = {'ok': (ev.ENDED_OK, None), 'error': (ev.ENDED_ERROR, None), 'rounds': (ev.ENDED_REFUSED, 'rounds'),
             'deny': (ev.ENDED_REFUSED, 'deny'), 'unanswered': (ev.ENDED_REFUSED, 'unanswered'),
             'limit': (ev.ENDED_REFUSED, 'limit'), 'cancelled': (ev.ENDED_CANCELLED, None),
             'invalid': (ev.ENDED_INVALID, 'malformed')}
    done = Log('done', session_id).start(ev.user_message('d-u', 'Look'))
    done.text('d-a', '')
    for how, (ending, code) in ended.items():
        done.add(ev.tool_call_start(f'd-{how}', 'look', 'd-a'), '{}').add(ev.tool_call_end(f'd-{how}'))
        done.add(ev.tool_call_result(f'd-{how}-r', f'd-{how}', HOSTILE if how == 'ok' else f'{how} said',
                                     metadata=ev.tureen_metadata(ending=ending, code=code)))
    done.finish()
    asking = Log('asking', session_id).start(ev.user_message('a-u', 'Look'))
    asking.text('a-a', '')
    asking.add(ev.tool_call_start('a-c', 'look', 'a-a'), '{}').add(ev.tool_call_end('a-c'))
    asking.finish(ev.interrupted([ev.interrupt('a-i', ev.APPROVAL, 'Allow Look to run?', 'a-c',
                                               ev.approval_schema(walks.OPTIONS), options=walks.OPTIONS, risk='read')]))
    working = Log('working', session_id).start(ev.user_message('w-u', 'Look'))
    working.text('w-a', '')
    working.add(ev.tool_call_start('w-c', 'look', 'w-a'), '{}').add(ev.tool_call_end('w-c'))
    stopped = Log('stopped', session_id).start(ev.user_message('s-u', 'Look'))
    stopped.text('s-a', '')
    stopped.add(ev.tool_call_start('s-c', 'look', 's-a'), '{}').add(ev.tool_call_end('s-c')).finish(ev.cancelled())
    return [done.run(), asking.run(rec.AUTH_REQUIRED), working.run(rec.WORKING), stopped.run(rec.CANCELED)], ended


# Text a result may hold that must never be read as markup, nor its address opened.
HOSTILE = '<b>bold</b> <a href="javascript:alert(1)">click</a> file:///etc/passwd ' + 'w' * 3000


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CompactCardTests(unittest.TestCase):
    """A call of one of Tureen's tools drawn small (`CompactToolRow`): one line saying how it stands, its result
    opened only when asked, and while it waits for approval the question and a button for each option."""

    def timeline(self, said=None, width=900, renderers=None):
        session = SessionReader('compact')
        said = said if said is not None else {}
        timeline = tl.Timeline(renderers=renderers, row_widgets={tl.TOOL: CompactToolRow},
                               labels=lambda row: said.get(row.id, {'title': 'Look'}) if row.kind == tl.TOOL else None)
        runs, ended = compact_calls('compact')
        timeline.apply(session.add_page(runs, None))
        shown(self, timeline, width=width, height=900)
        return timeline, ended

    def card(self, timeline, call_id):
        row_id = next(row_id for row_id, _kind in timeline.rows() if row_id.endswith(f'/tool_call:{call_id}'))
        timeline.show_row(row_id)
        pump_until(lambda: timeline.row_widget(row_id) is not None, WAIT)
        return timeline.row_widget(row_id)

    def test_each_call_says_how_it_stands_in_one_line(self):
        timeline, ended = self.timeline(said={'working/tool_call:w-c': {'title': 'Look', 'working': True}})
        words = {'ok': _('Done'), 'error': _('Failed'), 'rounds': _('Not run'), 'deny': _('Refused'),
                 'unanswered': _('Not answered'), 'limit': _('Not run'), 'cancelled': _('Cancelled'),
                 'invalid': _('Not run')}
        for how in ended:
            card = self.card(timeline, f'd-{how}')
            with self.subTest(how=how):
                self.assertIsInstance(card, CompactToolRow)
                self.assertEqual((card.name.get_text(), card.state.get_text()), ('Look', words[how]))
                self.assertFalse(card.spinner.get_visible())
                self.assertFalse(card.actions.get_visible())
                self.assertTrue(card.expander.get_visible(), 'its result opens')
        # Working, it runs, with a spinner; a stopped run's call is no longer running, and has no result to open.
        running = self.card(timeline, 'w-c')
        self.assertEqual(running.state.get_text(), _('Running'))
        self.assertTrue(running.spinner.get_visible() and running.spinner.get_spinning())
        self.assertFalse(running.expander.get_visible())
        stopped = self.card(timeline, 's-c')
        self.assertEqual(stopped.state.get_text(), _('Stopped'))
        self.assertFalse(stopped.spinner.get_visible())
        # Its owner's labels missing (the run not read yet), the call is named by its tool's name.
        timeline.labels = None
        stopped.refresh()
        self.assertEqual(stopped.name.get_text(), 'look')

    def test_a_result_is_made_only_when_opened_and_is_plain_text(self):
        made = []
        timeline, _ended = self.timeline(renderers={'look': lambda fields: made.append(fields['result'])
                                                    or tl.default_result(fields)})
        card = self.card(timeline, 'd-ok')
        self.assertEqual((made, texts(card.result)), ([], []))
        card.expander.set_expanded(True)
        self.assertEqual(made, [HOSTILE])
        result = [label for label in find_labels(card.result)]
        self.assertTrue(result)
        self.assertTrue(all(not label.get_use_markup() for label in result))
        self.assertTrue(any(label.get_text().startswith('<b>bold</b> <a href="javascript:') for label in result))
        self.assertFalse(any(isinstance(widget, Gtk.LinkButton) for widget in all_widgets(card)))
        # Opened stays opened as the row is drawn again, and the result is not made twice.
        card.refresh()
        self.assertEqual(len(made), 1)
        self.assertTrue(card.row.ui['expanded'])

    def test_an_approval_puts_the_question_and_its_options_on_the_line_and_one_press_answers(self):
        options = walks.OPTIONS
        said = {'asking/tool_call:a-c': {'title': 'Look', 'question': 'Allow Look to run?', 'interruptId': 'a-i',
                                          'options': options, 'ready': False}}
        timeline, _ended = self.timeline(said=said)
        signals = []
        timeline.connect('answer', lambda _t, *args: signals.append(args))
        card = self.card(timeline, 'a-c')
        self.assertEqual(card.state.get_text(), _('Waiting for approval'))
        self.assertEqual(card.question.get_text(), 'Allow Look to run?')
        self.assertEqual([button.get_label() for button in card.buttons], [option['name'] for option in options])
        self.assertEqual([button.has_css_class('destructive-action') for button in card.buttons],
                         [False, False, False, True])
        # Not ready (its generation not read, an answer in flight, the run not followed): offered, not pressable.
        self.assertFalse(any(button.get_sensitive() for button in card.buttons))
        said['asking/tool_call:a-c']['ready'] = True
        timeline.relabel()
        pump_until(lambda: all(button.get_sensitive() for button in card.buttons), WAIT)
        card.buttons[1].emit('clicked')
        self.assertEqual(signals, [('asking', 'a-i', {'optionId': 'allow_run'})])
        self.assertFalse(any(button.get_sensitive() for button in card.buttons), 'insensitive at once')
        # Chosen and waiting for the run's other questions: the choice marked and said, the buttons where they were,
        # to change it.
        buttons = list(card.buttons)
        said['asking/tool_call:a-c'].update(choice='allow_run', chosen='Chosen: Allow for this run.')
        timeline.relabel()
        pump_until(lambda: card.chosen.get_visible() and all(button.get_sensitive() for button in card.buttons), WAIT)
        self.assertEqual(card.chosen.get_text(), 'Chosen: Allow for this run.')
        self.assertEqual(card.buttons, buttons)
        self.assertTrue(card.actions.get_visible())
        self.assertEqual([button.has_css_class('timeline-chosen') for button in card.buttons],
                         [False, True, False, False])

    def test_the_card_stays_inside_a_narrow_window(self):
        options = walks.OPTIONS
        said = {'asking/tool_call:a-c': {'title': 'A tool with a long title ' * 4, 'question': 'Allow it? ' * 30,
                                          'interruptId': 'a-i', 'options': options, 'ready': True}}
        timeline, _ended = self.timeline(said=said, width=360)
        card = self.card(timeline, 'a-c')
        pump_until(lambda: card.get_width() > 0 and all(button.get_mapped() for button in card.buttons), WAIT)
        window = timeline.get_root()
        for widget in [card, card.line, card.question, card.actions, *card.buttons]:
            found, box = widget.compute_bounds(window)
            self.assertTrue(found)
            self.assertLessEqual(box.get_x() + box.get_width(), window.get_width() + 1, widget)
        self.assertEqual(card.name.get_ellipsize(), tl.Pango.EllipsizeMode.END)

    def test_a_followed_run_cut_off_is_said_and_is_no_longer_followed(self):
        timeline = tl.Timeline()
        timeline.session = SessionReader('cut')
        changed = []
        timeline.connect('run-changed', lambda _t, task_id: changed.append(task_id))
        ended = {}

        class Follower:
            TRUNCATED = 'truncated'

            def __init__(self, engine, task_id, reader=None, observer=None, ended=None, main_loop=None):
                self.ended = ended

            def start(self):
                return self
        timeline.session.add_run('cut')
        self.assertFalse(timeline.followed('cut'))
        with patch.object(tl, 'Follower', Follower):
            timeline.engine = object()
            timeline._follow('cut')
            follower = timeline._followers['cut']
            ended['call'] = follower.ended
        self.assertTrue(timeline.followed('cut'))
        ended['call'](Follower.TRUNCATED)
        self.assertFalse(timeline.followed('cut'))
        self.assertEqual(changed[-1], 'cut')


def find_labels(widget):
    return [child for child in all_widgets(widget) if isinstance(child, Gtk.Label)]


def all_widgets(widget):
    found = [widget]
    child = widget.get_first_child()
    while child is not None:
        found += all_widgets(child)
        child = child.get_next_sibling()
    return found


def left_open(session_id, task_id, how):
    """A run that ends `how` with things in it left open, as each ending leaves them: cut off, everything is
    still open; failed, the reader closes what was open; stopped, the engine closed all but a call's result."""
    log = Log(task_id, session_id).start(ev.user_message(f'{task_id}-u', 'Go'))
    log.add(ev.reasoning_start(f'{task_id}-r')).add(ev.reasoning_message_start(f'{task_id}-r'), 'Thinking it over.')
    if how == 'cancelled':
        log.add(ev.reasoning_message_end(f'{task_id}-r')).add(ev.reasoning_end(f'{task_id}-r'))
    log.add(ev.text_message_start(f'{task_id}-a'), 'Half a reply')
    if how == 'cancelled':
        log.add(ev.text_message_end(f'{task_id}-a'))
    log.add(ev.step_started('look'))
    log.add(ev.tool_call_start(f'{task_id}-c', 'shell'), '{}').add(ev.tool_call_end(f'{task_id}-c'))
    log.add(ev.subagent_started(f'{task_id}-s', 'Local / qwen'))
    if how == 'cancelled':
        log.add(ev.subagent_finished(f'{task_id}-s')).add(ev.step_finished('look')).finish(ev.cancelled())
        return log, rec.CANCELED
    if how == 'failed':
        log.add(ev.run_error('Out of memory', 'oom'))
    return log, rec.FAILED


class EndedTests(unittest.TestCase):
    """What a run left open says once it ended without finishing: live as it ends, and replayed."""

    @staticmethod
    def drawn(timeline):
        drawn = []
        for row in timeline.store:
            widget = tl.WIDGETS[row.kind](timeline)
            widget.bind(row)
            drawn.append((row.id, row.kind, texts(widget), widget.copy.get_visible() if row.kind == tl.ASSISTANT else None))
        return drawn

    @unittest.skipUnless(DISPLAY, 'GTK tests require a display')
    def test_rows_left_open_draw_as_stopped_live_and_replayed(self):
        word = {'cancelled': _('Stopped'), 'failed': _('Interrupted'), 'truncated': _('Interrupted')}
        for how in ('cancelled', 'failed', 'truncated'):
            with self.subTest(how=how):
                log, state = left_open('ended', how, how)
                live_session, replayed_session = SessionReader('ended'), SessionReader('ended')
                live, replayed = tl.Timeline(), tl.Timeline()
                run, changes = live_session.add_run(how)
                live.apply(changes)
                for row in log.rows:
                    live.apply(run.feed_rows([row]))
                if how == 'truncated':
                    live.apply(run.truncate(state))
                replayed.apply(replayed_session.add_page([log.run(state)], None))
                drawn = self.drawn(replayed)
                self.assertEqual(self.drawn(live), drawn)
                self.assertEqual(drawn[-1][1], tl.ENDING)
                said = {kind: (text, copy) for _id, kind, text, copy in drawn}
                for _id, kind, text, _copy in drawn:
                    self.assertNotIn(_('Running'), text, kind)
                    self.assertNotIn(_('Thinking...'), text, kind)
                self.assertIn(word[how], said[tl.TOOL][0])
                self.assertTrue(said[tl.ASSISTANT][1], 'a reply left open has its Copy button')
                self.assertIn(_('Thinking'), said[tl.REASONING][0])
                self.assertIn({'cancelled': _('Done'), 'failed': _('Failed'), 'truncated': _('Interrupted')}[how],
                              said[tl.SUBAGENT][0])
                if how == 'truncated':
                    self.assertIn(_('Interrupted'), said[tl.STEP][0])


def gated_fold(prefix):
    """`SessionReader.fold` held, on a loader's thread, inside each run whose id starts with `prefix`, until
    `release` is set: (the stand-in, the threads held so far, release)."""
    original = SessionReader.fold
    held, release = [], threading.Event()

    def fold(runs):
        if runs and runs[0]['id'].startswith(prefix) and threading.current_thread().name == 'TureenTimelineLoader':
            held.append(threading.current_thread())
            release.wait(WAIT)
        return original(runs)
    return staticmethod(fold), held, release


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class LoaderTests(unittest.TestCase):
    """The loader and the main loop, over a store in memory."""

    def test_close_and_opening_again_wait_for_no_thread_and_take_nothing_from_it(self):
        store = MemoryStore({'old': short_runs('old', 3, prefix='old'), 'new': short_runs('new', 2, prefix='new')})
        engine = MemoryEngine(store)
        fold, held, release = gated_fold('old-')
        self.addCleanup(release.set)
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        with patch.object(SessionReader, 'fold', fold):
            timeline.open(engine, 'old')
            pump_until(lambda: len(held) == 1, WAIT)
            timeline.close()  # it returns with the thread still inside a fold: it did not wait for it
            self.assertTrue(held[0].is_alive())
            self.assertFalse(release.is_set())
            timeline.open(engine, 'old')
            pump_until(lambda: len(held) == 2, WAIT)
            timeline.open(engine, 'new')  # the same, for the open before it
            self.assertTrue(held[1].is_alive())
            pump_until(lambda: timeline.complete and not timeline.busy, WAIT)
            self.assertEqual({row.task_id for row in timeline.store}, {'new-0', 'new-1'})
            release.set()
            pump_until(lambda: not any(thread.is_alive() for thread in held), WAIT)
            while GLib.MainContext.default().iteration(False):
                pass
        self.assertEqual({row.task_id for row in timeline.store}, {'new-0', 'new-1'})
        self.assertEqual(timeline.rows(), expected_rows(timeline.session.tree()))

    def pages(self):
        """A session read two runs at a time: a run waiting on an answer in the oldest page, one working in the
        newest, the rest finished."""
        asking = every_kind('pages')[0][1]
        working = Log('working', 'pages').start(ev.user_message('w-u', 'Go')).text('w-a', 'Going').run(rec.WORKING)
        return MemoryStore({'pages': [asking] + short_runs('pages', 4, prefix='done') + [working]})

    def test_a_run_not_ended_in_any_page_is_followed_from_where_it_was_read(self):
        store = self.pages()
        engine = MemoryEngine(store)
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        with patch.object(tl, 'PAGE', 2), patch.object(tl, 'PIECE', 2):
            timeline.open(engine, 'pages')
            pump_until(lambda: timeline.complete, WAIT)
        self.assertEqual(len(timeline.stats['pieces']), 3)
        followed = {params['taskId']: params.get('lastSeenSequence') for params in engine.subscriptions}
        self.assertEqual(followed, {'working': len(store.get_run('working')['events']),
                                    'asking': len(store.get_run('asking')['events'])})
        self.assertEqual(set(timeline._followers), {'working', 'asking'})
        self.assertEqual([(run_id, after) for run_id, after, _n, _main in store.reads],
                         [('working', followed['working']), ('asking', followed['asking'])])

    def test_two_runs_working_followed_before_the_page_keep_their_order(self):
        older = Log('older', 'two').start(ev.user_message('o-u', 'One')).text('o-a', 'Going').run(rec.WORKING)
        newer = Log('newer', 'two').start(ev.user_message('n-u', 'Two')).text('n-a', 'Going').run(rec.WORKING)
        store = MemoryStore({'two': short_runs('two', 3, prefix='done') + [older, newer]})
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        timeline.open(MemoryEngine(store), 'two')
        timeline.follow('newer')
        timeline.follow('older')
        pump_until(lambda: timeline.complete and {'older', 'newer'} <= set(timeline._followers), WAIT)
        self.assertEqual([(run_id, after, main) for run_id, after, _n, main in store.reads],
                         [('older', 3, True), ('newer', 3, True)])
        replayed = SessionReader('two')
        replayed.add_page(store.read_session('two')[0], None)
        self.assertEqual(timeline.rows(), expected_rows(replayed.tree()))
        tasks = [row.task_id for row in timeline.store]
        self.assertLess(tasks.index('older'), tasks.index('newer'))

    def test_a_follow_that_raises_stops_no_loading(self):
        store = self.pages()

        def refuse(params):
            raise RuntimeError(f'Following {params["taskId"]} broke (a test)')
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        loaded = []
        timeline.connect('loaded', lambda *args: loaded.append(1))
        with patch.object(tl, 'PAGE', 2), patch.object(tl, 'PIECE', 2), self.assertLogs(tl.log, 'ERROR') as logged:
            timeline.open(MemoryEngine(store, refuse), 'pages')
            pump_until(lambda: loaded, WAIT)
        self.assertEqual(len(logged.records), 2)
        self.assertTrue(timeline.complete)
        self.assertFalse(timeline.busy)
        self.assertEqual(timeline.rows(), expected_rows(timeline.session.tree()))
        self.assertEqual(timeline._followers, {})

    def test_a_run_that_cannot_be_followed_is_cut_off_once(self):
        store = self.pages()

        def stopped(_params):
            raise EngineError('The engine is not running (a test)')
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        applied = []
        apply = timeline.apply
        timeline.apply = lambda changes: (applied.extend(changes), apply(changes))
        with self.assertLogs(tl.log, 'WARNING'):
            timeline.open(MemoryEngine(store, stopped), 'pages')
            pump_until(lambda: timeline.complete and not timeline.busy, WAIT)
        cut = [change for change in applied if isinstance(change, Changed) and change.fields.get('truncated')]
        self.assertEqual([change.id for change in cut], ['working/stretch:working-s1', 'run:working'])
        ending = timeline.store.get_item(timeline.store.get_n_items() - 1)
        self.assertEqual((ending.id, ending.fields['reason'], ending.fields['taskState']),
                         ('end:working/stretch:working-s1', 'truncated', rec.FAILED))
        self.assertEqual(timeline.rows(), expected_rows(timeline.session.tree()))


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class FollowTests(EngineCase):
    def test_a_run_followed_before_its_page_is_in_is_read_on_the_loader_and_keeps_its_place(self):
        """The engine runs one run of a session at a time; two working at once are in `LoaderTests`."""
        context_id = str(uuid.uuid4())
        for number in range(3):
            task = self.start([[turn(number), finishing]], context_id=context_id)
            pump_until(lambda task=task: self.state(task['id']) == rec.COMPLETED, WAIT)
        gate = Gate()
        working = self.start([[turn(5), gate, turn(6), finishing]], context_id=context_id)['id']
        pump_until(gate.reached.is_set, WAIT)
        self.addCleanup(gate.open)
        engine = Spying(self.engine)
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        timeline.open(engine, context_id)
        timeline.follow(working)  # before the page is in
        self.assertEqual(list(timeline._wanted), [working])
        pump_until(lambda: working in timeline._followers, WAIT)
        on_main = [(run_id, after) for run_id, after, _rows, main in engine.reads if main]
        self.assertEqual([run_id for run_id, _after in on_main], [working])
        self.assertGreater(on_main[0][1], 0)  # only what came after what the loader read
        timeline.follow(working)  # again: nothing more
        gate.open()
        pump_until(lambda: not timeline.busy and self.state(working) == rec.COMPLETED, WAIT)
        replayed = tl.Timeline()
        self.addCleanup(replayed.close)
        replayed.open(self.engine, context_id)
        pump_until(lambda: replayed.complete and not replayed.busy, WAIT)
        self.assertEqual(timeline.rows(), replayed.rows())
        ids = [row_id for row_id, _kind in timeline.rows()]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(timeline.store.get_item(timeline.store.get_n_items() - 1).task_id, working)


    def test_a_closed_timeline_follows_nothing_until_it_is_opened_again(self):
        # Closed (its session may be being deleted), a follow asked after is not started: nothing is read of a
        # run that may be gone.
        context_id = str(uuid.uuid4())
        gate = Gate()
        working = self.start([[turn(1), gate, finishing]], context_id=context_id)['id']
        pump_until(gate.reached.is_set, WAIT)
        self.addCleanup(gate.open)
        engine = Spying(self.engine)
        timeline = tl.Timeline()
        self.addCleanup(timeline.close)
        timeline.open(engine, context_id)
        pump_until(lambda: timeline.complete, WAIT)
        timeline.close()
        read = len(engine.reads)
        timeline.follow(working)
        timeline._try_follow(working)
        self.assertEqual((timeline._followers, timeline._wanted, timeline.busy), ({}, {}, False))
        self.assertEqual(len(engine.reads), read)
        # Opened again, it follows.
        timeline.open(engine, context_id)
        timeline.follow(working)
        pump_until(lambda: working in timeline._followers, WAIT)
        gate.open()
        pump_until(lambda: not timeline.busy and self.state(working) == rec.COMPLETED, WAIT)


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class CloseTests(EngineCase):
    def leftovers(self, timeline, before):
        pump_until(lambda: not [thread for thread in threading.enumerate() if thread not in before
                                and thread.name.startswith(('TureenTimeline', 'TureenEngineReader'))], WAIT)
        self.assertEqual(self.engine._subscriptions, {})
        self.assertFalse(timeline.busy)
        self.assertEqual((timeline._piece_tick, timeline._end_tick, timeline._gone_source), (0, 0, 0))

    def test_close_and_destroying_leave_no_thread_follower_subscription_or_source(self):
        context_id = str(uuid.uuid4())
        for number in range(4):
            task = self.start([[turn(number), finishing]], context_id=context_id)
            pump_until(lambda task=task: self.state(task['id']) == rec.COMPLETED, WAIT)
        gate = Gate()
        live = self.start([[gate, turn(9), finishing]], context_id=context_id)['id']
        pump_until(gate.reached.is_set, WAIT)
        self.addCleanup(gate.open)
        before = set(threading.enumerate())
        with patch.object(tl, 'PAGE', 2), patch.object(tl, 'PIECE', 1):
            timeline = tl.Timeline()
            shown(self, timeline)
            timeline.open(self.engine, context_id)
            pump_until(lambda: timeline.stats['pieces'] and live in timeline._followers, WAIT)
            self.assertEqual(len(self.engine._subscriptions), 1)
            self.assertTrue(timeline.busy)
            timeline.close()
            self.leftovers(timeline, before)
            # Its window destroyed, with no close.
            other = tl.Timeline()
            window = shown(self, other)
            other.open(self.engine, context_id)
            pump_until(lambda: other.stats['pieces'] and live in other._followers, WAIT)
            window.destroy()
            self.leftovers(other, before)


class WidthTests(unittest.TestCase):
    @unittest.skipUnless(DISPLAY, 'GTK tests require a display')
    def test_where_the_time_goes_when_rows_are_asked_for_a_width(self):
        """Printed: real rows measured for their width and then their height, with GTK finding each wrapping
        label's smallest width itself (as D16's plain labels), and with `width-chars` set (what the rows do)."""
        rng = random.Random(16)
        made = [(tl.ASSISTANT, {'role': 'assistant', 'text': markdownish(rng, 200, 3000), 'open': False})
                for _n in range(30)]
        made += [(tl.USER, {'role': 'user', 'text': words(rng, 40, 300), 'artifacts': [], 'parts': None})
                 for _n in range(30)]
        made += [(tl.TOOL, {'name': 'search_collection', 'arguments': '{}', 'state': rd.CALL_ANSWERED,
                            'resultId': f'r{n}', 'result': words(rng, 500, 4000)}) for n in range(15)]
        figures = {}
        for name, chars in (('plain', -1), ('width-chars', tl.WIDTH_CHARS)):
            with patch.object(tl, 'WIDTH_CHARS', chars):
                timeline = tl.Timeline()
                widgets = []
                for number, (kind, fields) in enumerate(made):
                    widget = tl.WIDGETS[kind](timeline)
                    widget.bind(tl.Row(f'w{number}', kind, 't', dict(fields)))
                    widgets.append(widget)
                began = time.perf_counter()
                widths = [widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0] for widget in widgets]
                measured = time.perf_counter()
                heights = [widget.measure(Gtk.Orientation.VERTICAL, 860)[1] for widget in widgets]
                done = time.perf_counter()
                figures[name] = (measured - began, done - measured, widths, heights)
        plain, chars = figures['plain'], figures['width-chars']
        self.assertEqual(plain[3], chars[3])  # the same heights at the same width
        sys.stderr.write(f'\nmeasuring {len(made)} rows (30 replies of 200 to 3,000 characters, 30 questions, 15 tool '
                         f'results): width {plain[0] * 1000:.0f} ms plain, {chars[0] * 1000:.0f} ms with width-chars '
                         f'({plain[0] / max(chars[0], 1e-9):.1f}x); height for a width of 860 {plain[1] * 1000:.0f} ms, '
                         f'{chars[1] * 1000:.0f} ms; smallest widths up to {max(plain[2])} and {max(chars[2])} px\n')


def links(widget):
    """Every link inside a widget, in order: (its words, its address)."""
    found = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Gtk.LinkButton) and child.get_visible():
            found.append((child.get_label(), child.get_uri()))
        else:
            found += links(child)
        child = child.get_next_sibling()
    return found


WEB_SOURCES = [{'url': 'https://www.visitnorway.com/mountains/', 'title': 'Mountains in Norway'},
               {'url': 'https://example.com/peaks', 'title': ''}, {'url': 'javascript:alert(1)', 'title': 'Not a link'}]
SUGGESTED = [{'url': 'https://www.google.com/search?q=tallest+mountain', 'title': 'tallest mountain'}]


@unittest.skipUnless(DISPLAY, 'GTK tests require a display')
class WebFoundTests(EngineCase):
    """What a reply's host found as it searched the web (WP-254), kept on the reply's end: its sources, then the
    host's search suggestions, as links under labels of their own, live and when the session is opened again."""

    def test_the_sources_and_suggestions_are_links_live_and_replayed(self):
        context_id = str(uuid.uuid4())

        def write(context):
            message = context.text(message_id='m-web')
            message.write('Galdhøpiggen.')
            message.end(metadata=ev.tureen_metadata(status='complete', webSources=WEB_SOURCES,
                                                    searchSuggestions=SUGGESTED))
            plain = context.text(message_id='m-plain')
            plain.write('Nothing searched.')
            plain.end(metadata=ev.tureen_metadata(status='complete'))
        timelines = []
        for _round in range(2):
            timeline = tl.Timeline()
            self.addCleanup(timeline.close)
            shown(self, timeline)
            timeline.open(self.engine, context_id)
            pump_until(lambda: timeline.complete, WAIT)
            timelines.append(timeline)
            if _round == 0:
                task_id = self.start([[write, finishing]], context_id=context_id)['id']
                timeline.follow(task_id)
                pump_until(lambda: self.state(task_id) in rec.TERMINAL and not timeline.busy, WAIT)
        expected = [('Mountains in Norway', 'https://www.visitnorway.com/mountains/'),
                    ('https://example.com/peaks', 'https://example.com/peaks'),
                    ('tallest mountain', 'https://www.google.com/search?q=tallest+mountain')]
        for timeline in timelines:
            row_id = f'{task_id}/message:m-web'
            pump_until(lambda: timeline.row_widget(row_id) is not None
                       and links(timeline.row_widget(row_id)) == expected, WAIT)
            widget = timeline.row_widget(row_id)
            words = texts(widget)
            self.assertLess(words.index('Web sources'), words.index('Search suggestions from Google'))
            self.assertIn('Not a link', words)  # an address that is no web page is shown as words alone
            plain_id = f'{task_id}/message:m-plain'
            pump_until(lambda: timeline.row_widget(plain_id) is not None
                       and 'Nothing searched.' in ' '.join(texts(timeline.row_widget(plain_id))), WAIT)
            plain = timeline.row_widget(plain_id)
            self.assertEqual(links(plain), [])
            self.assertFalse(plain.found.get_visible())


class TooLongTests(EngineCase):
    """The notice under a reply whose host refused its request as too long for the model's context (WP-324), from the
    reply's end alone, live and when the session is opened again."""
    WORDS = "This model's maximum context length is 8192 tokens. However, you requested 9000 tokens"
    TARGET = rec.target('h1', 'little model')
    WENT = 'Tureen went by a context of {0} tokens'

    def played(self, ends):
        """Two timelines of a run whose replies end as `ends` ({message id: Tureen's metadata}): one that followed it and
        one opened after; and the run's id."""
        context_id = str(uuid.uuid4())

        def write(context):
            for name, ours in ends.items():
                context.text(message_id=name).end(metadata=ev.tureen_metadata(**ours))
        timelines, task_id = [], None
        for live in (True, False):
            timeline = tl.Timeline()
            self.addCleanup(timeline.close)
            shown(self, timeline, height=1400)
            timeline.open(self.engine, context_id)
            pump_until(lambda: timeline.complete, WAIT)
            timelines.append(timeline)
            if live:
                task_id = self.start([[write, finishing]], context_id=context_id)['id']
                timeline.follow(task_id)
                pump_until(lambda: self.state(task_id) in rec.TERMINAL and not timeline.busy, WAIT)
        return timelines, task_id

    def notice(self, timeline, row_id):
        """The notice of a row, once it is drawn; its lines."""
        def found():
            widget = timeline.row_widget(row_id)
            return widget is not None and widget.refused is not None and widget.refused.get_visible()
        pump_until(found, WAIT)
        notice = timeline.row_widget(row_id).refused.get_first_child()
        self.assertIsNone(notice.get_next_sibling())
        return notice, texts(notice)

    def test_each_size_line_live_and_read_again(self):
        def agent(limit=None, source=None):
            figures = {'tokens': 9000, **({'limit': limit} if limit else {}), **({'source': source} if source else {})}
            return {'status': 'failed', 'tooLong': True, 'error': self.WORDS, 'context': figures}
        chat = {'status': 'failed', 'tooLong': True, 'error': self.WORDS,
                'contextEstimate': {'explicit_context': 128000, 'context_source': 'assumed'}}
        ends = {'m-host': agent(65536, 'host'), 'm-person': agent(16384, 'person'), 'm-request': agent(4096, 'request'),
                'm-assumed': agent(128000, 'assumed'), 'm-none': agent(), 'm-chat': chat}
        timelines, task_id = self.played(ends)
        expected = {'m-host': self.WENT.format(65536) + ', which the host reports.',
                    'm-person': self.WENT.format(16384) + ', which you gave this model.',
                    'm-request': self.WENT.format(4096) + ', which this request’s options name.',
                    'm-assumed': self.WENT.format(128000) + ', which is assumed: the host does not say.',
                    'm-none': 'Tureen does not know this model’s context.',
                    'm-chat': self.WENT.format(128000) + ', which is assumed: the host does not say.'}
        for timeline in timelines:
            for name, line in expected.items():
                with self.subTest(name=name, live=timeline is timelines[0]):
                    notice, lines = self.notice(timeline, f'{task_id}/message:{name}')
                    self.assertEqual(lines[:3], [
                        'The server refused this request as too long for the model’s context.', self.WORDS, line])
                    # The run's request names no model: nothing to open.
                    self.assertIsNone(notice.button)

    def test_the_host_s_words_are_cut_and_drawn_plain(self):
        words = '<b>Bold</b> [a link](https://example.com) https://example.com/x ' + 'y' * 600
        timelines, task_id = self.played({'m': {'status': 'failed', 'tooLong': True, 'error': words}})
        for timeline in timelines:
            notice, lines = self.notice(timeline, f'{task_id}/message:m')
            self.assertEqual(lines[1], words[:500] + '…')
            label = notice.get_first_child().get_next_sibling()
            self.assertFalse(label.get_use_markup())
            self.assertEqual(links(notice), [])

    def test_no_notice_for_another_failure(self):
        ends = {'m-failed': {'status': 'failed', 'error': self.WORDS},
                'm-done': {'status': 'complete', 'context': {'limit': 128000, 'source': 'assumed', 'tokens': 9}}}
        timelines, task_id = self.played(ends)
        for timeline in timelines:
            for name in ends:
                row_id = f'{task_id}/message:{name}'
                pump_until(lambda: timeline.row_widget(row_id) is not None, WAIT)
                self.assertIsNone(timeline.row_widget(row_id).refused)

    def test_the_button_asks_the_window_for_the_model_with_the_size_named(self):
        asked = []
        action = Gio.SimpleAction.new('context_size', GLib.VariantType(tl.SET_CONTEXT_SIZE_TYPE))
        action.connect('activate', lambda _action, value: asked.append(value.unpack()))
        group = Gio.SimpleActionGroup()
        group.add_action(action)
        for words, offered in ((self.WORDS, 8192), ('exceeds the context window', 0)):
            box = tl.RefusedNotice(too_long.refusal({'tooLong': True, 'error': words}, self.TARGET), True)
            box.insert_action_group('win', group)
            shown(self, box)
            self.assertEqual(box.button.get_label(), 'Set Context Size…')
            self.assertTrue(box.button.get_sensitive())
            box.button.emit('clicked')
            self.assertEqual(asked.pop(), ('h1', 'little model', offered))


if __name__ == '__main__':
    unittest.main()
