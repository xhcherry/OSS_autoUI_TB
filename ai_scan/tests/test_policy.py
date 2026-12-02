import os
import unittest
from unittest.mock import patch

from ai_scan.core.policy import ActionPolicy, target_id
from ai_scan.core.runtime import ScanRuntime, TargetError


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.policy = ActionPolicy({
            "allowed_hosts": ["stage.example.test"],
            "limits": {"max_depth": 2, "max_actions_per_view": 25,
                       "page_action_seconds": 120, "table_rows": 10},
        }, "https://stage.example.test/#/home")

    def test_top_level_mutating_action_requires_flow(self):
        for text in ("删除", "保存", "确定", "批量删除"):
            with self.subTest(text=text):
                decision = self.policy.decision(
                    {"text": text, "kind": "button"}, "default")
                self.assertEqual("scenario", decision.mode)

    def test_probe_and_manual_actions_are_distinct(self):
        self.assertEqual("probe", self.policy.decision(
            {"text": "新增", "kind": "button"}, "default").mode)
        self.assertEqual("manual", self.policy.decision(
            {"text": "同步全部数据", "kind": "button"}, "default").mode)

    def test_environment_and_mutation_authorization_are_separate(self):
        self.assertTrue(self.policy.environment_allowed)
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(self.policy.mutations_allowed)
        with patch.dict(os.environ, {"AI_SCAN_ALLOW_MUTATIONS": "1"}, clear=True):
            self.assertTrue(self.policy.mutations_allowed)

    def test_target_id_ignores_row_position_but_keeps_context(self):
        first = {"text": "编辑", "kind": "row_button", "locator": "edit",
                 "row_index": 0, "trigger": "操作"}
        second = dict(first, row_index=8)
        self.assertEqual(target_id("default", first), target_id("default", second))
        self.assertNotEqual(target_id("default", first), target_id("tab:学员", first))
        self.assertNotEqual(target_id("default", first),
                            target_id("default", dict(first, trigger="更多")))


class _Candidate:
    def __init__(self, visible):
        self.visible = visible

    def is_visible(self):
        return self.visible


class _Locator:
    def __init__(self, candidates):
        self.candidates = candidates

    def count(self):
        return len(self.candidates)

    def nth(self, index):
        return self.candidates[index]


class RuntimeTargetTest(unittest.TestCase):
    def test_only_one_visible_target_is_allowed(self):
        self.assertRaises(TargetError, ScanRuntime.unique_visible, _Locator([]))
        self.assertRaises(TargetError, ScanRuntime.unique_visible,
                          _Locator([_Candidate(True), _Candidate(True)]))
        target = ScanRuntime.unique_visible(
            _Locator([_Candidate(False), _Candidate(True)]))
        self.assertTrue(target.is_visible())


if __name__ == "__main__":
    unittest.main()
