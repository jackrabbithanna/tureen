"""Every setting Tureen declares, as one registry: the shared policy's (`settings_policy`) and the application's own.
Read by the store, which checks each value against it, and by Preferences, which shows it."""
from gettext import gettext as _

from . import settings_policy
from .settings_descriptors import ACTIVITY, Descriptor, Registry

DEFAULT_MODEL = Descriptor('default_model', 'text', None, nullable=True,
                           label=lambda: _('Default model'),
                           help=lambda: _('The model commands and quick ask use on the default host.'))
# The activity record (step 3, WP-88): whether a command's session is kept when it does not say (`--save`,
# `--no-log`), read by the daemon as the run starts; and how long the activity's sessions are kept, read by the
# daemon's sweep (`engine.sessions`), 0 for ever.
RECORD_COMMANDS = 'activity.record_commands'
KEEP_DAYS = 'activity.keep_days'
# The most days `KEEP_DAYS` takes: ten years.
MOST_DAYS = 3650
DESCRIPTORS = (
    DEFAULT_MODEL,
    Descriptor(RECORD_COMMANDS, 'switch', True,
               label=lambda: _('Record commands'),
               help=lambda: _('Keep what each command did in the activity, apart from the history. A command run '
                              'with --save is kept in the history all the same.'),
               group=ACTIVITY, shown=True),
    Descriptor(KEEP_DAYS, 'number', 30, integer=True, minimum=0, maximum=MOST_DAYS,
               label=lambda: _('Keep activity for (days)'),
               help=lambda: _('How long commands and tool runs are kept before they are removed. 0 keeps them '
                              'for ever.'),
               group=ACTIVITY, shown=True),
)


def default_registry():
    """The descriptors of every part that declares settings."""
    return Registry(settings_policy.DESCRIPTORS, DESCRIPTORS)
