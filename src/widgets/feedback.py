"""Shared clipboard and nonblocking feedback actions, and a window's or dialog's jobs ended with it."""
from gettext import gettext as _
import weakref
from gi.repository import Adw, Gio, GLib


def toast(widget, message):
    """Show `message` as plain text (a file's name may hold `&` or `<`): no caller passes markup."""
    root = widget.get_root()
    overlay = getattr(root, 'toast_overlay', None)
    if overlay is not None:
        overlay.add_toast(Adw.Toast(title=message, use_markup=False))


def copy_text(widget, text):
    widget.get_clipboard().set(text)
    toast(widget, _('Copied'))


class ViewRequests:
    """Cancel a window's or dialog's jobs and suppress deliveries after it closes."""
    def __init__(self, window):
        self.closed = False
        self._cancellables = weakref.WeakSet()
        window.connect('closed' if isinstance(window, Adw.Dialog) else 'close-request', self.close)
        window.connect('destroy', self.close)

    def new_cancel(self):
        cancel = Gio.Cancellable()
        self._cancellables.add(cancel)
        if self.closed:
            cancel.cancel()
        return cancel

    def close(self, *args):
        self.closed = True
        for cancel in list(self._cancellables):
            cancel.cancel()
        return False

    def deliver(self, fn, *args, cancellable=None):
        def dispatch():
            if not self.closed and (cancellable is None or not cancellable.is_cancelled()):
                fn(*args)
            return False
        GLib.idle_add(dispatch)
