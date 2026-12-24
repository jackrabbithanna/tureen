"""The policy for a call that names a path (step 7, WP-172): the folder's trust level in the place of `approval.write`
inside the run's folders, every time outside them, protected paths refused, and answers that cover a folder and a
source and nothing else.

One table of the check alone: each trust level against a read and a write, inside and outside; protected paths; a
typed call; `--yes`; a chat; nobody to ask; what an earlier yes covers. Then through the executor of a real engine,
with the kit's `kit_read` and `kit_write` naming paths in folders the test made under a temporary folder: a folder at
`ask` asked once and its yes covering that folder alone, by that source alone; `read_only` and `.git` refused; `trusted`
unasked; outside asked every time; the question's facts. Nothing is read or written: the kit's tools take a path as
data."""
import os
import tempfile
import unittest

from src.engine import records as rec
from src.settings_policy import ASKING
from src.tools import READ, WRITE, Risk, ToolContext
from src.tools.paths import GIT, TUREEN, Folders, Grant, Where
from src.tools.policy import (ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_RUN, BY_ANSWER, BY_SETTING, BY_TRUST, BY_TYPED, BY_YES,
                              CHAT, DENY, NOBODY, PROTECTED, READ_ONLY, REJECT_ALWAYS, REJECT_ONCE, TERMINAL_OPTIONS,
                              Allow, Answer, Ask, Call, Limit, Refuse, check)
from test_mcp_policy import Trusting, made
from test_tool_executor import ExecutorCase, call, ours
from tool_kit import Look, Note, Scribble

NEVER, ONCE_PER_RUN, ALWAYS = ASKING
WORK, OTHER, DOCS = '/w/work', '/w/other', '/w/work/docs'
GRANTS = {'read_only': Grant(DOCS, 'read_only', 2), 'ask': Grant(WORK, 'ask', 1), 'trusted': Grant(OTHER, 'trusted', 3)}
INSIDE = {'read_only': f'{DOCS}/plan.md', 'ask': f'{WORK}/notes.txt', 'trusted': f'{OTHER}/a.txt'}
OUTSIDE = '/elsewhere/x.txt'
PATH_OPTIONS = (ALLOW_ONCE, ALLOW_RUN, REJECT_ONCE)  # no rule names a path: "always" and "never" are not offered
EVERY = (ALLOW_ONCE, REJECT_ONCE)  # asked every time
TOOLS = {READ: Look(), WRITE: Note()}


def settings(**asking):
    values = {f'approval.{risk}': ALWAYS for risk in ('read', 'write', 'network', 'paid', 'execute')}
    values.update({f'approval.{risk}': value for risk, value in asking.items()})
    values.update({'limits.max_tool_calls': 20, 'limits.cost_budget': None})
    return values


def inside(trust, path=None):
    return Where(path or INSIDE[trust], GRANTS[trust])


def outside(path=OUTSIDE, protected=None):
    return Where(path, None, protected)


def path_call(risk_class, where, kind='agent', profile='tab', can_ask=True, values=None, source='os', every=False,
              **facts):
    return Call(TOOLS[risk_class], Risk(risk_class, where=where, ask_every=every), {'path': where.path}, kind, profile,
                settings(read=NEVER) if values is None else values, can_ask=can_ask, source=source, **facts)


def answer(option=ALLOW_ONCE, risk_class=WRITE, tool='kit_write', source='os', where=None):
    where = where if where is not None else inside('ask')
    return Answer(option, tool, risk_class, source=source, path=where.path,
                  folder=where.grant.path if where.grant else None)


TYPED = {'kind': 'tool', 'profile': 'cli', 'typed': True}


def seen(verdict):
    if isinstance(verdict, Allow):
        return ('allow', verdict.by)
    if isinstance(verdict, Ask):
        return ('ask', verdict.risk_class, verdict.options)
    if isinstance(verdict, Refuse):
        return ('refuse', verdict.code)
    assert isinstance(verdict, Limit)
    return ('limit', verdict.key)


def rows():
    """(name, call, what the check says)."""
    git = Where(f'{WORK}/.git/hooks/pre-commit', GRANTS['ask'], GIT)
    own = outside('/home/u/.local/share/tureen/tureen.db', TUREEN)
    yield from [
        # Each trust level, a read and a write, inside; `approval.write` says the opposite of each and is not read.
        *((f'{trust}: a read inside runs', path_call(READ, inside(trust)), ('allow', BY_SETTING)) for trust in GRANTS),
        *((f'{trust}: a read inside under approval.read always asks', path_call(READ, inside(trust), values=settings()),
           ('ask', READ, PATH_OPTIONS)) for trust in GRANTS),
        *((f'read_only: a write is refused under {asking}', path_call(WRITE, inside('read_only'),
                                                                      values=settings(write=asking)),
           ('refuse', READ_ONLY)) for asking in ASKING),
        *((f'ask: a write asks under {asking}', path_call(WRITE, inside('ask'), values=settings(write=asking)),
           ('ask', WRITE, PATH_OPTIONS)) for asking in ASKING),
        *((f'trusted: a write runs under {asking}', path_call(WRITE, inside('trusted'), values=settings(write=asking)),
           ('allow', BY_TRUST)) for asking in ASKING),
        # Outside: every time, a read and a write alike, whatever the setting, a rule or an earlier answer says.
        *((f'outside: a {risk} asks every time', path_call(risk, outside(), values=settings(read=NEVER, write=NEVER)),
           ('ask', risk, EVERY)) for risk in (READ, WRITE)),
        ('outside: an allow rule does not let it through', path_call(WRITE, outside(), rules=(
            {'id': 1, 'kind': 'tool', 'effect': 'allow', 'profile': ''},)), ('ask', WRITE, EVERY)),
        ('outside: an answer for this run does not cover it', path_call(WRITE, outside(), answers=(
            answer(ALLOW_RUN, where=outside()),)), ('ask', WRITE, EVERY)),
        ('outside: yes does not cover it', path_call(WRITE, outside(), profile='cli', yes=frozenset({WRITE})),
         ('ask', WRITE, EVERY)),
        ('outside: nobody to ask refuses', path_call(READ, outside(), can_ask=False), ('refuse', NOBODY)),
        ('outside: a deny rule refuses', path_call(READ, outside(), rules=(
            {'id': 2, 'kind': 'tool', 'effect': 'deny', 'profile': ''},)), ('refuse', DENY)),
        # Marked asked every time (a file that may hold secrets; a folder of skills, WP-301): under every setting, in a
        # trusted folder, with a rule, an earlier yes and `--yes` alike; a typed one runs, and the refusals stand.
        *((f'every time: a write in a {trust} folder under {asking}', path_call(
            WRITE, inside(trust), values=settings(write=asking), every=True), ('ask', WRITE, EVERY))
          for trust in ('ask', 'trusted') for asking in ASKING),
        ('every time: a rule does not let it through', path_call(WRITE, inside('trusted'), every=True, rules=(
            {'id': 5, 'kind': 'tool', 'effect': 'allow', 'profile': ''},)), ('ask', WRITE, EVERY)),
        ('every time: an answer for this run does not cover it', path_call(WRITE, inside('ask'), every=True, answers=(
            answer(ALLOW_RUN),)), ('ask', WRITE, EVERY)),
        ('every time: yes does not cover it', path_call(WRITE, inside('trusted'), every=True, profile='cli',
                                                         yes=frozenset({WRITE})), ('ask', WRITE, EVERY)),
        ('every time: nobody to ask refuses', path_call(WRITE, inside('trusted'), every=True, can_ask=False),
         ('refuse', NOBODY)),
        ('every time: a typed one runs', path_call(WRITE, inside('ask'), every=True, can_ask=False, **TYPED),
         ('allow', BY_TYPED)),
        ('every time: a read_only folder still refuses', path_call(WRITE, inside('read_only'), every=True),
         ('refuse', READ_ONLY)),
        # Protected: a write is refused, inside a folder or in Tureen's own; a read of .git runs, of Tureen's asks.
        ('a write to .git is refused', path_call(WRITE, git, values=settings(write=NEVER)), ('refuse', PROTECTED)),
        ('a typed write to .git is refused', path_call(WRITE, git, **TYPED), ('refuse', PROTECTED)),
        ('a read of .git inside runs', path_call(READ, git), ('allow', BY_SETTING)),
        ('a write to Tureen\'s own is refused', path_call(WRITE, own), ('refuse', PROTECTED)),
        ('a typed write to Tureen\'s own is refused', path_call(WRITE, own, **TYPED), ('refuse', PROTECTED)),
        ('a read of Tureen\'s own asks every time', path_call(READ, own), ('ask', READ, EVERY)),
        # A typed call: unasked inside and outside, of either class; the refusals stand.
        *((f'typed: a {risk} outside runs', path_call(risk, outside(), can_ask=False, **TYPED), ('allow', BY_TYPED))
          for risk in (READ, WRITE)),
        ('typed: a write in an ask folder runs', path_call(WRITE, inside('ask'), can_ask=False, **TYPED),
         ('allow', BY_TYPED)),
        ('typed: a write in a read_only folder is refused', path_call(WRITE, inside('read_only'), **TYPED),
         ('refuse', READ_ONLY)),
        # `--yes write` covers a write in an ask folder, as `approval.write` would; the terminal's options otherwise.
        ('yes write: a write in an ask folder', path_call(WRITE, inside('ask'), profile='cli', yes=frozenset({WRITE})),
         ('allow', BY_YES)),
        ('a command\'s run is offered the terminal\'s options', path_call(WRITE, inside('ask'), profile='cli'),
         ('ask', WRITE, TERMINAL_OPTIONS)),
        # A `tool` rule's allow is not read for a call that names a path (its folder decides); its deny is.
        ('ask: a tool allow rule does not let a write through', path_call(WRITE, inside('ask'), rules=(
            {'id': 3, 'kind': 'tool', 'effect': 'allow', 'profile': ''},)), ('ask', WRITE, PATH_OPTIONS)),
        ('a tool allow rule does not let a read asked by approval.read through', path_call(
            READ, inside('trusted'), values=settings(), rules=({'id': 3, 'kind': 'tool', 'effect': 'allow',
                                                                'profile': ''},)), ('ask', READ, PATH_OPTIONS)),
        ('trusted: a tool deny rule refuses', path_call(WRITE, inside('trusted'), rules=(
            {'id': 4, 'kind': 'tool', 'effect': 'deny', 'profile': ''},)), ('refuse', DENY)),
        # A chat refuses a write wherever; nobody to ask refuses one that would ask.
        ('a chat refuses a write in a trusted folder', path_call(WRITE, inside('trusted'), kind='chat'),
         ('refuse', CHAT)),
        ('nobody to ask: an ask folder\'s write is refused', path_call(WRITE, inside('ask'), can_ask=False),
         ('refuse', NOBODY)),
        # What an earlier yes covers: the folder's writes by the same source, once per run, and nothing else.
        *((f'ask: after {option}, the folder\'s next write runs', path_call(
            WRITE, inside('ask', f'{WORK}/other.txt'), answers=(answer(option),)), ('allow', BY_ANSWER))
          for option in (ALLOW_ONCE, ALLOW_RUN)),
        ('ask: a yes by another tool of the source covers it', path_call(
            WRITE, inside('ask'), answers=(answer(tool='edit'),)), ('allow', BY_ANSWER)),
        ('ask: a yes to another folder does not', path_call(
            WRITE, Where(f'{WORK}/x', Grant(WORK, 'ask', 1)),
            answers=(answer(where=Where('/w/two/x', Grant('/w/two', 'ask', 4))),)), ('ask', WRITE, PATH_OPTIONS)),
        ('ask: a yes by another source does not', path_call(WRITE, inside('ask'), answers=(answer(source='kit'),)),
         ('ask', WRITE, PATH_OPTIONS)),
        ('ask: a yes to a write that named no path does not', path_call(WRITE, inside('ask'), answers=(
            Answer(ALLOW_ONCE, 'kit_write', WRITE, source='os'),)), ('ask', WRITE, PATH_OPTIONS)),
        ('ask: a yes to a write outside does not', path_call(WRITE, inside('ask'), answers=(
            answer(where=outside()),)), ('ask', WRITE, PATH_OPTIONS)),
        ('ask: a yes to a read in the folder does not', path_call(WRITE, inside('ask'), answers=(
            answer(risk_class=READ),)), ('ask', WRITE, PATH_OPTIONS)),
        ('ask: a no covers nothing', path_call(WRITE, inside('ask'), answers=(answer(REJECT_ONCE),)),
         ('ask', WRITE, PATH_OPTIONS)),
        ('once_per_run: a yes to a folder\'s write does not cover a write that names no path', Call(
            Note(), WRITE, {}, 'agent', 'tab', settings(write=ONCE_PER_RUN), can_ask=True, source='os',
            answers=(answer(),)), ('ask', WRITE, (ALLOW_ONCE, ALLOW_RUN, ALLOW_ALWAYS, REJECT_ONCE, REJECT_ALWAYS))),
    ]


class PathCheckTests(unittest.TestCase):
    def test_each_call_gets_its_verdict(self):
        names = set()
        for name, given, expected in rows():
            with self.subTest(name):
                self.assertNotIn(name, names)
                names.add(name)
                self.assertEqual(seen(check(given)), expected)

    def test_a_yes_to_a_folder_s_write_does_not_cover_an_outside_tool_s_write(self):
        # An outside server's tool is asked by its trust level; no yes to an OS tool's write is read for it.
        for trust, expected in (('ask', ('ask', WRITE)), ('ask_writes', ('ask', WRITE)), ('never_ask', ('allow',
                                                                                                        BY_TRUST))):
            with self.subTest(trust=trust):
                tool = made(Trusting(trust), 'change')
                verdict = check(Call(tool, tool.risk({}, ToolContext()), {}, 'agent', 'tab',
                                     settings(write=ONCE_PER_RUN), can_ask=True, trust=tool.trust(),
                                     source='mcp:srv-1', answers=(answer(), answer(ALLOW_RUN))))
                self.assertEqual(seen(verdict)[:2], expected)

    def test_the_question_carries_where_the_call_works(self):
        asked = check(path_call(WRITE, inside('ask')))
        self.assertEqual((asked.risk.where, asked.prefix), (inside('ask'), None))
        refused = check(path_call(WRITE, Where(f'{WORK}/.git/config', GRANTS['ask'], GIT)))
        self.assertIn('.git', refused.reason)
        self.assertIn('read-only', check(path_call(WRITE, inside('read_only'))).reason)

    def test_a_risk_names_where_its_path_lies(self):
        where = inside('ask')
        self.assertEqual(Risk(WRITE, where=where).where, where)
        with self.assertRaises(ValueError):
            Risk(WRITE, where='/w/work/a')
        folders = Folders(WORK, (GRANTS['ask'],))
        self.assertEqual(Note().risk({'path': 'a.txt'}, ToolContext(folders=folders)),
                         Risk(WRITE, where=Where(f'{WORK}/a.txt', GRANTS['ask'])))
        self.assertEqual(Look().risk({'key': 'k'}, ToolContext(folders=folders)), READ)


# Through the executor.

class PathRunTests(ExecutorCase):
    """A scripted agent run whose working folder is a folder the test made, granted at each trust level."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='tureen-paths-')
        self.addCleanup(temp.cleanup)
        self.root = os.path.realpath(temp.name)
        self.home, self.work, self.two, self.locked, self.open_ = (
            self.place(name) for name in ('home', 'work', 'two', 'locked', 'open'))
        self.scribble = Scribble()
        super().setUp()
        self.db.folders.environ = {'HOME': self.home}
        self.db.folders.add(self.work, trust='ask')
        self.db.folders.add(self.two, trust='ask')
        self.db.folders.add(self.locked, trust='read_only')
        self.db.folders.add(self.open_, trust='trusted')

    def place(self, name):
        path = os.path.join(self.root, name)
        os.makedirs(path)
        return path

    def open(self):
        runtime = super().open()
        runtime.context.tools.register('kit-other', [self.scribble])
        return runtime

    def record(self):
        return {'kind': 'agent', 'folder': self.work, 'allowedFolders': [self.two, self.locked, self.open_]}

    def tools(self):
        return self.runtime.context.tools.tool_set([*self.kit, self.scribble.name])

    def calling(self, calls, parent=None):
        def action(context):
            made_ = self.executor.run_calls(context, self.tools(), calls, parent)
            self.rounds.append(made_)
            self.settled.append(made_.settled)
            return made_.ask
        return action

    def resuming(self):
        def action(context):
            made_ = self.executor.resume(context, self.tools())
            self.resumed.append(made_)
            if made_ is not None:
                self.rounds.append(made_)
            return made_.ask if made_ is not None else None
        return action

    def write(self, path, tool='kit_write'):
        return call(tool, {'key': 'k', 'lines': ['x'], 'path': path})

    def test_a_folder_at_ask_is_asked_once_and_its_yes_covers_that_folder_by_that_source_alone(self):
        task_id = self.run_script([[self.calling([self.write('a.txt')])],
                                   [self.resuming(), self.calling([self.write('b.txt'),
                                                                   self.write(os.path.join(self.two, 'c.txt')),
                                                                   self.write('d.txt', 'kit_scribble')])],
                                   [self.resuming()]], self.record(), state=rec.AUTH_REQUIRED)
        item, = self.asked(task_id)
        facts = ours(item)
        self.assertEqual({key: facts.get(key) for key in ('path', 'folder', 'trust', 'outside', 'protected', 'source')},
                         {'path': os.path.join(self.work, 'a.txt'), 'folder': self.work, 'trust': 'ask',
                          'outside': False, 'protected': None, 'source': 'kit'})
        self.assertEqual([option['optionId'] for option in facts['options']], list(PATH_OPTIONS))
        self.assertIn(os.path.join(self.work, 'a.txt'), item['message'])
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.AUTH_REQUIRED)
        # b.txt is in the folder answered: it runs. The other folder's write and the other source's are asked.
        later = self.asked(task_id)
        self.assertEqual([(ours(one)['tool'], ours(one)['folder']) for one in later],
                         [('kit_write', self.two), ('kit_scribble', self.work)])
        self.assertEqual([one['path'] for one in self.kit['kit_write'].calls], ['a.txt', 'b.txt'])
        self.respond(task_id, 'reject_once', 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([(found['ending'], found.get('allowedBy') or found.get('code'))
                          for _id, _content, found in self.results(task_id)],
                         [('ok', 'answer'), ('ok', 'answer'), ('refused', 'rejected'), ('refused', 'rejected')])
        self.assertEqual(self.scribble.calls, [])

    def test_read_only_and_git_are_refused_trusted_runs_and_outside_asks_every_time(self):
        os.makedirs(os.path.join(self.work, '.git'))
        elsewhere = self.place('elsewhere')
        task_id = self.run_script([[self.calling([
            self.write(os.path.join(self.locked, 'a')), self.write('.git/config'),
            self.write(os.path.join(self.open_, 'b')), call('kit_read', {'key': 'k', 'path': '.git/HEAD'}),
            self.write(os.path.join(elsewhere, 'c')), call('kit_read', {'key': 'k', 'path': '../elsewhere/d'})])],
            [self.resuming(), self.calling([self.write(os.path.join(elsewhere, 'c'))])], [self.resuming()]],
            self.record(), state=rec.AUTH_REQUIRED)
        first = self.settled[0]
        self.assertEqual([(one.ending, one.code or one.metadata.get('allowedBy')) for one in first],
                         [('refused', 'read_only'), ('refused', 'protected'), ('ok', 'trust'), ('ok', 'setting')])
        asked = self.asked(task_id)
        self.assertEqual([(ours(one)['outside'], [o['optionId'] for o in ours(one)['options']]) for one in asked],
                         [(True, list(EVERY)), (True, list(EVERY))])
        self.assertIn('outside the folders', asked[0]['message'])
        self.respond(task_id, 'allow_once', 'allow_once')
        # The same write outside again, in the next reply: asked again, whatever was answered.
        self.reach(task_id, rec.AUTH_REQUIRED)
        again, = self.asked(task_id)
        self.assertEqual(ours(again)['path'], os.path.join(elsewhere, 'c'))
        self.respond(task_id, 'reject_once')
        self.reach(task_id, rec.COMPLETED)

    def test_a_typed_write_outside_runs_and_one_to_git_is_refused(self):
        for arguments, expected in (({'key': 'k', 'lines': ['x'], 'path': os.path.join(self.root, 'x')},
                                     ('ok', None)),
                                    ({'key': 'k', 'lines': ['x'], 'path': os.path.join(self.work, '.git', 'x')},
                                     ('refused', 'protected'))):
            with self.subTest(path=arguments['path']):
                record = {'kind': 'tool', 'name': 'kit_write', 'arguments': arguments}
                (settled,), _stored, _items = self.one([call('kit_write', arguments)], record, 'cli')
                self.assertEqual((settled.ending, settled.code), expected)


if __name__ == '__main__':
    unittest.main()
