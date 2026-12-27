"""The prompts of outside MCP servers where a message is written (step 17, WP-368): which there are for the `/` list
(`skill_completion`), what one that is taken puts into the message, and what goes beside it. The form for a prompt's
arguments (`prompt_dialog`) is loaded as it is opened.

Nothing of a prompt is kept once it is taken: its text is the person's, to change and to send, as whatever they typed."""
from gettext import gettext as _
from typing import Any, Callable, Dict, List

from .. import attached_text
from ..engine.artifacts import read_whole
from ..engine.errors import ServerReadError
from ..notifications import plain
from . import feedback

# The most prompts offered at once, as of skills; and what a list of things left out takes at most, in characters.
OFFERS = 8
LEFT_MOST = 300


def label_of(prompt: dict) -> str:
    """What a prompt is called in the list: its server and its name."""
    return f'{prompt["serverName"]}:{prompt["name"]}'


def error_words(prompt: dict, error: Exception) -> str:
    """Why a prompt was not taken, for a person: a server's own words said to be its."""
    if isinstance(error, ServerReadError) and (error.data or {}).get('code') == 'refused':
        return _('The server {name} said: {words}').format(name=prompt['serverName'], words=error)
    return str(error) or _('Error occurred.')


class ServerPrompts:
    """The prompts for `composer` (a `ChatInput`), of the servers its `ServerButton` found (`source`). `attaches`: whether its
    message takes attachments. `changed` is called whenever there are others to offer."""

    def __init__(self, composer: Any, source: Any, directory: Any, engine: Any, attaches: bool) -> None:
        self.composer, self.source, self.directory, self.engine = composer, source, directory, engine
        self.attaches = attaches
        self.changed: Callable[[], None] = lambda: None
        self._found: Dict[str, List[dict]] = {}  # a server's id -> its prompts, as last listed
        self._asking: Dict[str, Callable[[], None]] = {}  # a server's id -> what gives its list up
        self.wanted = False  # whether a name is being typed (`need`)
        self._asked: set = set()  # the servers asked for it: each once, as one that fails is told of as changed
        source.heard = self._servers_changed

    @property
    def here(self) -> bool:
        """Whether there is a server that may be asked for its prompts."""
        return bool(self.source.servers)

    def _servers_changed(self) -> None:
        there = {server['id'] for server in self.source.servers}
        for gone in set(self._asking) - there:
            self._asking.pop(gone)()
        if self.wanted:
            self._ask_all()
        if set(self._found) - there:
            self._found = {server_id: found for server_id, found in self._found.items() if server_id in there}
            self.changed()

    def need(self) -> None:
        """A name is being typed: as it is begun each server is asked for its prompts, side by side, and those it gave before
        stand meanwhile. The engine asks a server again only where its list is no longer fresh."""
        if not self.wanted:
            self.wanted, self._asked = True, set()
            self._ask_all()

    def _ask_all(self) -> None:
        for server in self.source.servers:
            if server['id'] not in self._asked:
                self._asked.add(server['id'])
                if server['id'] not in self._asking:
                    self._ask(server['id'])

    def _ask(self, server_id: str) -> None:
        def answered(found, error) -> None:
            self._asking.pop(server_id, None)
            if error is None:
                prompts = found['prompts']
            elif isinstance(error, ServerReadError) and (error.data or {}).get('code') in ('off', 'notOffered'):
                prompts = []
            else:
                return  # what it gave before stands, and says why as it is taken
            if prompts != self._found.get(server_id, []):
                self._found[server_id] = prompts
                self.changed()
        self._asking[server_id] = self.directory.ask_server(server_id, self.engine.list_server_prompts, {'id': server_id},
                                                            answered)

    def names(self, typed: str) -> List[tuple]:
        """The prompts whose `server:prompt` begins with `typed` or whose own name does, then those that hold it, case aside,
        each (its label, its description or title, itself), `OFFERS` at most."""
        typed = typed.casefold()
        begin: list = []
        hold: list = []
        for server in self.source.servers:
            for prompt in self._found.get(server['id'], ()):
                label = label_of(prompt)
                offer = (label, prompt['description'] or prompt['title'], prompt)
                if any(name.casefold().startswith(typed) for name in (label, prompt['name'])):
                    begin.append(offer)
                elif typed in label.casefold():
                    hold.append(offer)
        return [*begin, *hold][:OFFERS]

    def get(self, prompt: dict, arguments: dict, done: Callable[[Any, str], None]) -> Callable[[], None]:
        """Ask the server for what `prompt` puts into the message: `done(found, words)`, `words` why it gave nothing. Returns
        what gives it up."""
        engine = self.engine

        def got(params: dict) -> dict:
            made = engine.get_server_prompt(params)
            for each in made['attachments']:
                each['data'], _media = read_whole(engine, each['artifactId'])
            return made
        return self.directory.ask_server(
            prompt['serverId'], got, {'id': prompt['serverId'], 'name': prompt['name'], 'arguments': arguments,
                                      'attach': self.attaches},
            lambda found, error: done(found, '' if error is None else plain(error_words(prompt, error))))

    def suggest(self, prompt: dict, argument: str, value: str, done: Callable[[list], None]) -> Callable[[], None]:
        """Ask what `argument` may be, begun with `value`: `done(values)`. Returns what gives it up."""
        return self.directory.ask_server(
            prompt['serverId'], self.engine.complete_server_prompt,
            {'id': prompt['serverId'], 'name': prompt['name'], 'argument': argument, 'value': value},
            lambda found, error: done([] if error is not None else found['values']))

    def attach(self, prompt: dict, found: dict) -> None:
        """Attach what goes beside a prompt's text, and say what was left out, and why where that is known."""
        left, reasons = list(found['leftOut']), []
        for each in found['attachments']:
            if each['kind'] == 'image' and self.composer.image_support is False:
                words = _('This model does not support images.')
            else:
                words = self.composer.attach_served(each['kind'], each['data'], attached_text.Served(
                    plain(each['name']), plain(prompt['serverName']), each['address'], each['size']))
            if words:
                left.append(each['name'])
                reasons.append(words)
        if left:
            what = plain(', '.join(dict.fromkeys(left)))
            what = what if len(what) <= LEFT_MOST else what[:LEFT_MOST - 1].rstrip() + '…'
            feedback.toast(self.composer, ' '.join([_('Left out of the prompt: {what}.').format(what=what),
                                                    *dict.fromkeys(reasons)]))

    def close(self) -> None:
        """The tab is going: nothing more is asked."""
        for stop in self._asking.values():
            stop()
        self._asking = {}
        self._found = {}
        self.source.heard = None
        self.changed = lambda: None
