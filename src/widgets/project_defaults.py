"""What a project gives a tab, in the window (step 23, WP-436): the tab that takes it (`Giving`), Save as Project Defaults
(`Giving.save`), and on the project's page the part Defaults (`defaults_rows`) and the dialog of its instructions
(`InstructionsDialog`). What of the defaults can be used is worked out by `project_giving`.

**A tab made in a project** takes its defaults as it opens (`Giving.begin`, by `window.new_in_project` alone: a tab opened from
another takes what that one gives it). **One moved into a project before its first run** takes them where no setting was changed in
it, and is asked where one was (`Giving.moved`, by `session_moves`). Until then its Run or Send waits (`taking`), so that nothing is
sent with settings about to change. What is taken is copied: nothing of the tab follows the project after.

**Whether a setting was changed** is `tab.draft.chosen` (`drafts.DraftController`): each change of a setting by the person sets it,
no list that arrives does, and it is kept with the draft; one kept from before that, or made by another tab, counts as changed.
What changes a picker with nobody choosing, a host removed or a model that has not the Thinking chosen, counts so too, and leads to
one question more. A closed draft moved from its row in the sidebar takes nothing and asks nothing, also when it is opened later.

**While a message is on its way** nothing is taken and nothing asked: the session it makes has begun with what the tab had.

**A tab that leaves its project before its first run** gives back that project's instructions (`leave`), which were never the
tab's own; Undo puts them back. A closed draft gives them back as it is moved, or as it is opened where its project was
deleted (`drafts`, `opened`). The rest it took stays. A session that has run keeps its copy.

**Before a model is used that is not what the person knew its host as** (`Says`, `Giving.ask_models`), in a project or in none: what the
default kept of its models goes with the message that makes the session, and the engine refuses a message whose model is far or paid where
that was not, or where it was not as the last message was sent (`engine.project_models`). A recipe's run, a comparison, a model conversation,
Compact and Count Exactly are refused and asked about alike. The tab stays as one that is sending while the person is asked, once for all of it, and its message is sent again with their yes, or not at
all. A model the person chose themselves is judged by what its host was as they chose it, kept with the draft. Whether a model is the person's own choice is known by what they did (`Giving.watch`), never by what a list or a removed host put
in the drop-down.

**What a tab has for it:** `take_project(given, untouched)`, put what is given in its settings, `untouched` where nobody changed one;
`leave_project()`, give back the project's instructions, `{project, text}`, None for none, and `put_back(words)`; `replaced(given)`, which of `PARTS` that would
change; `default_part()`, what Save as Project Defaults keeps of it (None while that is not known). The task and what is attached
are in none of them."""
from dataclasses import replace
from functools import partial
from gettext import gettext as _, ngettext
from types import SimpleNamespace
from typing import Any, Callable, List, Optional

from gi.repository import Adw, Gtk

from .. import project_models
from ..drafts import choice_of, roles_of
from ..engine.connection import ConnectionClosed
from ..engine.errors import EngineError, ProjectModelsError, ProjectTaskChangedError
from ..engine.records import EXT
from ..project_giving import KINDS, Given, agent_name, changes, given, gives, kept_words, line, renewed, taken_words
from ..settings_registry import OWN_INSTRUCTIONS_BYTES
from .agent_folders import ask
from .feedback import toast
from .given_words import field_text, text_field
from .project_dialogs import error_label, refusal
from .timeline import plain, visible_line

# What of a tab's settings a project may replace, in the order they are named.
PARTS = ('folders', 'agent', 'model', 'instructions')
FIELD_HEIGHT = 220
# The most characters of a project's instructions its page's row says, and a reader of the screen reads.
MOST_SHOWN = 120


def parts_words(parts: List[str]) -> str:
    """What would be replaced, a line for each."""
    named = {'folders': _('The folders'), 'agent': _('The agent with its settings'), 'model': _('The model'),
             'instructions': _('The instructions')}
    return '\n'.join((_('This would replace:'), *(named[part] for part in PARTS if part in parts), '',
                      _('The message and what is attached stay as they are.')))


def agent_words(agent: dict) -> str:
    """A default's agent as the page names it."""
    count = changes(agent)
    if not count:
        return _('Agent: {name}').format(name=agent_name(agent))
    return ngettext('Agent: {name}, with {n} change', 'Agent: {name}, with {n} changes', count).format(
        name=agent_name(agent), n=count)


def model_words(kind: str, model: dict, host: Optional[dict]) -> str:
    """A default's model as the page names it."""
    said = {'chat': _('Model for chats: {model} on {host}'), 'decision': _('Model for decisions: {model} on {host}'),
            'image': _('Model for images: {model} on {host}')}[kind]
    return said.format(model=line(model['model']), host=line(host['name']) if host else _('a host that was removed'))


class Says:
    """What a message about to be sent says of its models, taken as the person sent it (`Giving.says`); `agreed`, what they said yes to
    before it, for its compact (`compact`); `roles`, those chosen for roles among what is `chosen`."""

    def __init__(self, led: Optional[dict], own: Optional[tuple], chosen: Any, agreed: Optional[list] = None, roles: Optional[dict] = None) -> None:
        self.led, self.own, self.chosen, self.agreed, self.roles = led, own, chosen, agreed, roles or {}

    def of(self, params: dict, agreed: Optional[list] = None) -> dict:
        return project_models.with_metadata(params, EXT, self.led, self.chosen, agreed or self.agreed)

    def compact(self) -> dict:
        """What the `turn` of `sessions/compact` says of the message."""
        return {**({project_models.CHOSEN: self.chosen} if self.chosen is not None else {}),
                **({project_models.AGREED: project_models.answer(self.agreed)} if self.agreed else {})}


def watch_choices(panel: Any, picker: Any, picked: Callable[[dict, Optional[str]], None]) -> None:
    """`picked(host, model)` for each choice the person makes in drop-downs of hosts (`panel`) and of models (`picker`), the model None for
    whichever the host gives first; not for what a list or a removed host puts there."""
    def host_picked(*_args: Any) -> None:
        host = panel.get_selected_host()
        if not panel.listing_hosts and host is not None:
            picked(host, None)

    def model_picked(*_args: Any) -> None:
        host, model = panel.get_selected_host(), picker.get_selected_model()
        if not picker.listing and not panel.listing_hosts and host is not None and model:
            picked(host, model)
    panel.host_dropdown.connect('notify::selected', host_picked)
    picker.model_dropdown.connect('notify::selected', model_picked)


class Choices:
    """The models the person chose in the pickers of a comparison or of a model conversation (`model_target.TargetPicker.picked`), kept
    with the draft and sent with the message, each judged by itself."""

    def __init__(self, tab: Any) -> None:
        self.tab = tab

    def watch(self, picker: Any) -> None:
        def picked(host: dict, model: Optional[str]) -> None:
            draft, facts = getattr(self.tab, 'draft', None), project_models.seen(host)
            if draft is not None and not draft.restoring and not draft.closed and facts is not None:
                picker.picked = (host['id'], model, facts)
                draft.changed()
        watch_choices(picker.panel, picker.input, picked)

    def drafted(self) -> List[dict]:
        """The pickers' values as the draft keeps them."""
        return [{**picker.value(), **({'picked': list(picker.picked)} if picker.picked is not None else {})} for picker in self.tab.targets]

    def says(self) -> Says:
        """What a message about to be sent says of them."""
        found = [choice_of(picker.picked, value['host_id'], value['model']) for picker in self.tab.targets for value in (picker.value(),)]
        return Says(None, None, [choice for choice in found if choice is not None] or None)

    def sent(self) -> None:
        """The message was taken: what the run kept is what its models are judged by from now on."""
        for picker in self.tab.targets:
            picker.picked = None
        self.tab.host_look.again()


class AsksModels:
    """What asks the person before a model is used whose host is not what they knew it as, over `tab`: a tab, by its `Giving`, or a page of the
    Activity window, which sends nothing but answers. One question at a time."""

    def __init__(self, tab: Any, engine: Any, directory: Any) -> None:
        self.tab, self.engine, self.directory = tab, engine, directory
        self.kind: Optional[str] = None  # the tab's among those a project has defaults for
        self.question: Optional[Adw.AlertDialog] = None  # the one shown now, closed with the tab
        self.closed = False

    def close(self) -> None:
        self.closed = True
        self._dismiss()

    def _dismiss(self) -> None:
        if self.question is not None:
            question, self.question = self.question, None
            question.force_close()

    def _there(self) -> bool:
        return not self.closed and not getattr(self.tab, 'closing', False)

    def ask_models(self, sent: Any, says: Says, finish: Callable[[], Any], resume: Optional[Callable[[list], None]] = None, over: Any = None) -> None:
        """The engine refused `sent.params` until the person says yes to its models (`sent.asked`, the error): ask, and send again or
        not. `sent` is then as the worker that sent it would have left it, and `finish` is called; the tab stays sending until then. With
        `resume` nothing was sent yet (a chat's Autocompact was refused): a yes calls that with the models instead. It is asked over the window `over`, while
        that is open, or, with None, over the tab."""
        error = sent.asked
        # In a session begun with no project's default there is none to change from now on, nor for a tab that saves none.
        models, project_id, kind = error.data['models'], error.data['project'], self.kind
        engine = self.engine

        def ended(words: str = '') -> None:
            sent.asked, sent.error = None, words
            finish()

        def look() -> Any:
            project = engine.get_project({'id': project_id})
            return project_id, renewed(engine, project, str(kind), models)

        def ask_now(found: Any, _error: Any) -> None:
            if not self._there():
                ended()
                return
            again = found[1] if found is not None else None  # what the project's default would be, and is
            dialog = Adw.AlertDialog(heading=project_models.heading(models), body=project_models.body(models, line))
            dialog.add_response('cancel', _('Cancel'))
            if again is not None:
                dialog.add_response('from-now-on', _('Use This from Now On'))
            dialog.add_response('yes', _('Yes'))
            dialog.set_default_response('cancel')
            dialog.set_close_response('cancel')

            def answered(_dialog: Any, response: str) -> None:
                self.question = None
                if response not in ('yes', 'from-now-on') or not self._there():
                    ended()
                    return
                kept = {'id': project_id, **again} if response == 'from-now-on' and again is not None else None
                if resume is None:
                    self._send_agreed(sent, says, models, kept, finish)
                else:
                    self._keep_agreed(kept, partial(resume, models))
            dialog.connect('response', answered)
            self.question = dialog
            if over is None or not over.get_mapped():
                dialog.present(self.tab)
                return
            # That window closed is a Cancel: the dialog goes with it, and would say nothing.
            closing = over.connect('close-request', lambda _window: dialog.force_close() if self.question is dialog else None)
            dialog.connect('response', lambda *_args: over.disconnect(closing))
            dialog.present(over)
        if project_id is None or kind is None:
            ask_now(None, None)
            return
        try:
            self.directory.call_apart('project-defaults', look, ask_now)
        except RuntimeError:  # the workers were shut down as the application quit
            ended()

    def _keep_agreed(self, kept: Optional[dict], then: Callable[[], None]) -> None:
        """The project's default changed first, where the person said so (`kept`): refused, why is said, and it goes on all the same."""
        def done(_result: Any, error: Any) -> None:
            if error is not None and self._there():
                self._refused(error)
            then()
        if kept is None:
            then()
        else:
            try:
                self.directory.call(self.engine.put_project, done, kept)
            except RuntimeError:  # the workers were shut down as the application quit
                then()

    def _send_agreed(self, sent: Any, says: Says, models: list, kept: Optional[dict], finish: Callable[[], Any]) -> None:
        """Send again with the person's yes, the project's default changed first where they said so (`kept`): refused, why is said, and
        the message is sent all the same."""
        engine, found = self.engine, SimpleNamespace(refused=None)

        def work() -> None:
            sent.asked, sent.error = None, ''
            if kept is not None:
                try:
                    engine.put_project(kept)
                except Exception as error:
                    found.refused = error
            sent.agreed = says.of(sent.params, models)
            try:
                sent.task = engine.send(sent.agreed)
                made = engine.get_session({'contextId': sent.task['contextId']})
                sent.title = made['title'] if made else None
            except ProjectModelsError as error:
                sent.asked = error  # changed again since: asked again
            except Exception as error:
                if sent.task is None and isinstance(error, (ConnectionClosed, TimeoutError)) and hasattr(sent, 'unanswered'):
                    sent.unanswered = sent.params
                sent.raised = error
                sent.error = str(error) or _('Error occurred.')

        def done(_result: Any, _error: Any) -> None:
            if found.refused is not None and self._there():
                self._refused(found.refused)
            finish()
        try:
            self.directory.call(work, done)
        except RuntimeError:  # as above
            sent.asked, sent.error = None, ''
            finish()

    def ask_answer(self, params: dict, error: ProjectModelsError, done: Callable[..., None], over: Any = None) -> None:
        """The engine refused an answer to a run that waits (`params`) until the person says yes to its models: ask, and send it again or not.
        `done(task, error)`, with what was sent beside a ProjectTaskChangedError: the task it was taken by, or what refused it, or neither where the person said no, and the run waits as it did. `over`, the
        window it was given in, where that is not the tab's."""
        sent = SimpleNamespace(task=None, error='', title=None, params=params, asked=error, raised=None)

        def ended() -> None:
            if sent.asked is not None and sent.task is None:
                self.ask_answer(params, sent.asked, done, over)  # changed again since
            else:
                if sent.task is not None and hasattr(self.tab, 'host_look'):  # a page of the Activity window has no pickers
                    self.tab.host_look.again()
                error = None if sent.task is not None else sent.raised
                if isinstance(error, ProjectTaskChangedError):
                    done(None, error, sent.agreed)  # the hosts were agreed to; a task of the project's plan is asked about next, and the answer sent with both
                else:
                    done(sent.task, error)
        self.ask_models(sent, Says(None, None, None), ended, over=over)

    def _refused(self, error: Any) -> None:
        toast(self.tab, visible_line(str(error) or _('Error occurred.')))


class Giving(AsksModels):
    """A tab's side of its project's defaults (see the module), made by its `ProjectButton`. `note` says which of them could not be
    used, `taking` that they are on their way."""

    def __init__(self, tab: Any, button: Any) -> None:
        self.button = button  # the tab's `ProjectButton`, which draws before the tab has it
        super().__init__(tab, tab.engine, tab.context.directory)
        self.kind = tab.mode if tab.mode in KINDS and getattr(tab, 'recipe', None) is None else None
        self.note = Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=['dim-label'])
        self.taking = False
        self.entry: Optional[Gtk.Widget] = None  # Save as Project Defaults in the tab's own menu, shown while it can be used
        self._lines: Any = None  # what the note says, of the model used now
        self._panel: Any = None
        self._input: Any = None
        self._asks = ''  # while it asks whether a project's settings are used, that project's name
        # The project left last with instructions given back, its id and they, for the toast that says so and its Undo.
        self.left: Optional[tuple] = None
        self._asked = 0

    def _busy(self) -> bool:
        """Whether a message of the tab is on its way, whose session begins with what the tab had."""
        return self.button._owed() or getattr(self.tab, 'sending', None) is not None

    def _here(self, project_id: str) -> bool:
        return self.button.project_id == project_id and self.tab.strategy.chat_id is None

    # Taking.

    def begin(self, project_id: str) -> None:
        """A new tab, just put in the project."""
        self._read(project_id, True, lambda _used: None)

    def moved(self, project: dict, done: Callable[[bool], None]) -> bool:
        """The tab, with nothing sent, was moved into the project; False where that has nothing for it. Else `done(used)`, once it
        is settled whether the project's settings are in the tab."""
        if self.kind is None or self._busy() or not gives(project, self.kind):
            return False
        self._read(project['id'], False, done)
        return True

    def leave(self) -> None:
        """The tab, with nothing sent, is about to leave its project: that one's instructions go, and so does a question about its
        settings, which says why."""
        self.left = None
        if self.kind is None or self.tab.strategy.chat_id is not None or self._busy():
            return
        self._asked += 1
        name, self._asks = self._asks, ''
        self._dismiss()
        if self.taking:
            self._take(False)
        if name and self._there():
            toast(self.tab, _('This tab is not in “{project}” any more, so its settings were not used.').format(project=name))
        words = self.tab.leave_project()
        if words is not None:
            self.left = self.button.project_id, words

    def say_left(self) -> None:
        """That the instructions of the project it left are gone, where no move's own toast says it."""
        if self.left is not None and self._there():
            project = self.button.project
            self._say_gone(self.left[1]['project'], project['name'] if project is not None else None)

    def _say_gone(self, old: str, project: Optional[str]) -> None:
        old = visible_line(old)
        toast(self.tab, _('Removed from {project}. Its instructions are no longer in this tab.').format(project=old)
              if project is None else _('Moved to {project}. The instructions of {old} are no longer in this tab.').format(
                  project=visible_line(project), old=old))

    def opened(self, left: Any) -> None:
        """The tab was opened with a draft that had instructions of a project it is not in any more (`drafts.Left`)."""
        if left.deleted:
            toast(self.tab, _('“{project}” was deleted. This draft is in no project now.').format(project=visible_line(left.old)))
        self._say_gone(left.old, left.project)

    def back(self, left: Optional[tuple]) -> None:
        """Undo of a move out of a project (`left`, as that move had it): the tab is in it again, with its instructions."""
        if left is not None and left[0] is not None and self._here(left[0]) and not self._busy():
            self.tab.draft.words_of = left[0]
            self.tab.put_back(left[1])
            self.tab.draft.changed()

    def _read(self, project_id: str, new: bool, done: Callable[[bool], None]) -> None:
        if self.kind is None:
            return
        self._asked += 1
        asked, engine, kind = self._asked, self.engine, self.kind
        self._take(True)

        def work() -> Optional[Given]:
            project = engine.get_project({'id': project_id})
            return given(engine, project, kind) if project is not None else None

        def read(found: Optional[Given], error: Any) -> None:
            if asked != self._asked or not self._there():
                return
            here = self._here(project_id) and not self._busy()
            if error is not None and here:
                toast(self.tab, visible_line(str(error) or _('Error occurred.')))
            if found is None or not here:
                self._settled(False, done)
                return
            chosen = self.tab.draft.chosen
            if chosen and found.agent_gone is not None:  # the tab's agent is the person's, and stays: its folders are still given
                found = replace(found, has_agent=False, model=None, roles={}, role_model=None, led=None, left=[], elsewhere=[])
            parts = self.tab.replaced(found) if chosen else []
            if not chosen:
                self._use(found, new, True, done)
            elif parts:
                self._ask(found, parts, new, done)
            else:
                self.say(kept_words(found))
                self._settled(False, done)
        try:
            self.directory.call_apart('project-defaults', work, read)  # it may wait on a host, and holds up no other call
        except RuntimeError:  # the workers were shut down as the application quit
            self._take(False)

    def _take(self, taking: bool) -> None:
        self.taking = taking
        self.tab._changed()

    def _settled(self, used: bool, done: Callable[[bool], None]) -> None:
        self._take(False)
        done(used)

    def _use(self, found: Given, new: bool, untouched: bool, done: Callable[[bool], None]) -> None:
        if found.has_agent or found.led is not None:
            draft, led = self.tab.draft, found.led or {}
            if found.model is not None or found.role_model is not None:
                draft.own = None
            elif draft.led is not None and draft.led.get('target') is not None:
                # The model there stays: what it is judged by does too. It may be the person's own (`own`).
                led = {**led, 'target': draft.led['target']}
            draft.led = project_models.part(found.project['id'], led.get('target'), led.get('roles'))
            if found.has_agent:
                draft.roles = {}  # the roles are the project's agent's now
        if found.instructions is not None:
            self.tab.draft.words_of = found.project['id']
        if found.anything or new:
            self.tab.take_project(found, untouched)
        if found.agent_gone is not None and not found.has_agent or found.model_gone is not None and self.tab.draft.own is not None:
            self.say(kept_words(found))
        else:
            self._lines = partial(taken_words, found)
            self._draw_note()
        self._settled(found.anything, done)

    def _ask(self, found: Given, parts: List[str], new: bool, done: Callable[[bool], None]) -> None:
        self._asks = visible_line(found.project['name'])
        dialog = Adw.AlertDialog(heading=_('Use the settings of “{project}”?').format(project=self._asks), body=parts_words(parts))
        dialog.add_response('keep', _('Keep My Settings'))
        dialog.add_response('use', _('Use the Project’s'))
        dialog.set_default_response('keep')
        dialog.set_close_response('keep')
        asked = self._asked

        def answered(_dialog: Any, response: str) -> None:
            if asked != self._asked or not self._there():
                return  # the tab left the project, or was closed
            self.question, self._asks = None, ''
            if self._busy() or not self._here(found.project['id']):
                self._settled(False, done)
            elif response == 'use':
                self._use(found, new, False, done)
            else:
                self.say(kept_words(found))
                self._settled(False, done)
        dialog.connect('response', answered)
        self.question = dialog
        dialog.present(self.tab)

    def say(self, said: List[str]) -> None:
        """What of the project's defaults could not be used, or nothing."""
        self._lines = (lambda _used: said) if said else None
        self._draw_note()

    def _draw_note(self) -> None:
        """The lines, with the model the tab has by now. They stand until the person chooses another, or sends the first message."""
        said = self._lines(self._used()) if self._lines is not None else []
        self.note.set_text('\n'.join(said))
        self.note.set_visible(bool(said))

    def _used(self) -> Optional[tuple]:
        """(the model, its host's name) the tab has now; None while a list is on its way."""
        host = self._panel.get_selected_host() if self._panel is not None else None
        model = self._input.get_selected_model() if self._input is not None and not self._input.pending_model_selection else None
        return (model, host['name']) if host and model else None

    # The person's own choice of a model, and the question before one the default did not mean.

    def watch(self, panel: Any, picker: Any) -> None:
        """The tab's drop-downs of hosts (`panel`) and of models (`picker`)."""
        self._panel, self._input = panel, picker
        watch_choices(panel, picker, self._picked)
        picker.connect('capabilities-changed', lambda *_args: self._draw_note())

    def _picked(self, host: dict, model: Optional[str]) -> None:
        draft = getattr(self.tab, 'draft', None)
        if draft is None or draft.restoring or draft.closed:
            return
        draft.picked(host['id'], model, project_models.seen(host))
        self.say([])

    def role_chosen(self, role: str, binding: Optional[tuple]) -> None:
        """The person chose a model for a role in the tab, or, with None, none of its own."""
        self.tab.draft.role_picked(role, binding, project_models.seen(self.directory.host(binding[0])) if binding is not None else None)

    def agent_chosen(self, model: Optional[dict], roles: Optional[dict] = None) -> None:
        """The person chose an agent themselves: the `roles` are its own now, and so is the session's model where it names one."""
        draft = self.tab.draft
        chosen = {role: (binding['hostId'], binding['model'], project_models.seen(self.directory.host(binding['hostId'])))
                  for role, binding in (roles or {}).items()}
        draft.roles = {role: picked for role, picked in chosen.items() if picked[2] is not None}
        if draft.led is not None:
            draft.led = project_models.part(draft.led['project'], draft.led.get('target'))
        if model is not None:
            facts = project_models.seen(self.directory.host(model['host_id']))
            draft.own = (model['host_id'], model['model'], facts) if facts is not None else None
        self.say([])

    def says(self, session: Optional[str], host_id: Any, model: Any) -> Says:
        """What a message about to be sent to this model says of it: that the person chose it, in whatever session; what the default kept
        only where it makes its session."""
        draft = self.tab.draft
        own, roles = draft.own_choice(host_id, model), roles_of(draft.roles)
        return Says(draft.led if session is None else None, draft.own, [*([own] if own is not None else []), *roles] if roles else own,
                    roles=draft.roles)

    def sent(self, says: Says) -> None:
        """The message was taken: what it said is the session's now."""
        draft = self.tab.draft
        if draft.own == says.own:
            draft.own = None
        draft.roles = {role: picked for role, picked in draft.roles.items() if says.roles.get(role) != picked}
        if self.tab.strategy.chat_id is not None:
            draft.led = None
        self.say([])
        self.tab.host_look.again()

    # Saving.

    def savable(self) -> bool:
        """Whether the tab is in a project that takes its settings as defaults."""
        project = self.button.project
        return self.kind is not None and project is not None and project['archivedAt'] is None

    def save(self) -> None:
        """Save as Project Defaults: asked first where the project has such a default."""
        part, project = self.tab.default_part(), self.button.project
        if part is None or not self.savable():
            return
        name = visible_line(project['name'])

        def read(found: Optional[dict], error: Any) -> None:
            if not self._there() or found is None:
                if error is not None:
                    self._refused(error)
                return
            if found['archivedAt'] is not None:
                toast(self.tab, _('The project {name} is archived. Make it active again first.').format(name=name))
                return
            # What it was asked of, so that another window's change meanwhile is not replaced unseen.
            were = {'agent': found['defaults'].get('agent')} if self.kind == 'agent' else {
                'models': {self.kind: (found['defaults'].get('models') or {}).get(self.kind)}}
            put = partial(self._put, found['id'], part, were, name)
            words = self._replaces(found)
            if words is None:
                put()
                return
            self.question = ask(self.tab, _('Replace the Default of “{project}”?').format(project=name), words, 'replace',
                                _('Replace'), put,
                                closed=lambda: setattr(self, 'question', None))
        self.directory.call(self.engine.get_project, read, {'id': project['id']})

    def _replaces(self, project: dict) -> Optional[str]:
        """What the project has already in the place of what is saved, in a sentence; None for nothing."""
        defaults = project['defaults']
        if self.kind == 'agent':
            if not defaults.get('agent'):
                return None
            old = agent_words(defaults['agent'])
        else:
            kept = (defaults.get('models') or {}).get(self.kind)
            if kept is None:
                return None
            old = model_words(str(self.kind), kept, self.directory.host(kept['hostId']))
        return _('The project has this already, and it is replaced. Sessions made from it stay as they are.') + '\n\n' + old

    def _put(self, project_id: str, part: dict, were: dict, name: str) -> None:
        def done(_found: Any, error: Any) -> None:
            if not self._there():
                return
            if error is not None:
                self._refused(error)
            else:
                toast(self.tab, _('Saved as the default of “{project}”').format(project=name))
        self.directory.call(self.engine.put_project, done, {'id': project_id, 'defaults': part, 'defaultsWere': were})


# A decision's and an image's tab, whose one setting a project gives is the model of their `picker`.

def picked(tab: Any) -> Optional[tuple]:
    """(host, model) as the tab's picker has them; None while it has none, or is on its way to one."""
    value = tab.picker.value()
    if not value.get('host_id') or not value.get('model') or tab.picker.input.pending_model_selection:
        return None
    return value['host_id'], value['model']


def pick(tab: Any, found: Given) -> None:
    """Choose the project's model in the tab's picker, which is no change of the person's."""
    if found.model is None:
        return
    restoring, tab.draft.restoring = tab.draft.restoring, True
    try:
        tab._target = {'host_id': found.model.host_id, 'model': found.model.model}
        tab.picker.select(tab._target)
    finally:
        tab.draft.restoring = restoring


class PickerTab:
    """A decision's and an image's tab."""
    picker: Any
    draft: Any
    mode: str

    def take_project(self, found: Given, _untouched: bool) -> None:
        pick(self, found)
        self.draft.took()

    def leave_project(self) -> None:
        return None

    def put_back(self, _words: dict) -> None:
        pass

    def replaced(self, found: Given) -> List[str]:
        return ['model'] if found.model is not None and picked(self) != found.model[:2] else []

    def default_part(self) -> Optional[dict]:
        chosen = picked(self)
        return None if chosen is None else {'models': {self.mode: {'hostId': chosen[0], 'model': chosen[1]}}}


# The project's page.

def defaults_rows(project: dict, host: Callable[[str], Optional[dict]]) -> List[tuple]:
    """The rows of the part Defaults, each (key, (its words, what clears it, None for the instructions')): the agent and each
    model the project has, then its instructions, there with none too."""
    defaults = project.get('defaults') or {}
    rows: List[tuple] = []
    if defaults.get('agent'):
        rows.append(('agent', (agent_words(defaults['agent']), {'agent': None})))
    for kind, model in (defaults.get('models') or {}).items():
        rows.append((kind, (model_words(kind, model, host(model['hostId'])), {'models': {kind: None}})))
    text = line(defaults.get('instructions'))
    text = text if len(text) <= MOST_SHOWN else text[:MOST_SHOWN].rstrip() + '…'
    rows.append(('instructions', (_('Instructions: {text}').format(text=text) if text else _('Instructions: none'), None)))
    return rows


def default_row(clear: Callable[[dict], None], edit: Callable[[], None], data: tuple) -> Adw.ActionRow:
    words, cleared = data
    row = Adw.ActionRow(title=words, use_markup=False, title_lines=1 if cleared is None else 3)
    button = Gtk.Button(label=_('Edit…') if cleared is None else _('Clear'), valign=Gtk.Align.CENTER, css_classes=['flat'])
    button.update_property([Gtk.AccessibleProperty.DESCRIPTION], [words])
    button.connect('clicked', lambda *_args: edit() if cleared is None else clear(cleared))
    row.add_suffix(button)
    return row


class InstructionsDialog(Adw.Dialog):
    """The project's instructions, to be changed: the field, how many of the bytes it may have are used, and why the engine refused
    it. Nothing else of the project is sent, so what another window changes meanwhile stays; where that is these instructions, the
    save is refused, in words, and a second one replaces them."""

    def __init__(self, context: Any, project: dict, saved: Callable[[], None]) -> None:
        super().__init__(title=_('Project Instructions'), content_width=520)
        self.engine, self.directory, self.project_id, self.saved = context.engine, context.directory, project['id'], saved
        self.closed = self.busy = False
        header = Adw.HeaderBar(show_end_title_buttons=False, show_start_title_buttons=False)
        cancel = Gtk.Button(label=_('Cancel'))
        cancel.connect('clicked', lambda *_args: self.close())
        self.save_button = Gtk.Button(label=_('Save'), css_classes=['suggested-action'])
        self.save_button.connect('clicked', lambda *_args: self.act())
        header.pack_start(cancel)
        header.pack_end(self.save_button)
        self.field, frame = text_field(_('Project Instructions'), FIELD_HEIGHT)
        self.stored = (project.get('defaults') or {}).get('instructions') or ''
        self.field.get_buffer().set_text(self.stored)
        self.count = Gtk.Label(xalign=0)
        self.notice = error_label()
        about = Gtk.Label(label=_('A new chat of this project has them in its system prompt. A new agent is sent them after Your '
                                  'Instructions. Sessions there are already stay as they are.'), wrap=True, xalign=0,
                          css_classes=['dim-label'])
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12, margin_start=12,
                       margin_end=12)
        for part in (about, frame, self.count, self.notice):
            body.append(part)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=body, propagate_natural_height=True,
                                                          hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.set_child(view)
        self.set_focus(self.field)
        self.field.get_buffer().connect('changed', lambda *_args: self._changed())
        self.connect('closed', lambda *_args: setattr(self, 'closed', True))
        self._changed()

    def _changed(self) -> None:
        used = len(field_text(self.field).encode('utf-8'))
        self.count.set_text(_('{0} of {1} bytes used').format(f'{used:,}', f'{OWN_INSTRUCTIONS_BYTES:,}'))
        self.count.set_css_classes(['error' if used > OWN_INSTRUCTIONS_BYTES else 'dim-label', 'caption'])
        self.save_button.set_sensitive(not self.busy)

    def act(self) -> None:
        if self.closed or self.busy:
            return
        text = field_text(self.field)
        if text == self.stored:
            self.close()
            return
        self.busy = True
        self._changed()
        engine, project_id, stored = self.engine, self.project_id, self.stored

        def work() -> tuple:
            """(why another window's change stood in the way, or None, what the project has then)."""
            try:
                engine.put_project({'id': project_id, 'defaults': {'instructions': text if text.strip() else None},
                                    'defaultsWere': {'instructions': stored or None}})
            except EngineError as error:
                if refusal(error).get('reason') != 'changed':
                    raise
                return error, (engine.get_project({'id': project_id}) or {}).get('defaults', {}).get('instructions') or ''
            return None, ''
        self.directory.call(work, self._put)

    def _put(self, found: Optional[tuple], error: Any) -> None:
        self.busy = False
        if found is not None and found[0] is not None:
            error, self.stored = found  # said, and saved over by a second Save
        if error is None:
            if not self.closed:
                self.close()
            self.saved()
        elif not self.closed:
            self.notice.set_text(plain(str(error) or _('Error occurred.')))
            self.notice.set_visible(True)
            self._changed()
            self.field.grab_focus()


__all__ = ['Giving', 'InstructionsDialog', 'PickerTab', 'Says', 'agent_words', 'default_row', 'defaults_rows', 'model_words', 'parts_words',
           'picked']
