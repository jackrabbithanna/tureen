"""Diagrams in a project's files (step 20, WP-399), without widgets: what `write` and `edit` say of the faulty diagrams of a
Markdown file, the tool `export_diagram` through the executor of a real engine with the real renderer (asked, refused, replaced,
kept and put back), and the file a diagram is made into. Needs JavaScriptCore, librsvg and pycairo."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gi.repository import Gio

from src import plan_pictures
from src.agent import diagram_faults as faults
from src.diagrams import files, raster, settings
from src.diagrams.renderer import Renderer
from src.engine import records as rec
from src.tools import os_write
from src.tools.types import STALE
from test_diagram_faults import FLOW, TALK, document, fenced
from test_diagram_set import FOLDER
from test_os_write import EVERY, NAMES, PATH_OPTIONS, WriteCase, edit, write
from test_tool_executor import call, ours

NO_SCRIPT = 'print(\'{"unavailable": "no JavaScriptCore"}\', flush=True)'
TITLED = 'flowchart TD\n  accTitle: From A [one]\n  A{{Six sides}} --> B'


def export(source, path, **more):
    return call('export_diagram', {'source': source, 'path': path, **more})


def corner(surface):
    """The first pixel of a surface as `#rrggbb`, and how much it covers."""
    blue, green, red, alpha = bytes(surface.get_data())[:4]
    return f'#{red:02x}{green:02x}{blue:02x}', alpha


class DiagramCase(WriteCase):
    def tools(self):
        return self.runtime.context.tools.tool_set([*NAMES, 'export_diagram'])

    def undrawn(self):
        """From here on no diagram is drawn: JavaScriptCore is not there."""
        engine = getattr(self.engine, 'inner', self.engine)
        engine._diagrams.close()
        engine._diagrams = Renderer([sys.executable, '-c', NO_SCRIPT])


class MarkdownTests(DiagramCase):
    def setUp(self):
        super().setUp()
        self.trusted()

    def test_a_faulty_diagram_is_named_the_file_written_and_named_once(self):
        first = document(TALK, FLOW)
        said, = self.content(write('Page.MD', first))
        self.assertEqual(self.read_file('Page.MD').decode(), first)
        head, diff = said.split('\n\n', 1)
        self.assertIn(faults.FAULTY, head)
        self.assertIn('\n- Diagram 1 of 2, which begins "sequenceDiagram": line 2 of the diagram: ', head)
        self.assertNotIn('Diagram 2', head)
        self.assertTrue(head.endswith('\n' + os_write.MEND_DIAGRAMS), head)
        self.assertTrue(diff.startswith('--- /dev/null\n'))  # so a person's view of the step finds the diff
        again, broken = self.content(edit('Page.MD', '# Plan', '# The plan'), edit('Page.MD', '--> B', '--> end'))
        self.assertNotIn('Diagram ', again)
        self.assertIn('- Diagram 2 of 2, which begins "flowchart TD": ', broken)
        self.assertNotIn('Diagram 1', broken)

    def test_a_file_that_ends_its_lines_with_crlf(self):
        self.write('a.markdown', document(TALK).replace('\n', '\r\n'))
        said, = self.content(edit('a.markdown', '# Plan', '# The plan'))
        self.assertNotIn('Diagram ', said)

    def test_nothing_is_said_of_another_file_a_secret_one_or_where_none_is_drawn(self):
        self.assertNotIn('Diagram ', self.content(write('a.txt', document(TALK)))[0])
        task_id = self.run_script([[self.calling([write('.env.md', document(TALK))])], [self.resuming()]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        self.respond(task_id, 'allow_once')
        self.reach(task_id, rec.COMPLETED)
        (_id, said, _found), = self.results(task_id)
        self.assertIn('new file', said)
        self.assertNotIn('sequenceDiagram', said)
        self.assertNotIn('Diagram ', said)
        self.undrawn()
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            said, = self.content(write('b.md', document(TALK)))
        self.assertNotIn('iagrams', said.split('\n\n')[0])

    def test_a_typed_call_checks_nothing(self):
        arguments = {'path': os.path.join(self.work, 'a.md'), 'content': document(TALK)}
        with patch.object(getattr(self.engine, 'inner', self.engine), 'draw_diagram', side_effect=AssertionError('asked')):
            typed, = self.one([call('write', arguments)], {'kind': 'tool', 'name': 'write', 'arguments': arguments}, 'cli')[0]
        self.assertEqual(typed.ending, 'ok', typed.content)
        self.assertNotIn('Diagram ', typed.content)


class ExportTests(DiagramCase):
    def setUp(self):
        super().setUp()
        self.trusted()

    def drawn(self, source=TITLED, scheme='light'):
        return self.engine.draw_diagram({'source': source, 'scheme': scheme})

    def surface(self, name):
        import cairo
        return cairo.ImageSurface.create_from_png(os.path.join(self.work, name))

    def test_an_svg_and_a_png_are_written_with_their_size_background_and_line(self):
        found = self.drawn()
        width, height = found['width'], found['height']
        svg, png = self.content(export(TITLED, 'docs/The flow.svg'), export(TITLED, 'flow.PNG'))
        self.assertEqual(svg, f'Wrote {self.work}/docs/The flow.svg: an SVG picture of {width} by {height} pixels.\n'
                              'This line shows it in a Markdown file in the same folder:\n'
                              '![From A \\[one\\]](The%20flow.svg)')
        self.assertIn(f'a PNG picture of {2 * width} by {2 * height} pixels.', png)
        self.assertTrue(png.endswith('\n![From A \\[one\\]](flow.PNG)'))
        surface = self.surface('flow.PNG')
        self.assertEqual((surface.get_width(), surface.get_height()), (2 * width, 2 * height))
        self.assertEqual(corner(surface), (settings.COLOURS['light']['background'], 255))
        # The SVG opened again by itself, on nothing: its own size, and its own background.
        import gi
        gi.require_version('Rsvg', '2.0')
        from gi.repository import Rsvg
        data = self.read_file('docs/The flow.svg')
        self.assertEqual(Rsvg.Handle.new_from_data(data).get_intrinsic_size_in_pixels()[1:], (width, height))
        self.assertEqual(corner(raster.pixels(data.decode(), width, height, 1, 10 ** 7)),
                         (settings.COLOURS['light']['background'], 255))

    def test_dark_and_a_diagram_with_no_title(self):
        svg, png = self.content(export(FLOW, 'a.svg', scheme='dark'), export(FLOW, 'a.png', scheme='dark'))
        self.assertTrue(svg.endswith('\n![Diagram (flowchart)](a.svg)'), svg)
        dark = settings.COLOURS['dark']['background']
        self.assertIn(f'fill="{dark}"', self.read_file('a.svg').decode())
        self.assertEqual(corner(self.surface('a.png')), (dark, 255))

    def test_a_file_that_exists_is_replaced_and_each_is_put_back(self):
        self.write('old.png', b'\x89PNG\r\n\x1a\nold')
        task_id = self.run_script([[self.calling([export(FLOW, 'old.png'), export(FLOW, 'new.svg')])]], self.record())
        said = [content for _id, content, _found in self.results(task_id)]
        self.assertIn('held was not text (11 bytes); it is replaced whole.', said[0])
        listed = self.engine.list_changes({'runId': task_id})['changes']
        self.assertEqual({os.path.basename(each['path']): each['created'] for each in listed},
                         {'old.png': False, 'new.svg': True})
        # What the view of the run's changes is given: a PNG is not compared, and an SVG is text.
        found = {os.path.basename(each['path']): each for each in self.engine.diff_changes({'runId': task_id})['files']}
        self.assertEqual((found['old.png']['notCompared'], found['new.svg']['state']), ('binary', 'made'))
        self.assertIn('\n+<svg ', found['new.svg']['diff'])
        answer = self.engine.revert_changes({'runId': task_id})
        self.assertEqual((len(answer['reverted']), answer['refused'], answer['changedSince']), (2, [], []))
        self.assertEqual(self.read_file('old.png'), b'\x89PNG\r\n\x1a\nold')
        self.assertFalse(os.path.exists(os.path.join(self.work, 'new.svg')))

    def test_a_question_says_what_it_is_of_and_shows_no_line_and_a_yes_of_a_write_covers_it(self):
        folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
        self.db.folders.update(folder['id'], {'trust': 'ask'})
        outside = os.path.join(self.elsewhere, 'a.png')
        task_id = self.run_script([[self.calling([export(FLOW, 'a.svg'), export(FLOW, outside)])], [self.resuming()]],
                                  self.record(), state=rec.AUTH_REQUIRED)
        inside, away = [ours(item) for item in self.asked(task_id)]
        self.assertEqual([[option['optionId'] for option in facts['options']] for facts in (inside, away)],
                         [PATH_OPTIONS, EVERY])
        plain = {'created': True, 'diff': '', 'cut': False, 'lines': 0, 'warnings': [], 'hidden': 'picture'}
        self.assertEqual(inside['change'], {**plain, 'added': 1, 'removed': 0})
        self.assertEqual((away['change'], away['outside']), (plain, True))
        self.respond(task_id, 'allow_run', 'reject_once')
        self.reach(task_id, rec.COMPLETED)
        self.assertEqual([found['ending'] for _id, _said, found in self.results(task_id)], ['ok', 'refused'])
        self.assertFalse(os.path.exists(outside))

    def test_a_place_never_changed_and_a_link_out_are_refused_as_a_write_is(self):
        os.mkdir(os.path.join(self.work, '.git'))
        os.symlink(self.elsewhere, os.path.join(self.work, 'out'))
        for path in ('.git/a.svg', 'out/a.svg'):
            with self.subTest(path=path):
                drawn, = self.ran(export(FLOW, path))
                written, = self.ran(write(path, 'x'))
                self.assertEqual((drawn.ending, drawn.code), (written.ending, written.code))
                self.assertEqual(drawn.content.replace('export_diagram', 'write'), written.content)
        self.assertEqual((os.listdir(self.elsewhere), self.all_changes()), ([], []))

    def test_a_faulty_source_and_another_ending_write_nothing_and_nobody_is_asked(self):
        folder, = [one for one in self.db.folders.folders() if one['path'] == self.work]
        self.db.folders.update(folder['id'], {'trust': 'ask'})
        faulty, other = self.ran(export(TALK, 'a.svg'), export(FLOW, 'a.jpg'))
        error = self.drawn(TALK)['error']
        self.assertEqual((faulty.ending, faulty.content), ('error', os_write.FAULTY.format(faults.fault(error))))
        self.assertIn('line 2 of the diagram: ', faulty.content)
        self.assertIn(error['hint'], faulty.content)
        self.assertEqual(other.ending, 'error')
        self.assertIn('a.jpg ends in neither .svg nor .png', other.content)
        self.assertEqual((os.listdir(self.work), self.all_changes()), ([], []))

    def test_where_none_is_drawn_that_is_said_and_what_to_do_in_its_place(self):
        with patch.object(raster, '_drawn', side_effect=raster.Unavailable('no Rsvg')):
            found, = self.ran(export(FLOW, 'a.png'))
        self.assertEqual((found.ending, found.content), ('error', os_write.NONE_HERE))
        self.undrawn()
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            found, = self.ran(export(FLOW + ' --> C', 'a.svg'))
        self.assertEqual((found.ending, found.content), ('error', os_write.NONE_HERE))
        self.assertEqual(os.listdir(self.work), [])

    def test_a_picture_that_is_not_what_was_last_seen_is_not_replaced(self):
        path = os.path.join(self.work, 'a.svg')

        def then(why, change, *before):
            def changing(_context):
                change()
            task_id = self.run_script([[*[self.calling([each]) for each in before], changing,
                                        self.calling([export(FLOW, 'a.svg')])]], self.record())
            _id, said, found = self.results(task_id)[-1]
            self.assertEqual((found['ending'], said), ('error', os_write.STALE_WORDS[why].format(path=path)))
            self.assertEqual(found['facts'], {STALE: {'path': path, 'why': why}})
        look = call('read', {'path': 'a.svg'})
        then(os_write.CHANGED, lambda: self.write('a.svg', '<svg/>'), export(FLOW, 'a.svg'))  # its own was a look
        then(os_write.CHANGED, lambda: self.write('a.svg', '<svg />'), look)
        then(os_write.DELETED, lambda: os.unlink(path), look)
        then(os_write.MADE, lambda: self.write('a.svg', '<svg/>'), look)
        self.assertEqual(self.read_file('a.svg'), b'<svg/>')

    def test_a_typed_call_draws(self):
        arguments = {'path': os.path.join(self.work, 'a.svg'), 'source': FLOW}
        typed, = self.one([call('export_diagram', arguments)],
                          {'kind': 'tool', 'name': 'export_diagram', 'arguments': arguments}, 'cli')[0]
        self.assertEqual(typed.ending, 'ok', typed.content)
        self.assertTrue(self.read_file('a.svg').startswith(b'<svg '))


class FileTests(unittest.TestCase):
    def test_an_svg_that_stands_alone_differs_from_the_renderer_s_in_its_root_and_its_background_alone(self):
        for name in ('sequence', 'scripts'):  # one with a title whose view does not begin at 0, and one with neither
            with self.subTest(diagram=name):
                svg = (FOLDER / f'{name}.light.svg').read_text(encoding='utf-8')
                made = files.made({'svg': svg}, files.SVG)
                text = made.data.decode()
                root = text[:text.index('>') + 1]
                x, y, width, height = root.split('viewBox="')[1].split('"')[0].split()
                self.assertEqual((made.width, made.height), (int(width), int(height)))
                self.assertIn(f' width="{width}" height="{height}" font-family="{files.FONTS}">', root)
                self.assertNotIn('style=', root)
                behind = f'<rect x="{x}" y="{y}" width="{width}" height="{height}" fill="#fafafb"/>'
                self.assertEqual(text[len(root):].replace(behind, '', 1), svg[svg.index('>') + 1:])
                self.assertEqual(text.index(behind), text.index('</title>') + 8 if name == 'sequence' else len(root))

    def test_the_line_of_a_picture(self):
        self.assertEqual(files.picture_line(' A [b]\n*c* \\ <d> & e', 'Plan (1) é.svg'),
                         '![A \\[b\\] \\*c\\* \\\\ \\<d\\> \\& e](Plan%20%281%29%20%C3%A9.svg)')
        self.assertEqual(files.picture_line('a[ ' * 100, 'x.png'), '![' + 'a\\[ ' * 66 + 'a…](x.png)')


class PlanTests(unittest.TestCase):
    def test_a_plan_is_saved_with_its_diagrams_as_svg_and_as_png(self):
        renderer = Renderer()
        self.addCleanup(renderer.close)
        temp = tempfile.TemporaryDirectory(prefix='tureen-pictures-')
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        pie = 'pie\n  accTitle: Bread\n  "a" : 1'
        text = '\n\n'.join(['# P', fenced(FLOW), fenced(TALK), fenced(pie)])
        for kind, begins in (('svg', b'<svg '), ('png', b'\x89PNG')):
            with self.subTest(kind=kind):
                found = plan_pictures.drawn(text, kind, lambda source: renderer.draw(source, 'light'))
                self.assertEqual((plan_pictures.save(found, Gio.File.new_for_path(temp.name), kind), found.left), (f'{kind}.md', 1))
                self.assertEqual((folder / f'{kind}.md').read_text(), '\n\n'.join(
                    ['# P', f'![Diagram (flowchart)]({kind}-1.{kind})', fenced(TALK), f'![Bread]({kind}-2.{kind})']))
                self.assertTrue((folder / f'{kind}-1.{kind}').read_bytes().startswith(begins))


if __name__ == '__main__':
    unittest.main()
