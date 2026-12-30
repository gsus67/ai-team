"""Antigravity integration through isolated profiles and a recording CLI stub."""

import contextlib
from datetime import datetime, timezone
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import agent_runtime
import ai_check
import context_policy
import context_run
import harness
import i18n
import native_antigravity
import native_launcher
import native_plugins
import native_team
import team
import usage_summary


MODELS_TSV = (
    'gemini-4-neon-low\tGemini 4 Neon (Low)\n'
    'gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)\n'
    'gemini-4-carbon-high\tGemini 4 Carbon (High)\n'
    'gemini-4-neon-low\tDuplicate\n'
    'gemini-pro-orchestrator-neon-high\tOrchestrator\n'
    'gemini-pro-orchestrator\tOrchestrator\n'
    'claude-opus-5-5-high\tClaude\n'
    '-evil-low\tInvalid\nbad line\ngemini-4-carbon-low\t\n'
)
MODELS = [{'id': 'gemini-4-neon', 'efforts': ['low', 'xhigh']},
          {'id': 'gemini-4-carbon', 'efforts': ['high']}]


class StubProfile(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / 'home'
        self.home.mkdir()
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.calls = self.root / 'calls.jsonl'
        self.enterContext(patch.dict(os.environ, {
            'HOME': str(self.home), 'PATH': str(self.bin),
            **{f'XDG_{key}_HOME': str(self.root / key.lower())
               for key in ('CONFIG', 'DATA', 'CACHE', 'STATE')},
            'XDG_RUNTIME_DIR': str(self.root / 'runtime'),
            'CLAUDE_CONFIG_DIR': str(self.root / 'claude'),
            'CODEX_HOME': str(self.root / 'codex'),
        }))

    def stub(self, name='agy', stdout='', code=0, *, folder=None, delay=0):
        path = (folder or self.bin) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'#!{sys.executable}\nimport json, sys, time\n'
            f'with open({str(self.calls)!r}, "a") as log:\n'
            '    log.write(json.dumps(sys.argv) + "\\n")\n'
            f'time.sleep({delay!r})\n'
            f'sys.stdout.write({stdout!r})\n'
            f'sys.exit({code})\n'
        )
        path.chmod(0o700)
        return path

    def recorded(self):
        return [json.loads(line) for line in self.calls.read_text().splitlines()] if self.calls.exists() else []


class AntigravityIdentityTests(StubProfile):
    def test_selectable_agent_with_its_own_cli_name_and_profile(self):
        self.assertEqual(harness.AGENTS.get('antigravity'), 'Antigravity')
        self.assertEqual(list(harness.AGENTS)[-1], 'antigravity')
        self.assertEqual(harness.CLI_NAME['antigravity'], 'agy')
        with harness.agent_profile('antigravity') as cli:
            self.assertEqual(cli, 'antigravity')
            self.assertEqual(os.environ['CODEX_HOME'], str(self.root / 'codex'))

    def test_detection_uses_mise_install_path_and_never_runs_the_shim(self):
        shim = self.stub(folder=self.root / 'mise' / 'shims')
        os.environ['PATH'] = str(shim.parent)
        installed = self.stub(folder=self.root / 'install' / 'bin')
        inventory = {'antigravity-cli': [{
            'installed': True, 'active': True, 'version': '1.5.29',
            'install_path': str(installed.parent.parent),
        }]}
        self.assertEqual(harness.agent_tool('antigravity', inventory), {
            'installation': 'installed', 'binary': str(installed), 'version': '1.5.29',
        })
        self.assertEqual(harness.detect_tool('agy', {})['installation'], 'launcher-only')
        self.assertEqual(self.recorded(), [])

    def test_version_is_confirmed_by_the_cli(self):
        binary = self.stub(stdout='1.5.29\n')
        tool = {'installation': 'installed', 'binary': str(binary), 'version': '1.5.29'}
        self.assertEqual(agent_runtime.check_version('agy', tool), '1.5.29')
        self.assertEqual(self.recorded(), [[str(binary), '--version']])
        with self.assertRaises(agent_runtime.AgentError):
            agent_runtime.check_version('agy', {**tool, 'version': '1.5.28'})

    def test_install_update_and_uninstall_are_refused_without_running_mise(self):
        self.stub('mise')
        self.stub()
        for action in ('install', 'update', 'uninstall'):
            with self.subTest(action=action), self.assertRaisesRegex(agent_runtime.AgentError, 'Antigravity'):
                agent_runtime.operate('agy', action, {}, harness.detect_tool, harness.mise_inventory)
        self.assertEqual(self.recorded(), [])

    def test_update_all_skips_antigravity_even_if_reported_as_managed(self):
        binary = self.stub()
        self.stub('mise', stdout='{}')
        self.stub('omarchy')
        current = {'agents': [{'id': 'antigravity', 'name': 'Antigravity', 'enabled': True,
                               'installation': 'installed', 'manager': 'mise', 'binary': str(binary)}],
                   'components': [{'id': 'superpowers', 'targets': []}]}
        with patch.object(harness, 'status', return_value=current), \
                patch.object(harness.shared_memory, 'inspect_runtime', return_value={'installed': False}):
            result = harness.update_runtimes({'agents': {'antigravity': True}}, 'core')
        self.assertEqual(result['updateErrors'], [])
        self.assertEqual([call[1:] for call in self.recorded() if Path(call[0]).name == 'mise'],
                         [['ls', '--installed', '--json']])
        self.assertFalse(any(Path(call[0]).name == 'agy' for call in self.recorded()))

    def test_saved_roles_allow_antigravity_for_every_role_and_reject_unknown_agents(self):
        row = dict(manual=True, agent='antigravity', model='gemini-4-neon', effort='high')
        roles = {key: row for key in ('review', 'simple', 'plan', 'code')}
        harness.save_config({'schemaVersion': 1, 'team': {'roles': roles}})
        self.assertEqual(harness.load_config()['team']['roles'], roles)
        with self.assertRaises(harness.HarnessError):
            harness.save_config({'schemaVersion': 1, 'team': {'roles': {'review': {**row, 'agent': 'unknown'}}}})
            harness.load_config()

    def test_profile_home_is_native_and_independent_of_other_profiles(self):
        self.assertEqual(native_plugins.agent_home('antigravity'), self.home / '.gemini' / 'antigravity-cli')

    def test_launch_and_auth_use_the_native_terminal_without_policy_flags(self):
        omarchy = self.stub('omarchy')
        binary = self.stub()
        for action in ('launch', 'login'):
            with self.subTest(action=action), patch.object(native_launcher.subprocess, 'Popen') as popen:
                if action == 'launch':
                    native_launcher.launch(str(binary), 'antigravity', self.home, config={})
                else:
                    native_launcher.authenticate(str(binary), 'antigravity', self.home)
                expected = [str(omarchy), 'launch', 'terminal', '/usr/bin/env',
                            '-u', 'CODEX_HOME', '-u', 'CLAUDE_CONFIG_DIR', str(binary)]
                self.assertEqual(popen.call_args.args[0], expected + (['login'] if action == 'login' else []))
        self.assertEqual(context_policy.launch_options('antigravity', context_policy.resolve({}, 'jefe')), ([], []))

    def test_unintegrated_components_are_excluded_from_reconciliation(self):
        row = dict(id='antigravity', name='Antigravity', enabled=True, installation='installed',
                   binary=str(self.stub()), version='1.5.29')
        for key in harness.MANAGED:
            with self.subTest(key=key):
                component = harness.component_status(key, {}, [row])
                self.assertTrue(component['targets'][0]['unsupported'])
                self.assertEqual(component['selectedCount'], 0)
                with self.assertRaises(native_plugins.PluginError):
                    harness.apply_component({}, key, 'antigravity', 'enable', row)
        self.assertEqual(self.recorded(), [])
        self.assertFalse((self.home / '.gemini').exists())

    def test_ai_check_skips_antigravity_without_running_inference_or_reading_memory(self):
        row = dict(id='antigravity', name='Antigravity', enabled=True,
                   installation='installed', binary=str(self.stub()))
        result = ai_check.run({}, {'agents': [row]})['results'][0]
        self.assertTrue(result['skipped'])
        self.assertEqual(i18n.localize(result, 'en')['warnings'],
                         ['Antigravity skipped: checking it would use account quota.'])
        self.assertEqual(self.recorded(), [])
        self.assertFalse((self.root / 'data').exists())

    def test_installed_agent_is_available_for_manual_roles_without_pi_setup(self):
        self.stub()
        config = {'agents': {'antigravity': True}, 'team': {'enabled': True}}
        row = next(row for row in harness.status(config)['agents'] if row['id'] == 'antigravity')
        self.assertEqual((row['manager'], row['setupState'], row['missingComponents']), ('external', 'ready', []))


class AntigravityModelsTests(StubProfile):
    def test_parser_groups_efforts_without_leaking_other_providers_or_invalid_rows(self):
        import native_antigravity

        self.assertEqual(native_antigravity.parse_models(MODELS_TSV), MODELS)
        self.assertEqual(native_antigravity.model_id('gemini-4-neon', 'high'), 'gemini-4-neon-high')

    def test_empty_catalog_uses_the_static_fallback(self):
        selected, catalog, free_pi = harness.team_context({'agents': {'antigravity': True}})
        rows = team.options(selected, catalog, free_pi, False)
        self.assertEqual([(row['model'], row['efforts']) for row in rows], [
            ('gemini-4-neon', ['low', 'medium', 'high', 'xhigh']),
            ('gemini-4-carbon', ['low', 'medium', 'high']),
            ('gemini-4-hydrogen', ['low', 'medium', 'high', 'xhigh']),
        ])
        self.assertEqual(team.effective({}, selected, catalog, free_pi)['roles'], {})

    def test_failed_model_reads_preserve_all_cached_catalogs_and_save_a_notice(self):
        config = {'teamModels': {'antigravity': MODELS, 'codex': [{'id': 'existing'}]}}
        before = json.dumps(config['teamModels'])
        for stdout, code, delay in ((MODELS_TSV, 2, 0), ('junk', 0, 0),
                                    (MODELS_TSV + 'x' * 65536, 0, 0), (MODELS_TSV, 0, 1)):
            with self.subTest(code=code, length=len(stdout), delay=delay):
                self.stub(stdout=stdout, code=code, delay=delay)
                # Keep the real timeout path while shortening this fixture's wait.
                import native_antigravity
                with patch.object(native_antigravity, 'MODEL_TIMEOUT', 0.2):
                    warning = harness.refresh_antigravity_models(config)
                self.assertIn('Antigravity', warning)
                self.assertEqual(json.dumps(config['teamModels']), before)
                self.assertIn(warning, config['team']['notices'])

    def test_codex_refresh_preserves_antigravity_models(self):
        self.stub('codex')
        config = {'agents': {'codex': True}, 'teamModels': {'antigravity': MODELS}}
        reply = {'data': [{'id': 'gpt-6.1-sol', 'supportedReasoningEfforts': [{'reasoningEffort': 'high'}]}]}
        with patch.object(native_plugins, 'codex_request', return_value=reply):
            self.assertEqual(harness.refresh_team_models(config), '')
        self.assertEqual(config['teamModels']['antigravity'], MODELS)
        self.assertEqual(config['teamModels']['codex'], reply['data'])
        self.assertTrue(config['teamModels']['checkedAt'])

    def test_activation_and_refresh_read_models_once_without_codex(self):
        binary = self.stub(stdout=MODELS_TSV)
        for activate in ('prepare_agent', 'select_agents', 'refresh_connections'):
            with self.subTest(activate=activate):
                self.calls.unlink(missing_ok=True)
                config = {'schemaVersion': 1, 'team': {'enabled': True}}
                if activate == 'prepare_agent':
                    harness.prepare_agent(config, 'antigravity')
                elif activate == 'select_agents':
                    harness.select_agents(config, {'antigravity'})
                else:
                    config['agents'] = {'antigravity': True}
                    self.assertEqual(harness.refresh_connections(config), [])
                self.assertEqual(harness.load_config()['teamModels']['antigravity'], MODELS)
                self.assertEqual(self.recorded(), [[str(binary), 'models']])

    def test_catalog_command_reads_only_selected_antigravity(self):
        binary = self.stub(stdout=MODELS_TSV)
        harness.save_config({'schemaVersion': 1, 'agents': {'antigravity': True}})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['team-models']), 0)
        reply = json.loads(output.getvalue())
        self.assertTrue(reply['ok'])
        self.assertEqual([row['id'] for row in reply['data']['usage']], ['antigravity'])
        self.assertEqual(harness.load_config()['teamModels']['antigravity'], MODELS)
        self.assertEqual(self.recorded(), [[str(binary), 'models'], [str(binary), 'usage']])


class AntigravityRolesTests(StubProfile):
    row = dict(agent='antigravity', model='gemini-4-neon', effort='high')

    def test_recipes_use_agy_print_json_and_the_mode_for_each_role(self):
        for role, mode in (('review', 'plan'), ('simple', 'plan'), ('plan', 'plan'), ('code', 'accept-edits')):
            with self.subTest(role=role):
                [line] = native_team.role_commands(role, self.row, ['antigravity'], settings_file=self.root / 'settings.json')
                self.assertTrue(line.endswith(' </dev/null'))
                argv = shlex.split(line.removesuffix(' </dev/null'))
                marker = argv.index('--')
                self.assertEqual(argv[marker - 6:marker], ['--agent', 'antigravity', '--role', role, '--cwd', '<dir>'])
                self.assertEqual(argv[marker + 1:], [
                    'agy', '-p', '<encargo>', '--output-format', 'json',
                    '--model', 'gemini-4-neon-high', '--mode', mode,
                ])

    def test_unknown_roles_and_invalid_model_ids_cannot_generate_a_recipe(self):
        self.assertTrue(native_team.role_commands('unknown', self.row, ['antigravity'])[0].startswith('# Antigravity:'))
        for model in ('--continue', 'claude-opus-5-5', 'gemini-pro-orchestrator', 'x; echo e'):
            with self.subTest(model=model):
                [line] = native_team.role_commands('review', {**self.row, 'model': model}, ['antigravity'])
                self.assertTrue(line.startswith('# Antigravity:'))

    def test_review_with_antigravity_is_independent_of_claude_code_assignment(self):
        config = {'agents': {'claude': True, 'antigravity': True}}
        selected, catalog, free_pi = harness.team_context(config)
        args = dict(selected=selected, catalog=catalog, free_pi=free_pi, paid_ok=False)
        team.set_role(config, 'code', 'claude', 'opus', 'high', **args)
        team.set_role(config, 'review', 'antigravity', 'gemini-4-neon', 'high', **args)
        state = team.effective(config, selected, catalog, free_pi)
        self.assertEqual(state['roles']['review']['agent'], 'antigravity')
        self.assertEqual(state['independence'], [])
        self.assertNotIn('no hay revisión independiente', native_team.review_rule(state['roles']))
        self.assertFalse(any(row['agent'] == 'antigravity' for row in team.alternatives('review', state['roles'], state['options'])))

    def test_team_set_command_persists_antigravity_for_code(self):
        harness.save_config({'schemaVersion': 1, 'agents': {'antigravity': True}})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['team-set', 'code', 'antigravity', 'gemini-4-neon', '--effort', 'high']), 0)
        self.assertEqual(harness.load_config()['team']['roles']['code'], {**self.row, 'manual': True})

    def test_second_coder_command_saves_switch_and_syncs_only_enabled_team(self):
        harness.save_config({'schemaVersion': 1, 'agents': {'antigravity': True}})
        with patch.object(harness, 'manage_component') as manage, \
                patch.object(harness, 'status', return_value={}), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['team-second-coder', 'true']), 0)
            config = harness.load_config()
            self.assertIs(config.get('secondCoder'), True)
            manage.assert_not_called()
            config['team'] = {'enabled': True, 'roles': {'code2': {**self.row, 'manual': True}}}
            harness.save_config(config)
            self.assertEqual(harness.main(['team-second-coder', 'false']), 0)
            config = harness.load_config()
            self.assertIs(config.get('secondCoder'), False)
            self.assertEqual(config['team']['roles']['code2'], {**self.row, 'manual': True})
            manage.assert_called_once_with(config, 'team', 'sync')

    def test_team_set_command_persists_antigravity_for_code2(self):
        harness.save_config({'schemaVersion': 1, 'agents': {'antigravity': True}})
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(harness.main(['team-set', 'code2', 'antigravity', 'gemini-4-neon', '--effort', 'high']), 0)
        self.assertEqual(harness.load_config()['team']['roles']['code2'], {**self.row, 'manual': True})

    def test_settings_reject_unknown_coder_role(self):
        harness.save_config({'schemaVersion': 1, 'team': {'roles': {'code3': {**self.row, 'manual': True}}}})
        with self.assertRaises(harness.HarnessError):
            harness.load_config()

    def test_generated_skill_describes_native_modes_and_limits(self):
        state = {'selected': ['antigravity'], 'roles': {'review': self.row, 'code': self.row}}
        skill = native_team.text({'profile': 'claude'}, self.root / 'settings.json', team=state)
        self.assertIn('Antigravity: Revisar, Tareas sencillas y Planificar en `--mode plan`', skill)
        self.assertIn('agy guarda artefactos en su carpeta interna', skill)
        self.assertIn('Programar en `--mode accept-edits` sin sandbox del sistema', skill)
        self.assertIn('agy -p', skill)


class AntigravityRunTests(StubProfile):
    report = dict(status='ok', references='backend/context_run.py:1', tests='Passed', error='', pending='')
    flags = ['--output-format', 'json', '--model', 'gemini-4-neon-high', '--mode', 'plan']

    def payload(self, status='SUCCESS', response=None):
        return {
            'conversation_id': 'synthetic', 'status': status,
            'response': json.dumps(self.report) if response is None else response,
            'duration_seconds': 0.25, 'num_turns': 1,
            'usage': {'input_tokens': 37, 'output_tokens': 12, 'thinking_tokens': 7,
                      'cache_read_tokens': 10, 'total_tokens': 56},
        }

    def run_report(self, binary, args, config=None, *, role='review'):
        out = io.StringIO()
        code = context_run.run([str(binary), *args], 'antigravity', role, config or {}, self.root, output=out)
        return code, json.loads(out.getvalue())

    def test_generated_second_coder_recipe_passes_context_run_validation(self):
        row = dict(agent='antigravity', model='gemini-4-neon', effort='high')
        skill = native_team.text({'profile': 'claude'}, self.root / 'settings.json',
                                 team={'selected': ['antigravity'], 'roles': {'code2': row}})
        _, marker, recipe = skill.partition('\nProgramar 2:\n```sh\n')
        self.assertTrue(marker)
        argv = shlex.split(recipe.splitlines()[0].removesuffix(' </dev/null'))
        cli = argv[argv.index('--') + 1:]
        self.assertEqual(cli[0], 'agy')
        binary = self.stub(stdout=json.dumps(self.payload()))
        self.assertEqual(self.run_report(binary, cli[1:], role=argv[argv.index('--role') + 1]), (0, self.report))

    def test_schema_goes_after_the_print_switch_with_fresh_workers_on_or_off(self):
        binary = self.stub(stdout=json.dumps(self.payload(), indent=2))
        for fresh in (True, False):
            with self.subTest(fresh=fresh):
                self.calls.unlink(missing_ok=True)
                config = {'context': {'fresh_worker_per_subtask': fresh}}
                args = [*self.flags[:2], '--print', 'revisa --continue en el código', *self.flags[2:]]
                self.assertEqual(self.run_report(binary, args, config), (0, self.report))
                [recorded] = self.recorded()
                self.assertEqual(recorded[:4], [str(binary), '--output-format', 'json', '--print'])
                self.assertEqual(recorded[5:], self.flags[2:])
                self.assertTrue(recorded[4].startswith('revisa --continue en el código\n\n'))
                schema = json.loads(recorded[4][recorded[4].index('{'):])
                self.assertEqual(set(schema['required']), set(self.report))
                self.assertFalse(schema['additionalProperties'])

    def test_refuses_bad_recipes_before_launch_for_every_policy(self):
        binary = self.stub(stdout=json.dumps(self.payload()))
        valid = ['-p', 'task', *self.flags]
        cases = [
            self.flags, ['-p', *self.flags], ['-p', '-task', *self.flags], ['-p', '', *self.flags],
            [*valid, '--print', 'second'], ['--print=task', *self.flags], ['--', *valid],
            ['-p', 'task', '--output-format', 'text', *self.flags[2:]],
            ['-p', 'task', *self.flags[2:]], [*valid, '--output-format', 'text'],
            [*valid, '--continue'], [*valid, '--continue=true'], [*valid, '--conversation', 'id'],
            [*valid, '--conversation=id'], [*valid, '--dangerously-skip-permissions'],
            ['-p', 'task', *self.flags[:-2]], [*valid, '--effort', 'high'], [*valid, '--json-schema', '{}'],
        ]
        with patch.object(context_run.os, 'execvpe', side_effect=AssertionError('invalid recipe reached exec')):
            for context in ({}, {'fresh_worker_per_subtask': False}, {'enabled': False}):
                for args in cases:
                    with self.subTest(context=context, args=args), self.assertRaises(ValueError):
                        self.run_report(binary, args, {'context': context})
                for role, mode in (('review', 'plan'), ('simple', 'plan'), ('plan', 'plan'), ('code', 'accept-edits')):
                    for invalid in {'plan', 'accept-edits', 'auto', 'unknown'} - {mode}:
                        args = [*valid[:-1], invalid]
                        with self.subTest(context=context, role=role, mode=invalid), self.assertRaises(ValueError):
                            self.run_report(binary, args, {'context': context}, role=role)
                with self.subTest(context=context, role='code'), self.assertRaises(ValueError):
                    self.run_report(binary, [*valid[:-1], 'accept-edits', '--dangerously-skip-permissions'],
                                    {'context': context}, role='code')
        self.assertEqual(self.recorded(), [])

    def test_wrapper_cli_with_context_enabled_preserves_the_report_and_skips_token_storage(self):
        binary = self.stub(stdout=json.dumps(self.payload()))
        wrapper = Path(context_run.__file__)
        args = ['-p', 'task', *self.flags]
        completed = subprocess.run([  # noqa: S603 -- local wrapper and test stub
            sys.executable, str(wrapper), '--agent', 'antigravity', '--role', 'review',
            '--cwd', str(self.root), '--', str(binary), *args,
        ], capture_output=True, text=True, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), self.report)
        self.assertFalse(any((self.root / 'state').rglob('*')))

    def test_wrapper_runs_the_code_recipe_with_context_enabled_or_disabled(self):
        payload = self.payload()
        binary = self.stub(stdout=json.dumps(payload))
        settings = self.root / 'settings.json'
        flags = [*self.flags[:-1], 'accept-edits']
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.calls.unlink(missing_ok=True)
                settings.write_text(json.dumps({'context': {'enabled': enabled}}))
                completed = subprocess.run([  # noqa: S603 -- local wrapper and test stub
                    sys.executable, str(Path(context_run.__file__)), '--settings', str(settings),
                    '--agent', 'antigravity', '--role', 'code', '--cwd', str(self.root),
                    '--', str(binary), '-p', 'task', *flags,
                ], capture_output=True, text=True, timeout=10)
                self.assertEqual(completed.returncode, 0, completed.stderr)
                self.assertEqual(json.loads(completed.stdout), self.report if enabled else payload)
                [recorded] = self.recorded()
                self.assertEqual(recorded[:2], [str(binary), '-p'])
                self.assertEqual(recorded[3:], flags)
                if enabled:
                    self.assertTrue(recorded[2].startswith('task\n\n'))
                else:
                    self.assertEqual(recorded[2], 'task')

    def test_status_and_exit_determine_native_failure_and_never_retry(self):
        for status, exit_code, expected in (('FAILED', 0, 1), ('QUOTA', 0, 1),
                                            ('LOGIN', 0, 1), ('SUCCESS', 5, 5)):
            with self.subTest(status=status, exit_code=exit_code):
                self.calls.unlink(missing_ok=True)
                binary = self.stub(stdout=json.dumps(self.payload(status)), code=exit_code)
                code, report = self.run_report(binary, ['-p', 'task', *self.flags])
                self.assertEqual(code, expected)
                self.assertEqual(report['status'], 'failed')
                self.assertEqual(report['references'], '')
                self.assertTrue(report['error'])
                [recorded] = self.recorded()
                self.assertEqual(recorded[3:], self.flags)

    def test_success_when_response_mentions_quota_login_or_task_failure(self):
        report = {**self.report, 'status': 'failed', 'error': 'Quota exceeded and login expired in the example.'}
        binary = self.stub(stdout=json.dumps(self.payload(response=json.dumps(report))))
        self.assertEqual(self.run_report(binary, ['-p', 'task', *self.flags]), (0, report))

    def test_malformed_or_oversized_native_output_fails_closed(self):
        for stdout in ('noise', json.dumps({'response': json.dumps(self.report)}),
                       json.dumps(self.payload(response='no report')), json.dumps(self.payload()) + '\n' * (2**20)):
            with self.subTest(length=len(stdout)):
                binary = self.stub(stdout=stdout)
                code, report = self.run_report(binary, ['-p', 'task', *self.flags])
                self.assertEqual(code, 1)
                self.assertEqual(report['status'], 'failed')
                self.assertEqual(report['references'], '')

    def test_prompt_instructs_antigravity_not_to_use_shell(self):
        binary = self.stub(stdout=json.dumps(self.payload()))
        flags = [*self.flags[:-1], 'accept-edits']
        for language, expected in (
            ('es', 'No ejecutes comandos de shell (en modo headless se deniegan); usa solo tus herramientas de leer y editar archivos; las pruebas las ejecuta quien dirige.'),
            ('en', 'Do not run shell commands (they are denied in headless mode); use only your file reading and editing tools; tests are run by the lead.'),
        ):
            with self.subTest(language=language), i18n.using(language):
                self.calls.unlink(missing_ok=True)
                self.assertEqual(self.run_report(binary, ['-p', 'task', *flags], role='code'), (0, self.report))
                [recorded] = self.recorded()
                self.assertIn(expected, recorded[2])
                schema = json.loads(recorded[2][recorded[2].index('{'):])
                self.assertEqual(set(schema['required']), set(self.report))

    def test_empty_response_with_denied_actions_reports_headless_permission_error(self):
        payload = {**self.payload(response=''),
                   'denied_actions': [{'display_name': 'Bash'}, {'display_name': 'Bash'}, {'display_name': 'Write'}]}
        raw = json.dumps(payload)
        self.assertEqual(native_antigravity.read_result(raw), ('', None))
        self.assertEqual(native_antigravity.denied_names(raw), ['Bash', 'Write'])
        binary = self.stub(stdout=raw)
        for language, fragment in (('es', 'denegó acciones por falta de permiso en modo headless'),
                                   ('en', 'denied actions due to missing permissions in headless mode')):
            with self.subTest(language=language), i18n.using(language):
                code, report = self.run_report(binary, ['-p', 'task', *self.flags])
                self.assertEqual(code, 1)
                self.assertEqual(report['status'], 'failed')
                self.assertEqual(report['references'], '')
                self.assertIn(fragment, report['error'])
                self.assertIn('Bash', report['error'])
                self.assertIn('Write', report['error'])
                self.assertNotIn('informe final', report['error'])
        many = json.dumps({'denied_actions': [{'display_name': f'Tool{i}_' + 'x' * 50} for i in range(8)] + ['bad', {}]})
        bounded = native_antigravity.denied_names(many)
        self.assertEqual(len(bounded), native_antigravity.MAX_DENIED_NAMES)
        self.assertTrue(all(len(name) <= native_antigravity.MAX_DENIED_NAME_LEN for name in bounded))

    def test_denied_names_strips_control_characters_and_ignores_empty_results(self):
        raw = json.dumps({'denied_actions': [
            {'display_name': '\x1b[31mBash\x1b[0m'},
            {'display_name': '\x1b\x07\x00'},
            {'display_name': '\x1b \x07'},
            {'display_name': '\x1b' * (native_antigravity.MAX_DENIED_NAME_LEN + 5) + 'Write'},
        ]})
        names = native_antigravity.denied_names(raw)
        self.assertEqual(names, ['[31mBash[0m', 'Write'])
        self.assertTrue(all('\x1b' not in name and name.isprintable() for name in names))

    def test_without_denied_actions_or_with_valid_report_behavior_is_unchanged(self):
        with i18n.using('es'):
            for payload in (self.payload(response=''), {**self.payload(response=''), 'denied_actions': []}):
                with self.subTest(denied='denied_actions' in payload):
                    binary = self.stub(stdout=json.dumps(payload))
                    code, report = self.run_report(binary, ['-p', 'task', *self.flags])
                    self.assertEqual(code, 1)
                    self.assertEqual(report['status'], 'failed')
                    self.assertEqual(report['error'], 'El obrero no entregó el informe final de cinco campos.')
        with_report = {**self.payload(), 'denied_actions': [{'display_name': 'Bash'}]}
        binary = self.stub(stdout=json.dumps(with_report))
        self.assertEqual(self.run_report(binary, ['-p', 'task', *self.flags]), (0, self.report))


class AntigravityUsageTests(StubProfile):
    reset = '2026-12-19T03:33:25Z'
    usage = (
        'Gemini Models	Weekly Limit Remaining	98%	2026-12-19T03:33:25Z\n'
        'Gemini Models	Five Hour Limit Remaining	98%	2026-12-12T08:33:25Z\n'
        'Claude and GPT models	Weekly Limit Remaining	100%	\n'
        'Claude and GPT models	Five Hour Limit Remaining	100%	\n'
    )

    def setUp(self):
        super().setUp()
        clock = self.enterContext(patch.object(usage_summary, 'datetime', wraps=datetime))
        clock.now.return_value = datetime(2026, 12, 12, 3, tzinfo=timezone.utc)

    def test_parse_usage_reads_all_tsv_windows(self):
        limits = native_antigravity.parse_usage(self.usage)
        self.assertEqual(
            [(limit['label'], round(limit['percent'] * 100, 8), limit['resetsAt']) for limit in limits],
            [('Gemini Models · Weekly (7-day)', 2, self.reset),
             ('Gemini Models · 5h', 2, '2026-12-12T08:33:25Z'),
             ('Claude and GPT models · Weekly (7-day)', 0, ''),
             ('Claude and GPT models · 5h', 0, '')],
        )

    def session_quota(self):
        path = Path(__file__).resolve().parents[1] / 'tools/session_usage.py'
        spec = importlib.util.spec_from_file_location('session_usage_cli', path)
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        with patch.object(sys, 'argv', [str(path), '--profile', 'antigravity']), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                code = cli.main()
            except SystemExit as error:
                self.fail(f'No se pudo consultar la cuota de antigravity: {error.code} {err.getvalue().splitlines()[-1]}')
        return code, json.loads(out.getvalue())

    def test_session_usage_converts_remaining_tsv_to_used_percent(self):
        binary = self.stub(stdout=self.usage)
        code, result = self.session_quota()
        self.assertEqual(self.recorded(), [[str(binary), 'usage']])
        self.assertEqual(code, 0)
        self.assertTrue(result['ok'])
        self.assertFalse(result['handoffRequired'])
        self.assertTrue(result['availableForContinuation'])
        self.assertEqual(result['windows']['fiveHour']['usedPercent'], 2)
        self.assertEqual(result['windows']['weekly']['remainingPercent'], 98)
        self.assertEqual(result['windows']['weekly']['resetsAt'], self.reset)

    def test_session_usage_uses_gemini_thresholds_inclusive(self):
        for five_hour, weekly, handoff in (('5.01%', '2.01%', False), ('5%', '98%', True), ('98%', '2%', True)):
            with self.subTest(five_hour=five_hour, weekly=weekly):
                sample = self.usage.replace('Five Hour Limit Remaining\t98%', f'Five Hour Limit Remaining\t{five_hour}')
                sample = sample.replace('Weekly Limit Remaining\t98%', f'Weekly Limit Remaining\t{weekly}')
                self.stub(stdout=sample.replace('100%', '0%'))  # Unrelated models are exhausted.
                code, result = self.session_quota()
                self.assertEqual(code, 0)
                self.assertIs(result['handoffRequired'], handoff)
                self.assertIs(result['availableForContinuation'], not handoff)

    def test_session_usage_reports_unknown_without_verified_gemini_windows(self):
        for stdout, status in ((self.usage, 1), ('', 0), (self.usage.split('\n', 1)[1], 0)):
            with self.subTest(stdout=bool(stdout), status=status):
                self.stub(stdout=stdout, code=status)
                code, result = self.session_quota()
                self.assertEqual(code, 1)
                self.assertFalse(result['ok'])
                self.assertIsNone(result['handoffRequired'])
                self.assertNotIn('windows', result)

    def test_parse_usage_rejects_invalid_rows(self):
        invalid_usage = (
            f'Gemini Models\tDaily\t100%\t{self.reset}\n'
            f'Gemini Models\t5h\t101%\t{self.reset}\n'
            f'Gemini Models\t5h\t-1%\t{self.reset}\n'
            'Gemini Models\t5h\t20%\tinvalid\n'
            f'Gemini Models\t5h\t20%\t{self.reset}\textra\n'
            f'<img src="remote">\t5h\t20%\t{self.reset}\n'
            'bad\n'
        )
        self.assertEqual(native_antigravity.parse_usage(invalid_usage), [])

    def rows(self, binary, **state):
        agent = {'id': 'antigravity', 'enabled': True, 'installation': 'installed', 'binary': str(binary)}
        return usage_summary.rows([{**agent, **state}])

    def test_home_bars_use_gemini_and_detail_lists_both_groups(self):
        binary = self.stub(stdout=self.usage)
        self.assertEqual(len(rows := self.rows(binary)), 1)
        row = rows[0]
        self.assertEqual((row['id'], row['name'], row['tier']), ('antigravity', 'Antigravity', ''))
        self.assertEqual((row['five'], row['weekly'], row['notice']), (2, 2, ''))
        self.assertEqual([(window['label'], window['percent']) for window in row['windows']],
                         [('Gemini Models · Weekly (7-day)', 2), ('Gemini Models · 5h', 2),
                          ('Claude and GPT models · Weekly (7-day)', 0), ('Claude and GPT models · 5h', 0)])
        self.assertEqual([bool(window['reset']) for window in row['windows']], [True, True, False, False])
        self.assertEqual(self.recorded(), [[str(binary), 'usage']])

    def test_absent_gemini_group_leaves_home_bars_empty(self):
        binary = self.stub(stdout=f'Claude and GPT models\tWeekly\t0%\t{self.reset}\n')
        self.assertEqual(len(rows := self.rows(binary)), 1)
        row = rows[0]
        self.assertIsNone(row['five'])
        self.assertIsNone(row['weekly'])
        self.assertEqual(row['notice'], '')
        self.assertEqual(row['windows'][0]['percent'], 100)

    def test_missing_quota_shows_notice_and_next_read_uses_fresh_data(self):
        for output, code in ((self.usage, 1), ('unexpected output', 0), (self.usage + '\n' * 2**20, 0)):
            with self.subTest(length=len(output), code=code):
                binary = self.stub(stdout=output, code=code)
                self.assertEqual(len(rows := self.rows(binary)), 1)
                row = i18n.localize(rows[0], 'en')
                self.assertIsNone(row['five'])
                self.assertIsNone(row['weekly'])
                self.assertEqual(row['windows'], [])
                self.assertEqual(row['notice'],
                                 'Could not read Antigravity usage. If your session expired, sign in from the panel.')
        self.assertEqual(len(rows := self.rows(self.stub(stdout=self.usage))), 1)
        self.assertEqual(rows[0]['five'], 2)
        self.assertEqual(self.recorded(), [[str(binary), 'usage']] * 4)

    def test_usage_never_runs_an_unverified_binary(self):
        binary = self.stub(stdout=self.usage)
        self.assertEqual(self.rows(binary.name), [])
        self.assertEqual(self.rows(binary, enabled=False), [])
        self.assertEqual(self.rows(binary, installation='launcher-only'), [])
        binary.chmod(0o600)
        self.assertEqual(self.rows(binary), [])
        self.assertEqual(self.rows(self.bin), [])
        self.assertEqual(self.recorded(), [])

    def test_panel_ai_check_only_reads_usage_for_the_returned_snapshot(self):
        binary = self.stub(stdout=self.usage)
        harness.save_config({'schemaVersion': 1, 'agents': {'antigravity': True}})
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(harness.main(['ai-check']), 0)
        data = json.loads(output.getvalue())['data']
        self.assertTrue(data['aiCheck']['results'][0]['skipped'])
        self.assertEqual(data['usage'][0]['five'], 2)
        self.assertEqual(self.recorded(), [[str(binary), 'usage']])


class AntigravityComponentsTests(StubProfile):
    def test_unsupported_components_explain_why_and_write_nothing(self):
        import native_antigravity

        agent = dict(id='antigravity', name='Antigravity', enabled=True,
                     installation='installed', binary=str(self.stub()), version='1.5.29')
        config = {}
        self.assertEqual(set(native_antigravity.COMPONENTS), {'memory', 'superpowers', 'local-tools', 'team', 'design'})
        with i18n.using('es'):
            for key in native_antigravity.COMPONENTS:
                with self.subTest(component=key):
                    state = harness.component_status(key, config, [agent])
                    self.assertTrue(state['targets'][0]['unsupported'])
                    self.assertEqual(state['targets'][0]['detail'],
                                     'Antigravity no admite este componente en esta versión. No se escribió ninguna configuración.')
                    self.assertEqual((state['selectedCount'], state['connectedCount']), (0, 0))
                    with self.assertRaises(native_plugins.PluginError):
                        harness.apply_component(config, key, 'antigravity', 'enable', agent)
        self.assertEqual(config, {})
        self.assertEqual(self.recorded(), [])
        self.assertEqual(list(self.home.iterdir()), [])


class AntigravityPanelTests(unittest.TestCase):
    root = Path(__file__).resolve().parents[1]

    def test_settings_and_preview_list_antigravity_after_muse(self):
        settings = (self.root / 'ui/SettingsPage.qml').read_text()
        self.assertTrue('["claude", "codex", "pi", "muse", "antigravity"]' in settings)
        preview = (self.root / 'tools/preview.py').read_text()
        self.assertTrue('("claude", "codex", "pi", "muse", "agy")' in preview)

    def test_readmes_explain_roles_and_account_quota(self):
        for name, roles in (('README.md', ('Plan', 'Review', 'Simple tasks', 'Code')),
                            ('README.es.md', ('Planificar', 'Revisar', 'Tareas sencillas', 'Programar'))):
            with self.subTest(readme=name):
                source = (self.root / name).read_text()
                lines = [line for line in source.splitlines() if 'Antigravity' in line]
                self.assertTrue(any(all(term in line for term in (*roles, '`--mode accept-edits`', '`agy usage`', 'Google AI Pro'))
                                    for line in lines))
                for line in lines:
                    self.assertNotRegex(line, r'(?i)\b(?:free|gratis|gratuit[oa]s?|sin coste)\b')
