"""单菜单详情接口：按文件签名缓存解析结果。"""
from __future__ import annotations

from pathlib import Path

from flask import Response, jsonify, request

from .common import AI_SCAN_DIR, MENU_CACHE, read_yaml, view_items, view_label


def menu_data(raw: str, inv_path: Path, cal_path: Path) -> dict:
    inv = read_yaml(inv_path)
    calibration = read_yaml(cal_path)
    by_fp = {
        item.get("fingerprint"): item
        for item in (calibration.get("items") or [])
        if isinstance(item, dict)
    }
    opens_view: dict[str, str] = {}
    for action in inv.get("actions") or []:
        if isinstance(action, dict) and action.get("text") and action.get("view_key"):
            opens_view.setdefault(str(action["text"]), str(action["view_key"]))

    views = []
    for key, view in (inv.get("views") or {}).items():
        buttons = []
        for item in view_items(view):
            if item.get("stale"):
                continue
            text = str(item.get("text", ""))
            matched = by_fp.get(item.get("fingerprint")) or {}
            code = matched.get("code_side")
            code_side = None
            if isinstance(code, dict):
                code_side = (f"{code.get('class', '')}.{code.get('attr', '')}"
                             f" ({code.get('file', '')})")
            locator_info = item.get("locator_info")
            scope = item.get("scope") or (
                locator_info.get("scope") if isinstance(locator_info, dict) else None
            ) or "page"
            buttons.append({
                "text": text,
                "kind": str(item.get("kind", "")),
                "scope": str(scope),
                "locator": str(item.get("locator") or ""),
                "risk": str(item.get("risk") or "normal"),
                "status": matched.get("status") or item.get("status") or "new",
                "code_side": code_side,
                "opens_view": opens_view.get(text),
            })
        controls = [
            {
                "text": str(c.get("text", "")),
                "kind": str(c.get("kind", "input")),
                "scope": str(c.get("scope") or "page"),
                "placeholder": c.get("placeholder"),
                "locator": c.get("locator"),
                "disabled": bool(c.get("disabled")),
                "status": str(c.get("status") or "new"),
            }
            for c in (view.get("controls") or []) if isinstance(c, dict)
        ]
        views.append({
            "key": key,
            "label": view_label(key),
            "buttons": buttons,
            "controls": controls,
            "table": view.get("table"),
        })

    menu = inv.get("menu") or {}
    return {
        "path": menu.get("path") or raw,
        "cn_path": menu.get("cn_path") or [],
        "url": inv.get("url") or "",
        "title": inv.get("title") or "",
        "status": "unmapped" if menu.get("mapped") is False else "ok",
        "scan_status": inv.get("scan_status") or "ok",
        "page_object": menu.get("page_object"),
        "summary": inv.get("summary") or {},
        "calibration": calibration.get("summary") or {},
        "copilot_recordings": [
            {key: item.get(key) for key in (
                "case_id", "title", "source", "assertion_pom", "status", "steps"
            )}
            for item in (inv.get("copilot_recordings") or [])
            if isinstance(item, dict)
        ],
        "views": views,
    }


def get_menu() -> Response:
    raw = request.args.get("path", "").strip()
    root = AI_SCAN_DIR.resolve()
    inv_path = (AI_SCAN_DIR / raw / "inventory.yaml").resolve()
    if not raw or not inv_path.is_relative_to(root) or not inv_path.is_file():
        return jsonify({"code": 400, "msg": "菜单不存在或路径非法",
                        "data": None}), 400

    cal_path = inv_path.parent / "calibration.yaml"
    current = (
        inv_path.stat().st_mtime_ns, inv_path.stat().st_size,
        cal_path.stat().st_mtime_ns if cal_path.is_file() else 0,
        cal_path.stat().st_size if cal_path.is_file() else 0,
    )
    cached = MENU_CACHE.get(raw)
    if cached and cached[0] == current:
        return jsonify({"code": 0, "data": cached[1]})

    data = menu_data(raw, inv_path, cal_path)
    if len(MENU_CACHE) > 64:
        MENU_CACHE.clear()
    MENU_CACHE[raw] = (current, data)
    return jsonify({"code": 0, "data": data})
