"""How Tureen has Mermaid draw: one fixed configuration for light and one for dark (`of`).

Nothing here is a setting of the user's, and nothing is read from the machine or the running style, so that the same
source and scheme give the same bytes everywhere. The text of a diagram cannot change it: every key of Mermaid's
configuration is among `SECURE`, which Mermaid ignores in an `init` directive and in front matter. (What a diagram
styles of itself, with `style` or `classDef`, is its content and is drawn.)

The colours are libadwaita's, on a transparent background: text and lines read on the window's own colour. `theme`
`base` is the one of Mermaid's themes meant to be given colours; what is not named here it works out from those that are.
"""
import functools
import json
import os
from typing import Any

LIGHT, DARK = 'light', 'dark'
SCHEMES = (LIGHT, DARK)
FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'mermaid')
MERMAID = os.path.join(FOLDER, 'mermaid.min.js')
FONT_TABLE = os.path.join(FOLDER, 'adwaita-sans.json')
# The longest source, in characters (Mermaid's own limit), and the largest SVG.
SOURCE_LIMIT = 50_000
SVG_LIMIT = 4 * 1024 * 1024
# The instant a drawing is made at, in milliseconds since 1970: Mermaid marks today in a Gantt chart, and begins a task
# with no date today, which would give other bytes on another day.
NOW = 0
# Every key of Mermaid 13's configuration (its table of keys begins `{theme:0,themeVariables:"open"`), so that the text
# of a diagram sets none. Those Mermaid never lets a diagram set (`output`, `limits`, `linkSchemes`…) need no naming.
SECURE = (
    'theme', 'themeVariables', 'themeCSS', 'look', 'layout', 'lineHops', 'curve', 'groupTitlePosition', 'maxTextSize',
    'maxEdges', 'ascii', 'darkMode', 'htmlLabels', 'imageLabels', 'fontFamily', 'altFontFamily', 'logLevel',
    'securityLevel', 'startOnLoad', 'arrowMarkerAbsolute', 'secure', 'legacyMathML', 'forceLegacyMathML',
    'deterministicIds', 'deterministicIDSeed', 'flowchart', 'swimlane', 'agentflow', 'sequence', 'gantt', 'journey',
    'timeline', 'class', 'state', 'er', 'pie', 'quadrantChart', 'xyChart', 'requirement', 'architecture', 'mindmap',
    'ishikawa', 'treemap', 'kanban', 'gitGraph', 'c4', 'c4beta', 'sankey', 'packet', 'block', 'eventmodeling',
    'treeView', 'radar', 'usecase', 'venn', 'wardley-beta', 'cynefin', 'railroad', 'json', 'zenuml', 'dompurifyConfig',
    'wrap', 'fontSize', 'markdownAutoWrap', 'markdownAlwaysOn', 'suppressErrorRendering')


def _numbered(name: str, colours: tuple, count: int, first: int = 0) -> dict:
    """`{name}0`, `{name}1`… as Mermaid names the colours of a row of like things."""
    return {f'{name}{index + first}': colours[index % len(colours)] for index in range(count)}


def _colours(dark: bool, window: str, text: str, line: str, muted: str, fills: tuple, strong: tuple, on_strong: str,
             **given: str) -> dict:
    """The theme's variables: the colours `given`, and those worked out from the window's colour, the text's, the
    lines', the colour of what stands back, and the row of soft fills and of strong colours the many-coloured types take."""
    return {
        'darkMode': dark, 'dropShadow': 'none', 'useGradient': False, 'fontSize': '14px', 'background': window,
        'primaryTextColor': text, 'textColor': text, 'noteTextColor': text, 'lineColor': line,
        'edgeLabelBackground': window, 'errorTextColor': text,
        'sequenceNumberColor': window,  # on a disc of the text's colour
        **_numbered('cScale', fills, 12), **_numbered('cScaleInv', strong, 12), **_numbered('cScaleLabel', (text,), 12),
        **_numbered('git', strong, 8), **_numbered('gitInv', fills, 8), **_numbered('gitBranchLabel', (on_strong,), 8),
        **_numbered('pie', fills, 12, 1), 'pieStrokeColor': line, 'pieOuterStrokeColor': line, 'pieOpacity': 1,
        **_numbered('fillType', fills, 8), **_numbered('actor', strong, 6), 'plotColorArray': ','.join(strong),
        'sectionBkgColor': muted, 'sectionBkgColor2': muted, 'altSectionBkgColor': window, 'excludeBkgColor': muted,
        'gridColor': muted, 'doneTaskBkgColor': muted, 'doneTaskBorderColor': line, 'critBkgColor': given['errorBkgColor'],
        'critBorderColor': strong[5], 'critTextColor': text, 'taskTextDarkColor': text, 'taskTextOutsideColor': text,
        'packetStartByteColor': text, 'packetEndByteColor': text, 'packetLabelColor': text, 'packetTitleColor': text,
        'packetBlockStrokeColor': line, 'packetBlockFillColor': fills[0], 'radarGraticuleColor': muted, **given}


# In both rows: blue, green, purple, orange, teal, red, yellow, grey.
COLOURS = {
    LIGHT: _colours(
        False, window='#fafafb', text='#323237', line='#5e5c64', muted='#e4e4e8',
        fills=('#dceafb', '#d9f2e0', '#efe0f5', '#fde6d2', '#d3f0f3', '#fbdfdf', '#fbf0c4', '#e6e6ea'),
        strong=('#3584e4', '#3a944a', '#9141ac', '#d56100', '#2190a4', '#e62d42', '#b07d00', '#6f8396'),
        on_strong='#ffffff',
        primaryColor='#dceafb', primaryBorderColor='#3584e4', secondaryColor='#d9f2e0', secondaryBorderColor='#3a944a',
        tertiaryColor='#f0f0f2', tertiaryBorderColor='#b8b7bd', noteBkgColor='#fbf0c4', noteBorderColor='#b07d00',
        errorBkgColor='#fbdfdf'),
    DARK: _colours(
        True, window='#222226', text='#ffffff', line='#c0bfbc', muted='#3a3a3f',
        fills=('#1f3a5c', '#22452c', '#432750', '#53301a', '#1b444b', '#56242b', '#4a3f16', '#3f444a'),
        strong=('#62a0ea', '#57c478', '#c78bdc', '#ff9a4d', '#4fbccd', '#ff7b84', '#e0b83a', '#a3b3c2'),
        on_strong='#222226',
        primaryColor='#1f3a5c', primaryBorderColor='#62a0ea', secondaryColor='#22452c', secondaryBorderColor='#57c478',
        tertiaryColor='#2e2e32', tertiaryBorderColor='#6b6b73', noteBkgColor='#4a3f16', noteBorderColor='#e0b83a',
        errorBkgColor='#56242b'),
}


@functools.lru_cache(maxsize=None)
def _font_table() -> Any:
    with open(FONT_TABLE, encoding='utf-8') as file:
        return json.load(file)


def of(scheme: str) -> dict:
    """Mermaid's configuration for a scheme.

    `output.cssVariables` off: librsvg draws boxes black with it. No shadows: they take ten times as long. `deterministic`:
    widths come from tables alone, never from a canvas the engine may have; the table of Adwaita Sans is Tureen's own."""
    return {'theme': 'base', 'themeVariables': COLOURS[scheme], 'fontFamily': 'Adwaita Sans', 'fontTables': [_font_table()],
            'securityLevel': 'strict', 'secure': list(SECURE), 'output': {'cssVariables': False}, 'deterministic': True,
            'limits': {'maxSourceLength': SOURCE_LIMIT, 'maxOutputLength': SVG_LIMIT}}
