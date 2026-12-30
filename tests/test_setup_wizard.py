import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT / 'tests'))

import state_confinement


def _snapshot(
    *,
    agents=None,
    components=None,
    default_agent='',
    launcher_menu=False,
    roles=None,
    github_flow=False,
    second_coder=False,
    usage_guard=None,
    language='system',
    host='omarchy',
):
    agent_rows = agents if agents is not None else [
        {'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': False, 'setupState': 'disabled'},
        {'id': 'codex', 'name': 'Codex', 'installation': 'installed', 'enabled': False, 'setupState': 'disabled'},
        {'id': 'pi', 'name': 'Pi', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'},
    ]
    comp_map = components if components is not None else {}
    component_rows = [
        {
            'id': key,
            'enabled': bool(comp_map.get(key, False)),
            'targets': [
                {
                    'agent': row['id'],
                    'available': row['installation'] == 'installed',
                    'enabled': bool(comp_map.get(key, False)) and bool(row.get('enabled')),
                    'verified': bool(comp_map.get(key, False)) and bool(row.get('enabled')),
                }
                for row in agent_rows
            ],
        }
        for key in ('superpowers', 'memory', 'team', 'local-tools')
    ]
    selected = sorted(row['id'] for row in agent_rows if row.get('enabled'))
    return {
        'host': {'name': host, 'version': '', 'cli': ''},
        'language': 'es',
        'languagePreference': language,
        'agents': agent_rows,
        'components': component_rows,
        'launcher': {
            'defaultAgent': default_agent,
            'menu': {'enabled': launcher_menu},
        },
        'team': {
            'enabled': bool(comp_map.get('team', False)),
            'selected': selected,
            'roles': roles if roles is not None else {},
            'githubFlow': github_flow,
            'secondCoder': second_coder,
            'usageGuard': usage_guard if usage_guard is not None else {'enabled': True, 'percent': 90},
        },
    }


def _completed(stdout, returncode=0, stderr=''):
    return subprocess.CompletedProcess(['python3'], returncode, stdout=stdout, stderr=stderr)


class SetupWizardPlanStepsTests(unittest.TestCase):
    def test_plan_steps_flags_emit_expected_argv(self):
        import setup_wizard

        snap = _snapshot(
            agents=[
                {'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True, 'setupState': 'ready'},
                {'id': 'codex', 'name': 'Codex', 'installation': 'installed', 'enabled': False, 'setupState': 'disabled'},
            ],
            components={'superpowers': True, 'memory': False, 'team': False, 'local-tools': False},
            roles={'plan': {'agent': 'claude', 'model': 'sonnet', 'effort': 'medium', 'manual': True}},
            language='system',
            host='omarchy',
        )
        answers = {
            'language': 'en',
            'agents': ['claude', 'codex'],
            'default': 'codex',
            'goals': ['superpowers', 'memory', 'team'],
            'github_flow': True,
            'second_coder': True,
            'team': 'recommended',
            'roles': [('plan', 'claude', 'opus', 'high')],
            'usage_guard': 85,
            'launcher_menu': True,
        }
        steps = setup_wizard.plan_steps(answers, snap, 'omarchy')
        self.assertEqual(
            steps,
            [
                ['set-language', 'en'],
                ['set-agents', 'claude,codex'],
                ['set-default-agent', 'codex'],
                ['memory-all', 'enable'],
                ['team-all', 'enable'],
                ['team-github', 'true'],
                ['team-second-coder', 'true'],
                ['team-recommend'],
                ['team-set', 'plan', 'claude', 'opus', '--effort', 'high'],
                ['usage-guard', 'true', '85'],
                ['launcher-menu', 'true'],
            ],
        )

    def test_plan_steps_no_changes_returns_empty(self):
        import setup_wizard

        snap = _snapshot(
            agents=[{'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True, 'setupState': 'ready'}],
            components={'superpowers': True, 'memory': True, 'team': False, 'local-tools': False},
            default_agent='claude',
            github_flow=True,
            second_coder=False,
            usage_guard={'enabled': True, 'percent': 88},
            language='es',
            launcher_menu=True,
            host='omarchy',
        )
        answers = {
            'language': 'es',
            'agents': ['claude'],
            'default': 'claude',
            'goals': ['superpowers', 'memory'],
            'team': 'keep',
            'github_flow': True,
            'second_coder': False,
            'usage_guard': 88,
            'launcher_menu': True,
        }
        self.assertEqual(setup_wizard.plan_steps(answers, snap, 'omarchy'), [])
        self.assertEqual(setup_wizard.plan_steps({}, snap, 'omarchy'), [])

    def test_plan_steps_none_host_omits_launcher_menu(self):
        import setup_wizard
        from host_shell import Host

        snap = _snapshot(host='none', launcher_menu=False)
        self.assertEqual(setup_wizard.plan_steps({'launcher_menu': True}, snap, 'none'), [])
        self.assertEqual(setup_wizard.plan_steps({'launcher_menu': True}, snap, Host('none', None)), [])
        self.assertEqual(setup_wizard.plan_steps({'launcher_menu': True}, snap, {'name': 'none'}), [])

    def test_plan_steps_first_selection_disables_unwanted_goals(self):
        import setup_wizard

        snap = _snapshot()
        steps = setup_wizard.plan_steps({'agents': ['claude'], 'goals': ['superpowers']}, snap, 'none')
        self.assertEqual(
            steps,
            [
                ['set-agents', 'claude'],
                ['superpowers-all', 'enable'],
                ['memory-all', 'disable'],
                ['team-all', 'disable'],
                ['local-tools-all', 'disable'],
            ],
        )

    def test_plan_steps_design_is_enabled_only_when_requested(self):
        import setup_wizard

        goals = setup_wizard.parse_goals('superpowers,design')
        steps = setup_wizard.plan_steps({'agents': ['claude'], 'goals': goals}, _snapshot(), 'none')
        self.assertEqual([step for step in steps if step[0] == 'design-all'], [['design-all', 'enable']])

    def test_plan_steps_retries_design_that_is_enabled_but_not_connected(self):
        import setup_wizard

        agents = [{'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True}]
        snap = _snapshot(agents=agents)
        target = {'agent': 'claude', 'enabled': False, 'verified': False}
        design = {'id': 'design', 'enabled': True, 'targets': [target]}
        snap['components'].append(design)
        answers = {'agents': ['claude'], 'goals': ['design']}
        retry = [step for step in setup_wizard.plan_steps(answers, snap, 'none') if step[0] == 'design-all']
        self.assertEqual(retry, [['design-all', 'enable']])
        for settled in ({'enabled': True, 'verified': True}, {'blocked': True}, {'unsupported': True},
                        {'available': False}):  # profile without its CLI: connecting can only fail
            with self.subTest(settled=settled):
                design['targets'] = [{**target, **settled}]
                steps = setup_wizard.plan_steps(answers, snap, 'none')
                self.assertEqual([step for step in steps if step[0] == 'design-all'], [])

    def test_plan_steps_default_ignored_when_agent_not_selected(self):
        import setup_wizard

        snap = _snapshot()
        steps = setup_wizard.plan_steps({'agents': ['claude'], 'default': 'codex'}, snap, 'omarchy')
        self.assertEqual(steps, [['set-agents', 'claude']])

    def test_plan_steps_usage_guard_off(self):
        import setup_wizard

        snap = _snapshot(usage_guard={'enabled': True, 'percent': 90})
        self.assertEqual(setup_wizard.plan_steps({'usage_guard': False}, snap, 'none'), [['usage-guard', 'false', '90']])
        snap_off = _snapshot(usage_guard={'enabled': False, 'percent': 90})
        self.assertEqual(setup_wizard.plan_steps({'usage_guard': False}, snap_off, 'none'), [])

    def test_plan_steps_never_emits_agent_install_for_missing_cli(self):
        import setup_wizard

        snap = _snapshot(
            agents=[
                {'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': False, 'setupState': 'disabled'},
                {'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'},
            ],
        )
        steps = setup_wizard.plan_steps({'agents': ['claude', 'codex'], 'default': 'codex'}, snap, 'omarchy')
        self.assertEqual(steps, [['set-agents', 'claude']])
        self.assertFalse(any(step[0] == 'agent-install' for step in steps))

    def test_plan_steps_omits_goal_enables_when_no_effective_agents(self):
        import setup_wizard

        missing_snap = _snapshot(
            agents=[
                {'id': 'claude', 'name': 'Claude Code', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'},
                {'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'},
            ],
        )
        self.assertEqual(
            setup_wizard.plan_steps({'agents': ['claude'], 'goals': ['superpowers', 'memory', 'team', 'local-tools']}, missing_snap, 'omarchy'),
            [],
        )
        self.assertEqual(setup_wizard.plan_steps({'goals': ['superpowers']}, _snapshot(), 'omarchy'), [])

        enabled_snap = _snapshot(
            agents=[{'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True, 'setupState': 'ready'}],
            components={'superpowers': True, 'memory': False},
        )
        self.assertEqual(
            setup_wizard.plan_steps({'agents': [], 'goals': ['memory']}, enabled_snap, 'omarchy'),
            [['set-agents', 'none'], ['superpowers-all', 'disable']],
        )


class SetupWizardRunStepTests(unittest.TestCase):
    def test_run_step_ok_uses_sibling_harness(self):
        import setup_wizard

        seen = []

        def fake_runner(command):
            seen.append(command)
            return _completed(json.dumps({'ok': True, 'message': 'Guardado.', 'data': {'a': 1}}))

        result = setup_wizard.run_step(['usage-guard', 'true', '85'], runner=fake_runner)
        self.assertEqual(
            seen,
            [[sys.executable, str(ROOT / 'backend/harness.py'), 'usage-guard', 'true', '85']],
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['argv'], ['usage-guard', 'true', '85'])
        self.assertEqual(result['message'], 'Guardado.')
        self.assertEqual(result['error'], '')
        self.assertEqual(result['data'], {'a': 1})

    def test_a_timed_out_step_never_leaks_its_command_or_restore_token(self):
        import setup_wizard

        token = 'a1' * 32

        def fake_runner(command):
            raise subprocess.TimeoutExpired(command, 180)

        result = setup_wizard.run_step(['memory-restore', '/x/ai-team-memory.zip', token], runner=fake_runner)
        self.assertFalse(result['ok'])
        self.assertNotIn(token, result['error'])
        self.assertNotIn('harness.py', result['error'])

    def test_the_step_deadline_outlasts_every_internal_operation(self):
        import harness
        import setup_wizard

        self.assertGreater(setup_wizard.STEP_TIMEOUT_SECONDS, 3 * harness.BACKEND_OPERATION_TIMEOUT_SECONDS)
        self.assertGreater(setup_wizard.STEP_TIMEOUT_SECONDS, harness.VERSION_PROBE_TIMEOUT_SECONDS)

    def test_run_step_ok_false_returns_error(self):
        import setup_wizard

        def fake_runner(_command):
            return _completed(json.dumps({'ok': False, 'error': 'Claude Code: fallo'}), returncode=1)

        result = setup_wizard.run_step(['superpowers-all', 'enable'], runner=fake_runner)
        self.assertFalse(result['ok'])
        self.assertEqual(result['error'], 'Claude Code: fallo')

    def test_run_step_invalid_json_returns_error(self):
        import setup_wizard

        def fake_runner(_command):
            return _completed('no-es-json', returncode=1)

        result = setup_wizard.run_step(['status'], runner=fake_runner)
        self.assertFalse(result['ok'])
        self.assertTrue(result['error'])

    def test_run_step_skips_dependents_when_set_agents_fails_and_runs_independents(self):
        import setup_wizard

        snap = _snapshot()
        calls = []

        def fake_runner(command):
            argv = command[2:]
            calls.append(argv)
            if argv == ['status']:
                return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))
            if argv[0] == 'set-agents':
                return _completed(json.dumps({'ok': False, 'error': 'Claude Code: error de perfil'}), returncode=1)
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Límite de consumo guardado.'}))

        out = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'claude', '--goals', 'superpowers,design', '--usage-guard', '85', '--yes'],
            runner=fake_runner,
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 1)
        self.assertEqual(calls, [['status'], ['set-agents', 'claude'], ['usage-guard', 'true', '85']])
        self.assertIn('set-agents claude', out.getvalue())


class SetupWizardGuardAndModeTests(unittest.TestCase):
    def test_non_tty_without_flags_exits_2_without_calling_runner(self):
        import setup_wizard

        calls = []

        def fake_runner(command):
            calls.append(command)
            return _completed('{}')

        err = io.StringIO()
        out = io.StringIO()
        code = setup_wizard.main([], runner=fake_runner, stdin=io.StringIO(), stdout=out, stderr=err)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertIn('--dry-run', err.getvalue())

    def test_non_tty_yes_without_flags_exits_2_with_exact_message(self):
        import setup_wizard

        calls = []

        def fake_runner(command):
            calls.append(command)
            return _completed('{}')

        out = io.StringIO()
        err = io.StringIO()
        code = setup_wizard.main(['--yes'], runner=fake_runner, stdin=io.StringIO(), stdout=out, stderr=err)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertEqual(out.getvalue(), '')
        self.assertEqual(err.getvalue().strip(), 'Sin terminal interactiva: usa flags o --dry-run.')

    def test_non_tty_flags_without_yes_exits_2_without_writing(self):
        import setup_wizard

        calls = []

        def fake_runner(command):
            calls.append(command)
            return _completed('{}')

        err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'claude'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=io.StringIO(),
            stderr=err,
        )
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertIn('--yes', err.getvalue())

    def test_dry_run_no_calls(self):
        import setup_wizard

        snap = _snapshot()
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = io.StringIO()
        code = setup_wizard.main(
            ['--dry-run', '--agents', 'claude', '--usage-guard', '85'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('set-agents claude', out.getvalue())
        self.assertIn('usage-guard true 85', out.getvalue())

    def test_json_shape(self):
        import setup_wizard

        snap = _snapshot()

        def fake_runner(command):
            argv = command[2:]
            if argv == ['status']:
                return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Aplicado.'}))

        out = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'claude', '--usage-guard', '85', '--yes', '--json'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        payload = json.loads(out.getvalue())
        self.assertTrue(payload['ok'])
        self.assertFalse(payload['dryRun'])
        self.assertEqual(len(payload['steps']), 2)
        for step in payload['steps']:
            self.assertEqual(set(step.keys()), {'argv', 'ok', 'message', 'error'})
            self.assertTrue(step['ok'])
        self.assertEqual([item['id'] for item in payload['missing']], ['pi'])

    def test_dry_run_json_shape_without_writes(self):
        import setup_wizard

        snap = _snapshot()
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = io.StringIO()
        code = setup_wizard.main(
            ['--dry-run', '--json', '--usage-guard', '80'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        payload = json.loads(out.getvalue())
        self.assertTrue(payload['ok'])
        self.assertTrue(payload['dryRun'])
        self.assertEqual(payload['steps'][0]['argv'], ['usage-guard', 'true', '80'])

    def test_missing_cli_is_informed_and_never_installs(self):
        import setup_wizard

        snap = _snapshot(
            agents=[
                {'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': False, 'setupState': 'disabled'},
                {'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'},
                {'id': 'codex-2', 'name': 'Codex-2', 'installation': 'missing-profile', 'enabled': False, 'setupState': 'disabled'},
            ],
        )
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Agentes guardados.'}))

        out = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'claude,codex,codex-2', '--yes'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status'], ['set-agents', 'claude']])
        text = out.getvalue()
        self.assertIn('Codex', text)
        self.assertIn('Codex-2', text)
        self.assertNotIn('agent-install', text)

    def test_unsupported_install_and_backup_flags_exit_2(self):
        import setup_wizard

        for bad_argv in (['--install'], ['--backup', '/nowhere']):
            with self.subTest(argv=bad_argv), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(setup_wizard.main(bad_argv, stdin=io.StringIO(), stdout=io.StringIO()), 2)

    def test_no_effective_agents_warns_instead_of_enabling_goals(self):
        import setup_wizard

        snap = _snapshot(
            agents=[{'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'}],
        )
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = io.StringIO()
        err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'codex', '--goals', 'superpowers,memory', '--yes'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('superpowers, memory', out.getvalue())
        self.assertNotIn('superpowers-all', out.getvalue())

        json_out = io.StringIO()
        json_err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'codex', '--goals', 'superpowers', '--dry-run', '--json'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=json_out,
            stderr=json_err,
        )
        self.assertEqual(code, 0)
        payload = json.loads(json_out.getvalue())
        self.assertEqual(payload['steps'], [])
        self.assertIn('superpowers', json_err.getvalue())

    def test_skipped_goals_warning_included_in_json_output(self):
        import setup_wizard

        snap = _snapshot(
            agents=[{'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'}],
        )
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        yes_out = io.StringIO()
        yes_err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'codex', '--goals', 'superpowers,memory', '--yes', '--json'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=yes_out,
            stderr=yes_err,
        )
        expected = 'Aviso: no queda ningún agente instalado seleccionado; se omite activar objetivos (superpowers, memory).'
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        yes_payload = json.loads(yes_out.getvalue())
        self.assertTrue(yes_payload['ok'])
        self.assertFalse(yes_payload['dryRun'])
        self.assertEqual(yes_payload['steps'], [])
        self.assertEqual(yes_payload['warnings'], [expected])
        self.assertIn(expected, yes_err.getvalue())

        dry_out = io.StringIO()
        dry_err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'codex', '--goals', 'superpowers', '--dry-run', '--json'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=dry_out,
            stderr=dry_err,
        )
        expected_dry = 'Aviso: no queda ningún agente instalado seleccionado; se omite activar objetivos (superpowers).'
        self.assertEqual(code, 0)
        dry_payload = json.loads(dry_out.getvalue())
        self.assertTrue(dry_payload['ok'])
        self.assertTrue(dry_payload['dryRun'])
        self.assertEqual(dry_payload['warnings'], [expected_dry])
        self.assertIn(expected_dry, dry_err.getvalue())

    def test_profile_and_component_warning_shown_in_dry_run_yes_and_json_stderr(self):
        import setup_wizard

        snap = _snapshot()

        def fake_runner(command):
            argv = command[2:]
            if argv == ['status']:
                return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Aplicado.'}))

        for argv, expect_stderr in (
            (['--dry-run', '--agents', 'claude', '--goals', 'superpowers'], False),
            (['--yes', '--agents', 'claude', '--goals', 'superpowers'], False),
            (['--dry-run', '--json', '--agents', 'claude', '--goals', 'superpowers'], True),
            (['--yes', '--json', '--agents', 'claude', '--goals', 'superpowers'], True),
        ):
            with self.subTest(argv=argv):
                out = io.StringIO()
                err = io.StringIO()
                code = setup_wizard.main(argv, runner=fake_runner, stdin=io.StringIO(), stdout=out, stderr=err)
                self.assertEqual(code, 0)
                if expect_stderr:
                    json.loads(out.getvalue())
                    self.assertIn('instalar componentes', err.getvalue())
                    self.assertIn('perfiles seleccionados', err.getvalue())
                else:
                    self.assertIn('instalar componentes', out.getvalue())
                    self.assertIn('perfiles seleccionados', out.getvalue())

    def test_printed_commands_use_shlex_join(self):
        import setup_wizard

        snap = _snapshot()

        def fake_runner(command):
            argv = command[2:]
            if argv == ['status']:
                return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))
            return _completed(json.dumps({'ok': False, 'error': 'Modelo no válido.'}), returncode=1)

        dry_out = io.StringIO()
        code = setup_wizard.main(
            ['--dry-run', '--role', 'plan=claude:my model'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=dry_out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertIn("python3 backend/harness.py team-set plan claude 'my model'", dry_out.getvalue())

        run_out = io.StringIO()
        code = setup_wizard.main(
            ['--yes', '--role', 'plan=claude:my model'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=run_out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 1)
        self.assertIn("python3 backend/harness.py team-set plan claude 'my model'", run_out.getvalue())

    def test_json_with_failed_step_returns_1_and_reports_error(self):
        import setup_wizard

        snap = _snapshot()

        def fake_runner(command):
            argv = command[2:]
            if argv == ['status']:
                return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))
            if argv[0] == 'set-agents':
                return _completed(json.dumps({'ok': False, 'error': 'Claude Code: error de perfil'}), returncode=1)
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Límite de consumo guardado.'}))

        out = io.StringIO()
        err = io.StringIO()
        code = setup_wizard.main(
            ['--agents', 'claude', '--goals', 'superpowers', '--usage-guard', '85', '--yes', '--json'],
            runner=fake_runner,
            stdin=io.StringIO(),
            stdout=out,
            stderr=err,
        )
        self.assertEqual(code, 1)
        payload = json.loads(out.getvalue())
        self.assertFalse(payload['ok'])
        self.assertFalse(payload['dryRun'])
        self.assertEqual([step['argv'][0] for step in payload['steps']], ['set-agents', 'superpowers-all', 'memory-all', 'team-all', 'local-tools-all', 'usage-guard'])
        self.assertFalse(payload['steps'][0]['ok'])
        self.assertEqual(payload['steps'][0]['error'], 'Claude Code: error de perfil')
        self.assertFalse(payload['steps'][1]['ok'])
        self.assertIn('set-agents', payload['steps'][1]['error'])
        self.assertTrue(payload['steps'][-1]['ok'])
        self.assertIn('perfiles seleccionados', err.getvalue())


class _FakeTty(io.StringIO):
    def isatty(self):
        return True


class SetupWizardInteractiveTests(unittest.TestCase):
    def test_interactive_enter_keeps_current_values(self):
        import setup_wizard

        snap = _snapshot(
            agents=[{'id': 'claude', 'name': 'Claude Code', 'installation': 'installed', 'enabled': True, 'setupState': 'ready'}],
            default_agent='claude',
            host='omarchy',
        )
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = _FakeTty()
        code = setup_wizard.main([], runner=fake_runner, stdin=_FakeTty('\n' * 9), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('1. Agentes', out.getvalue())

    def test_interactive_eof_before_confirm_makes_no_changes(self):
        import setup_wizard

        snap = _snapshot(host='omarchy')
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = _FakeTty()
        code = setup_wizard.main([], runner=fake_runner, stdin=_FakeTty('claude\n'), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])

    def test_interactive_eof_at_confirm_makes_no_changes(self):
        import setup_wizard

        snap = _snapshot(host='none')
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = _FakeTty()
        code = setup_wizard.main([], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\n'), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('usage-guard true 85', out.getvalue())
        self.assertIn('Cancelado; no se cambió nada.', out.getvalue())

    def test_interactive_confirm_executes_changes_and_none_host_skips_menu(self):
        import setup_wizard

        snap = _snapshot(host='none')
        calls = []

        def fake_runner(command):
            argv = command[2:]
            calls.append(argv)
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Límite de consumo guardado.'}))

        # 7 prompts on host=none (no selected agents -> skips default prompt; host=none -> skips launcher-menu prompt)
        # 1:agents='', 2:goals='', 3:team='', 4:github='', 5:second_coder='', 6:usage_guard='85', 7:language='', confirm='s'
        out = _FakeTty()
        code = setup_wizard.main([], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\ns\n'), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status'], ['usage-guard', 'true', '85']])
        self.assertNotIn('launcher-menu', out.getvalue())

    def test_interactive_decline_confirm_makes_no_changes(self):
        import setup_wizard

        snap = _snapshot(host='none')
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = _FakeTty()
        code = setup_wizard.main([], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\nn\n'), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('usage-guard true 85', out.getvalue())

    def test_interactive_dry_run_shows_plan_without_executing(self):
        import setup_wizard

        snap = _snapshot(host='none')
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        out = _FakeTty()
        code = setup_wizard.main(['--dry-run'], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\n'), stdout=out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn('python3 backend/harness.py usage-guard true 85', out.getvalue())
        self.assertNotIn('¿Aplicar estos cambios?', out.getvalue())

        empty_out = _FakeTty()
        code = setup_wizard.main(['--dry-run'], runner=fake_runner, stdin=_FakeTty('\n' * 7), stdout=empty_out, stderr=io.StringIO())
        self.assertEqual(code, 0)
        self.assertIn('No hay cambios que aplicar.', empty_out.getvalue())

    def test_tty_yes_without_flags_explains_and_exits_2(self):
        import setup_wizard

        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed('{}')

        err = io.StringIO()
        code = setup_wizard.main(['--yes'], runner=fake_runner, stdin=_FakeTty(), stdout=_FakeTty(), stderr=err)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertIn('--yes', err.getvalue())

    def test_interactive_json_prompts_to_stderr_and_stdout_is_only_json(self):
        import setup_wizard

        snap = _snapshot(host='none')
        calls = []

        def fake_runner(command):
            argv = command[2:]
            calls.append(argv)
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': 'Límite de consumo guardado.'}))

        out = io.StringIO()
        err = _FakeTty()
        code = setup_wizard.main(['--json'], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\ns\n'), stdout=out, stderr=err)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status'], ['usage-guard', 'true', '85']])
        payload = json.loads(out.getvalue())
        self.assertTrue(payload['ok'])
        self.assertFalse(payload['dryRun'])
        self.assertEqual(payload['steps'][0]['argv'], ['usage-guard', 'true', '85'])
        self.assertIn('Estado actual:', err.getvalue())
        self.assertIn('¿Aplicar estos cambios?', err.getvalue())

        cancel_out = io.StringIO()
        cancel_err = _FakeTty()
        code = setup_wizard.main(['--json'], runner=fake_runner, stdin=_FakeTty('\n\n\n\n\n85\n\nn\n'), stdout=cancel_out, stderr=cancel_err)
        self.assertEqual(code, 0)
        cancel_payload = json.loads(cancel_out.getvalue())
        self.assertTrue(cancel_payload['ok'])
        self.assertEqual(cancel_payload['steps'], [])
        self.assertIn('Cancelado; no se cambió nada.', cancel_err.getvalue())

    def test_json_requires_stderr_tty_for_interactive_mode(self):
        import setup_wizard

        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed('{}')

        out = _FakeTty()
        err = io.StringIO()
        code = setup_wizard.main(['--json'], runner=fake_runner, stdin=_FakeTty(), stdout=out, stderr=err)
        self.assertEqual(code, 2)
        self.assertEqual(calls, [])
        self.assertEqual(err.getvalue(), '')
        payload = json.loads(out.getvalue())
        self.assertFalse(payload['ok'])
        self.assertEqual(payload['steps'], [])
        self.assertEqual(payload['error'], 'Sin terminal interactiva: usa flags o --dry-run.')

    def test_interactive_warns_when_goals_skipped_without_installed_agents(self):
        import setup_wizard

        snap = _snapshot(
            agents=[{'id': 'codex', 'name': 'Codex', 'installation': 'missing', 'enabled': False, 'setupState': 'disabled'}],
            host='none',
        )
        calls = []

        def fake_runner(command):
            calls.append(command[2:])
            return _completed(json.dumps({'ok': True, 'data': snap, 'message': ''}))

        expected = 'Aviso: no queda ningún agente instalado seleccionado; se omite activar objetivos (superpowers, memory).'
        out = _FakeTty()
        code = setup_wizard.main(
            [],
            runner=fake_runner,
            stdin=_FakeTty('codex\nsuperpowers,memory\n\n\n\n\n\n'),
            stdout=out,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status']])
        self.assertIn(expected, out.getvalue())
        self.assertIn('No hay cambios que aplicar.', out.getvalue())
        self.assertNotIn('superpowers-all', out.getvalue())

        json_out = io.StringIO()
        json_err = _FakeTty()
        code = setup_wizard.main(
            ['--json'],
            runner=fake_runner,
            stdin=_FakeTty('codex\nsuperpowers,memory\n\n\n\n\n\n'),
            stdout=json_out,
            stderr=json_err,
        )
        self.assertEqual(code, 0)
        self.assertEqual(calls, [['status'], ['status']])
        payload = json.loads(json_out.getvalue())
        self.assertTrue(payload['ok'])
        self.assertEqual(payload['steps'], [])
        self.assertEqual(payload['warnings'], [expected])
        self.assertIn(expected, json_err.getvalue())


class SetupWizardIntegrationTests(unittest.TestCase):
    def _confined_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / 'home').mkdir(parents=True, exist_ok=True)
        state_confinement.isolate_env(self, root)
        state_confinement.guard_writes(self, root)
        return root

    def test_setup_integration_confined(self):
        import harness

        root = self._confined_root()
        with patch.dict(os.environ, {'PATH': '', 'LANG': 'es_ES.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}):
            help_out = io.StringIO()
            with contextlib.redirect_stdout(help_out):
                self.assertEqual(harness.main(['setup', '--help']), 0)
            self.assertIn('--dry-run', help_out.getvalue())

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = harness.main(['setup', '--usage-guard', '85', '--language', 'en', '--yes'])
            self.assertEqual(code, 0)

            settings_file = root / 'config/omarchy-ai-team/settings.json'
            self.assertTrue(settings_file.is_file())
            saved = json.loads(settings_file.read_text())
            self.assertEqual(saved['language'], 'en')
            self.assertEqual(saved['usageGuard'], {'enabled': True, 'percent': 85})

            before = settings_file.read_text()
            dry_out = io.StringIO()
            with contextlib.redirect_stdout(dry_out):
                self.assertEqual(harness.main(['setup', '--dry-run', '--agents', 'none']), 0)
            self.assertEqual(settings_file.read_text(), before)

    def test_setup_broken_settings_fails_without_writing(self):
        import harness

        root = self._confined_root()
        settings_file = root / 'config/omarchy-ai-team/settings.json'
        settings_file.parent.mkdir(parents=True)
        settings_file.write_text('{bad')
        with patch.dict(os.environ, {'PATH': ''}):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = harness.main(['setup', '--dry-run'])
            self.assertEqual(code, 1)
            self.assertEqual(settings_file.read_text(), '{bad')

    def test_harness_help_lists_setup(self):
        import harness

        self._confined_root()
        with patch.dict(os.environ, {'PATH': '', 'LANG': 'es_ES.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}):
            help_out = io.StringIO()
            with contextlib.redirect_stdout(help_out), self.assertRaises(SystemExit) as exc:
                harness.main(['--help'])
            self.assertEqual(exc.exception.code, 0)
            self.assertIn('setup', help_out.getvalue())

    def test_harness_main_setup_argparse_errors_return_2(self):
        import harness

        root = self._confined_root()
        settings_file = root / 'config/omarchy-ai-team/settings.json'
        with patch.dict(os.environ, {'PATH': '', 'LANG': 'es_ES.UTF-8', 'LC_ALL': '', 'LC_MESSAGES': ''}):
            for bad_argv in (
                ['setup', '--install'],
                ['setup', '--agents', 'desconocido'],
                ['setup', '--usage-guard', '10'],
            ):
                with self.subTest(argv=bad_argv):
                    err = io.StringIO()
                    with contextlib.redirect_stderr(err):
                        self.assertEqual(harness.main(bad_argv), 2)
                    self.assertTrue(err.getvalue().strip())
        self.assertFalse(settings_file.exists())


if __name__ == '__main__':
    unittest.main()
