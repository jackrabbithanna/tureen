"""A compact between runs: an agent's session's earlier work, or a chat's earlier turns (WP-338), summarised while no run
of the session is under way (step 15, WP-336). No widgets.

**What it is.** A run of the kind `compact` (`engine.records.COMPACT`), which `Engine.compact` starts and nothing a client
sends can. It is given no message, so it makes no row of the session's messages and is no turn of it. Its log holds one
step (`agent.summary.STEP`) and in it the summary, the same event a run's own summary is, written in one hold with the
run's end. `RunStore.context_details` reads a compact's events once it has completed, and every later request of the
session is built from its summary (`agent.summary.latest`), after a restart too; one stopped, failed or cut off by a
restart is never read. What its model used is the run's, by the prices of the model that wrote.

**Its target** is the model that is to write (`CompactKind.writer`): the one asked for, else the one the settings name
(`agent.summary.chosen`), else the session's own. Where the one the settings name cannot write, the session's own does, and
the record says so.

**What is summarised** is measured from the log alone, with only the writing model's host asked: the size of the
session's next request is what the last request of an agent's run there was measured at (`context` on its reply's end),
less what its messages were and with what they are now (`CompactKind._whole`). The context it is worked out for is the
smaller of the model's and what the session holds now with the reply's room (`agent.summary.early_limit`), so that the
share kept is a share of what there is. Whether there is enough to summarise is so known
before a run is started (`CompactKind.look`).

**What goes with it** is what goes with a run's own summary (`agent.loop`'s `_kept_plan`, `_kept_document` and
`_kept_skills`), asked for the earlier run the cut falls in, and for the skills for the last run (`_Earlier`). A plan
document only while it is the session's still: one replaced or cleared since, by the agent or by the person, is not.

**A chat's** is the same but in this: it is told what a conversation's summary holds (`agent.summary.CHAT_OUTLINE`), the cut
falls between its turns alone (`Whole.turns`), nothing goes with it, and its next request is measured by the estimate its
last reply's end kept (`contextEstimate`, `CompactKind._chat_whole`). Its last turn is the last whose host was asked: one
that never reached its host is no part of the conversation. Where that turn was refused as too long, the
context it is worked out for is the least of the one known, the one the host named and three quarters of what was sent;
and where that turn alone is more, there is nothing to win: it would be refused again.

**A chat's Autocompact** (WP-339) is one made for a new message the window is about to send, which the session does not hold
and the record's `turn` tells of: its model, which writes, loaded as the message's request will load it, its context, and
the tokens of the message and of what goes with every request. Whether it is due is read from the settings and the log
(`CompactKind._due`): one switched off, a message below the share, one too little after the last, or too soon after one that
failed or was stopped, has nothing to win.

**Rebuilt from the full history** (WP-343), where the record's `rebuild` says so: with no summary in the place of what the session
holds, not the one in force nor any before it (`agent.summary.Rebuild`). What is kept word for word is worked out for that
whole history, within the context the next request has; the most the session's requests held, now or as a compact of it was made,
stands for one not known. Where the
older part is longer than the context of the model that writes, it is put to it in several requests, about as many as
`CompactKind.requests` says before; before each but the first, what they have cost is held against the session's cost
budget. One stopped, failed or over it writes nothing, and the earlier summary stays in use.

**Undone** (WP-342), by `Engine.undo_compact`, while it is the session's latest summary and no message was sent and no run
began since (`CompactKind.undoable`). A run that is over takes no event more, so what undoes it is a run of this kind of its own,
written whole and completed at once, whose log names the compact (`events.COMPACT_UNDONE`); no model is asked by it.
`RunStore.context_details` then leaves the undone summary out, and what is built from it is what it would be had the compact
never been made: the next request byte for byte, the next compact's, and whether a chat's Autocompact is due. The earlier
summary, where there is one, is the latest again, and may be undone by the same rule.

A recipe's run is an agent's (`names.AGENT_KINDS`): its record names its tools, its settings and its profile as an
agent's does, and its model by its recipe's roles (`recipeLayer`); its messages and its check's are the session's."""
from dataclasses import dataclass, replace
from decimal import Decimal
from gettext import gettext as _
import threading
from types import SimpleNamespace
from typing import Any, Optional

from gi.repository import Gio

from ..chat_run import Spent, not_asked_runs, page_figure
from ..context import counted_tokens
from ..engine import events as ev
from ..engine import records as rec
from ..engine.names import AGENT_KINDS
from ..engine.run import RunKind
from ..model_summary import amount
from ..providers import RequestCancelled, carried_for
from ..providers.base import Capabilities
from ..records import WireOptions
from ..settings_registry import CHAT_AUTOCOMPACT, SUMMARY_INSTRUCTIONS, switched, words_of
from ..settings_store import ORCHESTRATOR
from ..pdf_text import PAGE_TOKENS
from ..too_long import named_limit
from ..tools import policy
from ..tools.types import Caller
from . import context as contexts
from . import owner as owners
from . import plan as plans
from . import presets
from . import summary as summaries
from . import trimming
from .summary import KEEP
from .loop import CONTEXT, KIND, AgentKind, kept_caller, other_writer, ready_writer, told

# The kind of a chat's turns, and how many of its newest runs are read for a compact that failed.
CHAT, LOOKED = 'chat', 50
# How long a look waits for the host of the model that is to write, for its context.
HOST_SECONDS = 5.0


class _Earlier:
    """An earlier run of the session as the agent's methods read the run they work for: its id, record, settings and log;
    what is the session's, and what is written, is the `context`'s, the compact's own."""

    def __init__(self, context: Any, row: dict, events: list):
        self._context = context
        self.task_id, self.context_id = row['id'], row['session_id']
        self.kind, self.request = row['kind'], row['request']
        self.settings = {key: item['value'] for key, item in (row['request'].get('settings') or {}).items()}
        self.profile = rec.profile_of(row['request'])
        self._rows = events

    def history(self) -> list:
        return [(row['sequence'], row['event']) for row in self._rows]

    def log_rows(self) -> list:
        return list(self._rows)

    def plan_document(self, version: Optional[int] = None) -> Optional[dict]:
        """The session's plan document as it stands now: none where it is cleared, and none for a `version` that is not
        it any more. A clearing of the person's is in no run's log, so the version a log names may be one cleared."""
        found = self._context.plan_document()
        return found if found is not None and version in (None, found['version']) else None

    def __getattr__(self, name):
        return getattr(self._context, name)


@dataclass(frozen=True)
class Look:
    """What a compact of a session would do, from its log: `details` and the latest summary in them (`found`); the
    session's last agent's run or a chat's last turn (`last`, its row; None for none that holds a message); its next request
    (`whole`); the context its model is known to have (`limit`), and the model (`target`); the older part's tokens
    (`older`) and those it must have (`least`); whether pictures or PDFs are in it (`attached`), which are not sent once
    it is summarised; and whether the last turn of a chat was `refused` as too long. Of one rebuilt from the full history,
    `whole` is the next request as it would be with no summary, and `now` the tokens it holds with the one in force; `cut`
    is where the older part ends."""
    details: dict
    found: Optional[summaries.Summary]
    last: Optional[dict]
    whole: Optional[summaries.Whole] = None
    limit: Optional[int] = None
    target: Optional[dict] = None
    older: int = 0
    least: int = 0
    attached: bool = False
    refused: bool = False
    now: Optional[int] = None
    cut: Optional[summaries.Cut] = None

    @property
    def chat(self) -> bool:
        return self.last is not None and self.last['kind'] == CHAT

    @property
    def worth(self) -> bool:
        return self.older > 0 and self.older >= self.least

    def figures(self) -> dict:
        """What a compact with nothing to win answers: the tokens of the next request and of its older part, those the
        older part must have, and the context, where known."""
        now = self.now if self.now is not None else self.whole.size.used if self.whole is not None else 0
        made = {'tokens': now, 'older': self.older, 'least': self.least}
        return made if self.limit is None else dict(made, limit=self.limit)


class CompactKind(RunKind):
    """The run that compacts an agent's session or a chat (see the module)."""
    name = rec.COMPACT
    session_kind = KIND
    steerable = False
    pausable = False
    automatic = summaries.AUTO  # the reason of one made for a new message (`Engine.compact_session`'s `turn`)

    def __init__(self, context):
        self.app = context
        self.agent = AgentKind(context)  # what goes with a summary is an agent's run's

    def run(self, context):
        look = self.look(context.request, context.context_details(), self.app.engine.run_store)
        if not look.worth:
            context.emit(summaries.not_made(ev.COMPACT_NOTHING))  # there was enough as it started, and is not now
            return context.finish()
        target: dict = context.request['target']
        claims: list = []
        try:
            self.agent._claim(target, claims)
            return self._compact(context, look, target, claims)
        finally:
            for claim in claims:
                claim.release()

    def _compact(self, context, look: Look, target: dict, claims: list):
        assert look.last is not None and look.whole is not None  # it is worth it (`Look.worth`)
        last = look.last
        cancel = Gio.Cancellable()
        context.on_cancel(cancel)
        not_asked = ev.tureen_metadata(asked=False)
        context.spent(None, not_asked)  # a stop before the host is asked says so
        turn, spent = context.request.get('turn'), Spent()
        writers: list = []
        own = _own(context.request, look)
        choice = summaries.chosen(context.settings, own, lambda *model: self.app.executor.allows(context, *model))
        writes: Optional[dict] = target
        named = None
        if choice is not None and (summaries.same_model(choice.target, target) or
                                   not choice.allowed and summaries.same_model(own, target)):
            named = self.agent.named_writer(context, choice, spent, cancel, claims, writers, own)
            writes = own  # where the one named cannot

        def ready():
            if writes is None:
                return summaries.Unmade(summaries.failed(None))  # no model of its own to ask
            if named is not None:
                self.agent._claim(writes, claims)
            by = self._writer(context, look, writes, turn, spent, cancel)
            if isinstance(by, summaries.Writer):
                writers.append(by)
            return by
        by: Any = ready
        if named is None:
            try:
                by = ready()
            except RequestCancelled:
                context.check()
                return context.cancelled(None, not_asked)
            if isinstance(by, summaries.Unmade):
                return context.fail(by.words, metadata=not_asked)
        rebuild = summaries.Rebuild(look.now, lambda: _over_budget(context, spent)) if look.now is not None else None
        made = summaries.make(self.app, context, look.details, look.found if rebuild is None else None, None,
                              _early(look.whole),
                              self.way(context.request, look, context.settings),
                              by, cancel, lambda cut, fits: self._beside(context, look, last, cut, fits), hold=context.keeping,
                              named=named, rebuild=rebuild)
        if made is None or made is summaries.NOTHING:
            return context.finish(usage=spent.usage(), metadata=spent.metadata())
        if isinstance(made, summaries.Unmade):
            asked = named is None or any(each.asked_at is not None for each in writers)
            return context.fail(made.words, usage=spent.usage(), metadata=spent.metadata() if asked else not_asked)
        return made

    def _writer(self, context, look: Look, target: dict, turn: Optional[dict], spent: Spent, cancel) -> Any:
        """The model of `target` ready to write (`agent.loop.ready_writer`): the session's own loaded as the session loads it,
        or the message `turn` will; another as its own settings say."""
        assert look.last is not None and look.whole is not None
        own = summaries.same_model(look.target, target)
        by = ready_writer(self.app, context, target, _turn_options(turn) if turn is not None else
                          _load_options(look.last['request']) if own else WireOptions(), spent, cancel)
        if own and isinstance(by, summaries.Writer):
            # The session's own model, whose host said its context as the last run asked it; or refused as much.
            if look.refused:
                by.limit = look.whole.limit if by.limit is None else min(by.limit, look.whole.limit)
            elif by.limit is None:
                # Of a rebuild, more than the session holds now was perhaps never sent.
                by.limit = look.limit if look.now is None else look.whole.limit
        return by

    @staticmethod
    def way(record: dict, look: Look, values: Any = None) -> summaries.Way:
        """How the compact of `record` summarises: its outline, else an agent's run's by the settings `values` the compact is
        made with (`agent.summary_instructions`, WP-430) or a chat's, with the person's words after it;
        the share it keeps, else its reason's (`agent.summary.share_kept`) by the settings the session's last run had;
        its reason."""
        own, ask, keep = ((summaries.CHAT_OUTLINE, summaries.CHAT_ASK, summaries.CHAT_KEEP) if look.chat else
                          (words_of(values, SUMMARY_INSTRUCTIONS), summaries.ASK, summaries.KEEP))
        outline = summaries.outline_with(record.get('outline') or own, record.get('keepWords'), keep)
        settings = (look.last or {}).get('request', {}).get('settings') or {}
        reason = record.get('reason') or summaries.ASKED
        share = record['share'] if 'share' in record else summaries.share_kept(
            reason, {key: item['value'] for key, item in settings.items()})
        return summaries.Way(outline, ask, share, reason)

    def writer(self, record: dict, look: Look, values: Any, allowed: Any) -> tuple:
        """(the model a compact of `record` is to be written by, None for none; whether it is the one the settings `values`
        name): that one where the session may use it (`allowed(host id, model)`, `agent.summary.chosen`), else the session's
        own: the one its last agent's run, or the chat's last turn, asked, or the message it is made for is to ask."""
        own = _own(record, look)
        choice = summaries.chosen(values, own, allowed)
        if choice is None or not choice.allowed:
            return own, False
        host = self.app.storage.get_host(choice.target['hostId']) or {}
        return rec.target(choice.target['hostId'], choice.target['model'], host.get('name')), True

    def requests(self, record: dict, look: Look, target: Optional[dict], values: dict) -> int:
        """About how many requests a rebuild takes, as `look` found it, written by the model `target` with the settings
        `values`: worked out as they are made (`agent.summary.Passes`). The context of the session's own model is the log's;
        another's host is asked, for `HOST_SECONDS` at most, and where it cannot say, the session's own is to write."""
        if look.cut is None or look.whole is None:
            return 0
        whole, limit, most = _early(look.whole), look.whole.limit, None
        if target is not None and not summaries.same_model(look.target, target) and not any(
                named and (self.app.storage.get_host(named['hostId']) or {}).get('provider') == 'chatgpt'
                for named in (target, look.target)):
            cancel = Gio.Cancellable()
            timer = threading.Timer(HOST_SECONDS, cancel.cancel)
            timer.daemon = True
            timer.start()
            try:
                by = other_writer(self.app, SimpleNamespace(settings=values), target, None, cancel)
            except RequestCancelled:
                by = None
            finally:
                timer.cancel()
            if isinstance(by, summaries.Writer) and by.limit is not None:
                limit, most = by.limit, by.most
        return summaries.Passes(look.cut.older, whole, self.way(record, look, values)).count(limit, most)

    @staticmethod
    def undoable(details: dict, runs: Any) -> tuple:
        """(The latest summary of the session's `details` (`agent.summary.latest`) where a compact between runs made it, else
        None; whether it can be undone still: no run came after it but compacts, by the run store `runs`)."""
        found = summaries.latest(details)
        row = runs.get_run(found.task_id) if found is not None else None
        if found is None or row is None or row['kind'] != rec.COMPACT:
            return None, False
        return found, not runs.followed(found.task_id)

    def look(self, record: dict, details: dict, runs: Any) -> Look:
        """What the compact of `record` would do (`Look`), from the session's `details` (`RunStore.context_details`) and
        the logs in `runs`, the run store. Nothing is written and no host asked. What a result says of a task of a project's plan is left out, as the plan's notes are:
        the next run on that plan is given it anew. The line in place of a trimmed read of a plan is as the session's next run would be sent it (`agent.trimming.of_plans_elsewhere`)."""
        details = summaries.without_task_words(details)
        found = summaries.latest(details)
        rows = [row for row in map(runs.get_run, details['runs'])
                if row is not None and (row['kind'] in AGENT_KINDS or row['kind'] == CHAT)]
        if not rows:
            return Look(details, found, None)
        last = rows[-1]
        if last['kind'] == CHAT:
            unasked = not_asked_runs(details)
            rows = [row for row in rows if row['id'] not in unasked]
            return self._look_chat(record, details, found, rows, runs) if rows else Look(details, found, None)
        found = summaries.standing(found, lambda: runs.plan_document_cleared(last['session_id']))
        details = trimming.of_plans_elsewhere(details, lambda: runs.get_session(last['session_id'])['project_id']
                                              if presets.told_of_plans(last['request'], rec.profile_of(last['request'])) else None)
        whole, limit, target = self._whole(details, found, rows, runs)
        now = None
        if record.get('rebuild'):
            now, whole = whole.size.used, _full(
                whole, self._whole(details, None, rows, runs)[0], details if limit is None else None)
        made = Look(details, found, last, whole, limit, target, now=now)
        cut, older, least = summaries.older_part(details, found if now is None else None, None, _early(whole),
                                                 self.way(record, made).share)
        return replace(made, older=older, least=least, attached=_attached(cut), cut=cut)

    def _look_chat(self, record: dict, details: dict, found, rows: list, runs: Any) -> Look:
        """`look` of a chat, whose turns that asked their host are `rows`."""
        turn = record.get('turn')
        whole, limit, target, refused = self._chat_whole(details, found, rows, runs, turn)
        now = None
        if record.get('rebuild'):
            now, whole = whole.size.used, _full(
                whole, self._chat_whole(details, None, rows, runs)[0], details if limit is None and not refused else None)
        made = Look(details, found, rows[-1], whole, limit, target, refused=refused, now=now)
        if turn is not None and not self._due(turn, whole, found, rows[-1], runs):
            return replace(made, least=summaries.least_worth(whole.output, whole.limit))
        cut, older, least = summaries.older_part(details, found if now is None else None, None, _early(whole),
                                                 self.way(record, made).share)
        if refused and cut is not None:
            messages = [item.message for item in cut.kept if item.run_id == rows[-1]['id']]
            if whole.fixed + contexts.estimate(messages, page_tokens=whole.pages) * whole.scale > whole.limit:
                older = 0  # the refused turn alone is too large
        return replace(made, older=older, least=least, attached=_attached(cut), cut=cut)

    def _due(self, turn: dict, whole: summaries.Whole, found, last: dict, runs: Any) -> bool:
        """Whether a chat's Autocompact is to be made for the new message `turn`, with which its next request is `whole`: the
        chat has it on, the request reaches the share a request is warned of from, not by what every request holds alone,
        and it has grown enough since the last one (`agent.summary.grown_to`)."""
        db = self.app.storage.db
        session = runs.get_session(last['session_id'])
        # As a message from a window's tab gets them, whoever sent the last one.
        values = {key: item['value'] for key, item in db.settings.resolve_all('tab', session=session['settings']).items()}
        size = replace(whole.size, share=contexts.near_share(values))
        if not switched(values, CHAT_AUTOCOMPACT) or not size.near or summaries.fixed_alone(size, turn['fixed']):
            return False
        failed, since = _failed_since(last['session_id'], runs)
        if failed and since is None:
            return False
        return size.used >= summaries.grown_to(size, since if failed else summaries.left(found))

    def _chat_whole(self, details, found, rows, runs, turn=None) -> tuple:
        """(a chat's next request as a summary shortens it, the context of the model its last turn asked, None where not
        known, that model, whether that turn was refused as too long). A turn's own passages are no other's: they are
        counted only where it was refused, and may be sent again. With `turn` its next request is that new message's: the
        chat's messages, that message and what goes with it, for its model and its context."""
        target = {key: (turn or rows[-1]['request'])['target'][key] for key in ('hostId', 'model')}
        pages, given = self._sent_to(target, None)
        pages = pages or PAGE_TOKENS  # a model that reads no PDF is sent its text

        def size(details, found) -> int:
            messages = [item.message for item in summaries.sent(summaries.without(details, found), None, given=given)]
            if found is not None:
                messages.insert(0, summaries.note(found.text, found.truncated, prefix=summaries.CHAT_PREFIX))
            return contexts.estimate(messages, page_tokens=pages)
        now = size(details, found)
        measured = _chat_measured(rows, runs)
        fixed, scale, fewer, output, limit, refused, named, asked = 0, 1.0, 0, 0, None, False, None, None
        if measured is not None:
            ours, at = measured
            estimate = ours['contextEstimate']
            parts, output = estimate['parts'], estimate.get('output_allowance') or 0
            refused = ours.get('tooLong') is True and at[0] == rows[-1]['id']
            loads = _load_options(rows[-1]['request']).options
            before_last = next(row['request'] for row in rows if row['id'] == at[0])
            asked = {key: before_last['target'][key] for key in target}
            same = asked == target \
                and _load_options(before_last).options == loads
            limit = estimate.get('explicit_context') if same else loads.get('num_ctx')
            passages = parts.get('retrieval') or 0
            fixed = parts['system'] + parts['tools_schema'] + (passages if refused else 0)
            used = _held(ours) - (0 if refused else passages)
            if refused:
                named = named_limit(ours.get('error'))
                used = max(used, named or 0)  # the host counted at least as much; a context set or assumed says nothing of it
                limit = min((each for each in (limit, named) if each), default=None)
            before = _before(details, *at)
            then = size(before, summaries.latest(before))
            scale = max(1.0, (used - fixed) / then) if then > 0 else 1.0
            if counted_tokens(estimate) is not None and used < fixed + then <= fixed + now:
                fewer = used - fixed - then  # the host counted the last request at less than it is reckoned at
        if turn is not None:
            # Counted as the model counted its last request; the limit an earlier refusal named holds for it too.
            scale, refused = scale if asked == target else 1.0, False
            limit = min(turn['limit'], named or turn['limit']) if asked == target else turn['limit']
            fixed, output = turn['fixed'] + turn['tokens'], turn['output']
            fewer = fewer if asked == target else 0
        used = max(0, fixed + int(now * scale) + fewer)
        most = limit if limit is not None else used + output
        if refused:
            most = min(most, fixed + (used - fixed) * 3 // 4)
        size_now = contexts.Fullness(used, most if refused else limit, output, fixed + now)
        return summaries.Whole(size_now, fixed, output, most, None, given, pages, turns=True), limit, target, refused

    def _whole(self, details, found, rows, runs) -> tuple:
        """(the session's next request as a summary shortens it, the context of the model it was last measured for, None
        where not known, that model or None)."""
        figures, counted, at, when, target, omitted = self._measured(rows, runs)
        notes = told()
        before = _before(details, *at) if at is not None else None
        read = None  # whether the model reads a PDF: the last request says, where the session held one by then
        if omitted:
            read = False
        elif before is not None and any(contexts.pages(item.message) for item in
                                        summaries.sent(summaries.without(before, summaries.latest(before)), None, notes)):
            read = True
        pages, given = self._sent_to(target, read)

        def size(details, found) -> int:
            messages = [item.message for item in summaries.sent(summaries.without(details, found), None, notes, given)]
            if found is not None:
                messages.insert(0, summaries.note(found.text, found.truncated, plan=found.plan, plan_text=found.plan_text,
                                                  skills=found.skills, document=found.document, diagrams=found.diagrams))
            return contexts.estimate(messages, page_tokens=pages)
        now = size(details, found)
        fixed, scale, output, limit = 0, 1.0, 0, None
        if figures is not None and before is not None:
            then = size(before, summaries.standing(summaries.latest(before), lambda: _cleared_by(
                runs.plan_document_versions(rows[-1]['session_id']), when)))
            fixed = max(0, figures['estimate'] - then)
            used = max(figures.get('tokens') or 0, counted or 0)
            scale = max(1.0, (used - fixed) / then) if then > 0 else 1.0
            output, limit = figures.get('output') or 0, figures.get('limit')
        used = fixed + int(now * scale)
        size_now = contexts.Fullness(used, limit, output, fixed + now)
        return (summaries.Whole(size_now, fixed, output, limit if limit is not None else used + output, notes, given, pages),
                limit, target)

    def _measured(self, rows: list, runs: Any) -> tuple:
        """(the figures the newest measured request of the first agents of the runs `rows` was kept with (`CONTEXT`),
        what its host counted, where its reply began (its run's id, the sequence) and when, the model it was made of, whether PDFs
        were left out of it, for a model that reads none); where none was measured, None for each but the last run's
        model."""
        for row in reversed(rows):
            kept = runs.read_events(row['id'])
            begun = {}
            found = None
            for index, item in enumerate(kept):
                event = item['event']
                if not owners.mine(event):
                    continue
                if event['type'] == ev.TEXT_MESSAGE_START:
                    begun[event['messageId']] = item['sequence'], item['at']
                elif event['type'] == ev.TEXT_MESSAGE_END:
                    ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
                    if isinstance(ours.get(CONTEXT), dict) and type(ours[CONTEXT].get('estimate')) is int:
                        found = index, ours, begun[event['messageId']]
            if found is not None:
                index, ours, began = found
                counted = (ours.get('metrics') or {}).get('prompt_eval_count')
                return ours[CONTEXT], counted, (row['id'], began[0]), began[1], self._model(row, kept[:index]), \
                    ours.get('historyDocumentsOmitted')
        return None, None, None, None, self._model(rows[-1], runs.read_events(rows[-1]['id'])), None

    def _model(self, row: dict, kept: list) -> Optional[dict]:
        """The model the run `row` asked, by its log `kept`: the one a stretch was asked of last where the log says
        (`agent.loop.kept_caller`), else its record's, else the one the role orchestrator is bound to for it; None."""
        run = _Earlier(None, row, kept)
        named = row['request'].get('target')
        if named is None:
            bound = self.app.executor.role(run, ORCHESTRATOR)
            named = {'hostId': bound[0], 'model': bound[1]} if bound is not None else {'hostId': None, 'model': None}
        caller = kept_caller(run, named)
        return {'hostId': caller.host_id, 'model': caller.model} if caller.host_id is not None else None

    def _sent_to(self, target: Optional[dict], read: Optional[bool]) -> tuple:
        """(a PDF page's tokens, what the host of `target` is given of what the replies carried): nothing of it where the
        host is not there any more. `read`: whether the model was sent the session's PDFs, as its last request says; None
        where none was there to send, and it is then the loop's own rule (`chat_run.page_figure`) by the details the
        catalog holds, or by none, which its type answers for: no host is asked."""
        host = self.app.storage.get_host(target['hostId']) if target is not None else None
        try:
            connection = self.app.connection(host) if host else None
        except ValueError:
            connection = None  # an address that is no address
        if connection is None or target is None:
            return 0, lambda messages: carried_for(messages, Capabilities(), None, None, None)
        if connection.kind == 'chatgpt':
            # A dry run has no permission, even to read a cached catalogue.
            pages = connection.capabilities.page_tokens if read is not False else 0
        elif read is None:
            pages = page_figure(connection, self.app.services.catalog.cached_details(connection, target['model']))
        else:
            pages = connection.capabilities.page_tokens if read else 0
        return pages, lambda messages: carried_for(
            messages, connection.capabilities, connection.host_id, connection.kind, target['model'],
            getattr(connection, 'registration', None))

    def _beside(self, context, look: Look, row: dict, cut, fits) -> summaries.Beside:
        """The plan, the plan document, the diagrams and the skills that go with the summary, as an agent's run keeps them; `row` is
        the session's last agent's run. A chat's has none."""
        if look.chat:
            return summaries.Beside()
        runs, agent = self.app.engine.run_store, self.agent
        last = _Earlier(context, row, runs.read_events(row['id']))
        inside = cut.task_id or cut.kept[0].run_id  # the run the cut falls in, or before
        run = last if inside == last.task_id else _Earlier(context, runs.get_run(inside), runs.read_events(inside))
        target = look.target or {'hostId': None, 'model': None}
        reads = SimpleNamespace(tools=agent.tool_set(last.request),
                                caller=Caller(target['hostId'], target['model'], None, look.limit))
        plan = agent._kept_plan(run, look.details, cut, look.found)
        document, more = agent._kept_document(run, reads, cut)
        if document is not None and run.plan_document(document['version']) is None:
            document, more = None, {}  # the line of a finished plan, given from the log alone
        diagrams = agent._kept_diagrams(run, reads, cut)
        skills = agent._kept_skills(last, reads, look.details, cut, look.found,
                                    lambda skills: fits(summaries.Beside(plan, document, skills, diagrams=diagrams)))
        return summaries.Beside(plan, document, skills, plans.kept_gave(plan, more), diagrams)


def _chat_measured(rows: list, runs: Any) -> Optional[tuple]:
    """(what the newest reply's end that kept its request's estimate says, where that reply began: its run's id and the
    sequence) of a chat's turns `rows`; None for none."""
    for row in reversed(rows):
        begun, found = {}, None
        for item in runs.read_events(row['id']):
            event = item['event']
            if event['type'] == ev.TEXT_MESSAGE_START:
                begun[event['messageId']] = item['sequence']
            elif event['type'] == ev.TEXT_MESSAGE_END:
                ours = (event.get('metadata') or {}).get(ev.TUREEN) or {}
                if isinstance(ours.get('contextEstimate'), dict):
                    found = ours, (row['id'], begun[event['messageId']])
        if found is not None:
            return found
    return None


def _held(ours: dict) -> int:
    """The tokens the request of a chat's reply held, by what the reply's end keeps (`_chat_measured`): the host's count of
    it before it was sent (`chat_run.counted`), else the higher of its estimate and what the host counted with the reply."""
    tokens = counted_tokens(ours['contextEstimate'])
    return tokens if tokens is not None else max(ours['contextEstimate']['text_tokens'],
                                                 (ours.get('metrics') or {}).get('prompt_eval_count') or 0)


def _load_options(request: dict) -> WireOptions:
    """What the `request` of a run says of how its model is loaded: its context size and how long it stays loaded, which a
    summary's request to the same model is sent too, so that a host that sets them per request (Ollama) neither loads it
    anew nor cuts what was fitted to that size. Not its sampling, its output cap, its format, its thinking or its tools:
    those are of the turn's reply. An agent's record holds neither: its model's size is the settings' (`with_sizes`)."""
    options = request.get('options') or {}
    return WireOptions(options={'num_ctx': options['num_ctx']} if options.get('num_ctx') else {},
                       keep_alive=request.get('keepAlive'))


def _turn_options(turn: dict) -> WireOptions:
    """How the model of a new message (`turn`) is to be loaded, as `_load_options` says it of a run's."""
    return WireOptions(options={'num_ctx': turn['contextSize']} if turn.get('contextSize') else {},
                       keep_alive=turn.get('keepAlive'))


def _failed_since(session_id: str, runs: Any) -> tuple:
    """(whether the chat's newest compact failed or was stopped, the tokens of the first turn sent since, None for none),
    by its newest `LOOKED` runs; one undone (WP-342), and what undid it, are passed over, as never made."""
    since: list = []
    undone: set = set()
    for row in runs.list_runs(session_id, limit=LOOKED)[0]:
        if row['kind'] == CHAT:
            since.append(row)
        elif row['kind'] == rec.COMPACT and row['state'] in rec.TERMINAL:
            if row['state'] == rec.COMPLETED:
                gone = undone_by(kept['event'] for kept in runs.read_events(row['id']))
                if gone is not None:
                    undone.add(gone)
                elif row['id'] not in undone:
                    break
                continue
            sent = next((found for found in (_chat_measured([turn], runs) for turn in reversed(since)) if found), None)
            return True, _held(sent[0]) if sent is not None else None
    return False, None


def undone_by(events: Any) -> Optional[str]:
    """The run of the compact the run of `events` undid (`events.COMPACT_UNDONE`); None for any other run."""
    return next((event['value']['taskId'] for event in events
                 if event['type'] == ev.CUSTOM and event.get('name') == ev.COMPACT_UNDONE), None)


def _own(record: dict, look: Look) -> Optional[dict]:
    """The session's own model for the compact of `record`: its message's (`turn`), else the last one asked (`Look.target`)."""
    turn = record.get('turn')
    return turn['target'] if turn is not None else look.target


def _attached(cut) -> bool:
    """Whether the older part of `cut` holds pictures, PDFs or attached texts."""
    return cut is not None and any(item.message.get(key) for item in cut.older
                                   for key in ('images', 'documents', 'texts'))


def _early(whole: summaries.Whole) -> summaries.Whole:
    """`whole` as a compact is worked out for it: no request here fails to fit, so for no more than the session holds
    (`agent.summary.early_limit`)."""
    return replace(whole, limit=summaries.early_limit(whole.size))


def _full(now: summaries.Whole, whole: summaries.Whole, details: Optional[dict]) -> summaries.Whole:
    """`whole`, the session's next request as it would be with no summary, within the context of the one it has `now`; with
    `details`, the session's, where that context is not known: then the most its requests held stands for it, now or before
    one of its summaries was made, as their records say."""
    before = [event['ours'].get('tokens') for event in details['events'] if event.get('name') == ev.SUMMARY
              and owners.mine(event) and isinstance(event.get('ours'), dict)] if details is not None else []
    limit = max(now.limit, *(tokens['before'] + now.output for tokens in before
                             if isinstance(tokens, dict) and type(tokens.get('before')) is int), 0)
    return replace(whole, limit=limit, size=replace(whole.size, limit=limit))


def _over_budget(context: Any, spent: Spent) -> Optional[str]:
    """Why a rebuild goes no further, where what its requests cost has passed the session's cost budget; None for no
    budget, for less, and where no host said what they cost."""
    over = policy.budget_limit(context.settings, context.profile, spent.cost, 0)
    if over is None or spent.cost is None:
        return None
    return _('The compact has spent ${0}, more than the cost budget of ${1}, so it was ended. The earlier summary stays in '
             'use.').format(amount(Decimal(str(spent.cost))), amount(Decimal(str(over.value))))


def _cleared_by(versions: list, at: float) -> bool:
    """Whether the session's plan document of `versions` (newest first) stood cleared at the time `at`."""
    newest = next((row for row in versions if not row['superseded'] and row['at'] <= at), None)
    return newest is not None and not newest['size']


def _before(details: dict, run_id: str, sequence: int) -> dict:
    """`details` as they were before the event `sequence` of the run `run_id`: the runs before it whole, and of it what
    came before."""
    order = {each: number for number, each in enumerate(details['runs'])}
    place, known = order[run_id], summaries.sequences(details)
    events, reached = [], False
    for event in details['events']:
        reached = reached or (event['run_id'] == run_id and event['sequence'] >= sequence)
        if not reached:
            events.append(event)
    messages = [row for row in details['messages'] if order[row['run_id']] < place
                or (row['run_id'] == run_id and known[row['uid']] < sequence)]
    return dict(details, messages=messages, events=events)


__all__ = ['KEEP', 'CompactKind', 'Look', 'undone_by']
