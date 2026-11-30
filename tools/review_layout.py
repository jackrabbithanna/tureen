#!/usr/bin/env python3
"""Capture real GTK layouts using isolated fixture data and mocked providers. Sessions are run through the engine."""
import argparse
from contextlib import ExitStack
import gettext
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--resource', required=True)
parser.add_argument('--output', default='validation-screenshots')
parser.add_argument('--language', default='en')
parser.add_argument('--turns', type=int, default=500, help='Turns of the long chat captured')
args = parser.parse_args()
output = Path(args.output)
output.mkdir(parents=True, exist_ok=True)
# Settings live in memory only, never in the user's dconf.
os.environ['GSETTINGS_BACKEND'] = 'memory'
gettext.install('tureen')
import gi
gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')
from gi.repository import Gtk, Adw, Gio, GLib
from tests.provider_fixture import provider_patch

WAIT = 30
WEATHER = {'type': 'function', 'function': {
    'name': 'get_weather', 'description': 'The weather in a city.',
    'parameters': {'type': 'object', 'properties': {'city': {'type': 'string'}}, 'required': ['city']}}}
FOUND = dict(query='How are drafts kept?', host='http://127.0.0.1:9', model='embed', metric='cosine',
             config=dict(model='embed', preset='plain', dimensions=8, digest='0123456789abcdef'),
             hits=[dict(title='Drafts', text='A draft is saved with its images and settings.', id='passage',
                        pages=[], score=0.9)])
CODE = ('Draft text, images, and settings are saved together.\n\n```python\ndef recover_draft(storage, draft_id):\n'
        '    return storage.get_draft(draft_id)\n```')
TABLE = ('Each part of a draft is kept where it can be read again:\n\n| Part | Kept in | Survives a restart |\n'
         '|:--|:--|:-:|\n| Text | `drafts.text` | **yes** |\n| Images | artifacts | **yes** |\n'
         '| Settings | `drafts.settings` | **yes** |\n\n```python\nwith storage.writer:\n'
         '    storage.save_draft(draft)\n```')


def pump(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        while GLib.MainContext.default().pending():
            GLib.MainContext.default().iteration(False)
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('Layout did not settle')


def until(predicate, timeout=WAIT):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError('The run did not end')
        time.sleep(.005)


def said(content, thinking='', calls=None):
    """A host's reply: its thinking, its text and any calls, then its figures."""
    def chat(**kwargs):
        if thinking:
            yield dict(message={'content': '', 'thinking': thinking}, done=False)
        yield dict(message={'content': content, **({'tool_calls': calls} if calls else {})}, done=False)
        yield dict(message={'content': ''}, done=True, done_reason='stop', prompt_eval_count=42, eval_count=96,
                   eval_duration=1_500_000_000)
    return chat


def chatted(runtime, turns):
    """A long chat run through the engine: `turns` turns with code, then one that is given sources and makes a
    round of calls, answered, then one that thinks and answers with a table. Returns the session."""
    from src import chat_run
    from src.engine import records as rec
    from src.knowledge import DEFAULT_RAG
    from src.records import ModelTarget, RequestSettings, ViewState, WireOptions
    engine, context = runtime.engine, runtime.context
    host = context.storage.get_all_hosts()[0]
    target = ModelTarget(host['id'], host['hostname'], 'cedar:8b')
    session = None

    def turn(prompt, chat, settings=RequestSettings(target)):
        nonlocal session
        with provider_patch('chat', side_effect=chat):
            task = engine.send(chat_run.send_params(settings, prompt, (), session))
            until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL + rec.WAITING)
        session = task['contextId']
        return task
    for _index in range(turns):
        turn('Explain how drafts survive a restart.', said(CODE))
    knowledge = dict(DEFAULT_RAG, enabled=True, config_id='config', host='http://127.0.0.1:9', model='embed',
                     collection_ids=['source'])
    call = {'function': {'name': 'get_weather', 'arguments': {'city': 'Leeds'}}}
    with patch.object(context.knowledge, 'retrieve', side_effect=lambda *a: json.loads(json.dumps(FOUND))), \
            patch.object(context.knowledge, 'hit_images', return_value=[]):
        task = turn('How are drafts kept, and is it raining in Leeds?', said('', calls=[call]),
                    RequestSettings(target, WireOptions(tools=[WEATHER]), ViewState(knowledge=knowledge)))
        events = [row['event'] for row in context.storage.db.runs.read_events(task['id'])]
        pending = next(e['outcome']['pendingToolCallIds'] for e in reversed(events) if e.get('outcome'))
        with provider_patch('chat', side_effect=said('A draft is saved with its images and settings, so it survives '
                                                    'a restart. In Leeds it is raining.')):
            engine.send(chat_run.tool_results_params(task['id'], [(pending[0], 'Rain, 11 °C')],
                                                     engine.get_task({'id': task['id']})['generation']))
            until(lambda: engine.get_task({'id': task['id']})['status']['state'] in rec.TERMINAL)
    # Last, so that the panel the chat reopens with is a plain one.
    turn('Which parts of a draft are kept?', said(TABLE, thinking='The draft has three parts: its text, its images '
                                                                   'and its settings. Each is stored on its own.'),
         RequestSettings(target, WireOptions(thinking=True)))
    return session


with tempfile.TemporaryDirectory(prefix='tureen-layout-') as temporary, ExitStack() as mocks:
    os.environ.update(XDG_DATA_HOME=temporary, XDG_CONFIG_HOME=temporary)
    if args.language != 'en':
        import locale
        os.environ['LANGUAGE'] = args.language
        locale.setlocale(locale.LC_ALL, 'en_US.UTF-8')
        catalog = Path(temporary) / args.language / 'LC_MESSAGES' / 'tureen.mo'
        catalog.parent.mkdir(parents=True)
        subprocess.run(['msgfmt', '-o', str(catalog), str(ROOT / 'po' / (args.language + '.po'))], check=True)
        locale.bindtextdomain('tureen', temporary)
        locale.bind_textdomain_codeset('tureen', 'UTF-8')
        locale.textdomain('tureen')
        gettext.bindtextdomain('tureen', temporary)
        gettext.textdomain('tureen')
        gettext.install('tureen', temporary)
    Gtk.init()
    Adw.init()
    Gtk.Settings.get_default().set_property('gtk-enable-animations', False)
    Gio.Resource.load(args.resource)._register()
    from src.runtime import Runtime
    from src.widgets import timeline as tl
    from src.window import TureenWindow
    mocks.enter_context(provider_patch('list_models', return_value=['cedar:8b', 'juniper:4b']))
    mocks.enter_context(provider_patch('show_model', return_value={'capabilities': ['completion', 'vision', 'thinking', 'tools']}))
    runtime = Runtime(temporary).start()
    context = runtime.context
    storage = context.storage
    started = time.perf_counter()
    session = chatted(runtime, args.turns)
    seeded = time.perf_counter() - started
    app = Adw.Application(application_id='io.github.jackrabbithanna.Tureen.LayoutReview', flags=Gio.ApplicationFlags.NON_UNIQUE)
    app.register(None)
    Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if args.language == 'ar' else Gtk.TextDirection.LTR)
    window = TureenWindow(application=app, context=context, runtime=runtime)
    window.present()
    pump(lambda: context.services.idle and storage.writer.idle)
    captures, heartbeats = [], []
    previous = [time.monotonic()]
    def beat():
        now = time.monotonic()
        heartbeats.append((now - previous[0]) * 1000)
        previous[0] = now
        return True
    heartbeat = GLib.timeout_add(10, beat)
    def capture(name, width, dark=False, rtl=False):
        rtl = rtl or args.language == 'ar'
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if rtl else Gtk.TextDirection.LTR)
        window.set_direction(Gtk.TextDirection.RTL if rtl else Gtk.TextDirection.LTR)
        window.set_visible(False)
        window.set_default_size(width, 900)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK if dark else Adw.ColorScheme.FORCE_LIGHT)
        window.present()
        start = time.monotonic()
        pump(lambda: window.get_mapped() and time.monotonic() - start > .3)
        assert window.get_width() <= width, (name, width, window.get_width())
        if name.startswith('chat'):
            assert tab.chat_input.entry.view.get_width() > 180
        print(name, window.get_width(), window.get_height(), flush=True)
        window.allocate(window.get_width(), window.get_height(), -1, None)
        window.get_child().allocate(window.get_width(), window.get_height(), -1, None)
        if name.startswith('comparison'):
            visible = [(box, bubble) for box, bubble, stop in comparison.results.values() if box.get_parent()]
            assert all(bubble.bubble_box.get_width() >= box.get_width() - 60 for box, bubble in visible)
            if len(visible) == 2:
                assert abs(visible[0][1].bubble_box.get_width() - visible[1][1].bubble_box.get_width()) <= 2
        snapshot = Gtk.Snapshot()
        snapshot.render_background(window.get_style_context(), 0, 0, window.get_width(), window.get_height())
        window.snapshot_child(window.get_child(), snapshot)
        texture = window.get_renderer().render_texture(snapshot.to_node(), None)
        texture.save_to_png(str(output / (name + '.png')))
        captures.append(dict(name=name, width=width, height=window.get_height()))
    # The long chat, opened at its end on the timeline, in place of the empty chat the window opens with.
    first = window.tabs()[0]
    window.close_tab(first)
    pump(lambda: first not in window.tabs())
    opened = time.perf_counter()
    tab = window.open_chat_tab(storage.conversation_page(session))
    pump(lambda: not tab.loading and tab.timeline.complete and context.services.idle)
    loaded = time.perf_counter() - opened
    rows = tab.timeline.rows()
    built = sum(tab.timeline.stats['built'].values())
    # Every turn is in the timeline's model; in a long chat, row widgets are made only near the view.
    assert len([kind for _id, kind in rows if kind == tl.USER]) == args.turns + 2, len(rows)
    assert built < len(rows) / 2 or args.turns < 300, (built, len(rows))
    last = [row_id for row_id, kind in rows if kind == tl.ASSISTANT][-1]
    pump(lambda: tab.timeline.row_widget(last) is not None and tab.timeline.row_widget(last).get_mapped())
    tab.chat_input.entry.restore_draft('  Keep the code indentation.\n  Explain the recovery path next.')
    capture('chat-wide-light', 1200)
    window.split_view.set_show_sidebar(False)
    capture('chat-narrow-dark', 360, True)
    comparison = window.new_comparison_tab()
    pump(lambda: all(p.input.get_selected_model() for p in comparison.targets))
    comparison.targets[1].input.select_model('juniper:4b')
    pump(lambda: all(not p.input.capabilities_loading for p in comparison.targets))
    comparison.chat_input.entry.restore_draft('Explain durable draft recovery in two sentences.')
    def response(**kwargs):
        content = ('```python\nresult = persist_draft(text, images, settings)\n```' if kwargs['model'] == 'cedar:8b' else
                   'Save the editor text and attachment bytes together.\n\n```markdown\n# Literal source stays available\n```')
        yield dict(message={'content': content}, done=True, eval_count=42)
    with provider_patch('chat', side_effect=response):
        comparison.send_or_stop()
        pump(lambda: comparison.request is None and len(comparison.results) == 2 and storage.writer.idle)
    assert len(comparison.results) == 2, comparison.notice.get_text()
    capture('comparison-wide-light', 1200)
    capture('comparison-narrow-dark', 360, True)
    capture('comparison-narrow-rtl', 360, False, True)
    for box, bubble, stop in comparison.results.values():
        bubble.api_expander.set_expanded(True)
    capture('comparison-api-wide-light', 1200)
    capture('comparison-api-narrow-dark', 360, True)
    conversation = window.new_model_conversation_tab()
    pump(lambda: all(p.input.get_selected_model() and not p.input.capabilities_loading for p in conversation.targets))
    conversation.targets[1].input.select_model('juniper:4b')
    conversation.targets[0].system_entry.restore_draft('Propose a practical design. Explain one improvement per turn.')
    conversation.targets[1].system_entry.restore_draft('Review the proposal. Identify a weakness and suggest a concrete refinement.')
    conversation.chat_input.entry.restore_draft('Design reliable draft recovery for a desktop chat application.')
    conversation.rounds.set_value(2)
    pump(lambda: all(not p.input.capabilities_loading for p in conversation.targets))
    capture('model-conversation-setup-wide-light', 1200)
    capture('model-conversation-setup-narrow-dark', 360, True)
    # Paused after two real turns, so the saved transcript also offers Resume.
    second, release = threading.Event(), threading.Event()
    asked = []
    def turn(**kwargs):
        asked.append(kwargs['model'])
        if len(asked) == 2:
            second.set()
            release.wait(WAIT)
        yield from response(**kwargs)
    with provider_patch('chat', side_effect=turn):
        conversation.start()
        pump(second.is_set)
        pump(lambda: conversation.run is not None and conversation.run['status'] == 'running')
        conversation.pause()
        pump(lambda: conversation.pause_taken)
        release.set()
        pump(lambda: conversation.run['status'] == 'paused' and conversation.request is None and storage.writer.idle)
    replies = [row_id for row_id, kind in conversation.timeline.rows() if kind == tl.ASSISTANT]
    assert len(replies) == 2, (replies, conversation.notice.get_text())
    pump(lambda: all(conversation.timeline.row_widget(row_id) is not None for row_id in replies))
    capture('model-conversation-transcript-wide-light', 1200)
    capture('model-conversation-transcript-narrow-dark', 360, True)
    capture('model-conversation-transcript-narrow-rtl', 360, False, True)
    # A turn's request details: its context estimate, under each reply.
    for row_id in replies:
        conversation.timeline.row_widget(row_id).more.set_expanded(True)
    capture('model-conversation-api-narrow-dark', 360, True)
    GLib.source_remove(heartbeat)
    (output / 'layout-report.json').write_text(json.dumps(dict(captures=captures, rendered_messages=built,
        stored_messages=len(storage.db.runs.context_messages(session)), stored_turns=args.turns + 2,
        timeline_rows=len(rows), seed_s=round(seeded, 3), open_to_loaded_s=round(loaded, 3),
        open_to_first_rows_ms=round((tab.timeline.stats['first_rows'] - tab.timeline.stats['opened']) * 1000),
        heartbeat_max_ms=max(heartbeats), heartbeat_samples=len(heartbeats)), indent=2) + '\n')
    window.request_shutdown()
    pump(lambda: window._allow_close)
