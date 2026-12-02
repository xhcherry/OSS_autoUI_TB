import unittest

from ai_scan.core import controls
from ai_scan.core.runtime import ScanRuntime


class ControlsTest(unittest.TestCase):
    def test_sensitive_cells_and_row_key_share_masking(self):
        cells = controls.sanitize_cells(
            ["姓名", "手机号", "邮箱"], ["autioui", "13800000000", "a@example.test"])
        self.assertEqual(["autioui", "***", "***"], cells)
        self.assertEqual("autioui", controls.row_key(cells))
        self.assertEqual("stable-id", controls.row_key(["***"], "stable-id"))


class _Candidate:
    def __init__(self, states):
        self.states = list(states)
        self.checks = 0

    def is_visible(self):
        index = min(self.checks, len(self.states) - 1)
        self.checks += 1
        return self.states[index]


class _Locator:
    def __init__(self, candidates):
        self.candidates = candidates

    def count(self):
        return len(self.candidates)

    def nth(self, index):
        return self.candidates[index]


class _Page:
    def __init__(self, locator):
        self.locator = locator

    def get_by_text(self, text, exact=False):
        return self.locator


class TextVisibilityTest(unittest.TestCase):
    def test_wait_hidden_requires_all_matches_to_disappear(self):
        first = _Candidate([True, False])
        second = _Candidate([True, True, False])
        runtime = ScanRuntime.__new__(ScanRuntime)
        runtime.page = _Page(_Locator([first, second]))
        runtime.wait_text_visibility("autioui", False, 1000)
        self.assertGreaterEqual(second.checks, 3)


if __name__ == "__main__":
    unittest.main()
