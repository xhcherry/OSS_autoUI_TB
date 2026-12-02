"""
只读校准器：把 ai_scan 的按钮事实与 pages 层定位器做 AST 对账。

用法（在项目根目录执行）：
  python -m ai_scan.core.calibrate
  python -m ai_scan.core.calibrate --path primary/module_a/feature

只读取 pages/，只写各菜单 calibration.yaml 与 state/manifest.yaml。
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from ai_scan.core import inventory

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

_TEXT_PATTERNS = (
    re.compile(r'name\s*=\s*["\']([^"\']+)["\']'),
    re.compile(r'get_by_text\(\s*["\']([^"\']+)["\']'),
    re.compile(r'has_text\s*=\s*["\']([^"\']+)["\']'),
    re.compile(r'get_by_placeholder\(\s*["\']([^"\']+)["\']'),
)
_LOCATOR_MARKERS = ("get_by_", ".locator(", "frame_locator")


def _norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _expr_texts(expr: str) -> list[str]:
    found: list[str] = []
    for pattern in _TEXT_PATTERNS:
        for value in pattern.findall(expr):
            if value and value not in found:
                found.append(value)
    return found


def _page_locators(directory: Path) -> list[dict]:
    """AST 读取 pages 目录下所有 __init__ 的定位器声明。"""
    entries: list[dict] = []
    if not directory.is_dir():
        return entries
    for py in sorted(directory.glob("*.py")):
        try:
            source = py.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        rel = str(py.relative_to(_ROOT)).replace("\\", "/")
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            for node in cls.body:
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if node.name != "__init__":
                    continue
                for stmt in ast.walk(node):
                    if not isinstance(stmt, ast.Assign):
                        continue
                    for target in stmt.targets:
                        if not (isinstance(target, ast.Attribute)
                                and isinstance(target.value, ast.Name)
                                and target.value.id == "self"):
                            continue
                        expr = ast.get_source_segment(source, stmt.value) or ""
                        if any(marker in expr for marker in _LOCATOR_MARKERS):
                            entries.append({
                                "file": rel,
                                "class": cls.name,
                                "attr": target.attr,
                                "expr": expr,
                                "texts": _expr_texts(expr),
                            })
    return entries


def _classify(text: str, code_by_text: dict[str, dict]) -> tuple[str, dict | None]:
    key = _norm(text)
    if key in code_by_text:
        return "covered", code_by_text[key]
    for code_text, entry in code_by_text.items():
        if len(code_text) < 2 or len(key) < 2:
            continue
        if (code_text in key or key in code_text) \
                and SequenceMatcher(None, key, code_text).ratio() > 0.5:
            return "drift", entry
    return "missing_in_pages", None


def calibrate_one(inv_path: Path) -> dict:
    data = inventory.yaml_load(inv_path)
    menu_path = data.get("menu", {}).get("path") or ""
    code_entries = _page_locators(_ROOT / "pages" / menu_path)
    code_by_text: dict[str, dict] = {}
    for entry in code_entries:
        for text in entry["texts"]:
            code_by_text.setdefault(_norm(text), entry)

    items: list[dict] = []
    matched_attrs: set[str] = set()
    for view_key, view in (data.get("views") or {}).items():
        for button in inventory._iter_items(view):
            text = str(button.get("text", ""))
            if not text:
                continue
            status, code = _classify(text, code_by_text)
            if code:
                matched_attrs.add(f"{code['file']}::{code['class']}::{code['attr']}")
            items.append({
                "text": text,
                "fingerprint": button.get("fingerprint"),
                "view": view_key,
                "status": status,
                "page_side": {
                    "locator": button.get("locator"),
                    "kind": button.get("kind"),
                    "scope": button.get("scope"),
                },
                "code_side": None if code is None else {
                    "file": code["file"], "class": code["class"],
                    "attr": code["attr"], "expr": code["expr"],
                },
                "plan": {"covered": "skip", "missing_in_pages": "append",
                         "drift": "needs_review"}[status],
                "reason": {
                    "covered": "页面按钮与 POM 定位器文本一致",
                    "missing_in_pages": "页面存在该按钮，POM 中未找到对应定位器",
                    "drift": "文案或作用域近似但不完全一致，需人工确认",
                }[status],
            })

    for entry in code_entries:
        ident = f"{entry['file']}::{entry['class']}::{entry['attr']}"
        if ident in matched_attrs or not entry["texts"]:
            continue
        items.append({
            "text": entry["texts"][0],
            "fingerprint": None,
            "view": None,
            "status": "stale_in_pages",
            "page_side": None,
            "code_side": {"file": entry["file"], "class": entry["class"],
                          "attr": entry["attr"], "expr": entry["expr"]},
            "plan": "needs_review",
            "reason": "POM 有定位器但本次扫描未出现，可能只是未展示元素",
        })

    counts = {status: 0 for status in
              ("covered", "missing_in_pages", "stale_in_pages", "drift")}
    for item in items:
        counts[item["status"]] += 1
    result = {
        "menu": menu_path,
        "summary": {"scanned": len(items) - counts["stale_in_pages"], **counts},
        "items": items,
    }
    target = inv_path.parent / "calibration.yaml"
    inventory.yaml_save(target, result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 扫描只读校准器")
    parser.add_argument("--path", default=None, help="只校准指定菜单路径")
    args = parser.parse_args()
    if args.path:
        files = [inventory.AI_SCAN / args.path / "inventory.yaml"]
    else:
        files = sorted(inventory.AI_SCAN.rglob("inventory.yaml"))
    total: dict[str, int] = {}
    with inventory.write_lock():
        for path in files:
            if not path.is_file():
                continue
            result = calibrate_one(path)
            for key, value in result["summary"].items():
                total[key] = total.get(key, 0) + value
            print(f"[calibrate] {result['menu']}: {result['summary']}")
        manifest = inventory.load_manifest()
        manifest.setdefault("summary", {})["calibration"] = total
        inventory.yaml_save(inventory.MANIFEST_FILE, manifest)
    print(f"[calibrate] 共 {len(files)} 个菜单，汇总 {total}")


if __name__ == "__main__":
    main()
