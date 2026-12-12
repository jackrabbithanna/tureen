"""The window's state in GSettings: its size, whether it is maximized, and whether its sidebar is shown.

Only the window reads these and losing them costs nothing, so they are kept apart from the database.
Without the schema installed, as in a run from the build tree, the window opens at its defaults and saves nothing.
"""
import logging
from gi.repository import Gio

SCHEMA = 'io.github.jackrabbithanna.Tureen'
# The keys bound straight to the window's properties of the same meaning.
WINDOW_KEYS = (('window-width', 'default-width'), ('window-height', 'default-height'),
               ('window-maximized', 'maximized'))

log = logging.getLogger(__name__)


def window_settings(source=None):
    """The window's settings, or None when the schema is not installed.

    Looked up first: Gio.Settings.new ends the process for a schema it cannot find."""
    source = source or Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(SCHEMA, True) if source is not None else None
    if schema is None:
        log.warning('The settings schema %s is not installed; the window opens at its defaults and saves nothing',
                    SCHEMA)
        return None
    return Gio.Settings.new_full(schema, None, None)
