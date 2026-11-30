"""Every setting Tureen declares, as one registry: the shared policy's (`settings_policy`) and the application's own.
Read by the store, which checks each value against it, and by Preferences, which shows it."""
from gettext import gettext as _

from . import settings_policy
from .settings_descriptors import Descriptor, Registry

DEFAULT_MODEL = Descriptor('default_model', 'text', None, nullable=True,
                           label=lambda: _('Default model'),
                           help=lambda: _('The model commands and quick ask use on the default host.'))
DESCRIPTORS = (DEFAULT_MODEL,)


def default_registry():
    """The descriptors of every part that declares settings."""
    return Registry(settings_policy.DESCRIPTORS, DESCRIPTORS)
