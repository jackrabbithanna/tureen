"""Answering what a waiting run asks, from a view of its session: the Agents tab, the Activity window's page of a
command's session, and a chat's tab. Each draws the executor's questions in a `Timeline` (the Agents tab and the
Activity window as the large card, `approval_card.ApprovalRow`; a chat on its calls' cards), and answers through one
`Answering`. A chat also answers questions of its own through it (a failed search, an outside server's start, its
tool round), with `answer`.

Only the session's newest run is answered, while it waits. The generation it had when the view read it waiting is
read each time it starts to wait, and every answer is sent with it (`ifGenerationMatch`), so an answer to a run that
has moved on since is refused and said. The card may be answered at once, before that read has come back: an answer
given meanwhile is held, and sent with the generation once it is read, or dropped and said when the run no longer
waits. A pause is carried on at once; an approval, a limit or a role's model is kept until every question of the
run's last stretch has its answer, then all are sent as one resume; so is an outside server's question
(`server_question`), its form as filled in, the plan's question and the agent's (`ask_question`, WP-290). One answer is in flight at a time. A role's
question has its picker (`role_picker.Pickers`), kept while it waits. The plan's question names a version of the plan
document, whose text is read here once by its number (`document`, WP-331) and drawn on its card.

Who may answer is the engine's (WP-108): a window may answer any run, so the view only says when its buttons may be
pressed (`may_answer`), and what the engine refuses is said in words. Where the host of one of the run's models is not what it was as
the message was sent, the engine refuses the answer until the person says yes (`ProjectModelsError`): `ask` asks them (`project_defaults.AsksModels.ask_answer`) and sends
it again; said no to, the run waits as it did and its card is as it was. A run whose outside client asks its own user
(WP-137, `asks_client`) is the client's alone to answer: its card offers no answer, and says so. A question of an agent
an outside client started (WP-360) says above it whose run asks (`started_words`)."""
from gettext import gettext as _
import uuid
from types import SimpleNamespace
from typing import Any, Callable, Optional

from ..agent.request import pause_answer_params
from ..engine import events as ev
from ..engine import reader as rd
from ..engine import records as rec
from ..engine.errors import ProjectModelsError, ProjectTaskChangedError, TaskGenerationMismatchError
from ..engine.names import PLAN_VERSION
from ..asked_together import entries as group_entries, key as group_key, option_words
from ..run_words import boxes_of, is_compact, walk
from .approval_card import answer_payload, chosen, executors, role_chosen, role_question
from .role_picker import Pickers, session_picker
from .ask_question import ask_question, is_answer as agent_answer
from .plan_question import asked as plan_asked, is_answer as plan_answer, plan_question
from .server_question import is_answer, server_chosen, server_question
from .task_question import TaskQuestion
from .timeline import plain


def newest(timeline):
    """The reader of the newest run of the session a timeline shows, or None. A compact between an agent's runs is no
    run of the agent's, and is passed over: it asks nothing, and says nothing of how the last run went."""
    session = timeline.session
    return next((reader for reader in reversed(session.ordered()) if not is_compact(reader.root.fields)), None) \
        if session is not None else None


def compacting(timeline):
    """The reader of the compact between runs under way in the session a timeline shows, its newest run, or None."""
    session = timeline.session
    last = next(reversed(session.ordered()), None) if session is not None else None
    return last if last is not None and is_compact(last.root.fields) and not last.root.fields.get('truncated') \
        and last.root.fields.get('state') in (rd.NEW, rd.WORKING) else None


def open_questions(reader):
    """The questions a waiting run asks now, in order: those of its last stretch still open, which one answer must
    cover."""
    stretch = reader.root.children[-1] if reader.root.children else None
    return [item for item in (stretch.children if stretch is not None else ())
            if item.kind == rd.INTERRUPT and item.fields.get('state') == rd.OPEN and not item.fields.get('ended')]


def group_of(reader, fields: dict) -> list:
    """The questions of a run answered together with the one of `fields`, itself among them, in order (`asked_together`,
    WP-461); none where it is asked alone. Answered or not: a group is the same once it no longer waits."""
    def key(item):
        return group_key(item.fields.get('reason'), item.fields.get('metadata'), item.fields.get('options'))
    own = group_key(fields.get('reason'), fields.get('metadata'), fields.get('options'))
    if own is None:
        return []
    for stretch in reversed(reader.root.children):
        asked = [item for item in stretch.children if item.kind == rd.INTERRUPT]
        if any(item.fields.get('interruptId') == fields.get('interruptId') for item in asked):
            found = [item for item in asked if key(item) == own]
            return found if len(found) > 1 else []
    return []


def follows(reader, fields: dict) -> bool:
    """Whether a question is drawn on the card of the first of its group, and has none of its own."""
    found = group_of(reader, fields)
    return bool(found) and found[0].fields.get('interruptId') != fields.get('interruptId')


def paused(reader):
    """The pause a waiting run's last stretch asks to be carried on from, or None."""
    return next((item for item in open_questions(reader) if item.fields.get('reason') == ev.PAUSED), None)


def asks_client(reader) -> bool:
    """Whether a run's outside client asks its own user what the run asks (WP-137): only that client answers it."""
    return rec.asks_client(reader.root.fields.get('request'))


def started_words(reader) -> Optional[str]:
    """Said above a question of an agent an outside client started: whose run asks; None for any other run. Both names
    are as the run's record keeps them, the client's its own claim."""
    found = rec.started_for(reader.root.fields.get('request'))
    if found is None:
        return None
    client, agent = (' '.join(plain(name).split()) for name in found)
    # Translators: above the question an agent asks; {client} is the MCP client that started it.
    return _('{client} started {agent}, which asks:').format(client=client, agent=agent)


def waits(reader) -> bool:
    """Whether a run waits for an answer (or a pause to be carried on), as its log reads now."""
    fields = reader.root.fields
    return not fields.get('truncated') and fields.get('state') in (rd.WAITING, rd.PENDING)


class Answering:
    """See the module. Made by a view for its `timeline`, with the window's `engine` and `directory`; `call(work,
    then)` makes a call on a worker and hands back what it gave and raised; `session()` is the session's id and
    `profile` the one its runs resolve a role's models for. `closing()` says the view is closing, which sends no
    answer and stops a run an answer in flight set working; `blocked()` that no button may be pressed now; `gone()`
    that the view is disposed; `said(words)` gives the view an answer's failure ('' when there is none) and
    `refresh()` has it draw its cards and controls again; `cancel(task_id)` stops a run; `ask(params, error, done, over)` asks before a
    model is used whose host is another now, over the window `over` or, with None, the view's."""

    def __init__(self, engine, directory, timeline, call: Callable, *, session: Callable, profile: str,
                 closing: Callable, blocked: Callable, gone: Callable, said: Callable, refresh: Callable,
                 cancel: Callable, ask: Callable) -> None:
        self.engine, self.directory, self.timeline, self.call = engine, directory, timeline, call
        self.session, self.profile = session, profile
        self.closing, self.blocked, self.gone = closing, blocked, gone
        self.refresh, self.cancel, self.ask = refresh, cancel, ask
        self._said = said
        # Whether a call is run although a task of the project's plan was changed since it was asked for (WP-465).
        self.tasks = TaskQuestion()
        # The window the answer being given is given in, where that is not the view's own (the plan's), which sets it: a question is asked over it.
        self.over: Any = None
        # The words of the last answer's failure, for the plan's window (WP-332), which answers here too.
        self.failure = ''
        # The generation each waiting run had when the view read it waiting: what an answer is sent with.
        self.generations: dict = {}
        # The waiting runs whose generation is being read.
        self.reading: set = set()
        # The options chosen for a waiting run's questions, until every question of its stretch has one.
        self.choices: dict = {}
        # Of the questions answered together (`group_of`): the calls refused by themselves, a set of interrupt ids for each
        # run; and the answer pressed for a group and not yet sent, by its first question's id, for each run.
        self.refused: dict = {}
        self.together: dict = {}
        self.answering = False
        # An answer given before the run's generation was read: (task id, the params' maker, the stale words,
        # the ids of the questions it answers, what is done once it is taken, what where the person said no to its model, the window it was given in).
        self.held: Optional[tuple] = None
        # The versions of the plan document the plan's questions name, by (session, version): the text, or None for one
        # that is not there; one being read, or that could not be, is in `documents_reading` or `documents_failed`.
        self.documents: dict = {}
        self.documents_reading: set = set()
        self.documents_failed: set = set()
        # A role question's picker, kept while its question waits.
        self.pickers = Pickers(self._picker)
        timeline.pickers = self.pickers.get

    def said(self, words):
        """An answer's failure, or '' for none: kept, and said by the view."""
        self.failure = words
        self._said(words)

    def _picker(self, kind, role):
        return session_picker(self.directory, self.engine, self.call, kind, role, self.session(), self.profile)

    def newest(self):
        return newest(self.timeline)

    def may_answer(self, task_id) -> bool:
        """Whether a waiting run's questions may be answered from here now: it is the session's newest and waiting,
        and no answer is in flight. Its generation need not have been read yet (`answer` holds what is given)."""
        reader = self.newest()
        return (reader is not None and reader.task_id == task_id and waits(reader) and not asks_client(reader)
                and not self.answering and not self.blocked())

    def read_generation(self, task_id):
        """The generation a waiting run has as the view draws it, read each time it starts to wait; one that could
        not be read is read again on the run's next change, or as a button is pressed."""
        self.generations.pop(task_id, None)
        self.reading.add(task_id)

        def found(task, error):
            self.reading.discard(task_id)
            reader = self.newest()
            read = (error is None and not self.gone() and reader is not None and reader.task_id == task_id
                    and waits(reader))
            if read:
                self.generations[task_id] = int(task['generation'])
            held = self.held if self.held is not None and self.held[0] == task_id else None
            if held is not None:
                self.held = None
                if read and not self.closing() and self._asked_now() == held[3]:
                    self._send(task_id, held[1], held[2], self.generations[task_id], *held[4:])
                    return
                self.answering = False  # it moved on, or could not be read: nothing is sent
                if not self.gone() and not self.closing():
                    self.said(str(error) if error is not None else held[2])
            if not self.gone():
                self.refresh()
        self.call(lambda: self.engine.get_task({'id': task_id, 'historyLength': 0}), found)

    def unread_generation(self, reader) -> bool:
        """Whether a waiting run's generation is to be read: not known, and not being read."""
        return (reader is not None and waits(reader) and reader.task_id not in self.generations
                and reader.task_id not in self.reading and not self.answering and not self.blocked())

    def moved(self, reader, changed: bool):
        """The session's runs changed; `changed` when the newest run's state is not the one the view last drew.
        Each question no longer waiting loses its picker; a run that has come to wait has its generation read, and
        one that no longer waits its choices dropped."""
        session = self.timeline.session
        self.pickers.keep({item.fields.get('interruptId') for run in (session.runs.values() if session else ())
                           for item in walk(run.root) if item.kind == rd.INTERRUPT
                           and item.fields.get('state') == rd.OPEN and not item.fields.get('ended')})
        if changed:
            self.documents_failed.clear()  # read again
        if reader is not None and changed:
            if waits(reader) and not self.answering:
                self.read_generation(reader.task_id)
            if not waits(reader):
                for kept in (self.choices, self.refused, self.together):
                    kept.pop(reader.task_id, None)
        if self.unread_generation(reader):
            self.read_generation(reader.task_id)  # one that could not be read, or was spent by an answer

    def answered(self, task_id, interrupt_id, payload):
        """A question row's button: a pause carried on at once; an approval, a limit or a role's model kept until
        every question of the stretch has its answer, then all sent as one. Of a group (`group_of`), `{'refuse': bool}`
        refuses one call by itself, or no longer, which answers nothing yet and takes back what was chosen for the group;
        `{'optionId', 'together': True}` answers all of them in one step, those refused as refused."""
        session = self.timeline.session
        reader = session.runs.get(task_id) if session is not None else None
        if reader is None or not self.may_answer(task_id):
            if reader is not None and reader is self.newest() and self.unread_generation(reader):
                self.read_generation(task_id)  # it could not be read: read again, and pressed again once it is
            self.timeline.relabel()
            return
        asked = open_questions(reader)
        item = next((each for each in asked if each.fields.get('interruptId') == interrupt_id), None)
        if item is None:
            self.timeline.relabel()
            return
        if item.fields.get('reason') == ev.PAUSED:
            self.answer(task_id, lambda generation: pause_answer_params(task_id, interrupt_id, generation),
                        stale=_('This run has already been continued.'))
            return
        members = [each.fields['interruptId'] for each in group_of(reader, item.fields)]
        if isinstance(payload, dict) and 'refuse' in payload:
            if members:
                refused = self.refused.setdefault(task_id, set())
                (refused.add if payload['refuse'] else refused.discard)(interrupt_id)
                self._take_back(task_id, members)
            self.timeline.relabel()
            return
        if isinstance(payload, dict) and payload.get('together') and members:
            option = payload.get('optionId')
            refused = self.refused.get(task_id, set()) & set(members)
            if not isinstance(option, str) or (len(refused) == len(members) and not option.startswith('reject')):
                self.timeline.relabel()
                return
            self.together.setdefault(task_id, {})[members[0]] = option
            self._choose(task_id, asked, group_entries(members, refused, option))
            return
        if server_question(item.fields):
            # A server's question: the action, and the form as filled in.
            if not is_answer(payload):
                return
            option = dict(payload)
        elif plan_question(item.fields):
            # The plan's question (WP-285): the option, with the words sent back where there are any.
            if not plan_answer(payload):
                return
            option = dict(payload)
        elif ask_question(item.fields):
            # The agent's questions (WP-290): an option's label or the person's words for each.
            if not agent_answer(payload):
                return
            option = dict(payload)
        elif role_question(item.fields):
            # A role's model: the payload as the card made it, the host and model chosen and how long.
            if not (isinstance(payload, dict) and payload.get('hostId') and payload.get('model')):
                return
            option = dict(payload)
        else:
            option = payload.get('optionId') if isinstance(payload, dict) else None
            if not isinstance(option, str):
                return
            if boxes_of(item.fields.get('metadata')):
                option = {'optionId': option, 'ticked': list(payload.get('ticked') or [])}
        if members:
            self._take_back(task_id, members)  # one of a group answered by itself: the others wait for theirs
        self._choose(task_id, asked, {interrupt_id: option})

    def _take_back(self, task_id, members):
        """What was chosen for the questions `members` of a group is chosen no longer, all of it together."""
        for interrupt_id in members:
            self.choices.get(task_id, {}).pop(interrupt_id, None)
        self.together.get(task_id, {}).pop(members[0], None)

    def _choose(self, task_id, asked, chosen_now):
        """Keep the choices of `chosen_now` (by question), made in one step, and send every answer once each of the questions
        `asked` has one; not taken, those of this step are chosen no longer, all of them together."""
        choices = self.choices.setdefault(task_id, {})
        choices.update(chosen_now)
        if any(each.fields.get('interruptId') not in choices for each in asked):
            self.timeline.relabel()
            return
        entries = [ev.resume_entry(each.fields['interruptId'], payload=answer_payload(choices[each.fields['interruptId']]))
                   for each in asked]
        self.choices.pop(task_id, None)
        others = {key: choice for key, choice in choices.items() if key not in chosen_now}
        together = {key: option for key, option in self.together.pop(task_id, {}).items() if key not in chosen_now}

        def undone():
            if others:
                self.choices.setdefault(task_id, others)  # the card pressed last is as it was, and the others keep their answers
                self.together.setdefault(task_id, together)
        self.answer(task_id, lambda generation: rec.send_params(
            rec.resume_message(str(uuid.uuid4()), task_id, entries), if_generation_match=int(generation)),
            stale=_('This question has already been answered.'), undone=undone)
        self.timeline.relabel()

    def answer(self, task_id, make, stale='', done=None, undone=None):
        """Answer a waiting run with `make(generation)`'s params, sent with the generation it had when the view
        drew it, so an answer to a run that has moved on since is refused (`stale` says so). Given before the
        generation was read, it is held until it is (`read_generation`). `done()` once it was taken; `undone()` where
        the person said no to a model whose host changed, or closed the question about a task that did, and it was not."""
        if self.answering or self.closing():
            return
        self.answering, self.failure = True, ''
        generation = self.generations.get(task_id)
        if generation is None:
            self.held = (task_id, make, stale, self._asked_now(), done, undone, self.over)
            if task_id not in self.reading:
                self.read_generation(task_id)
            self.refresh()
            return
        self.refresh()
        self._send(task_id, make, stale, generation, done, undone, self.over)

    def _asked_now(self) -> frozenset:
        """The ids of the questions the newest run asks now: what a held answer answers."""
        reader = self.newest()
        return frozenset(item.fields.get('interruptId') for item in (open_questions(reader) if reader else ()))

    def _send(self, task_id, make, stale, generation, done=None, undone=None, over=None):
        made = []  # the params as sent, for the same answer sent again with a yes

        def send():
            made.append(make(generation))
            return self.engine.send(made[-1])

        def told(run):
            if run is None or self.gone() or self.closing():
                answered(None, None)
                return
            made.append(rec.with_tasks_agreed(made[-1], changed[-1], run))
            self.call(lambda: self.engine.send(made[-1]), answered)

        changed = []

        def answered(task, error, params=None):
            if params is not None:
                made.append(params)  # as the hosts' question sent it, with its yes
            if isinstance(error, ProjectTaskChangedError) and not self.gone() and not self.closing():
                changed.append(error.data['tasks'])
                self.tasks.ask(changed[-1], self.timeline, told, over)
                return
            if isinstance(error, ProjectModelsError) and not self.gone() and not self.closing():
                self.ask(made[-1], error, answered, over)  # nothing of it is taken: no card answers until they have said
                return
            self.answering = False
            if error is None and task is None:  # the person said no: the run waits as it did
                if not self.gone():
                    if undone is not None:
                        undone()
                    self.said('')
                    if self.unread_generation(self.newest()):
                        self.read_generation(task_id)
                    self.refresh()
                return
            if error is None:
                if self.generations.get(task_id) == generation:
                    self.generations.pop(task_id, None)  # spent; one read since is the run's new wait's
                if self.closing():
                    # Closed while it was answered: the run it set working is stopped, as a closed tab's is.
                    self.cancel(task_id)
            if self.gone():
                return
            if error is None and done is not None:
                done()
            if isinstance(error, TaskGenerationMismatchError):
                older = isinstance(error.data, dict) and error.data.get('reason') == PLAN_VERSION
                self.said(str(error) if older else stale or str(error))
                self.read_generation(task_id)
            else:
                self.said(str(error) if error is not None else '')
                if self.unread_generation(self.newest()):
                    self.read_generation(task_id)  # waiting again at once: its new question is answered as well
            self.refresh()
        self.call(send, answered)

    def carry_on(self):
        """Continue the newest run, paused: its pause answered `resolved`, so it goes on from its log."""
        reader = self.newest()
        asked = paused(reader) if reader is not None else None
        if asked is not None:
            self.answered(reader.task_id, asked.fields['interruptId'], None)

    # What a question's card is told.

    def chosen(self, row) -> dict:
        """What a question's card says of the answer chosen and not yet sent: an option, or a role's model."""
        choices = self.choices.get(row.task_id) or {}
        choice = choices.get(row.fields.get('interruptId'))
        if isinstance(choice, dict) and server_question(row.fields):
            return server_chosen(choice)
        if isinstance(choice, dict) and (plan_question(row.fields) or boxes_of(row.fields.get('metadata'))):
            interrupt_id = row.fields.get('interruptId')
            return chosen({interrupt_id: choice.get('optionId')}, interrupt_id, row.fields.get('options'))
        if isinstance(choice, dict) and ask_question(row.fields):
            return {'choice': choice, 'chosen': _('Answered here. Sent once every question here is answered.')}
        if isinstance(choice, dict):
            return role_chosen(choice, {host['id']: host.get('name') for host in self.directory.hosts})
        return chosen(choices, row.fields.get('interruptId'), row.fields.get('options'))

    def group(self, row, reader) -> dict:
        """What a question of a group is told of it (`group_of`), {} for one asked alone: `group`, a dict for each of its
        questions in order (`interruptId`, its `fields`, whether it is `refused` by itself); and in place of a question's own
        `choice` and `chosen`, the group's."""
        found = group_of(reader, row.fields)
        if not found:
            return {}
        refused = self.refused.get(row.task_id, set())
        members = [{'interruptId': item.fields['interruptId'], 'fields': item.fields,
                    'refused': item.fields['interruptId'] in refused} for item in found]
        option = self.together.get(row.task_id, {}).get(members[0]['interruptId'])
        said = {'group': members, 'choice': option, 'chosen': None}
        if option is not None:
            left = sum(not each['refused'] for each in members)
            names = [{**each, 'name': option_words(each.get('optionId') or '', each.get('name') or '', left)}
                     for each in row.fields.get('options') or () if isinstance(each, dict)]
            said.update(chosen({'': option}, '', names))
        return said

    def _host_name(self, host_id):
        return (self.directory.host(host_id) or {}).get('name')

    def asked(self, row, reader) -> dict:
        """What the approval card shows of the call a question asks about: its tool's title, its host's name, and
        the call as the model wrote it (`{name, arguments}`)."""
        ours = row.fields.get('metadata') or {}
        name = ours.get('tool') if isinstance(ours.get('tool'), str) else None
        tool = self.directory.tool(name) if name else None
        host = ours.get('hostId') if isinstance(ours.get('hostId'), str) else None
        call_id = row.fields.get('toolCallId')
        item = reader.item(f'{row.task_id}/{rd.TOOL_CALL}:{call_id}') if call_id else None
        call = None if item is None else {'name': item.fields.get('name'),
                                           'arguments': item.fields.get('arguments')}
        hosts = {each['id']: each.get('name') or each['id'] for each in self.directory.hosts}
        return {'title': tool['title'] if tool else name, 'host': self._host_name(host) if host else None,
                'call': call, 'hosts': hosts}

    def document(self, fields) -> dict:
        """What the plan's question's card is told of the version it names: `document`, its text, None where it is not
        there or could not be read; and `reading`, while it is being read, once for each version."""
        version, session = plan_asked(fields).get('version'), self.session()
        if type(version) is not int or session is None:
            return {}
        key = (session, version)
        if key not in self.documents and key not in self.documents_failed and key not in self.documents_reading:
            self.documents_reading.add(key)
            engine = self.engine

            def read(result, error):
                self.documents_reading.discard(key)
                if error is not None:
                    self.documents_failed.add(key)
                else:
                    self.documents[key] = (result.get('document') or {}).get('text')
                if not self.gone():
                    self.refresh()
            self.call(lambda: engine.session_plan_document({'contextId': session, 'version': version}), read)
        return {'document': self.documents.get(key), 'reading': key in self.documents_reading}

    def labels(self, row, reader, note=None) -> dict:
        """What a question's row is told (`ApprovalRow`): whether it may be answered now, the choice kept, a note
        under it, and for one of the executor's the call it asks about."""
        said = {'ready': self.may_answer(row.task_id), 'note': note, **self.chosen(row)}
        if executors(row.fields):
            said.update(self.asked(row, reader))
        together = self.group(row, reader)
        if together:
            for each in together['group']:
                each['call'] = self.asked(SimpleNamespace(task_id=row.task_id, fields=each['fields']), reader)['call']
            said.update(together)
        if plan_question(row.fields):
            said.update(self.document(row.fields))
        if row.fields.get('state') == rd.OPEN and not row.fields.get('ended'):
            said['started'] = started_words(reader)
        if asks_client(reader) and row.fields.get('state') == rd.OPEN and not row.fields.get('ended'):
            # Not ours to answer: no answer is offered, and the card says who answers.
            said.update(offer=False, note='\n'.join(text for text in (
                _('The MCP client asks its own user; only the client can answer.'), note) if text))
        return said

    def close(self):
        self.tasks.close()
        self.pickers.close()
