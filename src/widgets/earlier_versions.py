"""The earlier versions of a chat's turn: the turns a current one took the place of (`reader.replaced_runs`), read
only, in a dialog of their own, newest first, each under when it was asked.

The chat draws its current turns alone; under a turn that replaced others stands a line saying how many
(`line_words`), a flat button that opens this dialog. Each version is drawn as the chat draws a turn: the question
in its bubble with its images, then each reply in the chat's bubble, its host and model, its reasoning, its text,
how it ended and its figures. Nothing can be sent from here: the dialog has a Close button, and no composer, no
Retry, no Edit; a reply's Copy Answer copies to the clipboard alone, as it does in the chat.

What a version holds is given whole by the chat (`ChatTab.show_earlier`); the time it was asked is given later, as
the run's row is read on a worker (`asked`), in the words the Activity window and `tureen history` use
(`run_words.when`).
"""
from gettext import gettext as _, ngettext
from typing import Callable, Optional

from gi.repository import Adw, Gtk, Pango

from ..bubbles import AiBubble
from ..run_words import when
from .decision_images import load

# The side an attached image is shown at, at most, as the chat shows it.
IMAGE_SIDE = 200


def line_words(count: int) -> str:
    """What the line under a turn that replaced others says."""
    return ngettext('{0} earlier version', '{0} earlier versions', count).format(count)


class EarlierVersions:
    """The dialog. `versions` are newest first, each a dict: `taskId`, `question` and `images` (artifact ids),
    `replies` (each `text`, `thinking` and `metadata`, a reply's end as the bubble reads it), `model`, `host`,
    `format` and `show_stats`. `read(artifact_id)` gives an image's bytes and `submit` runs it on a worker."""

    def __init__(self, versions: list, read: Optional[Callable] = None, submit: Optional[Callable] = None) -> None:
        self.dialog = Adw.Dialog(title=_('Earlier Versions'), content_width=560, content_height=640)
        self.headings: dict = {}
        self.versions: list = []  # (task id, the box that draws it), newest first
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        for version in versions:
            drawn = self._version(version, read, submit)
            self.versions.append((version['taskId'], drawn))
            box.append(drawn)
        self.close_button = Gtk.Button(label=_('Close'))
        self.close_button.connect('clicked', lambda _button: self.dialog.close())
        header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
        header.pack_end(self.close_button)
        toolbar = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, vexpand=True,
                                                             hscrollbar_policy=Gtk.PolicyType.NEVER))
        toolbar.add_top_bar(header)
        self.dialog.set_child(toolbar)

    def _version(self, version: dict, read, submit) -> Gtk.Box:
        drawn = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading = Gtk.Label(xalign=0, wrap=True, css_classes=['heading'])
        self.headings[version['taskId']] = heading
        drawn.append(heading)
        question = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.END, css_classes=['user-bubble'])
        images = version.get('images') or []
        if images:
            row = Gtk.Box(spacing=6, halign=Gtk.Align.END)
            for artifact_id in images:
                picture = Gtk.Picture(content_fit=Gtk.ContentFit.SCALE_DOWN, can_shrink=True)
                picture.set_size_request(IMAGE_SIDE, IMAGE_SIDE)
                row.append(picture)
                if read is not None and submit is not None:
                    load(artifact_id, lambda seen, picture=picture: picture.set_paintable(seen.texture if seen else None),
                         submit, lambda artifact_id=artifact_id: read(artifact_id))
            question.append(row)
        for words in version.get('texts') or []:  # what a server gave, by where it came from
            question.append(Gtk.Label(label=words, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0,
                                      css_classes=['dim-label']))
        if version.get('question'):
            question.append(Gtk.Label(label=version['question'], wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                                      xalign=0, selectable=True))
        drawn.append(question)
        for reply in version.get('replies') or []:
            bubble = AiBubble(model_name=version.get('model'), output_format=version.get('format'),
                              host_name=version.get('host'))
            bubble.append_thinking(reply.get('thinking') or '')
            bubble.append_text(reply.get('text') or '')
            bubble.show_response_metadata(reply.get('metadata') or {}, version.get('show_stats', True))
            drawn.append(bubble)
        return drawn

    def asked(self, task_id: str, created_at) -> None:
        """When a version was asked, once its run's row is read: a time, or nothing for a row not read."""
        heading = self.headings.get(task_id)
        said = when(created_at) if created_at is not None else ''
        if heading is not None and said:
            heading.set_text(_('Asked at {0}').format(said))

    def present(self, parent: Gtk.Widget) -> None:
        self.dialog.present(parent)

    def close(self) -> None:
        self.dialog.close()
