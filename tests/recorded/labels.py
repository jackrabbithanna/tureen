"""What of a recording is replaced before it is kept, each by a label, and why.

What can be fixed is fixed (`reach`: the clock, the ids' order, the folders, the addresses); what is here is what cannot.
**`REPLACED` is the one list of it,** by field or by form. Nothing else of a recording is changed, so a value that is not
named here is compared as it is.

An id becomes `<id 3>`, numbered as it is first met, and the same id is the same label everywhere: in a request, an answer,
an event, a row, a file's name. Only an id made in the scene is one, told by the mark `reach.ids_in_order` gives it and by
where it stands: inside a longer word it is left alone, and counted as a fault of the recording (`Labels.left`)."""
import calendar
import itertools
import json
import re
import time

from reach import BEGIN, MARK

# How an id Tureen made looks: a whole UUID, the same as 32 digits, or a token or an id cut short. None stands in a longer word.
_NUMBER = MARK + '([0-9a-f]{4})'
ID = re.compile(rf'(?<![0-9A-Za-z])(?:{_NUMBER}-{MARK}-4{MARK[1:]}-8{MARK[1:]}-{MARK}00000000'
                rf'|{_NUMBER}{MARK}4{MARK[1:]}8{MARK[1:]}{MARK}00000000|{_NUMBER}(e*)(?!-{MARK}))(?![0-9A-Za-z])')
# A time of the scene's clock as text, in RFC 3339 or as a log has it: what is under a minute is how often the clock was looked at.
STAMP = re.compile(r'2031-03-\d\d(?:T\d\d:\d\d:\d\d(?:\.\d+)?Z| \d\d:\d\d:\d\d)')
MONTH = 30 * 86400
FRACTIONS = {3: ', with milliseconds', 6: ', with microseconds'}

REPLACED = (
    ('an id', 'by form, with the mark of the recorder', '<id N>, by its first appearance, with its form where it is no UUID: 32 digits, a longer token, or cut short',
     'made anew in each run, and by several threads in no fixed order'),
    ('a time of the scene\'s clock', 'by form: a number or a text within the month after the scene begins',
     '<minute N>, with its form: seconds or whole seconds, milliseconds, a text with no fraction, milliseconds or microseconds',
     'below the minute the clock counts how often it was looked at, which several threads do in no fixed order'),
    ('elapsedSeconds, firstTokenSeconds', 'by field, a number', '<seconds>', 'measured with time.monotonic, which is not patched'),
    ('delta of consecutive pieces of one message', 'by the type of the event', 'joined into one piece',
     'the engine gathers what comes within a twentieth of a second, so the cuts are the machine\'s'),
    ('seconds, among the facts of a tool\'s result', 'by field', '<seconds>', 'the same'),
    ('how long a command ran, in what a model reads of it', 'by the sentences "It ran on …, for 0.1 seconds" and "It is still running after 1.0 seconds"',
     '<seconds>', 'measured with time.monotonic'),
    ('device and inode of the data folder, in the answer to initialize', 'by field', '<of this computer>',
     'by them a client tells whether the daemon serves its folder; they are the file system\'s'),
    ('the number of an outside server\'s process', 'in the lines Tureen writes to the server\'s log alone', '<process>',
     'given by the system'),
    ('the order of looks at the lists of several hosts', 'consecutive GET requests', 'sorted by the address, each host\'s in their order',
     'list_models asks every host at once, each on a thread of its own'),
    ('the order of calls an outside server had side by side', 'tools/call that came before the one before was answered',
     'sorted by what they ask, their numbers staying in order', 'Tureen makes the calls of one reply at once, each on a thread of its own'),
    ('the order of the files in `before` of run_repositories', 'by column', 'sorted by name',
     'Tureen gathers their names in a set, whose order is another in each process'),
    ('notifications/daemon/http', 'by the method of the notice', 'left out',
     'the daemon says how its HTTP door is once the first client is there, which that client hears or not'),
    ('the notice that a run is followed (stream opened)', 'by its method', 'left out',
     'it comes before or after the first events, and counts those written before the recorder followed the run; the events '
     'themselves are all compared'),
    ('sequence and position, and the order between agents', 'in the scene of sub-agents alone, in the events and the rows',
     'left out; what each agent did is kept by itself, in its order',
     'each agent is a thread, and two of them write to one log as they come. In the scene of a comparison the requests alone '
     'are kept so, for both models are asked at once'),
    ('the order of the members round an event', 'in the envelope a stream\'s item has', 'one order',
     'the engine writes them in another order for an event out of the log than for one just made, and which of the first are out '
     'of the log is a matter of when the recorder followed the run'),
    ('requestId of a stream\'s item', 'left out', '', 'the number of the client\'s request, which the client counts; the stream it '
     'belongs to is said by where it is kept'),
)
OPENED = 'notifications/stream/opened'
RAN = re.compile(r'(\b(?:It ran (?:on|in) [^\n]{0,400}?, for|(?:It|c\d+) is still running,? after) )\d+(?:\.\d+)?(?= seconds?\b)')
# The forms in which JSON is stored, told apart, for what reads a column may rest on its bytes: a column's value is read and kept
# under the name of its form.
JSON = {'json': {'ensure_ascii': False, 'separators': (',', ':')}, 'json, in ASCII': {'separators': (',', ':')},
        'json, spaced': {'ensure_ascii': False}, 'json, spaced, in ASCII': {}}
COMPUTERS = frozenset((('dataFolder', 'device'), ('dataFolder', 'inode')))
# A line of Tureen's in an outside server's log.
PROCESS = re.compile(r'(?m)^(\[tureen [^\]\n]*\] process )\d+\b')
SECONDS_FIELDS = frozenset(('elapsedSeconds', 'firstTokenSeconds'))


class Labels:
    def __init__(self):
        self.ids = {}
        self.left = []  # ids met inside a longer word

    def id(self, match):
        label = self.ids.setdefault(match[1] or match[2] or match[3], len(self.ids) + 1)
        form = '' if match[1] else ', 32 digits' if match[2] else f', token of {len(match[0])}' if match[4] else ', short'
        return f'<id {label}{form}>'

    def text(self, value):
        value = ID.sub(self.id, value)
        value = STAMP.sub(self.stamp, value)
        value = RAN.sub(r'\1<seconds>', value)
        value = PROCESS.sub(r'\1<process>', value)
        if value.isdigit() and len(value) == 13 and self.minute(int(value) / 1000) is not None:
            return f'<minute {self.minute(int(value) / 1000)}, milliseconds as text>'
        if MARK in value and re.search(_NUMBER, value):
            self.left.append(value[:200])
        return value

    @staticmethod
    def minute(seconds):
        return int((seconds - BEGIN) // 60) if BEGIN <= seconds < BEGIN + MONTH else None

    def stamp(self, match):
        minute = self.minute(calendar.timegm(time.strptime(match[0][:19].replace('T', ' '), '%Y-%m-%d %H:%M:%S')))
        if minute is None:
            return match[0]
        if 'T' not in match[0]:
            return f'<minute {minute}, as a log has it>'
        places = len(match[0].partition('.')[2].rstrip('Z'))
        return f'<minute {minute}{FRACTIONS.get(places, f", {places} places") if places else ""}>'

    def of(self, value, key=None, within=None):
        """`value`, the member `key` of the one named `within`, with every label in place, in the order it is read."""
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            if within == 'before' and key in JSON:
                value = dict(sorted(value.items()))
            return {self.text(name): self.of(item, name, key) for name, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.of(item) for item in value]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if (within, key) in COMPUTERS:
                return '<of this computer>'
            if key in SECONDS_FIELDS or (within, key) == ('facts', 'seconds'):
                return '<seconds>'
            for size, unit in ((1, 'seconds'), (1000, 'milliseconds')):
                if (minute := self.minute(value / size)) is not None:
                    # The clock never gives a whole second; of milliseconds it gives no part.
                    whole = value == int(value)
                    return f'<minute {minute}, {"whole " if whole and size == 1 else "parts of " if not whole and size > 1 else ""}{unit}>'
        return value


def joined(items):
    """A stream's items with consecutive pieces of one message put together, and without the number of the request and the
    notice that it is open."""
    made = []
    for item in items:
        if item.get('notice') == OPENED:
            continue
        if 'event' not in item:
            made.append({name: value for name, value in item.items() if name != 'requestId'})
            continue
        item = {name: item[name] for name in ('notice', 'taskId', 'sequence', 'event', *item) if name in item and name != 'requestId'}
        event = item.get('event') or {}
        before = made[-1].get('event') if made else None
        if (before and 'delta' in event and isinstance(event['delta'], str) and 'sequence' not in item and 'sequence' not in made[-1]
                and {**event, 'delta': ''} == {**before, 'delta': ''}):
            made[-1] = {**made[-1], 'event': {**before, 'delta': before['delta'] + event['delta']}}
        else:
            made.append(item)
    return made


def in_order(requests):
    """The requests as they came, but that several hosts asked for their lists at once stand by their address."""
    made = []
    for look, several in itertools.groupby(requests, lambda each: each['method'] == 'GET'):
        made += sorted(several, key=lambda each: each['to']) if look else several
    return made


def side_by_side(lines):
    """The messages an outside server was sent, as it wrote them down with the numbers of the calls it answered; calls that were
    there at once stand by what they ask."""
    made, together, waiting = [], [], set()

    def put():
        asked = sorted(together, key=lambda place: json.dumps(made[place]['params'].get('arguments'), sort_keys=True))
        given = [(made[place]['params']['name'], made[place]['params'].get('arguments')) for place in asked]
        for place, (name, arguments) in zip(together, given):
            made[place] = {**made[place], 'params': {**made[place]['params'], 'name': name, 'arguments': arguments}}
        together.clear()
    for line in lines:
        if 'answered' in line:
            waiting.discard(line['answered'])
            continue
        if line.get('method') == 'tools/call':
            if not waiting:
                put()
            together.append(len(made))
            waiting.add(line['id'])
        made.append(line)
    put()
    return made


def by_agent(kept, requests_alone=False):
    """A recording whose agents worked side by side: what each did by itself, in its order, and no number that counts them
    all. It is for a scene of several alone (`Scene.apart`)."""
    names = {}
    for run in kept['events']:
        for item in run:
            if item.get('event', {}).get('type') == 'SUBAGENT_STARTED':
                names[item['event']['subagentRunId']] = item['event']['name']

    def whose(item):
        if 'the stream is' in item:
            return 'the stream'
        if item.get('name') in names.values():
            return item['name']
        text = json.dumps(item)
        return next((name for number, name in names.items() if f'"subagentRunId": "{number}"' in text), 'the parent')

    def apart(items, key):
        made = {}
        for item in items:
            made.setdefault(key(item), []).append({name: value for name, value in item.items() if name not in ('sequence', 'position')})
        return dict(sorted(made.items()))
    kept = {**kept, 'requests': apart(kept['requests'], lambda made: made.get('of') or made['path'])}
    if requests_alone:
        return kept
    rows = {table: {**found, **({'new': apart(found['new'], whose)} if 'new' in found else {})} for table, found in kept['rows'].items()}
    return {**kept, 'events': [apart(run, whose) for run in kept['events']], 'rows': rows}
