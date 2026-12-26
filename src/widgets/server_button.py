"""Attach from a Server (step 17, WP-367): the composer's second button, shown while there is an outside MCP server whose
resources may be read, and what choosing one there does. The dialog itself (`server_resources`) is loaded as it is opened."""
from gettext import gettext as _
from typing import Any, Callable, Optional


def resource_line(served) -> str:
    """What stands in an agent's message for a resource chosen (`attached_text.Served`): a line for its model, which opens
    it with `read_resource`."""
    name, server = (' '.join(words.split()) for words in (served.name, served.server))
    return f'Resource "{name}" of the server {server}: {"".join(served.address.splitlines())}'


class ServerButton:
    """The button of `composer` (`ChatInput.server_button`): the servers are asked for as the composer is shown and each
    time a server changes (`servers/resources`, which asks none of them). What is chosen is attached to the message, or,
    with `inserts`, written into it as a line of its own. `dialog` is the one open."""

    def __init__(self, composer: Any, directory: Any, engine: Any, inserts: bool = False) -> None:
        self.composer, self.directory, self.engine, self.inserts = composer, directory, engine, inserts
        self.servers: list = []
        self.dialog: Any = None
        self._asked, self._closed = 0, False
        if inserts:
            composer.inserts_resources = True
            composer.update_capability_controls()
        composer.server_button.connect('clicked', lambda _button: self.open())
        self._shown = composer.connect('map', lambda *_args: self.read())
        self._heard: Optional[Callable] = directory.connect('servers', lambda *_args: self.read())

    def read(self) -> None:
        """Read which servers there are to read from; the button is shown while there is one."""
        if self._closed or self.engine is None:
            return
        self._asked += 1
        asked = self._asked

        def answered(found, error) -> None:
            if self._closed or asked != self._asked:
                return
            self.servers = [] if error is not None else found['servers']
            self.composer.server_button.set_visible(bool(self.servers))
        self.directory.call(self.engine.list_server_resources, answered, {})

    def open(self) -> None:
        from .server_resources import ServerResourcesDialog
        if self.dialog is not None or not self.servers:
            return
        dialog = self.dialog = ServerResourcesDialog(self.directory, self.engine, self.servers)
        if self.inserts:
            dialog.offer_insert(self._insert)
        else:
            dialog.offer_attach(self._attach, self._refusal)

        def closed(*_args) -> None:
            self.dialog = None
        dialog.connect('closed', closed)
        dialog.present(self.composer)

    def _refusal(self, kind: str) -> str:
        """Why the composer takes no attachment of `kind` now, or ''."""
        return _('This model does not support images.') if kind == 'image' and self.composer.image_support is False else ''

    def _attach(self, found) -> str:
        return self.composer.attach_served(found.kind, found.data, found.served)

    def _insert(self, served) -> None:
        """Write the line at the cursor of the message, on a line of its own."""
        entry = self.composer.entry
        buffer = entry.view.get_buffer()
        at = buffer.get_iter_at_mark(buffer.get_insert())
        selected = buffer.get_selection_bounds()
        start, end = selected if selected else (at, at.copy())
        before = '' if start.starts_line() else '\n'
        after = '' if end.ends_line() and not end.is_end() else '\n'
        entry.insert_text(f'{before}{resource_line(served)}{after}')
        entry.grab_focus()

    def close(self) -> None:
        """The tab is going: nothing more is read, and an open dialog closes, with what it waits for."""
        self._closed = True
        if self._heard is not None:
            self._heard()
            self._heard = None
            self.composer.disconnect(self._shown)
        if self.dialog is not None:
            self.dialog.force_close()
