import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import native_team
import team
import harness


def role(agent, model, effort=''):
    return dict(agent=agent, model=model, effort=effort)


CAT = {'codex': [dict(id=model, isDefault=i == 0, supportedReasoningEfforts=[
    {'reasoningEffort': effort} for effort in ('medium', 'high', 'xhigh')])
    for i, model in enumerate(('gpt-6.1-sol', 'gpt-6-luna'))]}


class SecondCoderTests(unittest.TestCase):
    neon = role('antigravity', 'gemini-4-neon', 'high')

    def state(self, config):
        return team.effective(config, *harness.team_context(config))

    def test_disabled_by_default_with_options_for_both_writers(self):
        state = self.state({'agents': {'claude': True, 'antigravity': True}})
        self.assertIs(state.get('secondCoder'), False)
        self.assertNotIn('code2', state['roles'])
        self.assertEqual(team.ROLES, ('plan', 'code', 'review', 'simple'))
        for row in state['options']:
            self.assertEqual('code2' in row['roles'], 'code' in row['roles'])
            self.assertEqual(row['recommendedEfforts']['code2'], row['recommendedEfforts']['code'])

    def test_recommends_neon_when_enabled(self):
        state = self.state({'agents': {'claude': True, 'antigravity': True}, 'secondCoder': True})
        self.assertEqual(state['roles'].get('code2'), dict(self.neon, manual=False, recommended=self.neon))

    def test_second_recommendation_skips_neon_on_code_or_review_conflict(self):
        choices = team.options(*harness.team_context({'agents': {'claude': True, 'antigravity': True}}), False)
        self.assertEqual(team.second_recommendation(None, choices), self.neon)
        self.assertEqual(team.second_recommendation({}, choices), self.neon)
        no_conflict = {'code': role('claude', 'opus', 'high'), 'review': role('claude', 'sonnet', 'high')}
        self.assertEqual(team.second_recommendation(no_conflict, choices), self.neon)
        code_conflict = {'code': self.neon, 'review': role('claude', 'sonnet', 'high')}
        self.assertEqual(team.second_recommendation(code_conflict, choices), role('claude', 'opus', 'high'))
        review_conflict = {'code': role('claude', 'opus', 'high'), 'review': self.neon}
        self.assertEqual(team.second_recommendation(review_conflict, choices), role('claude', 'sonnet', 'high'))
        state = self.state({'agents': {'claude': True, 'antigravity': True}, 'secondCoder': True,
                            'team': {'roles': {'code': dict(self.neon, manual=True)}}})
        self.assertFalse(team.same_model(state['roles']['code2'], self.neon))
        self.assertEqual(state['roles']['code2'], dict(role('claude', 'opus', 'high'),
                                                       manual=False, recommended=role('claude', 'opus', 'high')))

    def test_fallback_uses_a_model_distinct_from_both_coder_and_reviewer(self):
        state = self.state({'agents': {'claude': True, 'codex': True}, 'secondCoder': True})
        roles = state['roles']
        self.assertIn('code2', roles)
        for key in ('code', 'review'):
            self.assertFalse(team.same_model(roles['code2'], roles[key]))

    def test_manual_choice_survives_turning_off_second_coder(self):
        config = {'agents': {'claude': True, 'antigravity': True}, 'secondCoder': True}
        selected, catalog, free_pi = harness.team_context(config)
        args = dict(selected=selected, catalog=catalog, free_pi=free_pi, paid_ok=False)
        self.assertIn('code2', team.options(selected, catalog, free_pi, False)[0]['roles'])
        team.set_role(config, 'code2', 'antigravity', 'gemini-4-neon', 'high', **args)
        stored = dict(self.neon, manual=True)
        self.assertEqual(config['team']['roles']['code2'], stored)
        self.assertTrue(self.state(config)['roles']['code2']['manual'])
        with self.assertRaises(team.TeamError):
            team.set_role(config, 'code3', 'antigravity', 'gemini-4-neon', 'high', **args)
        team.set_second_coder(config, False)
        self.assertNotIn('code2', self.state(config)['roles'])
        self.assertEqual(config['team']['roles']['code2'], stored)

    def test_second_coder_sharing_reviewer_model_warns(self):
        config = {'agents': {'claude': True, 'antigravity': True}, 'secondCoder': True,
                  'team': {'roles': {'review': dict(self.neon, manual=True),
                                     'code2': dict(self.neon, manual=True)}}}
        self.assertIn('No hay revisión independiente: Programar 2 y Revisar usan el mismo modelo.',
                      self.state(config)['independence'])

    def test_second_coder_model_is_excluded_from_review_alternatives(self):
        state = self.state({'agents': {'claude': True, 'codex': True}, 'secondCoder': True})
        assignments = {key: state['roles'][key] for key in ('code', 'review')}
        assignments['code2'] = role('claude', 'sonnet', 'high')
        alternatives = team.alternatives('review', assignments, state['options'])
        self.assertEqual(alternatives, [role('codex', 'gpt-6-luna', 'high')])

    def test_switch_requires_a_boolean(self):
        config = {}
        self.assertTrue(callable(getattr(team, 'set_second_coder', None)))
        with self.assertRaises(team.TeamError):
            team.set_second_coder(config, 'true')
        team.set_second_coder(config, True)
        self.assertIs(config.get('secondCoder'), True)


class TeamTests(unittest.TestCase):
    def test_newest_sol_and_luna_by_version(self):
        catalog = {'codex': [dict(id=model) for model in (
            'gpt-5.6-sol', 'gpt-6-sol', 'gpt-6.1-sol', 'gpt-6.2-luna', 'gpt-6-luna',
            'gpt-6.10-sol', 'gpt-99-sol-preview')]}
        roles, _ = team.recommend({'codex-2'}, catalog, [])
        self.assertEqual(roles['code']['model'], 'gpt-6.10-sol')
        self.assertEqual(roles['simple']['model'], 'gpt-6.2-luna')
        catalog['codex'] = catalog['codex'][:5]
        self.assertEqual(team.recommend({'codex'}, catalog, [])[0]['code']['model'], 'gpt-6.1-sol')

    def test_stored_muse_plan_is_dropped_for_the_recommendation(self):
        config = self.config()
        config['team']['roles']['plan'] = dict(agent='muse', model='x', effort='', manual=True)
        row = team.effective(config, {'codex'}, CAT, [])['roles']['plan']
        self.assertEqual(row['agent'], 'codex')
        self.assertFalse(row['manual'])

    def test_manual_role_with_vanished_model_falls_back_but_is_kept(self):
        for field, value in (('model', 'vanished'), ('effort', 'vanished')):
            with self.subTest(field=field):
                config = self.config()
                stored = dict(agent='codex', model='gpt-6.1-sol', effort='high', manual=True)
                stored[field] = value
                config['team']['roles']['plan'] = dict(stored)
                state = team.effective(config, {'codex'}, CAT, [])
                self.assertFalse(state['roles']['plan']['manual'])
                self.assertEqual(config['team']['roles']['plan'], stored)
                warning = next(w for w in state['warnings'] if 'Planificar' in w)
                self.assertIn(stored['model'], warning)
                # The manual choice returns once the catalog offers it again.
                config['team']['roles']['plan'] = dict(agent='codex', model='gpt-6.1-sol', effort='high', manual=True)
                self.assertTrue(team.effective(config, {'codex'}, CAT, [])['roles']['plan']['manual'])
                team.reset(config)
                self.assertFalse(config['team'].get('notices'))

    def test_claude_and_codex(self):
        expected = dict(plan=role('claude', 'opus', 'xhigh'), code=role('claude', 'opus', 'high'),
                        review=role('codex', 'gpt-6.1-sol', 'high'), simple=role('codex', 'gpt-6-luna', 'medium'))
        for selected in ({'claude', 'codex-2'}, {'claude', 'codex'}, {'claude', 'codex', 'codex-2', 'pi'}):
            self.assertEqual(team.recommend(selected, CAT, ['nous/x:free'])[0], expected)

    def test_only_claude(self):
        self.assertEqual(team.recommend({'claude'}, CAT, [])[0],
                         {key: role('claude', model, effort) for key, model, effort in zip(team.ROLES, ('opus', 'opus', 'sonnet', 'haiku'), ('xhigh', 'high', 'high', 'medium'))})

    def test_only_codex(self):
        expected = {key: role('codex', model, effort) for key, model, effort in (
            ('plan', 'gpt-6.1-sol', 'xhigh'), ('code', 'gpt-6.1-sol', 'high'),
            ('review', 'gpt-6-luna', 'high'), ('simple', 'gpt-6-luna', 'medium'))}
        for selected in ({'codex'}, {'codex-2'}, {'codex', 'codex-2'}, {'codex', 'pi'}):
            self.assertEqual(team.recommend(selected, CAT, [])[0], expected)
        self.assertEqual(team.recommend({'codex', 'pi'}, CAT, ['nous/x:free'])[0]['simple'], role('pi', 'nous/x:free'))

    def test_claude_pi_free(self):
        for free, review, simple in ((['nous/x:free'], role('pi', 'nous/x:free'), role('pi', 'nous/x:free')),
                                     ([], role('claude', 'sonnet', 'high'), role('claude', 'haiku', 'medium'))):
            roles, _ = team.recommend({'claude', 'pi'}, CAT, free)
            self.assertEqual(roles['review'], review)
            self.assertEqual(roles['simple'], simple)

    def test_only_pi_warns(self):
        roles, warnings = team.recommend({'pi'}, CAT, ['nous/x:free'])
        self.assertTrue(all(value == role('pi', 'nous/x:free') for value in roles.values()))
        self.assertIn('revisión independiente', ' '.join(warnings))
        self.assertEqual(team.recommend({'pi'}, CAT, [])[0], {})
        self.assertEqual(team.recommend(set(), CAT, [])[0], {})

    def test_missing_catalog_uses_defaults_and_warns(self):
        roles, warnings = team.recommend({'codex-2'}, {}, [])
        self.assertTrue(all(row['model'] in team.CODEX_DEFAULTS for row in roles.values()))
        self.assertIn('catálogo', ' '.join(warnings))

    def test_model_missing_uses_cli_default_and_warns(self):
        cat = {'codex': [{'id': 'other', 'isDefault': True, 'supportedReasoningEfforts': [{'reasoningEffort': 'medium'}]}]}
        roles, warnings = team.recommend({'codex'}, cat, [])
        self.assertTrue(all(row == role('codex', 'other', 'medium') for row in roles.values()))
        self.assertIn('predeterminado', ' '.join(warnings))

    def test_claude_2_alone_selects_the_claude_family(self):
        self.assertEqual(team.families({'claude-2'}), ['claude'])
        self.assertEqual(team.families({'claude-2', 'codex-2', 'pi'}), ['claude', 'codex', 'pi'])
        roles, _ = team.recommend({'claude-2'}, {}, [])
        self.assertTrue(roles and all(row['agent'] == 'claude' for row in roles.values()))

    def test_options(self):
        cat = {**CAT, 'pi': [{'id': 'xai/grok'}]}
        options = team.options({'claude', 'codex-2', 'pi'}, cat, ['nous/x:free'], True)
        self.assertEqual(team.families({'codex-2', 'pi', 'claude'}), ['claude', 'codex', 'pi'])
        self.assertEqual({r['model'] for r in options if r['agent'] == 'claude'}, set(team.CLAUDE_MODELS))
        self.assertTrue(any('xhigh' in r['efforts'] for r in options))
        self.assertTrue(next(r for r in options if r['model'] == 'xai/grok')['paid'])
        self.assertFalse(next(r for r in options if r['model'] == 'nous/x:free')['paid'])

    def test_effective_options_expose_model_efforts(self):
        cat = {**CAT, 'pi': [{'id': 'xai/grok'}]}
        options = team.effective({}, {'claude', 'codex-2', 'pi'}, cat, ['nous/x:free'])['options']
        by_model = {(row['agent'], row['model']): row for row in options}
        self.assertEqual(len(options), len(by_model))
        self.assertEqual(by_model['claude', 'haiku']['efforts'], list(team.CLAUDE_EFFORTS))
        self.assertEqual(by_model['codex', 'gpt-6.1-sol']['efforts'], ['medium', 'high', 'xhigh'])
        self.assertEqual(by_model['pi', 'nous/x:free']['efforts'], [''])
        self.assertEqual(by_model['codex', 'gpt-6.1-sol']['label'], 'Codex · gpt-6.1-sol')
        self.assertEqual(by_model['codex', 'gpt-6.1-sol']['recommendedEfforts'],
                         dict(plan='xhigh', code='high', review='high', simple='medium', code2='high'))

    def test_claude_models_show_name_and_version(self):
        options = team.effective({}, {'claude'}, CAT, [])['options']
        by_model = {row['model']: row for row in options}
        self.assertEqual({m: by_model[m]['display'] for m in team.CLAUDE_MODELS},
                         dict(fable='Fable 5.1', opus='Opus 5.5', sonnet='Sonnet 5.5', haiku='Haiku 5.5'))
        self.assertEqual(by_model['sonnet']['label'], 'Claude · Sonnet 5.5')

    def test_sonnet_and_haiku_follow_the_cli_effort_levels(self):
        # The local CLI accepts these five values and advertises no per-model restriction.
        by_model = {r['model']: r for r in team.effective({}, {'claude'}, CAT, [])['options']}
        for model in ('sonnet', 'haiku'):
            self.assertEqual(by_model[model]['efforts'], ['low', 'medium', 'high', 'xhigh', 'max'])

    def test_manual_ultra_allowed_with_warning(self):
        config = self.config()
        cat = copy.deepcopy(CAT)
        cat['codex'][0]['supportedReasoningEfforts'].append({'reasoningEffort': 'ultra'})
        for key in ('plan', 'simple'):
            team.set_role(config, key, 'codex', 'gpt-6.1-sol', 'ultra',
                          selected={'codex-2'}, catalog=cat, free_pi=[], paid_ok=False)
        result = team.effective(config, {'codex-2'}, cat, [])
        self.assertEqual(result['roles']['plan']['effort'], 'ultra')
        self.assertTrue(result['roles']['plan']['manual'])
        one_family = 'Solo hay una familia disponible (Codex): Planificar y Revisar la comparten.'
        self.assertEqual(result['warnings'], [
            one_family, 'Ultra hace que Codex reparta el trabajo por su cuenta: rompe el reparto del equipo y gasta tokens por partida doble.'])
        team.reset(config)
        self.assertEqual(team.effective(config, {'codex-2'}, cat, [])['warnings'], [one_family])

    def config(self):
        return {'team': {'enabled': True, 'roles': {}}, 'foreign': 'keep'}

    def test_manual_kept_on_selection_change(self):
        config = self.config()
        team.set_role(config, 'plan', 'claude', 'haiku', '', selected={'claude', 'codex'}, catalog=CAT, free_pi=[], paid_ok=False)
        before = copy.deepcopy(config)
        value = team.effective(config, {'claude', 'pi'}, CAT, [])
        self.assertEqual(value['roles']['plan']['model'], 'haiku')
        self.assertTrue(value['roles']['plan']['manual'])
        self.assertEqual(value['roles']['plan']['recommended'], role('claude', 'opus', 'xhigh'))
        self.assertEqual(config, before)
        team.reset(config)
        self.assertEqual(config['team']['roles'], {})
        self.assertTrue(config['team']['enabled'])
        self.assertEqual(config['foreign'], 'keep')

    def test_manual_on_deselected_agent_falls_back(self):
        config = self.config()
        team.set_role(config, 'plan', 'claude', 'haiku', '', selected={'claude', 'codex'}, catalog=CAT, free_pi=[], paid_ok=False)
        result = team.effective(config, {'codex-2'}, CAT, [])
        self.assertEqual(result['roles']['plan']['agent'], 'codex')
        self.assertFalse(result['roles']['plan']['manual'])
        self.assertIn('haiku', ' '.join(result['warnings']))

    def test_review_equal_code_is_saved_with_warning(self):
        for changed, model in (('review', 'opus'), ('code', 'sonnet')):
            config = self.config()
            notes = team.set_role(config, changed, 'claude', model, '', selected={'claude'}, catalog=CAT, free_pi=[], paid_ok=False)
            self.assertEqual(config['team']['roles'][changed]['model'], model)
            self.assertIn('revisión independiente', ' '.join(notes))

    def test_single_model_allowed_with_warning(self):
        config = self.config()
        team.set_role(config, 'review', 'pi', 'nous/x:free', '', selected={'pi'}, catalog={}, free_pi=['nous/x:free'], paid_ok=False)
        self.assertIn('revisión independiente', ' '.join(team.effective(config, {'pi'}, {}, ['nous/x:free'])['warnings']))

    def test_paid_pi_needs_consent(self):
        config = self.config(); cat = {'pi': [{'id': 'xai/grok'}]}
        with self.assertRaisesRegex(team.TeamError, 'pago'):
            team.set_role(config, 'simple', 'pi', 'xai/grok', '', selected={'pi'}, catalog=cat, free_pi=[], paid_ok=False)
        config['piPaidApproved'] = True
        team.set_role(config, 'simple', 'pi', 'xai/grok', '', selected={'pi'}, catalog=cat, free_pi=[], paid_ok=True)
        self.assertEqual(config['team']['roles']['simple']['model'], 'xai/grok')

    def test_consent_is_per_provider_and_tokenplan_is_not_paid(self):
        cat = {'pi': [{'id': 'xiaomi/mimo-v2.6-pro'}]}
        with self.assertRaisesRegex(team.TeamError, 'pago'):
            team.set_role({'team': {}}, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                          selected={'pi'}, catalog=cat, free_pi=[], paid_ok={'xai': True, 'xiaomi': False})
        # The Token Plan is only free with its regional provider active and its auth entry present.
        config = {'piXiaomiMode': 'tokenplan'}
        with self.assertRaisesRegex(team.TeamError, 'pago'):
            team.set_role(config, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                          selected={'pi'}, catalog=cat, free_pi=[], paid_ok=False)
        config = {'piXiaomiMode': 'tokenplan', 'piXiaomiRegion': 'ams', 'piProviders': {'xiaomi': True}}
        with patch('native_pi.xiaomi_auth_entry', return_value=True) as entry:
            self.assertFalse(next(row for row in team.options({'pi'}, cat, [], False, team.tokenplan_free(config))
                                  if row['model'] == 'xiaomi/mimo-v2.6-pro')['paid'])
            team.set_role(config, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                          selected={'pi'}, catalog=cat, free_pi=[], paid_ok=False)
        entry.assert_called_with('xiaomi-token-plan-ams')
        self.assertEqual(config['team']['roles']['simple']['model'], 'xiaomi/mimo-v2.6-pro')
        config = {'piXiaomiMode': 'tokenplan', 'piProviders': {'xiaomi': True}}
        with patch('native_pi.xiaomi_auth_entry', return_value=False):
            with self.assertRaisesRegex(team.TeamError, 'pago'):
                team.set_role(config, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                              selected={'pi'}, catalog=cat, free_pi=[], paid_ok=False)
        with patch('native_pi.xiaomi_auth_entry', return_value=True):
            with self.assertRaisesRegex(team.TeamError, 'pago'):
                team.set_role({'piXiaomiMode': 'tokenplan'}, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                              selected={'pi'}, catalog=cat, free_pi=[], paid_ok=False)
        config = {'piXiaomiMode': 'api'}
        team.set_role(config, 'simple', 'pi', 'xiaomi/mimo-v2.6-pro', '',
                      selected={'pi'}, catalog=cat, free_pi=[], paid_ok={'xai': False, 'xiaomi': True})
        self.assertEqual(config['team']['roles']['simple']['model'], 'xiaomi/mimo-v2.6-pro')

    def test_tokenplan_is_inactive_with_non_object_providers(self):
        for providers in (None, [], 'xiaomi', True):
            with self.subTest(providers=providers):
                self.assertFalse(team.tokenplan_free({'piXiaomiMode': 'tokenplan', 'piProviders': providers}))

    def test_xiaomi_options_offer_off_and_high_and_recommend_high(self):
        # The model names come from native_pi.XIAOMI_MODELS. Only the
        # xiaomi-token-plan-<region>/ IDs are synthetic inputs for the provider boundary.
        # native_pi.model_catalog requests catalog_providers=("xai", "xiaomi").
        models = tuple(f'{provider}/{model}' for provider in ('xiaomi', 'xiaomi-token-plan-sgp')
                       for model in ('mimo-v2.6-pro', 'mimo-v2.6-flash', 'mimo-v2.6-pro-ultraspeed'))
        catalog = {'pi': [{'id': model} for model in models]}
        options = team.effective({}, {'pi'}, catalog, [])['options']
        self.assertEqual([row['model'] for row in options], list(models))
        for row in options:
            with self.subTest(model=row['model']):
                self.assertEqual(row['efforts'], ['off', 'high'])
                self.assertEqual(row['recommendedEfforts'],
                                 dict(plan='high', code='high', review='high', simple='high', code2='high'))

    def test_xiaomi_provider_boundary_applies_to_efforts(self):
        expected = {
            'xiaomi': ['off', 'high'],
            'xiaomi-token-plan-sgp': ['off', 'high'],
            'xiaomi-token-plan-ams': ['off', 'high'],
            'xiaomi-token-plan-cn': ['off', 'high'],
            'xiaomi-token-plan-foo': [''],
            'xiaomi-token-plan': [''],
            'xiaomi-preview': [''],
            'other': [''],
        }
        catalog = {'pi': [{'id': f'{provider}/mimo-v2.6-pro'} for provider in expected]}
        rows = team.options({'pi'}, catalog, [], False)
        self.assertEqual({row['model'].partition('/')[0]: row['efforts'] for row in rows}, expected)

    def test_pi_efforts_for_bare_xiaomi_provider(self):
        self.assertEqual(team.pi_efforts({}, 'xiaomi'), [''])

    def test_token_plan_payment_exemption_only_applies_to_xiaomi_catalog_ids(self):
        catalog = {'pi': [{'id': 'xiaomi/mimo-v2.6-pro'}, {'id': 'xiaomi-token-plan-ams/mimo-v2.6-pro'}]}
        for tokenplan in (False, True):
            with self.subTest(tokenplan=tokenplan):
                rows = team.options({'pi'}, catalog, [], False, tokenplan=tokenplan)
                self.assertEqual({row['model'].partition('/')[0]: row['paid'] for row in rows},
                                 {'xiaomi': not tokenplan, 'xiaomi-token-plan-ams': True})

    def test_pi_alternatives_keep_catalog_order_among_models_with_effort(self):
        catalog = {'pi': [{'id': 'xiaomi/mimo-v2.6-pro'}], 'nousEffort': ['nous/with-effort:free']}
        free_pi = ['nous/main:free', 'nous/without-effort:free', 'nous/with-effort:free']
        choices = team.options({'pi'}, catalog, free_pi, False, tokenplan=True)
        assignments = {'simple': role('pi', 'nous/main:free')}
        self.assertEqual(team.alternatives('simple', assignments, choices), [
            role('pi', 'nous/with-effort:free', 'medium'),
            role('pi', 'xiaomi/mimo-v2.6-pro', 'high'),
            role('pi', 'nous/without-effort:free'),
        ])

    def test_saved_xiaomi_role_keeps_model_when_effort_is_normalized(self):
        for provider in ('xiaomi', 'xiaomi-token-plan-sgp'):
            model = f'{provider}/mimo-v2.6-pro'
            catalog = {**CAT, 'pi': [{'id': model}]}
            for effort, expected in (('', 'high'), ('medium', 'high'), ('off', 'off'), ('high', 'high')):
                with self.subTest(provider=provider, effort=effort):
                    stored = dict(role('pi', model, effort), manual=True)
                    config = {'team': {'roles': {'simple': stored}}, 'piPaidApproved': {provider: True}}
                    effective = team.effective(config, {'codex', 'pi'}, catalog, [])['roles']['simple']
                    self.assertEqual((effective['model'], effective['effort'], effective['manual']),
                                     (model, expected, True))
                    self.assertEqual(stored['effort'], effort)

    def test_pi_recipe_uses_the_api_provider_with_non_object_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            settings = Path(directory) / 'settings.json'
            row = role('pi', 'xiaomi/mimo-v2.6-pro')
            for value in (None, [], 'tokenplan', True):
                with self.subTest(value=value):
                    settings.write_text(json.dumps(value))
                    self.assertIn('pi -p --provider xiaomi --model mimo-v2.6-pro',
                                  native_team.role_commands('code', row, [], settings_file=settings)[0])

    def test_pi_recipe_uses_the_api_provider_or_the_token_plan_per_region(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        settings = Path(temp.name) / 'settings.json'
        row = {'agent': 'pi', 'model': 'xiaomi/mimo-v2.6-pro', 'effort': 'high'}
        settings.write_text(json.dumps({'piXiaomiMode': 'api'}))
        self.assertIn('pi -p --provider xiaomi --model mimo-v2.6-pro --thinking high',
                      native_team.role_commands('code', row, [], settings_file=settings)[0])
        for region in ('sgp', 'ams', 'cn'):
            with self.subTest(region=region):
                settings.write_text(json.dumps({'piXiaomiMode': 'tokenplan', 'piXiaomiRegion': region}))
                self.assertIn('pi -p --provider xiaomi-token-plan-' + region + ' --model mimo-v2.6-pro --thinking high',
                              native_team.role_commands('code', row, [], settings_file=settings)[0])

    def test_invalid_role_model_effort_or_agent_rejected(self):
        for key, agent, model, effort in (('bad', 'claude', 'opus', ''), ('plan', 'pi', 'opus', ''),
                                         ('plan', 'claude', 'unknown', ''), ('plan', 'codex', 'gpt-6.1-sol', 'unknown')):
            with self.subTest(key=key, agent=agent, model=model), self.assertRaises(team.TeamError):
                team.set_role({}, key, agent, model, effort, selected={'claude', 'codex'}, catalog=CAT, free_pi=[], paid_ok=False)

    def test_never_recommends_max_or_ultra(self):
        cat = copy.deepcopy(CAT)
        for row in cat['codex']:
            row['defaultReasoningEffort'] = 'ultra'
            row['supportedReasoningEfforts'] = [{'reasoningEffort': effort} for effort in ('max', 'ultra', 'medium')]
        for selected in ({'claude'}, {'codex'}, {'claude', 'codex'}, {'claude', 'pi'}):
            roles, _ = team.recommend(selected, cat, [])
            for key, row in roles.items():
                self.assertNotIn(row['effort'], ('max', 'ultra'))
                if key != 'plan': self.assertNotEqual(row['effort'], 'xhigh')

    def test_effort_kept_or_reset_on_model_change(self):
        config = self.config(); selected = {'claude', 'codex'}
        cat = copy.deepcopy(CAT)
        cat['codex'].append({'id': 'medium-only', 'supportedReasoningEfforts': [{'reasoningEffort': 'medium'}]})
        def choose(agent, model, effort):
            team.set_role(config, 'simple', agent, model, effort, selected=selected, catalog=cat, free_pi=[], paid_ok=False)
            return config['team']['roles']['simple']['effort']
        self.assertEqual(choose('claude', 'haiku', 'high'), 'high')
        self.assertEqual(choose('codex', 'gpt-6.1-sol', ''), 'high')
        self.assertEqual(choose('codex', 'medium-only', 'high'), 'medium')

    def test_recommended_effort_kept_on_first_manual_model_change(self):
        config = self.config()
        cat = copy.deepcopy(CAT)
        cat['codex'][0]['supportedReasoningEfforts'] = [{'reasoningEffort': 'medium'}]
        self.assertEqual(team.effective(config, {'codex'}, cat, [])['roles']['plan']['effort'], 'medium')
        team.set_role(config, 'plan', 'codex', 'gpt-6-luna', '',
                      selected={'codex'}, catalog=cat, free_pi=[], paid_ok=False)
        self.assertEqual(config['team']['roles']['plan']['effort'], 'medium')

    def test_paid_options_visible_but_not_effective_without_consent(self):
        cat = {'pi': [{'id': 'xai/grok'}]}
        self.assertTrue(team.options({'pi'}, cat, [], False)[0]['paid'])
        config = {'team': {'roles': {'simple': dict(agent='pi', model='xai/grok', effort='', manual=True)}}}
        self.assertNotIn('simple', team.effective(config, {'pi'}, cat, [])['roles'])

    def test_single_codex_model_counts_efforts_as_one_model(self):
        cat = {'codex': [{'id': 'single', 'isDefault': True, 'supportedReasoningEfforts': [
            {'reasoningEffort': 'medium'}, {'reasoningEffort': 'high'}]}]}
        config = self.config()
        team.set_role(config, 'review', 'codex', 'single', 'high', selected={'codex-2'}, catalog=cat, free_pi=[], paid_ok=False)
        self.assertIn('revisión independiente', ' '.join(team.effective(config, {'codex-2'}, cat, [])['warnings']))
