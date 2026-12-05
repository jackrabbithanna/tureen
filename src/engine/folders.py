"""Tureen's own calls on the folders the user grants the agent (step 7, WP-171), as the engine makes them in process:
the list, and granting, changing and forgetting one (`agent_folders`).

Any client may list; only a window that is not marked may grant, change or forget (`calls.OWN_ACCESS`), as it does
outside servers. These are the calls that take and give a file path: a folder's, resolved as the daemon sees it. A
folder that may not be granted is refused with `FolderRefusedError`, its reason in `data.reason`
(`agent_folders.REASONS`): `home` asks for the second confirmation, which `folders/add` then carries as
`homeConfirmed`. A folder's environment values come in as text only: a secret one, kept in the keyring, comes with
the command's environment (WP-175)."""
from gettext import gettext as _
from typing import Any, Optional

from ..agent_folders import UNFIT, FolderNotFound, FolderRefused
from . import own
from . import records as rec
from .errors import FolderNotFoundError, FolderRefusedError, invalid

# A folder's fields as a call names them, and as its row does.
FIELDS = {'trust': 'trust', 'network': 'network', 'environment': 'environment', 'binds': 'binds'}


def folder(row: dict) -> dict:
    """A granted folder's record from its row."""
    return {'id': str(row['id']), 'path': row['path'], 'trust': row['trust'], 'network': row['network'],
            'environment': row['environment'], 'binds': row['binds'], 'addedBy': row['added_by'],
            'addedRef': row['added_ref'], 'addedAt': rec.timestamp(row['added_at'])}


def _refused(exc: FolderRefused):
    if exc.reason == UNFIT:
        return invalid(str(exc), (exc.field,))
    return FolderRefusedError(str(exc), {'reason': exc.reason})


def _id(text: str) -> Optional[int]:
    return int(text) if text.isascii() and text.isdigit() else None


class FolderCalls(own.Part):
    """The engine's calls on the granted folders (`Engine` is made of this)."""

    def list_folders(self, params: Any = None) -> dict:
        """`folders/list`: every granted folder, by path."""
        own.params('folders/list', self._in(params or {}))
        return self._out({'folders': [folder(row) for row in self.folder_store.folders()]})

    def add_folder(self, params: Any) -> dict:
        """`folders/add`: grant a folder, resolved; the folder. Refused, in words, where it may not be granted;
        the home folder, or one that holds it, only with `homeConfirmed`."""
        params = own.params('folders/add', self._in(params))
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        store = self.folder_store
        try:
            row = self.write(lambda: store.add(params['path'], home_confirmed=params.get('homeConfirmed') is True,
                                               **fields))
        except FolderRefused as exc:
            raise _refused(exc) from None
        return self._out(folder(row))

    def update_folder(self, params: Any) -> dict:
        """`folders/update`: change what is given of a folder (its binds whole); the folder."""
        params = own.params('folders/update', self._in(params))
        found = _id(params['id'])
        fields = {column: params[name] for name, column in FIELDS.items() if name in params}
        store = self.folder_store
        try:
            if found is None:
                raise FolderNotFound(params['id'])
            folder_id = found
            row = self.write(lambda: store.update(folder_id, fields))
        except FolderNotFound:
            raise FolderNotFoundError(_('This folder is no longer granted.'), {'id': params['id']}) from None
        except FolderRefused as exc:
            raise _refused(exc) from None
        return self._out(folder(row))

    def remove_folder(self, params: Any) -> dict:
        """`folders/remove`: forget a granted folder, with its binds; whether there was one."""
        params = own.params('folders/remove', self._in(params))
        found = _id(params['id'])
        if found is None:
            return self._out({'removed': False})
        folder_id, store = found, self.folder_store
        return self._out({'removed': bool(self.write(lambda: store.remove(folder_id)))})
