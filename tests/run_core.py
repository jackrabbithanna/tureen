"""Core/data compatibility entry point, including the Python 3.11 CI job."""
import faulthandler
import os
from pathlib import Path
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root), str(root / 'tests')]
import runner_home  # noqa: E402

NAMES = ('test_storage', 'test_vectors', 'test_transport', 'test_sockets', 'test_anthropic', 'test_gemini', 'test_retrieval_reference', 'test_decision',
                 'test_decision_run', 'test_decision_store', 'test_image_generation',
                 'test_image_store', 'test_image_providers', 'test_image_run', 'test_image_bounds',
                 'test_comparison_run', 'test_chat_run', 'test_agent_loop', 'test_agent_stuck', 'test_unlimited', 'test_fewer_questions', 'test_sent_figures', 'test_agent_session', 'test_agent_cost', 'test_context_size', 'test_too_long', 'test_agent_summary', 'test_compact_run', 'test_compact_now', 'test_compact_chat', 'test_compact_undo', 'test_compact_rebuild', 'test_autocompact', 'test_compact_writer', 'test_trimming', 'test_agent_owner', 'test_agent_subagents', 'test_agent_plan', 'test_plan_document', 'test_plan_first', 'test_plan_approval', 'test_plan_given', 'test_plan_compare', 'test_plan_comments', 'test_ask_user', 'test_approval_boxes', 'test_create_skill', 'test_recipe_run', 'test_recipe_agent', 'test_generate_run', 'test_model_conversation_run', 'test_carried', 'test_host_search', 'test_openai_search', 'test_openai_phase', 'test_speed', 'test_verbosity', 'test_exact_count', 'test_cache_hour', 'test_gateway_routing', 'test_ceiling_fallbacks', 'test_host_account', 'test_model_load', 'test_citations', 'test_documents', 'test_run_schema', 'test_run_store', 'test_run_derived', 'test_run_steps', 'test_subagent_views', 'test_search_reader', 'test_search_provider', 'test_quick_session',
                 'test_artifact_store', 'test_own_calls', 'test_role_calls', 'test_recipe', 'test_recipe_saving', 'test_recipe_calls', 'test_saved_agent', 'test_small_model', 'test_agent_calls', 'test_project_store', 'test_project_calls', 'test_plan_sections', 'test_project_plan_store', 'test_project_diagram_store', 'test_project_diagram_calls', 'test_project_plan_calls', 'test_project_plan_text', 'test_project_plan_comments', 'test_plan_text', 'test_project_tasks', 'test_project_task_calls', 'test_project_plans_tool', 'test_project_plan_changes', 'test_project_diagrams', 'test_project_plan_seen', 'test_own_plan_seen', 'test_own_plan_note', 'test_own_plan_sent', 'test_project_plan_long', 'test_project_plan_names', 'test_project_note', 'test_project_note_sent', 'test_project_note_later', 'test_project_news', 'test_project_plan_left', 'test_plan_preview', 'test_task_holds', 'test_project_plan_workers', 'test_task_states', 'test_review_files', 'test_project_plan_copy', 'test_run_costs', 'test_run_instructions', 'test_project_overview', 'test_project_defaults', 'test_draft_words', 'test_project_collections', 'test_project_notes', 'test_project_rules', 'test_project_never', 'test_project_models', 'test_sent_for', 'test_sent_for_answers', 'test_host_calls', 'test_library_calls', 'test_settings_store', 'test_settings_file', 'test_settings_import', 'test_import_words', 'test_engine_records',
                 'test_runtime', 'test_engine', 'test_who_answers', 'test_socket', 'test_caller_run', 'test_plans_kept_back', 'test_daemon', 'test_notifications', 'test_global_shortcut', 'test_client', 'test_reader', 'test_export_files', 'test_upgrade',
                 'test_checklist', 'test_pane_room', 'test_tool_registry', 'test_rule_store', 'test_tool_policy', 'test_command_policy', 'test_path_policy', 'test_tool_executor', 'test_tool_run',
                 'test_tool_handles', 'test_contain', 'test_contain_real', 'test_portal', 'test_flatpak_host', 'test_flatpak_workspace', 'test_flatpak_folders', 'test_paths', 'test_agent_folders', 'test_tureen_tools', 'test_read_document', 'test_model_tools', 'test_live_reply', 'test_named_model', 'test_result_fits', 'test_result_limit', 'test_fetch_tool', 'test_os_read', 'test_os_write', 'test_stale_writes', 'test_folder_workers', 'test_session_states', 'test_change_diff', 'test_edit_blocks', 'test_os_shell', 'test_running_commands', 'test_os_git', 'test_new_agent', 'test_project_instructions', 'test_uncommitted', 'test_runner', 'test_cli', 'test_cli_run',
                 'test_cli_approval', 'test_cli_commands', 'test_cli_diagram', 'test_cli_files', 'test_cli_chat', 'test_cli_agent', 'test_cli_activity',
                 'test_cli_history', 'test_cli_changes', 'test_cli_compact', 'test_cli_collections', 'test_cli_complete', 'test_cli_recipe', 'test_cli_project', 'test_cli_agents', 'test_cli_skills', 'test_cli_skill_imports', 'test_mcp_bridge',
                 'test_mcp_door', 'test_mcp_server', 'test_mcp_http', 'test_mcp_resources', 'test_mcp_agent_runs', 'test_agent_allowance', 'test_mcp_token', 'test_mcp_servers', 'test_mcp_servers_import', 'test_mcp_client_stdio',
                 'test_mcp_client_forms', 'test_mcp_client_http', 'test_mcp_client_resources', 'test_mcp_client_prompts', 'test_mcp_client_questions', 'test_chatgpt_sign_in', 'test_chatgpt_sessions', 'test_chatgpt_provider', 'test_chatgpt_tools', 'test_chatgpt_plans', 'test_chatgpt_plan_use', 'test_chatgpt_lines', 'test_chatgpt_commands', 'test_mcp_sign_in', 'test_mcp_sign_in_calls', 'test_mcp_roots', 'test_mcp_tools', 'test_mcp_policy', 'test_mcp_runs', 'test_switched_off', 'test_read_resource', 'test_server_resources', 'test_server_prompts', 'test_saved_resource', 'test_collection_tools', 'test_notify_tool', 'test_own_instructions', 'test_given_words', 'test_memory', 'test_memory_folders', 'test_memory_calls', 'test_find_tools', 'test_call_tool', 'test_step24_run', 'test_chat_trust', 'test_call_subject',
                 'test_mcp_documentation', 'test_mcp_client_documentation', 'test_mcp_client_conformance',
                 'test_os_agent_documentation', 'test_desktop_documentation', 'test_step9_documentation',
                 'test_step11_documentation', 'test_projects_documentation', 'test_model_updates_documentation', 'test_planning_documentation', 'test_diagrams_documentation', 'test_skills_documentation', 'test_skill_reading', 'test_hidden_text', 'test_skill_places', 'test_skill_store', 'test_skill_calls', 'test_skill_trash', 'test_skill_packing', 'test_skill_unpacking', 'test_skill_check', 'test_skill_imports', 'test_skill_github', 'test_skill_updates', 'test_skillsmp', 'test_skill_offered', 'test_skill_project', 'test_project_skills', 'test_skill_list', 'test_skill_tools', 'test_skill_handles', 'test_skill_scripts', 'test_skill_rules', 'test_skill_summary', 'test_skill_choice', 'test_skill_by_name', 'test_folder_skills', 'test_builtin_skills', 'test_suite_parts', 'test_build_stamp', 'test_diagram_set', 'test_diagrams', 'test_diagram_faults', 'test_named_diagrams', 'test_plan_pictures', 'test_flow_diagram', 'test_recorded')
# One part of them, where CI runs them as several jobs (`TUREEN_TEST_PART=K/N`, as `tests/run.py` takes it): the
# names are dealt out by the seconds each takes (`suite_parts.chosen`), and a part's are run in the order they have above.
names = NAMES
if os.environ.get('TUREEN_TEST_PART'):
    import suite_parts  # noqa: E402
    try:
        part, parts = suite_parts.parse(os.environ['TUREEN_TEST_PART'])
    except ValueError as error:
        sys.exit(str(error))
    kept = set(suite_parts.chosen(NAMES, part, parts))
    names = tuple(name for name in NAMES if name in kept)
    sys.stderr.write(f'Part {part} of {parts}: {len(names)} of {len(NAMES)} test files\n')
# Every name is loaded, and every test run, under a home folder of the run's own.
with tempfile.TemporaryDirectory(prefix='tureen-tests-', ignore_cleanup_errors=True) as temp:
    runner_home.take(temp)
    runner_home.no_system_skills()
    runner_home.no_builtin_skills()
    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromName(name) for name in names)
    # A run that hangs says where: after TUREEN_TEST_HANG_MINUTES it prints every thread's stack and ends, before
    # the job's own limit would end it with nothing said (CI sets it; test_model_conversation_run hung there once,
    # 2026-12-28, and the log held only the test's name).
    minutes = os.environ.get('TUREEN_TEST_HANG_MINUTES', '')
    if minutes.isdigit() and int(minutes):
        faulthandler.dump_traceback_later(int(minutes) * 60, exit=True)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    faulthandler.cancel_dump_traceback_later()
sys.exit(not result.wasSuccessful())
