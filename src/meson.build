pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()
moduledir = pkgdatadir / 'tureen'
gnome = import('gnome')

tureen_resources = gnome.compile_resources('tureen',
  'tureen.gresource.xml',
  gresource_bundle: true,
  install: true,
  install_dir: pkgdatadir,
)


python = import('python')
py3 = python.find_installation('python3')
run_command(py3, '-c', 'import sys, sqlite3; assert sys.version_info >= (3, 11), "Python 3.11+ is required"; assert sqlite3.sqlite_version_info >= (3, 41, 0), "SQLite 3.41+ is required"; db=sqlite3.connect(":memory:"); assert hasattr(db, "blobopen"); db.execute("CREATE VIRTUAL TABLE test USING fts5(text)"); db.close()', check: true)
run_command(py3, '-c', 'from jsonschema import Draft202012Validator; from referencing import Registry, Resource; from importlib.metadata import version; assert tuple(map(int, version("jsonschema").split(".")[:2])) >= (4, 26), "jsonschema 4.26+ is required"', check: true)
run_command(py3, '-c', 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_version("Soup", "3.0"); from gi.repository import Gtk, Adw, Soup', check: true)
run_command(py3, '-c', 'import gi; gi.require_version("Secret", "1"); from gi.repository import Secret', check: true)
run_command(py3, '-c', 'import sqlite3, sqlite_vec; from pypdf import PdfReader; db=sqlite3.connect(":memory:"); db.enable_load_extension(True); sqlite_vec.load(db); db.enable_load_extension(False); assert db.execute("SELECT vec_version()").fetchone()[0] == "v0.1.9"', check: true)
run_command(py3, '-c', 'import trafilatura, markdownify, cssselect; from lxml import html; from importlib.metadata import version; assert version("trafilatura") == "2.2.0"; assert version("markdownify") == "1.2.3"; html.fromstring("<main>test</main>").cssselect("main")', check: true)

# Check for python-markdown
markdown_check = run_command(py3, '-c', 'import markdown', check: false)
if markdown_check.returncode() != 0
  warning('python3-markdown not found. Markdown rendering will be limited.')
endif

# Check for ziamath (optional, for rendering equations)
ziamath_check = run_command(py3, '-c', 'import ziamath', check: false)
if ziamath_check.returncode() != 0
  warning('ziamath not found. Display equations will be shown as TeX source.')
endif

# Check for GtkSourceView (optional, for code highlighting)
dependency('gtksourceview-5', required: false)

# Check for GtkSourceView python bindings explicitly
gtksource_check = run_command(py3, '-c', 'import gi; gi.require_version("GtkSource", "5"); from gi.repository import GtkSource', check: false)
if gtksource_check.returncode() != 0
  warning('GtkSourceView 5 python bindings not found. Code highlighting will be disabled.')
endif


conf = configuration_data()
conf.set('PYTHON', py3.full_path())
conf.set('VERSION', meson.project_version())
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)
conf.set('bindir', get_option('prefix') / get_option('bindir'))

configure_file(
  input: 'tureen.in',
  output: 'tureen',
  configuration: conf,
  install: true,
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x'
)

tureen_sources = [
  '__init__.py',
  'main.py',
  'startup.py',
  'attach_failure.py',
  'runtime.py',
  'vectors.py',
  'window.py',
  'activity_window.py',
  'window_context.py',
  'window_link.py',
  'window_notices.py',
  'window_state.py',
  'notifications.py',
  'session_links.py',
  'open_files.py',
  'quick_ask.py',
  'quick_model.py',
  'global_shortcut.py',
  'tab.py',
  'records.py',
  'attached_text.py',
  'pdf_text.py',
  'sent_files.py',
  'services.py',
  'history.py',
  'search_reader.py',
  'search_provider.py',
  'asked_together.py',
  'run_words.py',
  'too_long.py',
  'drafts.py',
  'context.py',
  'daemon.py',
  'app_context.py',
  'export.py',
  'comparison.py',
  'called.py',
  'chat_run.py',
  'generate_run.py',
  'sending.py',
  'sites.py',
  'model_conversation.py',
  'library_repository.py',
  'structured.py',
  'tool_calling.py',
  'decision.py',
  'decision_run.py',
  'diagram_block.py',
  'diagram_store.py',
  'project_store.py',
  'project_diagram_store.py',
  'project_plan_store.py',
  'project_task_store.py',
  'plan_work_store.py',
  'task_words.py',
  'task_states.py',
  'plan_sections.py',
  'project_giving.py',
  'project_models.py',
  'project_words.py',
  'session_states.py',
  'run_costs.py',
  'run_instructions.py',
  'tool_run.py',
  'image_run.py',
  'image_bounds.py',
  'image_convert.py',
  'image_files.py',
  'image_generation.py',
  'knowledge.py',
  'knowledge_service.py',
  'lanes.py',
  'knowledge_store.py',
  'collections_store.py',
  'web_store.py',
  'notes_store.py',
  'origin_store.py',
  'web_import.py',
  'credentials.py',
  'chatgpt_sign_in.py',
  'chatgpt_oauth.py',
  'chatgpt_records.py',
  'chatgpt_sessions.py',
  'chatgpt_lines.py',
  'chatgpt_reasons.py',
  'keys.py',
  'directory.py',
  'storage.py',
  'writer.py',
  'database.py',
  'connections.py',
  'store_common.py',
  'host_store.py',
  'legacy_tables.py',
  'run_store.py',
  'run_derived.py',
  'artifact_store.py',
  'artifact_ids.py',
  'settings_descriptors.py',
  'settings_policy.py',
  'settings_store.py',
  'allowed_entries.py',
  'hidden_text.py',
  'line_diff.py',
  'plan_comments.py',
  'plan_compare.py',
  'plan_pictures.py',
  'change_words.py',
  'skill_choice.py',
  'recipe_store.py',
  'agent_store.py',
  'skill_store.py',
  'rule_store.py',
  'flatpak.py',
  'mcp_import.py',
  'mcp_servers.py',
  'agent_folders.py',
  'file_changes.py',
  'rule_words.py',
  'settings_registry.py',
  'settings_file.py',
  'settings_changes.py',
  'import_words.py',
  'markdown_view.py',
  'markdown_syntax.py',
  'named_diagrams.py',
  'citations.py',
  'fallbacks.py',
  'host_account.py',
  'math_render.py',
  'bubbles.py',
  'host_manager.py',
  'model_manager.py',
  'preferences.py',
  'model_summary.py',
]

install_data(tureen_sources, install_dir: moduledir)

tureen_widget_sources = [
  'widgets/__init__.py',
  'widgets/fallback_rows.py',
  'widgets/load_row.py',
  'widgets/feedback.py',
  'widgets/chat_view.py',
  'widgets/citation_popover.py',
  'widgets/composer.py',
  'widgets/comparison_view.py',
  'widgets/decision_answers.py',
  'widgets/decision_form.py',
  'widgets/decision_images.py',
  'widgets/decision_view.py',
  'widgets/image_results.py',
  'widgets/image_settings.py',
  'widgets/image_view.py',
  'widgets/history_sidebar.py',
  'widgets/host_look.py',
  'widgets/workspace_section.py',
  'widgets/model_target.py',
  'widgets/setting_rows.py',
  'widgets/model_conversation_view.py',
  'widgets/agent_view.py',
  'widgets/approval_card.py',
  'widgets/group_card.py',
  'widgets/answering.py',
  'widgets/reverting.py',
  'widgets/role_picker.py',
  'widgets/prompt_dialog.py',
  'widgets/server_button.py',
  'widgets/server_prompts.py',
  'widgets/server_question.py',
  'widgets/server_resources.py',
  'widgets/earlier_versions.py',
  'widgets/import_confirm.py',
  'widgets/session_guards.py',
  'widgets/mcp_agents.py',
  'widgets/own_instructions.py',
  'widgets/given_words.py',
  'widgets/what_is_sent.py',
  'widgets/works_on.py',
  'widgets/mcp_clients.py',
  'widgets/memory_page.py',
  'widgets/note_rows.py',
  'widgets/other_sessions.py',
  'widgets/project_button.py',
  'widgets/project_defaults.py',
  'widgets/project_dialogs.py',
  'widgets/project_page.py',
  'widgets/project_parts.py',
  'widgets/project_rules.py',
  'widgets/projects_view.py',
  'widgets/session_moves.py',
  'widgets/task_question.py',
  'widgets/used_folders.py',
  'widgets/session_state.py',
  'widgets/attention.py',
  'widgets/queued_run.py',
  'widgets/folder_notes.py',
  'widgets/notes_read.py',
  'widgets/mcp_servers.py',
  'widgets/agent_folders.py',
  'widgets/compact_dialog.py',
  'widgets/compact_undo.py',
  'widgets/recipe_dialogs.py',
  'widgets/recipe_form.py',
  'widgets/recipe_list.py',
  'widgets/agent_list.py',
  'widgets/chatgpt.py',
  'widgets/chat_input.py',
  'widgets/options_panel.py',
  'widgets/json_view.py',
  'widgets/tool_switches.py',
  'widgets/plan_page.py',
  'widgets/plans_part.py',
  'widgets/make_project_plan.py',
  'widgets/skill_completion.py',
  'widgets/skill_import.py',
  'widgets/skill_update.py',
  'widgets/skill_manager.py',
  'widgets/skillsmp_page.py',
  'widgets/skill_view.py',
  'widgets/skills_page.py',
  'widgets/plan_comment_list.py',
  'widgets/kept_rows.py',
  'widgets/writing_in_place.py',
  'widgets/plan_task_open.py',
  'widgets/plan_tasks.py',
  'widgets/plan_sessions.py',
  'widgets/plan_task_dialogs.py',
  'widgets/plan_every_agent.py',
  'widgets/plan_question.py',
  'widgets/plan_window.py',
  'widgets/session_plan_window.py',
  'widgets/project_plan_window.py',
  'widgets/project_windows.py',
  'widgets/changes_panel.py',
  'widgets/changes_reading.py',
  'widgets/changes_window.py',
  'widgets/diagram_list.py',
  'widgets/diagrams_part.py',
  'widgets/diagram_versions.py',
  'widgets/diagram_window.py',
  'widgets/versions.py',
  'widgets/run_changes.py',
  'widgets/run_split.py',
  'widgets/side_pane.py',
  'widgets/ask_question.py',
  'widgets/create_skill_card.py',
  'widgets/tool_view.py',
  'widgets/knowledge_view.py',
  'widgets/knowledge_common.py',
  'widgets/collection_views.py',
  'widgets/source_views.py',
  'widgets/url_import.py',
  'widgets/knowledge_import.py',
  'widgets/search.py',
  'widgets/timeline.py',
]

install_data(tureen_widget_sources, install_dir: moduledir / 'widgets')

tureen_provider_sources = [
  'providers/__init__.py',
  'providers/anthropic.py',
  'providers/base.py',
  'providers/gemini.py',
  'providers/imaging.py',
  'providers/inference_manager.py',
  'providers/lmstudio.py',
  'providers/ollama.py',
  'providers/openai.py',
  'providers/openai_platform.py',
  'providers/chatgpt.py',
  'providers/chatgpt_tools.py',
  'providers/openrouter.py',
  'providers/registry.py',
  'providers/sockets.py',
  'providers/systemone.py',
  'providers/transport.py',
  'providers/vercel.py',
]

install_data(tureen_provider_sources, install_dir: moduledir / 'providers')

tureen_engine_sources = [
  'engine/__init__.py',
  'engine/artifacts.py',
  'engine/attach.py',
  'engine/calls.py',
  'engine/client.py',
  'engine/connection.py',
  'engine/diagrams.py',
  'engine/drafts.py',
  'engine/engine.py',
  'engine/outline.py',
  'engine/plans.py',
  'engine/errors.py',
  'engine/events.py',
  'engine/feed.py',
  'engine/hosts.py',
  'engine/imports.py',
  'engine/instructions.py',
  'engine/jobs.py',
  'engine/library.py',
  'engine/lock.py',
  'engine/models.py',
  'engine/names.py',
  'engine/notes.py',
  'engine/notices.py',
  'engine/ordering.py',
  'engine/own.py',
  'engine/peer.py',
  'engine/reaper.py',
  'engine/reader.py',
  'engine/records.py',
  'engine/run.py',
  'engine/server.py',
  'engine/sessions.py',
  'engine/settings.py',
  'engine/settings_import.py',
  'engine/recipes.py',
  'engine/agents.py',
  'engine/projects.py',
  'engine/project_diagrams.py',
  'engine/project_plans.py',
  'engine/plan_work.py',
  'engine/project_repository.py',
  'engine/project_defaults.py',
  'engine/project_models.py',
  'engine/skills.py',
  'engine/skill_imports.py',
  'engine/skill_making.py',
  'engine/skill_updates.py',
  'engine/skillsmp.py',
  'engine/roles.py',
  'engine/rules.py',
  'engine/servers.py',
  'engine/folders.py',
  'engine/changes.py',
  'engine/tools.py',
  'engine/upkeep.py',
  'engine/messages.py',
  'engine/wire.py',
]

install_data(tureen_engine_sources, install_dir: moduledir / 'engine')

tureen_cli_sources = [
  'cli/__init__.py',
  'cli/agents.py',
  'cli/approver.py',
  'cli/chatgpt.py',
  'cli/bridge.py',
  'cli/chat.py',
  'cli/collections.py',
  'cli/complete.py',
  'cli/decide.py',
  'cli/diagram.py',
  'cli/files.py',
  'cli/folders.py',
  'cli/form.py',
  'cli/history.py',
  'cli/hosts.py',
  'cli/image.py',
  'cli/in_project.py',
  'cli/main.py',
  'cli/model_options.py',
  'cli/memory.py',
  'cli/changes.py',
  'cli/revert.py',
  'cli/models.py',
  'cli/names.py',
  'cli/options.py',
  'cli/output.py',
  'cli/projects.py',
  'cli/recipe.py',
  'cli/rules.py',
  'cli/run.py',
  'cli/runner.py',
  'cli/search.py',
  'cli/service.py',
  'cli/settings.py',
  'cli/skill_imports.py',
  'cli/skills.py',
  'cli/statuses.py',
  'cli/tools.py',
]

install_data(tureen_cli_sources, install_dir: moduledir / 'cli')

tureen_tools_sources = [
  'tools/__init__.py',
  'tools/collections.py',
  'tools/diagram.py',
  'tools/memory.py',
  'tools/notify.py',
  'tools/plan_looks.py',
  'tools/plan_rewrite.py',
  'tools/plan_sight.py',
  'tools/project_diagram.py',
  'tools/project_plan_changes.py',
  'tools/project_plans.py',
  'tools/commands.py',
  'tools/contain.py',
  'tools/executor.py',
  'tools/finding.py',
  'tools/git.py',
  'tools/handles.py',
  'tools/host.py',
  'tools/mcp.py',
  'tools/os.py',
  'tools/os_shell.py',
  'tools/os_write.py',
  'tools/files.py',
  'tools/paths.py',
  'tools/portal.py',
  'tools/runner.py',
  'tools/running.py',
  'tools/policy.py',
  'tools/prompts.py',
  'tools/questions.py',
  'tools/registry.py',
  'tools/resources.py',
  'tools/documents.py',
  'tools/section_names.py',
  'tools/shared.py',
  'tools/starting.py',
  'tools/subject.py',
  'tools/switched_off.py',
  'tools/target.py',
  'tools/tureen.py',
  'tools/types.py',
  'tools/host_search.py',
  'tools/web.py',
  'tools/workspace.py',
]

install_data(tureen_tools_sources, install_dir: moduledir / 'tools')

tureen_agent_sources = [
  'agent/__init__.py',
  'agent/allowance.py',
  'agent/ask_user.py',
  'agent/blocks.py',
  'agent/by_name.py',
  'agent/context.py',
  'agent/create_skill.py',
  'agent/diagram_faults.py',
  'agent/draw_diagram.py',
  'agent/instructions.py',
  'agent/laying.py',
  'agent/loop.py',
  'agent/notes.py',
  'agent/own_instructions.py',
  'agent/own_note.py',
  'agent/own_plan.py',
  'agent/owner.py',
  'agent/plan.py',
  'agent/plan_document.py',
  'agent/plan_first.py',
  'agent/project_news.py',
  'agent/project_note.py',
  'agent/compact_run.py',
  'agent/player.py',
  'agent/preview.py',
  'agent/presets.py',
  'agent/project_skills.py',
  'agent/questions.py',
  'agent/recipe.py',
  'agent/request.py',
  'agent/saved.py',
  'agent/saving.py',
  'agent/skill_list.py',
  'agent/skill_scripts.py',
  'agent/skill_tools.py',
  'agent/stuck.py',
  'agent/subagents.py',
  'agent/summary.py',
  'agent/trimming.py',
]

install_data(tureen_agent_sources, install_dir: moduledir / 'agent')

tureen_skills_sources = [
  'skills/__init__.py',
  'skills/check.py',
  'skills/fence.py',
  'skills/files.py',
  'skills/github.py',
  'skills/github_address.py',
  'skills/installing.py',
  'skills/offered.py',
  'skills/making.py',
  'skills/packing.py',
  'skills/places.py',
  'skills/project.py',
  'skills/reaching.py',
  'skills/reading.py',
  'skills/skillsmp.py',
  'skills/state.py',
  'skills/trash.py',
  'skills/unpacking.py',
  'skills/words.py',
]

install_data(tureen_skills_sources, install_dir: moduledir / 'skills')

# Tureen's own skills (step 13, WP-297), found beside `skills/places.py`: each file by its path in `skills/builtin`,
# which `preserve_path` keeps.
tureen_builtin_skills = [
  'skills/builtin/tureen-diagrams/SKILL.md',
  'skills/builtin/tureen-diagrams/references/agentflow.md',
  'skills/builtin/tureen-diagrams/references/class.md',
  'skills/builtin/tureen-diagrams/references/er.md',
  'skills/builtin/tureen-diagrams/references/flowchart.md',
  'skills/builtin/tureen-diagrams/references/sequence.md',
  'skills/builtin/tureen-diagrams/references/state.md',
  'skills/builtin/tureen-skill-author/SKILL.md',
  'skills/builtin/tureen-skill-author/references/example.md',
  'skills/builtin/tureen-skill-author/references/header.md',
  'skills/builtin/tureen-sub-agents/SKILL.md',
  'skills/builtin/tureen-sub-agents/references/examples.md',
  'skills/builtin/tureen-tools/SKILL.md',
  'skills/builtin/tureen-tools/references/decisions.md',
  'skills/builtin/tureen-tools/references/examples.md',
]

install_data(tureen_builtin_skills, install_dir: moduledir, preserve_path: true)

tureen_mcp_sources = [
  'mcp/__init__.py',
  'mcp/agent_runs.py',
  'mcp/addresses.py',
  'mcp/client.py',
  'mcp/client_http.py',
  'mcp/http.py',
  'mcp/http_token.py',
  'mcp/jsonrpc.py',
  'mcp/oauth.py',
  'mcp/oauth_http.py',
  'mcp/oauth_listener.py',
  'mcp/resources.py',
  'mcp/server.py',
  'mcp/sign_in.py',
]

install_data(tureen_mcp_sources, install_dir: moduledir / 'mcp')

# AG-UI's schema, vendored with its licence, beside the module that loads it; and the settings file's own
# (`settings_file`, WP-227), Tureen's.
tureen_engine_schema = [
  'engine/schema/__init__.py',
  'engine/schema/schema.json',
  'engine/schema/LICENSE',
  'engine/schema/SOURCE',
  'engine/schema/settings-file.schema.json',
]

install_data(tureen_engine_schema, install_dir: moduledir / 'engine' / 'schema')

# Diagrams (step 20): the renderer, and beside it Mermaid, vendored with its licence and its notices, with the font
# table that is Tureen's own.
tureen_diagram_sources = [
  'diagrams/__init__.py',
  'diagrams/agentflow.py',
  'diagrams/files.py',
  'diagrams/helper.py',
  'diagrams/hints.py',
  'diagrams/raster.py',
  'diagrams/renderer.py',
  'diagrams/settings.py',
]

install_data(tureen_diagram_sources, install_dir: moduledir / 'diagrams')

tureen_mermaid = [
  'diagrams/mermaid/mermaid.min.js',
  'diagrams/mermaid/LICENSE',
  'diagrams/mermaid/THIRD_PARTY_NOTICES',
  'diagrams/mermaid/SOURCE',
  'diagrams/mermaid/adwaita-sans.json',
]

install_data(tureen_mermaid, install_dir: moduledir / 'diagrams' / 'mermaid')

# The stamp of this build (WP-383): a hash of every file installed above, from these lists and not from the installed
# folder, where an earlier install may have left a file. The launcher reads it as a process starts.
custom_target('build-stamp',
  input: [
    tureen_sources, tureen_widget_sources, tureen_provider_sources, tureen_engine_sources, tureen_cli_sources,
    tureen_tools_sources, tureen_agent_sources, tureen_skills_sources, tureen_builtin_skills, tureen_mcp_sources,
    tureen_engine_schema, tureen_diagram_sources, tureen_mermaid,
  ],
  output: 'build-stamp',
  command: [py3, files('../tools/build_stamp.py'), meson.current_source_dir(), '@OUTPUT@', '@INPUT@'],
  install: true,
  install_dir: moduledir,
)

# Bytecode beside the installed sources, written at install: a native install's folder is not the user's to write
# at run time, and the Flatpak's files all have the time 0, so each .pyc is checked by its source's hash, not its
# time. The path recorded in each is the installed one, whatever DESTDIR is.
meson.add_install_script(py3, '-c', '''
import compileall, os, py_compile, sys
final = sys.argv[1]
target = os.path.join(os.environ['MESON_INSTALL_DESTDIR_PREFIX'], os.path.relpath(final, os.environ['MESON_INSTALL_PREFIX']))
sys.exit(not compileall.compile_dir(target, ddir=final, quiet=1,
                                    invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH))
''', moduledir)
