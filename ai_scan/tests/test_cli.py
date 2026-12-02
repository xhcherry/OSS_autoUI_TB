import unittest
from unittest.mock import patch

from ai_scan.core import simple_explorer


class CliPreflightTest(unittest.TestCase):
    def test_policy_error_returns_two_before_browser_start(self):
        with patch.object(simple_explorer.ActionPolicy, "load",
                          side_effect=ValueError("非法 policy")), \
                patch.object(simple_explorer, "sync_playwright") as browser:
            self.assertEqual(2, simple_explorer.run_explorer("https://example.test"))
            browser.assert_not_called()

    def test_flow_error_returns_two_before_browser_start(self):
        with patch.object(simple_explorer.ActionPolicy, "load", return_value=object()), \
                patch.object(simple_explorer.scan_flows, "validate_all_flows",
                             side_effect=ValueError("非法 flows")), \
                patch.object(simple_explorer, "sync_playwright") as browser:
            self.assertEqual(2, simple_explorer.run_explorer("https://example.test"))
            browser.assert_not_called()


if __name__ == "__main__":
    unittest.main()
