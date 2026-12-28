"""`render_diagram` (step 20, WP-400), the tool for outside MCP clients alone, through the real MCP server and renderer in both
of the protocol's forms: who is offered it, the picture and the words it gives, a faulty source, the switch in Preferences, its
call kept as a run; and the bounds of the picture. Also `tureen diagram -o` with a PNG, for the same reason: needs
JavaScriptCore, librsvg and pycairo."""
import base64
import io
import os
import sys
from pathlib import Path
from unittest.mock import patch

import cairo

from src.agent import diagram_faults, presets
from src.cli import statuses
from src.diagrams import raster, settings
from src.diagrams.renderer import Renderer
from src.engine import records as rec
from src.mcp import server as mcp_server
from src.settings_registry import MCP_TOOLS
from src.tools import diagram
from test_cli_commands import Case as CommandCase, setUpModule, tearDownModule  # noqa: F401  (the commands' folders)
from test_mcp_server import McpCase, SecondForm, words

DRAWN = Path(__file__).resolve().parent / 'fixtures' / 'diagrams'
FLOW = (DRAWN / 'flowchart.mmd').read_text()
FAULTY = 'flowchart TD\n  A --> B\n  B --> end\n'
NO_SCRIPT = 'print(\'{"unavailable": "no JavaScriptCore"}\', flush=True)'


def surface(data: bytes):
    return cairo.ImageSurface.create_from_png(io.BytesIO(data))


def corner(made) -> str:
    blue, green, red = bytes(made.get_data())[:3]
    return f'#{red:02x}{green:02x}{blue:02x}'


class RenderTests(McpCase):
    def render(self, client=None, **arguments) -> dict:
        answered = (client or self.client()).tool('render_diagram', arguments)
        self.assertNotIn('error', answered)
        return answered['result']

    def picture(self, result) -> bytes:
        image, = [part for part in result['content'] if part['type'] == 'image']
        self.assertEqual(image['mimeType'], 'image/png')
        return base64.b64decode(image['data'])

    def test_it_is_offered_to_an_outside_client_alone(self):
        self.assertIn('render_diagram', [tool['name'] for tool in self.client().result('tools/list')['tools']])
        self.assertNotIn('render_diagram', [tool['name'] for tool in self.engine.list_tools()['tools']])
        registry = self.runtime.context.tools
        self.assertNotIn('render_diagram', registry.listed())
        for agents in (False, True):  # a recipe's run, and an agent's
            self.assertIn('export_diagram', presets.listed(registry, agents=agents))
            self.assertNotIn('render_diagram', presets.listed(registry, agents=agents))

    def test_a_diagram_comes_back_in_words_and_as_a_picture(self):
        result = self.render(source=FLOW)
        self.assertFalse(result.get('isError'))
        said = words({'result': result})
        drawn = self.engine.draw_diagram({'source': FLOW, 'scheme': 'light'})
        self.assertIn(f'of the type flowchart, {drawn["width"]:g} by {drawn["height"]:g} pixels, titled "{drawn["title"]}"', said)
        self.assertIn(drawn['text'], said)
        data = self.picture(result)
        made = surface(data)
        self.assertLessEqual(max(made.get_width(), made.get_height()), diagram.LONGEST)
        self.assertIn(f'a PNG of {made.get_width()} by {made.get_height()} pixels', said)
        self.assertEqual(corner(made), settings.COLOURS['light']['background'])
        dark = surface(self.picture(self.render(source=FLOW, scheme='dark')))
        self.assertEqual(corner(dark), settings.COLOURS['dark']['background'])

    def test_a_faulty_diagram_is_an_error_with_its_line_message_and_hint(self):
        result = self.render(source=FAULTY)
        self.assertIs(result['isError'], True)
        error = self.engine.draw_diagram({'source': FAULTY, 'scheme': 'light'})['error']
        self.assertEqual(words({'result': result}), diagram.FAULTY.format(diagram_faults.fault(error)))
        self.assertEqual([part['type'] for part in result['content']], ['text'])

    def test_a_handle_s_braces_are_a_shape(self):
        self.assertIn('Six sides', words({'result': self.render(source='flowchart TD\n  A{{Six sides}} --> B')}))

    def test_switched_off_it_is_neither_listed_nor_called(self):
        client = self.client()
        self.db.settings.set(MCP_TOOLS, ['render_diagram'])
        self.assertNotIn('render_diagram', [tool['name'] for tool in client.result('tools/list')['tools']])
        self.assertEqual(client.tool('render_diagram', {'source': FLOW})['error'],
                         {'code': -32602, 'message': 'Unknown tool: render_diagram'})
        self.assertEqual(self.runs(), 0)

    def test_its_call_is_kept_as_a_run_of_the_client_s(self):
        self.render(source=FLOW)
        task, = self.engine.list_tasks({})['tasks']
        run = self.db.runs.get_run(task['id'])
        self.assertEqual((run['state'], run['request']['kind'], run['request']['name'], run['request']['arguments']),
                         (rec.COMPLETED, 'tool', 'render_diagram', {'source': FLOW}))
        session = self.db.runs.get_session(run['session_id'])
        self.assertEqual((session['origin'], session['kind']), ('mcp', 'tool'))

    def test_none_is_drawn_without_javascriptcore(self):
        engine = getattr(self.engine, 'inner', self.engine)
        engine._diagrams.close()
        engine._diagrams = Renderer([sys.executable, '-c', NO_SCRIPT])
        with self.assertLogs('src.diagrams.renderer', 'WARNING'):
            result = self.render(source=FLOW)
        self.assertEqual((result['isError'], words({'result': result})), (True, diagram.NONE_HERE))

    def test_the_words_are_given_where_no_picture_can_be_made(self):
        with patch.object(raster, 'png', side_effect=raster.Unavailable('No librsvg.')), \
                self.assertLogs('src.tools.diagram', 'WARNING'):
            result = self.render(source=FLOW)
        self.assertFalse(result.get('isError'))
        self.assertIn(diagram.NO_PICTURE, words({'result': result}))
        self.assertEqual([part['type'] for part in result['content']], ['text'])


class SecondFormRenderTests(SecondForm, RenderTests):
    pass


class BoundTests(McpCase):
    def test_a_large_picture_is_drawn_smaller_and_never_left_out(self):
        wide = {'width': 9000.0, 'height': 90.0, 'svg': '<svg xmlns="http://www.w3.org/2000/svg" width="9000" height="90" '
                                                        'viewBox="0 0 9000 90"/>'}
        made = diagram.picture(wide, 'light')
        self.assertEqual((made.width, surface(made.data).get_width()), (diagram.LONGEST, diagram.LONGEST))
        found = self.engine.draw_diagram({'source': FLOW, 'scheme': 'light'})
        whole = diagram.picture(found, 'light')
        most = len(whole.data) // 3
        with patch.object(diagram, 'MOST_BYTES', most):
            less = diagram.picture(found, 'light')
        self.assertLessEqual(len(less.data), most)
        self.assertLess(less.width, whole.width)
        self.assertLessEqual(diagram.MOST_BYTES, mcp_server.INLINE_MOST)


class CommandTests(CommandCase):
    def test_a_png_in_light_and_dark(self):
        source = os.path.join(self.base, 'a.mmd')
        Path(source).write_text(FLOW)
        for scheme, more in (('light', ()), ('dark', ('--dark',))):
            path = os.path.join(self.base, f'{scheme}.png')
            self.assertEqual(self.tureen('diagram', source, '-o', path, *more), (statuses.OK, path + '\n', ''))
            self.assertEqual(corner(cairo.ImageSurface.create_from_png(path)), settings.COLOURS[scheme]['background'])
