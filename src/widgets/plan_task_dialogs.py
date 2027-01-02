"""Two looks at the tasks of a project's plan, over its window (step 25, WP-469): which of them changed since the person approved a version of its document (`SinceDialog`), and the text of a task's section as it
was when the task was done beside that of now (`SectionDialog`). Every text is shown as it is written, as plain text with nothing hidden."""
from gettext import gettext as _
import time
from typing import List, Optional

from gi.repository import Adw, Gtk

from .. import line_diff
from ..plan_sections import FOUND, Sections
from .json_view import DiffList
from .timeline import visible, visible_line
from .writing_in_place import said, words_label

# How long two texts of a section are compared, in seconds.
SECONDS = 2.0


def _framed(dialog: Adw.Dialog, content: Gtk.Widget) -> None:
    view = Adw.ToolbarView(content=content)
    view.add_top_bar(Adw.HeaderBar())
    dialog.set_child(view)


class SinceDialog(Adw.Dialog):
    """The tasks of `plan` that changed since the approval, by what was done to them (`approved.changed`)."""

    def __init__(self, plan: dict) -> None:
        super().__init__(title=_('Tasks Changed Since'), content_width=460)
        tasks = {task['number']: task for key in ('tasks', 'tasksOut') for task in plan[key]}
        about = words_label('dim-label')
        said(about, _('A task keeps no words from before: each is shown as it is now.'))
        self.groups: List[tuple] = []  # each group's title and the lines under it, for tests
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(about)
        # Translators: these four stand over the tasks of a plan that changed since the person approved it.
        for key, title in (('added', _('Added')), ('takenOut', _('Taken Out')), ('reworded', _('Reworded')), ('otherSection', _('Given Another Section'))):
            lines = [self._line(tasks[number], key == 'otherSection') for number in plan['approved']['changed'][key] if number in tasks]
            if lines:
                self.groups.append((title, lines))
                head = words_label('heading', accessible_role=Gtk.AccessibleRole.HEADING)
                said(head, title)
                box.append(head)
                for line in lines:
                    label = words_label()
                    said(label, line)
                    box.append(label)
        _framed(self, Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True))

    @staticmethod
    def _line(task: dict, section: bool) -> str:
        """The task's number and words, and where its `section` is another its name, None for one that was taken away."""
        line = f'{task["number"]}. {visible(task["text"])}'
        if section:
            kept = task['section']
            line = '\n'.join([line, _('Its section is now: {section}').format(section=visible_line(kept['section']['words']) if kept is not None else _('None'))])
        return line


def section_then_and_now(before: str, now: str, kept: dict, name_before: str, name_now: str) -> Optional[str]:
    """The section `kept` in one text of a document and in another, as a diff with all of its lines; None where it cannot be told apart in one of them. On a worker."""
    found = []
    for text in (before, now):
        sections = Sections(text)
        state, section = sections.find(kept)
        if state != FOUND or section is None:
            return None
        found.append(sections.whole(section).split('\n'))
    old, new = found
    try:
        changes = line_diff.opcodes(old, new, time.monotonic() + SECONDS)
    except line_diff.Late:  # the one whole, and then the other
        changes = [('replace', 0, len(old), 0, len(new))]
    lines = [f'--- {name_before}', f'+++ {name_now}', f'@@ -1,{len(old)} +1,{len(new)} @@']
    for tag, old_from, old_to, new_from, new_to in changes:
        if tag == 'equal':
            lines += [f' {line}' for line in old[old_from:old_to]]
        else:
            lines += [*(f'-{line}' for line in old[old_from:old_to]), *(f'+{line}' for line in new[new_from:new_to])]
    return '\n'.join(lines)


class SectionDialog(Adw.Dialog):
    """The section `words` of a plan's document as it was in version `then`, which a task was done by, and as it is in version `now`, the newest: `text` is `section_then_and_now`'s."""

    def __init__(self, words: str, then: int, now: int, text: Optional[str]) -> None:
        super().__init__(title=_('Section Then and Now'), content_width=640, content_height=560 if text is not None else -1)
        name, about = words_label('heading'), words_label()
        said(name, visible_line(words))
        said(about, _('The task was done by version {then}. The newest is version {now}.').format(then=then, now=now) if text is not None else
             _('This section cannot be told apart in version {n}.').format(n=then))
        self.about = about
        self.diff: Optional[DiffList] = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        box.append(name)
        box.append(about)
        if text is not None:
            self.diff = DiffList()
            self.diff.show_diff(text)
            box.append(Gtk.ScrolledWindow(child=self.diff, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=['editor-frame']))
        _framed(self, box)


__all__ = ['SectionDialog', 'SinceDialog', 'section_then_and_now']
