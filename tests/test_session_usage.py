import importlib.util
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("session_usage", Path(__file__).resolve().parents[1] / "tools/session_usage.py")
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


class SessionUsageTests(unittest.TestCase):
    def response(self, used, minutes=300):
        return {"rateLimits": {"primary": {"usedPercent": used, "windowDurationMins": minutes}}}

    def test_handoff_starts_at_ten_percent_remaining(self):
        self.assertFalse(usage.five_hour_window(self.response(89.9))["handoffRequired"])
        value = usage.five_hour_window(self.response(90))
        self.assertTrue(value["handoffRequired"])
        self.assertEqual(value["remainingPercent"], 10)
        self.assertTrue(usage.five_hour_window(self.response(100))["handoffRequired"])

    def test_weekly_or_short_windows_cannot_trigger_five_hour_handoff(self):
        for minutes in (15, 10080, None):
            with self.assertRaises(ValueError):
                usage.five_hour_window(self.response(99, minutes))

    def test_native_codex_bucket_has_priority_over_unrelated_buckets(self):
        response = self.response(99)
        response["rateLimitsByLimitId"] = {"codex": {"secondary": {"usedPercent": 53, "windowDurationMins": 300}},
                                          "other": {"primary": {"usedPercent": 100, "windowDurationMins": 300}}}
        result = usage.five_hour_window(response)
        self.assertEqual(result["remainingPercent"], 47)
        self.assertFalse(result["handoffRequired"])

    def test_unknown_or_invalid_percent_is_not_treated_as_available_quota(self):
        for used in (None, "90", True, -1, 101, float("nan")):
            with self.assertRaises(ValueError):
                usage.five_hour_window(self.response(used))

    def test_coder_handoff_checks_both_codex_windows_at_the_new_thresholds(self):
        for five_hour, weekly, handoff in ((94.99, 97.99, False), (95, 20, True), (20, 98, True)):
            response = self.response(five_hour)
            response['rateLimits']['secondary'] = {'usedPercent': weekly, 'windowDurationMins': 10080}
            tool = {'installation': 'installed', 'binary': '/fake/codex'}
            with self.subTest(five_hour=five_hour, weekly=weekly), \
                    patch.object(sys, 'argv', ['session_usage.py', '--for-handoff']), \
                    patch.object(usage.harness, 'mise_inventory', return_value=({}, '')), \
                    patch.object(usage.harness, 'detect_tool', return_value=tool), \
                    patch.object(usage.native_plugins, 'codex_request', return_value=response), \
                    contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                try:
                    code = usage.main()
                except SystemExit as error:
                    self.fail(f'Falló la consulta de relevo: {error.code} {err.getvalue().splitlines()[-1]}')
                self.assertEqual(code, 0)
                value = json.loads(out.getvalue())
                self.assertIs(value['handoffRequired'], handoff)
                self.assertEqual(value['windows']['weekly']['usedPercent'], weekly)


if __name__ == "__main__":
    unittest.main()
