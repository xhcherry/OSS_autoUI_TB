import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from ai_scan.core.flows import explore_view, flow_targets, page_coverage, run_flow
from ai_scan.core.policy import ActionPolicy, target_id


def _action(outcome, tid="target:one"):
    return {
        "target_id": tid,
        "source_view": "default",
        "action": {"text": "删除", "kind": "button"},
        "outcome": outcome,
        "restored": outcome != "recovery_failed",
    }


def _page(actions=None):
    return {
        "default_view": {"buttons": [], "collection_errors": []},
        "default_actions": actions or [],
        "tabs": [],
        "flow_results": [],
    }


class CoverageTest(unittest.TestCase):
    def test_empty_page_can_be_complete(self):
        self.assertEqual("complete", page_coverage(_page())["status"])

    def test_incomplete_outcomes_never_report_ok(self):
        for outcome in ("requires_flow", "needs_review", "blocked_environment",
                        "blocked_target", "click_failed", "recovery_failed",
                        "time_budget_exhausted"):
            with self.subTest(outcome=outcome):
                coverage = page_coverage(_page([_action(outcome)]))
                self.assertEqual("partial", coverage["status"])
                self.assertTrue(coverage["pending_targets"])

    def test_collection_error_is_partial(self):
        page = _page()
        page["default_view"]["collection_errors"] = ["控件采集失败"]
        self.assertEqual("partial", page_coverage(page)["status"])

    def test_successful_flow_covers_scenario_target(self):
        page = _page([_action("requires_flow")])
        page["flow_results"] = [{
            "flow_id": "student.delete", "status": "ok", "covers": ["target:one"],
            "business_cleanup": {"status": "succeeded"},
        }]
        coverage = page_coverage(page)
        self.assertEqual("complete", coverage["status"])
        self.assertEqual([], coverage["pending_targets"])

    def test_failed_cleanup_keeps_page_partial(self):
        page = _page([_action("requires_flow")])
        page["flow_results"] = [{
            "flow_id": "student.delete", "status": "failed", "covers": ["target:one"],
            "business_cleanup": {"status": "failed"},
        }]
        self.assertEqual("partial", page_coverage(page)["status"])


class FlowContractTest(unittest.TestCase):
    def test_resume_targets_are_processed_before_budget_truncation(self):
        first = {"text": "未知动作A", "kind": "button", "locator": "a"}
        second = {"text": "未知动作B", "kind": "button", "locator": "b"}
        resume_id = target_id("default", second)
        policy = ActionPolicy({"allowed_hosts": [], "limits": {"max_actions_per_view": 1}})
        runtime = SimpleNamespace(page=SimpleNamespace(url="https://example.test"))
        records = explore_view(
            runtime, {"buttons": [first, second]}, policy,
            lambda page, root: {}, resume={resume_id})
        attempted = [record for record in records if record.get("outcome") == "needs_review"]
        self.assertEqual(1, len(attempted))
        self.assertEqual(resume_id, attempted[0]["target_id"])

    def test_flow_target_index_uses_structured_controls(self):
        page = _page()
        page["default_view"]["controls"] = [{
            "text": "学员姓名", "kind": "input", "locator": "name-input",
            "locator_info": {"type": "placeholder", "text": "请输入姓名"},
        }]
        targets = flow_targets(page)
        self.assertEqual(1, len(targets))
        self.assertEqual("placeholder", next(iter(targets.values()))["locator_info"]["type"])

    def test_mutating_flow_is_blocked_without_explicit_switch(self):
        policy = ActionPolicy({"allowed_hosts": ["stage.example.test"]},
                              "https://stage.example.test")
        flow = {
            "id": "student.delete", "mutating": True,
            "steps": [{"op": "click", "target": {"target_id": "target:one"}}],
            "cleanup": [{"op": "wait_text", "text": "已清理"}],
            "allow_writes": ["/delete"],
        }
        with patch.dict(os.environ, {}, clear=True):
            result = run_flow(None, flow, {}, policy, {})
        self.assertEqual("failed", result["status"])
        self.assertIn("AI_SCAN_ALLOW_MUTATIONS", result["error"])

    def test_nested_action_restores_even_when_observe_fails(self):
        class Runtime:
            def __init__(self):
                self.page = SimpleNamespace(url="https://stage.example.test")
                self.blocked_requests = []
                self.restore_calls = 0

            def capture_state(self):
                return {"url": self.page.url}

            def click(self, action, root, timeout_ms):
                pass

            def observe(self, before):
                raise RuntimeError("观察失败")

            def restore(self, before):
                self.restore_calls += 1
                return {"status": "restored"}

        policy = ActionPolicy({"allowed_hosts": ["stage.example.test"]},
                              "https://stage.example.test")
        runtime = Runtime()
        with patch("ai_scan.core.flows.visible_dialogs", return_value=[]):
            records = explore_view(
                runtime, {"buttons": [{"text": "新增", "kind": "button"}]},
                policy, lambda page, root: {}, depth=1)
        self.assertEqual(1, runtime.restore_calls)
        self.assertEqual("click_failed", records[0]["outcome"])
        self.assertTrue(records[0]["restored"])

    def test_non_mutating_flow_cannot_allow_writes(self):
        policy = ActionPolicy({"allowed_hosts": ["stage.example.test"]},
                              "https://stage.example.test")
        flow = {"id": "invalid", "steps": [{"op": "wait_text", "text": "就绪"}],
                "allow_writes": ["/write"]}
        result = run_flow(None, flow, {}, policy, {})
        self.assertEqual("failed", result["status"])
        self.assertIn("非写场景", result["error"])

    def test_cleanup_does_not_run_before_its_step_boundary(self):
        class FailingRuntime:
            def __init__(self):
                self.calls = 0

            def execute_step(self, step, targets, variables):
                self.calls += 1
                raise RuntimeError("前置步骤失败")

        policy = ActionPolicy({"allowed_hosts": ["stage.example.test"]},
                              "https://stage.example.test")
        flow = {
            "id": "student.create", "mutating": True, "cleanup_after": 2,
            "steps": [{"op": "wait_text", "text": "第一步"},
                      {"op": "wait_text", "text": "保存完成"}],
            "validate": [],
            "cleanup": [{"op": "click", "target": {"target_id": "target:delete"}}],
            "allow_writes": ["/students"],
        }
        runtime = FailingRuntime()
        with patch.dict(os.environ, {"AI_SCAN_ALLOW_MUTATIONS": "1"}, clear=True):
            result = run_flow(runtime, flow, {}, policy, {})
        self.assertEqual("failed", result["status"])
        self.assertEqual("not_needed", result["business_cleanup"]["status"])
        self.assertEqual(1, runtime.calls)


if __name__ == "__main__":
    unittest.main()
