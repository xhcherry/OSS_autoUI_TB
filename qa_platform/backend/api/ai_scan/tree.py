"""菜单树接口：只从 manifest/config 构建，避免解析全部扫描结果。"""
from __future__ import annotations

from flask import Response, jsonify

from ...config import PROJECT_ROOT
from .common import AI_SCAN_DIR, CACHE, PLATFORM_LABELS, read_yaml


def signature() -> tuple:
    files = sorted(AI_SCAN_DIR.rglob("inventory.yaml"))
    files += [AI_SCAN_DIR / "state" / "manifest.yaml",
              AI_SCAN_DIR / "config" / "config.yaml"]
    return tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size)
                 for p in files if p.is_file())


def build_tree() -> dict:
    manifest = read_yaml(AI_SCAN_DIR / "state" / "manifest.yaml")
    config = read_yaml(AI_SCAN_DIR / "config" / "config.yaml")
    summary = dict((manifest.get("summary") or {}).get("calibration") or {})
    pages = manifest.get("pages") or {}

    cn_by_path: dict[str, str] = {}
    for entry in (config.get("menus") or {}).values():
        path = entry.get("path")
        cn = entry.get("cn_path") or []
        if path and cn:
            cn_by_path[path] = cn[-1]

    platforms: dict[str, dict] = {}
    total_buttons = 0
    for rel, meta in sorted(pages.items()):
        if not isinstance(meta, dict):
            continue
        parts = rel.split("/")
        if len(parts) < 2:
            continue
        platform, section = parts[0], parts[1]
        buttons = meta.get("button_count") or 0
        total_buttons += buttons
        po_rel = f"pages/{rel}/main_page.py"
        node = {
            "id": rel,
            "path": rel,
            "label": cn_by_path.get(rel) or meta.get("menu") or parts[-1],
            "type": "menu",
            "buttonCount": buttons,
            "status": meta.get("status") or "ok",
            "page_object": po_rel if (PROJECT_ROOT / po_rel).is_file() else None,
        }
        platform_node = platforms.setdefault(platform, {
            "id": platform,
            "label": PLATFORM_LABELS.get(platform, platform),
            "type": "platform",
            "sections": {},
        })
        section_node = platform_node["sections"].setdefault(section, {
            "id": f"{platform}/{section}",
            "label": meta.get("top_tab") or section,
            "type": "section",
            "children": [],
        })
        section_node["children"].append(node)

    tree = []
    for platform_node in platforms.values():
        platform_node["children"] = list(platform_node.pop("sections").values())
        tree.append(platform_node)
    summary["menus"] = sum(1 for meta in pages.values() if isinstance(meta, dict))
    summary["buttons"] = total_buttons
    return {"tree": tree, "summary": summary}


def get_tree() -> Response:
    """平台 → 板块 → 菜单树，带按钮数与校准汇总。"""
    current = signature()
    if CACHE["signature"] != current or CACHE["data"] is None:
        CACHE["signature"] = current
        CACHE["data"] = build_tree()
    return jsonify({"code": 0, "data": CACHE["data"]})
