"""What an API key may be, checked where it is typed and again where it is kept. No message holds a key."""
from gettext import gettext as _


class CredentialError(Exception):
    """A recoverable credential or keyring error; never includes secret values."""


def check_key(key):
    """The key without the spaces around it; CredentialError for one that holds anything but printable ASCII."""
    key = key.strip()
    if not key or any(ord(char) < 33 or ord(char) > 126 for char in key):
        raise CredentialError(_('Enter a valid API key.'))
    return key
