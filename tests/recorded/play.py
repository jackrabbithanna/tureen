"""Plays one scene and gives all that came of it: what the host was asked, the calls and their answers, each run's events,
the notices, every row and file that is not as it was, and what the tools did (`Scene.recorded`).

A scene is played in folders of fixed names under `HERE`, which is the sandbox's own `/tmp`, over a fresh copy of the data
folder. The scene's clock moves a minute with each thing the scene does, once all that came before it is at rest."""
import base64
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

import host as hosts
import reach
from labels import JSON, Labels, by_agent, in_order, joined, side_by_side

HERE = Path('/tmp/recorded')
DATA, RUNTIME, WORK, HOME = HERE / 'data', HERE / 'run', HERE / 'work', HERE / 'home'
CLOCK, KEYS, RAN, NAMES = HERE / 'clock', HERE / 'keys.json', HERE / 'ran.jsonl', HERE / 'names.json'
FOLDER, OUTSIDE = Path(__file__).with_name('folder.tar.xz'), HERE / 'outside.py'
SECONDS = 90.0
DATABASE = 'tureen.db'
# Files of the data folder that hold no content of their own: the database, which is read by its rows, and what a daemon
# keeps of itself. And git's index, which holds the times of the files.
NOT_FILES = re.compile(r'(index|tureen\.db(-wal|-shm)?|daemon\.log(\.\d+)?|.*\.lock|lock|daemon-[a-z]+\.json)$')
# The tables SQLite keeps for a full text search, in a form of their own: what they hold is compared as the rows of the table
# they serve.
SHADOWS = re.compile(r'.*_search_(data|idx|content|docsize|config)$')
ENDED = ('TASK_STATE_COMPLETED', 'TASK_STATE_FAILED', 'TASK_STATE_CANCELED', 'TASK_STATE_REJECTED')
WAITS = ('TASK_STATE_INPUT_REQUIRED', 'TASK_STATE_AUTH_REQUIRED')


class Fault(AssertionError):
    """The scene did not go as its script says."""


def until(found, what, seconds=SECONDS):
    end = time.monotonic() + seconds
    while True:
        value = found()
        if value:
            return value
        if time.monotonic() > end:
            raise Fault(f'Not in {seconds:.0f} s: {what}')
        time.sleep(0.01)


def environment():
    """The one a daemon is given: nothing of the person's, and no bus to reach."""
    kept = {name: value for name, value in os.environ.items() if name in ('PATH', 'PYTHONPATH', 'PYTHONHASHSEED', 'LD_LIBRARY_PATH',
                                                                        'GI_TYPELIB_PATH')}
    return {**kept, 'HOME': str(HOME), 'XDG_DATA_HOME': str(HOME / 'data'), 'XDG_CONFIG_HOME': str(HOME / 'config'),
            'XDG_CACHE_HOME': str(HOME / 'cache'), 'XDG_STATE_HOME': str(HOME / 'state'), 'XDG_RUNTIME_DIR': str(RUNTIME),
            'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nowhere', 'TZ': 'UTC', 'LC_ALL': 'C.UTF-8', 'LANGUAGE': 'en',
            'GSETTINGS_BACKEND': 'memory', 'PYTHONDONTWRITEBYTECODE': '1', 'RECORDED_CLOCK': str(CLOCK), 'RECORDED_KEYS': str(KEYS)}


class Client:
    """One connection to the daemon, and all that crossed it."""

    def __init__(self, scene, kind):
        self.scene, self.kind = scene, kind
        self.lock = threading.Lock()
        self.calls, self.notices, self.streams = [], [], {}
        self._asked, self._quiet = {}, threading.local()
        self.client = reach.connected(reach.socket_path(str(RUNTIME)), kind, self._tap)

    def _tap(self, direction, message, method):
        with self.lock:
            if direction == 'out':
                if 'id' in message:
                    if method == 'events/subscribe':
                        self.streams[message['id']] = []
                    made = {'method': method, 'params': message.get('params')}
                    self._asked[message['id']] = made
                    if not getattr(self._quiet, 'on', False) and not method.startswith('recorder/'):
                        self.calls.append(made)
                return
            if 'id' in message:
                made = self._asked.get(message['id'], {})
                answer = {'refused': message['error']} if 'error' in message else {'answer': message.get('result')}
                made.update(answer)
                if message['id'] in self.streams:  # a stream is answered as it ends, with the reason
                    self.streams[message['id']].append({'the stream is': 'ended', **answer})
                return
            params = message.get('params') or {}
            if params.get('requestId') in self.streams:
                self.streams[params['requestId']].append({'notice': message['method'], **params})
            elif 'requestId' in params:
                self.scene.faults.append(f'A notice is of a request nobody made: {json.dumps(message)[:300]}')
            else:
                self.notices.append({'method': message['method'], 'params': params})

    def call(self, method, params):
        return reach.calling(self.client, method)(params)

    def quietly(self, method, params):
        """A call the recorder makes for itself, which is not recorded."""
        self._quiet.on = True
        try:
            return self.call(method, params)
        finally:
            self._quiet.on = False

    def follow(self, task_id):
        """Follow a run's events from its first, and keep them as they come."""
        self._quiet.on = True
        try:
            return self.streams[self.client.subscribe_events({'taskId': task_id}, lambda item: None)]
        finally:
            self._quiet.on = False

    def close(self):
        self.client.close()


class Run:
    """One run of a scene's."""

    def __init__(self, scene, client, task):
        self.scene, self.client = scene, client
        self.id, self.session = task['id'], task['contextId']
        self.events = []

    def task(self):
        return self.client.quietly('GetTask', {'id': self.id})

    def state(self):
        return self.task()['status']['state']

    def reach(self, *states):
        """Wait until the run waits or has ended, in one of `states` where they are named."""
        found = until(lambda: self.scene.allowed() and (state := self.state()) in (*ENDED, *WAITS) and state, f'the end of {self.id}')
        if states and found not in states:
            raise Fault(f'The run is {found}, not {states}: {self.task()["status"]}')
        if found in ENDED:
            until(lambda: self.events and 'the stream is' in self.events[-1], f'the end of the stream of {self.id}')
        self.scene.rest()
        return found

    def heard(self, words):
        """Wait until the run's reader was given `words` of a reply, and no more."""
        until(lambda: ''.join(item['event'].get('delta') or '' for item in list(self.events) if item.get('event')).endswith(words), words)

    def log(self):
        return [row['event'] for row in self.client.quietly('events/read', {'taskId': self.id})]

    def questions(self):
        """What the run asks now."""
        return self.log()[-1]['outcome']['interrupts']

    def options(self, place=0):
        """The ids of the options of the question at `place`."""
        return [option['optionId'] for option in self.questions()[place]['metadata'][self.scene.build.events.TUREEN]['options']]

    def answer(self, *options, only=None, client=None):
        """Answer each open question: an option's id, an (option's id, the person's words), a whole payload, or None to walk
        away. One option serves every question. `only`: the places of the questions answered."""
        events, records = self.scene.build.events, self.scene.build.records
        asked = self.questions()
        asked = [asked[place] for place in only] if only is not None else asked
        given = options * len(asked) if len(options) == 1 else options
        entries = []
        for item, option in zip(asked, given, strict=True):
            if option is None:
                entries.append(events.resume_entry(item['id'], events.CANCELLED))
                continue
            payload = option if isinstance(option, dict) else {'optionId': option} if isinstance(option, str) else {
                'optionId': option[0], 'message': option[1]}
            entries.append(events.resume_entry(item['id'], payload=payload))
        generation = int(self.task()['generation'])
        self.scene.sent += 1
        message = records.resume_message(self.scene.message_id(), self.id, entries)
        return self.scene.ask('SendMessage', records.send_params(message, if_generation_match=generation), client=client)


class Scene:
    def __init__(self, name, folder=True, mark=reach.MARK):
        """`folder`: it begins with the packed one, and not with none. `mark`: the one of the ids made in it; those of the packed
        folder have their own, and its day is the one before."""
        self.name, self.runs, self.clients, self.sent = name, [], [], 0
        self.daemons, self.ran, self.extra = 0, {}, {}
        self.faults, self.ends, self.texts = [], [], []  # what no scene may do; how each daemon ended; the artifacts read
        # Whether agents work side by side in it, so that what each does is kept by itself (`by_agent`): False, True, or
        # 'requests' where only what the host is asked comes in either order.
        self.apart = False
        self.process = self.before = self.plan_allowed = None
        self.told = 0  # the agents' messages the window has answered
        os.umask(0o022)
        shutil.rmtree(HERE, ignore_errors=True)
        for path in (HERE, DATA, RUNTIME, WORK, HOME):
            path.mkdir(mode=0o700)
        if folder:
            with tarfile.open(FOLDER) as archive:
                archive.extractall(HERE, filter='data')
        shutil.copy(Path(__file__).with_name('outside.py'), OUTSIDE)  # by a name that is the same wherever this tree stands
        self.clock = reach.Clock(str(CLOCK), reach.BEGIN if mark == reach.MARK else reach.BEFORE)
        self.mark = mark
        self.clock.taken()
        reach.ids_in_order(0x8000, self.mark)
        self.host = hosts.Host()
        self.build = reach.build()
        # The ids of what the data folder holds, by the names `folder.py` gave them.
        self.names = json.loads(NAMES.read_text()) if folder else {}
        self.before = self.stored()

    # The daemon.

    def open(self, kind=reach.WINDOW):
        """Start the daemon and attach a client of `kind`."""
        first = 1 + self.daemons * 0x2000
        self.daemons += 1
        with open(HERE / f'daemon-{self.daemons}.out', 'wb') as out:
            self.process = subprocess.Popen([sys.executable, str(Path(reach.__file__)), str(DATA), str(RUNTIME), str(first), self.mark],
                                            env=environment(), cwd=str(HERE), stdout=out, stderr=out, stdin=subprocess.DEVNULL)
        path = reach.socket_path(str(RUNTIME))
        until(lambda: os.path.exists(path) or self.process.poll() is not None, 'the daemon')
        if self.process.poll() is not None:
            raise Fault(f'The daemon ended: {self.said()[-3000:]}')
        self.window = self.attach(kind)
        return self

    def attach(self, kind):
        client = until(lambda: self._attached(kind), 'a connection')
        self.clients.append(client)
        return client

    def _attached(self, kind):
        try:
            return Client(self, kind)
        except (ConnectionRefusedError, FileNotFoundError):
            return None

    def said(self):
        """What the daemon wrote to its output."""
        return (HERE / f'daemon-{self.daemons}.out').read_text('utf-8', 'backslashreplace')

    def stop(self):
        """End the daemon, by its own number, as the system would: its clients are still there, and hear it."""
        if self.process is None:
            return
        if self.process.poll() is not None:
            raise Fault(f'The daemon ended before it was asked to ({self.process.returncode}): {self.said()[-3000:]}')
        self.rest()
        for name, times in self.window.quietly('recorder/ran', {}).items():
            self.ran[name] = self.ran.get(name, 0) + times
        self.process.send_signal(signal.SIGTERM)
        try:
            self.process.wait(SECONDS)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait(SECONDS)
            raise Fault('The daemon did not end when asked') from None
        for client in self.clients:
            client.close()
        self.ends.append({'code': self.process.returncode, **({'said': said} if (said := self.said()) else {})})
        self.process = None

    def give_up(self):
        """End the daemon of a scene that failed, whatever it is at, and say how far the scene came."""
        for made in self.host.requests[-8:]:
            print(made['method'], made['path'], made.get('answered'), json.dumps(made['body'])[-300:])
        for run in self.runs:
            print('A run:', ' '.join(item['event']['type'] for item in run.events if 'event' in item)[-700:])
            print('   ends', json.dumps([item['event'] for item in run.events if 'event' in item][-1:])[:900], json.dumps(run.events[-1:])[:200])
        print(f'Left of the script: {len(self.host.script)}. Faults: {self.host.faults}. The log: {self.warnings()[-5:]}')
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait(SECONDS)

    def restart(self, what='before the daemon was started again'):
        """The daemon ended and started again on the same folder; what was stored in between is kept too."""
        self.stop()
        self.extra[what] = self.changes()
        return self.open()

    def rest(self):
        """Wait until nothing is in progress."""
        if not self.window.quietly('recorder/settled', {})['settled']:
            raise Fault('The engine did not come to rest')

    # What a scene does.

    def ask(self, method, params, busy=False, client=None, refused=False):
        """One call, a minute after the last; its answer. `busy`: a run is held, and no rest is waited for. `refused`: the
        call is to be refused, and the refusal is given; with None it may be."""
        if not busy:
            self.rest()
        self.clock.forward()
        client = client or self.window
        try:
            answer = client.call(method, params)
        except reach.refusals() as error:
            if refused is not False:
                return error
            raise Fault(f'{method} was refused: {error} {getattr(error, "data", "")}') from error
        if refused:
            raise Fault(f'{method} was not refused: {answer}')
        return answer

    def look(self, what):
        """Keep what is stored now, before the scene changes it again: a row made and taken away is not there at the end."""
        self.rest()
        self.extra[what] = self.changes()

    def job(self, number):
        """Wait for a job's end; what it came to."""
        found = until(lambda: (job := self.window.quietly('jobs/get', {'id': number})) and job['state'] not in ('working', 'queued')
                      and job, f'the job {number}')
        if found['state'] != 'completed':
            raise Fault(f'The job {found["title"]} is {found["state"]}: {found.get("error")}')
        self.rest()
        return found

    def read(self, artifact):
        """The text of an artifact, which may be gone once the daemon ends."""
        found = self.window.quietly('artifacts/read', {'artifactId': artifact})
        text = base64.b64decode(found['data']).decode('utf-8')
        self.texts.append({'artifact': artifact, 'type': found.get('mediaType'), 'text': text})
        return text

    def message_id(self):
        import uuid
        return str(uuid.uuid4())

    def run(self, params, client=None, busy=False):
        """Start a run and follow it from its first event: the host answers nothing until the run is followed."""
        client = client or self.window
        self.host.hold()
        try:
            run = Run(self, client, self.ask('SendMessage', params, busy, client))
            run.events = client.follow(run.id)
        finally:
            self.host.go_on()
        self.runs.append(run)
        return run

    def taken_up(self, run, task=None, session=None):
        """A run begun before this daemon, followed by this connection from its first event."""
        made = Run(self, self.window, {'id': task or run.id, 'contextId': session or run.session})
        made.events = self.window.follow(made.id)
        self.runs.append(made)
        return made

    def compacted(self, answer, session):
        """Wait for the run of a compact that was asked for."""
        found = answer.get('taskId') or (answer.get('task') or {}).get('id')
        if not found:
            raise Fault(f'The compact began no run: {answer}')
        self.taken_up(None, found, session).reach('TASK_STATE_COMPLETED')

    def agent(self, prompt, *replies, to=(), model=hosts.HERON, host='kitchen', client=None, **fields):
        """An agent's run whose model says `replies`, until it waits or ends."""
        for reply in replies:
            self.host.say(reply)
        run = self.run(self.build.agent.send_params(prompt, self.target(model, host), **fields), client)
        run.reach(*to)
        return run

    def pass_at(self, gate, minutes=1):
        """Once the host stands at the gate, and all that came before it is stored, let so many minutes pass, and open it."""
        gate.wait()
        if not self.window.quietly('recorder/stored', {})['settled']:
            raise Fault('What was to be stored is not')
        self.clock.forward(minutes)
        gate.open()

    def allow_plan(self):
        """From now on allow each use of a ChatGPT plan, as the window does when it is asked."""
        self.ask('plans/prepare', {'action': 'listen'})
        self.plan_allowed = 0

    def allowed(self):
        """What a window does of itself while a run works, as it is looked at: what was asked of a plan's use is allowed, and an
        agent's message is said to have been shown. Always true."""
        messages = [notice['params'] for notice in list(self.window.notices) if notice['method'] == 'notifications/agents/message']
        for message in messages[self.told:]:
            self.told += 1
            self.window.call('notices/answer', {'noticeId': message['noticeId'], 'outcome': 'sent'})
        if self.plan_allowed is not None:
            asked = [notice['params'] for notice in list(self.window.notices) if notice['method'] == 'notifications/plans/ask']
            for ask in asked[self.plan_allowed:]:
                self.plan_allowed += 1
                self.window.call('plans/answer', {'operationId': ask['operationId'], 'decision': 'allow'})
        return True

    def yes(self, run, option):
        """Answer all the run asks now with `option`, and wait for what comes of it."""
        run.answer(option)
        return run.reach()

    def say_yes(self, run, *to):
        """Answer whatever the run asks with the first thing offered, until it ends."""
        while run.state() in WAITS:
            run.answer(*[run.options(place)[0] for place in range(len(run.questions()))])
            run.reach()
        return run.reach(*to)

    def target(self, model=hosts.HERON, host='kitchen'):
        return self.build.records.target(self.names[host], model)

    def settings(self, model=hosts.HERON, host='kitchen', view=None, **wire):
        made = self.build.settings
        return made.RequestSettings(target=made.ModelTarget(self.names[host], None, model), wire=made.WireOptions(**wire),
                                    view=made.ViewState(**(view or {})))

    # What came of it.

    def stored(self):
        """Every row of every table, by its key."""
        path = DATA / DATABASE
        if not path.exists():
            return {}
        made = {}
        with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as database:
            tables = [name for name, in database.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
            for table in tables:
                if SHADOWS.match(table):
                    continue
                try:
                    columns = database.execute(f'PRAGMA table_info("{table}")').fetchall()
                    keys = [column[0] for column in sorted(columns, key=lambda each: each[5]) if column[5]]
                    names = [column[1] for column in columns]
                    try:
                        rows = database.execute(f'SELECT rowid, * FROM "{table}" ORDER BY rowid').fetchall()
                    except sqlite3.OperationalError:  # a table without one
                        rows = [(None, *row) for row in database.execute(f'SELECT * FROM "{table}"')]
                except sqlite3.OperationalError as error:
                    made[table] = {'unread': {'because': str(error)}}  # a virtual table whose module is not here
                    continue
                found = made[table] = {}
                for row in rows:
                    key = tuple(row[place + 1] for place in keys) if keys else row[0]
                    found[key] = {name: cell(value) for name, value in zip(names, row[1:])}
        return made

    def schema(self):
        """What the database is made of: each table, index and trigger as it was declared, and the schema's number."""
        with sqlite3.connect(f'file:{DATA / DATABASE}?mode=ro', uri=True) as database:
            made = {name: sql for name, sql in database.execute('SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY name')}
            return {'version': database.execute('PRAGMA user_version').fetchone()[0], 'declared': made}

    def changes(self):
        """Every row that is new, changed or gone against the folder the scene began with, in the order they were stored;
        a table that is new or gone is told by its name."""
        before, now = self.before, self.stored()
        made = {}
        for table in sorted({*before, *now}):
            if table not in now or table not in before:
                made[table] = {'the table is': 'gone' if table not in now else 'new'}
            old, new = before.get(table, {}), now.get(table, {})
            found = {'new': [row for key, row in new.items() if key not in old],
                     'changed': [{'was': {name: value for name, value in old[key].items() if value != row.get(name)},
                                  'is': {name: value for name, value in row.items() if value != old[key].get(name)},
                                  'row': readable(key)}
                                 for key, row in new.items() if key in old and old[key] != row],
                     'gone': [readable(key) for key in old if key not in new]}
            if any(found.values()):
                made.setdefault(table, {}).update({name: rows for name, rows in found.items() if rows})
        return made

    def files(self):
        made = {}
        for top in (DATA, WORK, HOME):
            for path in sorted(top.rglob('*')):
                name = str(path.relative_to(HERE))
                if path.is_symlink():
                    made[name] = {'link': os.readlink(path)}
                elif path.is_file() and not (top is not HOME and NOT_FILES.match(path.name)):
                    made[name] = {'mode': f'{path.stat().st_mode & 0o7777:o}', **a_file(path.read_bytes())}
                elif path.is_dir() and not any(path.iterdir()):
                    made[name] = {'folder': 'empty'}
        return made

    def warnings(self):
        """What the daemon's log says beyond its course: a level and the words, without the module's name."""
        found = []
        log = DATA / 'daemon.log'
        for line in log.read_text('utf-8').split('\n') if log.exists() else ():
            match = re.match(r'\S+ \S+ \d+ (WARNING|ERROR|CRITICAL) \S+: (.*)', line)
            if match:
                found.append({'level': match[1], 'words': match[2]})
        return found

    def recorded(self, began):
        """All of it, labelled."""
        self.stop()
        self.host.close()
        if self.host.faults or self.faults:
            raise Fault('\n'.join([*self.host.faults, *self.faults]))
        log = DATA / 'daemon.log'
        if not log.exists() or not log.read_text('utf-8').strip():
            raise Fault('The daemon kept no log, so its warnings cannot be told')
        now = self.files()
        kept = {'requests': in_order(self.host.requests),
                'calls': [{'client': client.kind, 'calls': client.calls} for client in self.clients],
                'events': [joined(run.events) for run in self.runs],
                'notices': [told(client) for client in self.clients],
                **({'in between': self.extra} if self.extra else {}),
                'rows': self.changes(), 'schema': self.schema(),
                'files': {'new': {name: now[name] for name in now if name not in began},
                          'changed': {name: now[name] for name in now if name in began and began[name] != now[name]},
                          'gone': [name for name in began if name not in now]},
                'ran': {**dict(sorted(self.ran.items())), **outside_ran()},
                'outside server': outside_heard(),
                **({'texts': self.texts} if self.texts else {}),
                'log': self.warnings(), 'daemons': self.ends}
        kept = json.loads(json.dumps(kept))
        labels = Labels()
        if self.apart:
            kept = by_agent(kept, self.apart == 'requests')
        made = labels.of(kept)
        if labels.left:
            raise Fault(f'An id stands inside a longer word, where no label can stand for it: {labels.left[:3]}')
        return made


def told(client):
    """A connection's notices by what they are about, each in its order: two threads tell of two things in either."""
    made = {}
    for notice in client.notices:
        if notice['method'] == 'notifications/daemon/http':
            continue
        made.setdefault(notice['method'], []).append(notice['params'])
    return dict(sorted(made.items()))


def outside_lines():
    """Each message the outside server was sent, by its own account (`outside.py`)."""
    return [json.loads(line) for line in RAN.read_text('utf-8').splitlines()] if RAN.exists() else []


def outside_ran():
    """How often each of its tools was called."""
    made = {}
    for message in outside_lines():
        if message.get('method') == 'tools/call':
            name = message['params']['name']
            made[name] = made.get(name, 0) + 1
    return {f'outside: {name}': times for name, times in sorted(made.items())}


def outside_heard():
    """What each start of the server was sent, by method, in order within one."""
    starts = {}
    for line in outside_lines():
        starts.setdefault(line.pop('process'), []).append(line)
    made = []
    for lines in starts.values():
        found = {}
        for message in side_by_side(lines):
            found.setdefault(message.pop('method', 'an answer'), []).append(message)
        made.append(dict(sorted(found.items())))
    return made


def readable(key):
    return [cell(part) for part in key] if isinstance(key, tuple) else key


def cell(value):
    """A column's value: JSON is read, so that a difference in it is told by its place, and bytes are told by their digest."""
    if isinstance(value, bytes):
        return a_file(value)
    if isinstance(value, str) and value[:1] in '{[' and value[-1:] in '}]':
        try:
            found = json.loads(value)
        except ValueError:
            return value
        for form, how in JSON.items():
            if json.dumps(found, **how) == value:
                return {form: found}
    return value


def a_file(data):
    """A short text is kept as it is, with what the labels replace in it; of any other file its size and digest."""
    try:
        text = data.decode('utf-8') if len(data) <= 4096 and b'\0' not in data else None
    except UnicodeDecodeError:
        text = None
    return {'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()} if text is None else {'text': text}


def encoded(data):
    return base64.b64encode(data).decode()


def picture():
    """A small image, the same every time."""
    return base64.b64decode(hosts.PICTURE)
