"""AI 扫描预览公共常量与 YAML 读取工具。"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from ...config import PROJECT_ROOT

AI_SCAN_DIR = PROJECT_ROOT / "ai_scan"
PLATFORM_LABELS = {"primary": "主平台", "admin": "管理后台", "sub": "子系统"}
YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

CACHE: dict[str, Any] = {"signature": None, "data": None}
MENU_CACHE: dict[str, tuple[tuple, dict]] = {}


def read_yaml(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return yaml.load(f, Loader=YAML_LOADER) or {}
    except (OSError, yaml.YAMLError):
        return {}


def view_items(view: dict) -> list[dict]:
    """收集视图内按钮，兼容 dropdown 项为纯文本的情况。"""
    items: list[dict] = []
    for key in ("buttons", "row_buttons"):
        for item in view.get(key) or []:
            items.append(item if isinstance(item, dict)
                         else {"text": str(item), "kind": "dropdown_item"})
    for key in ("dropdowns", "row_dropdowns"):
        for group in view.get(key) or []:
            if not isinstance(group, dict):
                continue
            for item in group.get("items") or []:
                items.append(item if isinstance(item, dict)
                             else {"text": str(item), "kind": "dropdown_item"})
    return items


def view_label(key: str) -> str:
    if key == "default":
        return "默认视图"
    if key.startswith("tab:"):
        return f"Tab: {key[4:]}"
    if key.startswith("action:"):
        return f"动作 / 弹窗: {key.split(':')[-1]}"
    return key
