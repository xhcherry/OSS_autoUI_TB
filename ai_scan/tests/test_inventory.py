import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_scan.core import inventory


class YamlWriteTest(unittest.TestCase):
    def test_yaml_save_is_loadable_and_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "inventory.yaml"
            payload = {"views": {"default": {"buttons": [{"text": "新增"}]}}}
            inventory.yaml_save(path, payload)
            self.assertEqual(payload, inventory.yaml_load(path))
            self.assertEqual([], list(path.parent.glob("*.tmp")))

    def test_write_lock_releases_only_owner_token(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            with patch.object(inventory, "RUNTIME_DIR", runtime):
                with inventory.write_lock():
                    owner = runtime / ".write.lock" / "owner"
                    self.assertTrue(owner.is_file())
                    self.assertTrue(owner.read_text(encoding="utf-8").startswith(
                        f"{inventory.os.getpid()}:"))
                self.assertFalse((runtime / ".write.lock").exists())


class MergeTest(unittest.TestCase):
    def test_same_content_with_different_fingerprints_deduplicates(self):
        items = [
            {"text": "编辑", "kind": "button", "locator": "edit", "fingerprint": "a"},
            {"text": "编辑", "kind": "button", "locator": "edit", "fingerprint": "b"},
        ]
        self.assertEqual(1, len(inventory._dedup_items(items)))

    def test_dropdown_renumber_keeps_trigger_and_row_kind(self):
        groups = inventory._renumber_groups(
            [{"trigger": "操作", "items": ["删除"]}],
            "row_dropdowns", "oss/administration/student", "default")
        item = groups[0]["items"][0]
        self.assertEqual("操作", item["trigger"])
        self.assertEqual("row_dropdown_item", item["kind"])
        self.assertTrue(item["target_id"].startswith("target:"))

    def test_partial_scan_does_not_mark_old_item_stale(self):
        item = {"text": "新增", "kind": "button", "locator": "add", "fingerprint": "old"}
        old = {
            "schema_version": 2,
            "menu": {"path": "oss/administration/student"},
            "url": "https://example.test", "title": "学员", "scan_status": "ok",
            "coverage": {"status": "complete", "pending_targets": [], "errors": []},
            "tabs": [], "frames": [], "actions": [], "flow_results": [],
            "views": {"default": {"buttons": [item]}},
        }
        new = copy.deepcopy(old)
        new["scan_status"] = "partial"
        new["coverage"] = {"status": "partial", "pending_targets": [], "errors": ["timeout"]}
        new["views"] = {"default": {"buttons": []}}
        merged = inventory.merge_inventory(old, new)
        self.assertFalse(merged["views"]["default"]["buttons"][0].get("stale", False))

    def test_inventory_contains_coverage_and_stable_target_id(self):
        config = {
            "sections": {"教务": "administration"},
            "menus": {"教务/学员管理": {
                "path": "oss/administration/student", "nav_key": "student",
                "cn_path": ["教务", "学员管理"],
            }},
            "menu_aliases": {},
        }
        page = {
            "top_tab": "教务", "menu": "学员管理", "url": "https://example.test",
            "scan_status": "ok",
            "coverage": {"status": "complete", "pending_targets": [], "errors": []},
            "default_view": {"buttons": [{
                "text": "新增", "kind": "button", "locator": "add",
            }]},
            "default_actions": [], "tabs": [],
        }
        _, data = inventory.page_to_inventory(page, config)
        button = data["views"]["default"]["buttons"][0]
        self.assertEqual(2, data["schema_version"])
        self.assertEqual("complete", data["coverage"]["status"])
        self.assertEqual("full", data["coverage"]["mode"])
        self.assertTrue(button["target_id"].startswith("target:"))
        self.assertNotIn("test_dir", data["menu"])

    def test_partial_merge_preserves_pending_not_rediscovered(self):
        old = {
            "coverage": {"status": "partial", "errors": [], "pending_targets": [
                {"target_id": "target:old", "outcome": "time_budget_exhausted"}]},
            "views": {}, "actions": [], "flow_results": [],
        }
        new = {
            "coverage": {"status": "partial", "errors": ["timeout"], "pending_targets": []},
            "views": {}, "actions": [], "flow_results": [],
        }
        merged = inventory.merge_inventory(old, new)
        pending = merged["coverage"]["pending_targets"]
        self.assertEqual("target:old", pending[0]["target_id"])
        self.assertEqual("not_rediscovered", pending[0]["outcome"])


class FinishedPagesTest(unittest.TestCase):
    def test_only_full_complete_inventory_is_finished(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {"pages": {}}
            for name, coverage in (("full", {"status": "complete", "mode": "full"}),
                                   ("legacy", {}),
                                   ("tabs", {"status": "complete", "mode": "tabs"})):
                path = f"oss/administration/{name}"
                manifest["pages"][path] = {
                    "top_tab": "教务", "menu": name, "status": "ok"}
                inventory.yaml_save(root / path / "inventory.yaml", {"coverage": coverage})
            with patch.object(inventory, "AI_SCAN", root), \
                    patch.object(inventory, "load_manifest", return_value=manifest):
                finished = inventory.load_finished_pages()
            self.assertEqual({("教务", "full")}, finished)


if __name__ == "__main__":
    unittest.main()
