"""
AI 扫描结果公共库：菜单映射、YAML 读写、页面 IR 转换、合并与增量校验。

命令（在项目根目录执行）：
  python -m ai_scan.core.inventory init      生成 config/ 与 state/manifest.yaml
  python -m ai_scan.core.inventory migrate   迁移根目录 explore_results.json 后删除
  python -m ai_scan.core.inventory verify    校验所有 inventory.yaml 与 state/manifest.yaml
"""

from __future__ import annotations

import argparse
import ast
import copy
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import yaml

from ai_scan.core.policy import target_id as make_target_id

AI_SCAN = Path(__file__).resolve().parents[1]
_ROOT = AI_SCAN.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

INDEX_FILE = AI_SCAN / "config" / "index.yaml"
CONFIG_FILE = AI_SCAN / "config" / "config.yaml"
MANIFEST_FILE = AI_SCAN / "state" / "manifest.yaml"
RUNTIME_DIR = AI_SCAN / "runtime"
RUNTIME_STATE = RUNTIME_DIR / "state.yaml"
LEGACY_RESULTS = _ROOT / "explore_results.json"

RISKY_KEYWORDS = ("提交", "保存", "确定", "确认", "发送", "支付", "删除", "审核", "审批", "批量")
NAV_KEY_ALIASES = {
    "lead_mgmt": "lead",
    "follow_mgmt": "follow",
    "trial_mgmt": "trial",
    "class": "classes",
}
ITEM_LIST_KEYS = ("buttons", "row_buttons")
GROUP_LIST_KEYS = ("dropdowns", "row_dropdowns")


class _NoAliasDumper(yaml.SafeDumper):
    """禁用锚点与别名，保证重复文本不会被折叠，diff 可读。"""

    def ignore_aliases(self, data):
        return True


def yaml_dump(data: Any) -> str:
    return yaml.dump(data, Dumper=_NoAliasDumper, allow_unicode=True,
                     sort_keys=False, default_flow_style=False, width=120)


def yaml_load(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def yaml_save(path: Path, data: Any) -> None:
    """同目录临时文件 + fsync + 原子替换，避免半截 YAML。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", newline="\n", dir=path.parent,
                prefix=f".{path.name}.", suffix=".tmp", delete=False) as f:
            temp_name = f.name
            f.write(yaml_dump(data))
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_name, path)
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


@contextmanager
def write_lock():
    """带 owner 的跨进程锁；活跃写者不超时抢占，非 owner 不得释放。"""
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    lock = RUNTIME_DIR / ".write.lock"
    owner = lock / "owner"
    token = f"{os.getpid()}:{uuid.uuid4().hex}"
    deadline = time.monotonic() + 30
    while True:
        try:
            os.mkdir(lock)
            try:
                owner.write_text(token, encoding="utf-8")
            except Exception:
                owner.unlink(missing_ok=True)
                lock.rmdir()
                raise
            break
        except FileExistsError:
            try:
                stale = time.time() - lock.stat().st_mtime > 300
                if stale:
                    owner_text = owner.read_text(encoding="utf-8").strip()
                    pid = int(owner_text.split(":", 1)[0])
                    stale = not _pid_alive(pid)
                if stale:
                    owner.unlink(missing_ok=True)
                    lock.rmdir()
                    continue
            except FileNotFoundError:
                try:
                    if time.time() - lock.stat().st_mtime > 300:
                        owner.unlink(missing_ok=True)
                        lock.rmdir()
                except FileNotFoundError:
                    pass
                continue
            except (OSError, ValueError):
                pass
            if time.monotonic() >= deadline:
                raise TimeoutError("等待 ai_scan 写锁超时")
            time.sleep(0.1)
    try:
        yield
    finally:
        try:
            if owner.read_text(encoding="utf-8").strip() == token:
                owner.unlink()
                lock.rmdir()
        except FileNotFoundError:
            pass


def _norm(text: Any) -> str:
    return re.sub(r"\s+", "", str(text or "")).lower()


def _assign_node(path: Path, name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return node.value
    return None


def _read_registries() -> tuple[dict, list, dict]:
    """从 Header 与 scanner 的源码读取菜单注册表，不导入运行时依赖。"""
    header_path = _ROOT / "pages" / "primary" / "header.py"
    tabs_node = _assign_node(header_path, "_TABS")
    menus_node = _assign_node(header_path, "_MENUS")
    tabs = ast.literal_eval(tabs_node) if tabs_node is not None else {}
    menus = ast.literal_eval(menus_node) if menus_node is not None else []

    dir_cn: dict[str, str] = {}
    scanner_path = _ROOT / "qa_platform" / "backend" / "core" / "scanner.py"
    node = _assign_node(scanner_path, "_DIR_CN_MAP")
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if k is None:
                continue
            try:
                dir_cn[ast.literal_eval(k)] = ast.literal_eval(v)
            except (ValueError, SyntaxError, TypeError):
                continue
    return tabs, menus, dir_cn


def build_config() -> dict:
    """生成 config.yaml：一级板块、中文菜单到 pages 目录的映射、规则词典。"""
    tabs, menus, dir_cn = _read_registries()
    cn_to_path: dict[tuple[str, str], str] = {}
    for path, cn in dir_cn.items():
        parts = path.split("/")
        if len(parts) == 3 and parts[0] == "primary":
            cn_to_path[(parts[1], _norm(cn))] = path

    section_by_key = {key: cn for cn, key in tabs.items()}
    menu_map: dict[str, dict] = {}
    for section_key, menu_text, nav_key, _opt in menus:
        tab_cn = section_by_key.get(section_key)
        if tab_cn is None or menu_text is None:
            continue
        path = cn_to_path.get((section_key, _norm(menu_text)))
        if not path:
            for module in (NAV_KEY_ALIASES.get(nav_key, nav_key), nav_key):
                candidate = f"primary/{section_key}/{module}"
                if (_ROOT / "pages" / candidate).is_dir():
                    path = candidate
                    break
        menu_map[f"{_norm(tab_cn)}/{_norm(menu_text)}"] = {
            "path": path or "",
            "nav_key": nav_key,
            "cn_path": [tab_cn, menu_text],
        }

    return {
        "version": 1,
        "sections": dict(tabs),
        "menus": menu_map,
        "menu_aliases": {},
        "risk_keywords": list(RISKY_KEYWORDS),
        "intent_dict": {
            "create": ["新建", "添加", "创建", "新增"],
            "edit": ["编辑", "修改"],
            "delete": ["删除", "移除"],
            "export": ["导出", "下载"],
            "import": ["导入", "上传"],
            "search": ["查询", "搜索", "筛选"],
            "submit": ["提交", "保存"],
            "cancel": ["取消", "关闭", "返回"],
        },
    }


def build_index(config: dict) -> dict:
    """按 pages 目录树生成 index.yaml，作为结果目录的重建依据。"""
    _, _, dir_cn = _read_registries()
    platforms: dict[str, Any] = {}
    for platform in ("primary", "admin", "sub"):
        base = _ROOT / "pages" / platform
        if not base.is_dir():
            continue
        sections: dict[str, Any] = {}
        for sec_dir in sorted(d for d in base.iterdir()
                              if d.is_dir() and d.name != "__pycache__"):
            rel_sec = f"{platform}/{sec_dir.name}"
            modules: dict[str, Any] = {}
            for mod_dir in sorted(d for d in sec_dir.iterdir()
                                  if d.is_dir() and d.name != "__pycache__"):
                rel = f"{rel_sec}/{mod_dir.name}"
                modules[mod_dir.name] = {"path": rel, "cn": dir_cn.get(rel, mod_dir.name)}
            sections[sec_dir.name] = {
                "path": rel_sec,
                "cn": dir_cn.get(rel_sec, sec_dir.name),
                "modules": modules,
            }
        platforms[platform] = {"sections": sections}
    return {
        "version": 1,
        "layout": "platform/section/module",
        "source": "pages/",
        "platforms": platforms,
    }


def empty_manifest() -> dict:
    return {
        "version": 2,
        "pages": {},
        "unmapped": [],
        "menus": [],
        "summary": {},
    }


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        yaml_save(CONFIG_FILE, build_config())
    return yaml_load(CONFIG_FILE)


def load_manifest() -> dict:
    if not MANIFEST_FILE.exists():
        yaml_save(MANIFEST_FILE, empty_manifest())
    return yaml_load(MANIFEST_FILE)


def menu_path(top_tab: Any, menu: Any, config: dict) -> tuple[str, dict]:
    """扫描结果的 (一级 tab, 菜单) 映射到 ai_scan 下的相对目录。"""
    tab = str(top_tab or "").strip()
    menu_text = str(menu or "").strip()
    section = config.get("sections", {}).get(tab)
    entry = config.get("menus", {}).get(f"{_norm(tab)}/{_norm(menu_text)}")
    if not entry:
        alias = config.get("menu_aliases", {}).get(menu_text)
        if alias:
            entry = config.get("menus", {}).get(f"{_norm(tab)}/{_norm(alias)}")
    if entry and entry.get("path") and (_ROOT / "pages" / entry["path"]).is_dir():
        return entry["path"], {
            "cn_path": entry.get("cn_path", [tab, menu_text]),
            "nav_key": entry.get("nav_key"),
            "mapped": True,
        }
    if not menu_text and section:
        return f"primary/{section}", {"cn_path": [tab], "nav_key": None, "mapped": True}
    safe = re.sub(r'[\\/:*?"<>|\s]+', "", menu_text) or "unnamed"
    base = f"primary/{section}" if section else "primary/_unknown"
    return f"{base}/{safe}", {
        "cn_path": [tab, menu_text], "nav_key": None, "mapped": False,
    }


def fingerprint(path: str, view_key: str, item: dict) -> str:
    """元素指纹；下拉项额外带所属分组，避免同名菜单项互相冲突。

    普通按钮不写 group 字段时保持原有指纹，存量结果不会整体失效。
    """
    raw = "|".join([
        path, view_key, str(item.get("text", "")), str(item.get("kind", "")),
        str(item.get("locator", "")), str(item.get("scope", "")),
        str(item.get("row_index", "")),
    ])
    group = str(item.get("group") or "")
    if group:
        raw += "|" + group
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _as_item(value: Any) -> dict:
    """扫描器的 dropdown 项可能是纯文本，统一补成字典。"""
    return value if isinstance(value, dict) else {
        "text": str(value), "kind": "dropdown_item"}


def _decorate(item: dict, path: str, view_key: str) -> dict:
    out = copy.deepcopy(item)
    out["target_id"] = str(out.get("target_id") or make_target_id(view_key, out))
    out["fingerprint"] = fingerprint(path, view_key, out)
    text = str(out.get("text", ""))
    out["risk"] = "irreversible" if any(k in text for k in RISKY_KEYWORDS) else "normal"
    count = out.get("locator_count")
    info = out.get("locator_info")
    if out.get("ambiguous") or (isinstance(count, int) and count > 1) \
            or (isinstance(info, dict) and info.get("stable") is False):
        out["status"] = "needs_review"
    else:
        out["status"] = "new"
    return out


def _view_to_yaml(view: dict | None, path: str, view_key: str) -> dict:
    out: dict[str, Any] = {}
    for key, value in (view or {}).items():
        if key in ITEM_LIST_KEYS and isinstance(value, list):
            out[key] = [_decorate(_as_item(i), path, view_key)
                        for i in value]
        elif key in GROUP_LIST_KEYS and isinstance(value, list):
            groups = []
            for group in value:
                g = copy.deepcopy(group) if isinstance(group, dict) \
                    else {"text": str(group), "items": []}
                if isinstance(g.get("items"), list):
                    g["items"] = [_decorate(_as_item(i), path, view_key)
                                  for i in g["items"]]
                groups.append(g)
            out[key] = groups
        elif key == "controls" and isinstance(value, list):
            controls = []
            for raw in value:
                control = copy.deepcopy(raw) if isinstance(raw, dict) else {}
                if control:
                    control["target_id"] = str(
                        control.get("target_id") or make_target_id(view_key, control))
                controls.append(control)
            out[key] = controls
        else:
            out[key] = copy.deepcopy(value)
    return _dedup_view(out, path, view_key)


def _iter_items(view: dict):
    for key in ITEM_LIST_KEYS:
        for item in view.get(key, []) or []:
            if isinstance(item, dict):
                yield item
    for key in GROUP_LIST_KEYS:
        for group in view.get(key, []) or []:
            if not isinstance(group, dict):
                continue
            for item in group.get("items", []) or []:
                if isinstance(item, dict):
                    yield item


def _group_key(group: dict) -> tuple:
    """下拉分组去重键：触发文本 + 菜单项文本序列，不含业务行数据。"""
    items = [str(i.get("text", "")) if isinstance(i, dict) else str(i)
             for i in (group.get("items") or [])]
    return (str(group.get("trigger") or group.get("text") or ""),
            tuple(items))


def _content_key(item: dict) -> str:
    """同一下拉分组内按内容去重，与历史指纹无关。"""
    return "|".join(str(item.get(k, "")) for k in
                    ("text", "kind", "locator", "scope"))


def _merge_group_items(target: dict, group: dict) -> None:
    """把下拉菜单项按内容并入目标组，保留首次出现顺序。"""
    items = target.setdefault("items", [])
    seen = {_content_key(i) for i in items if isinstance(i, dict)}
    for raw in group.get("items") or []:
        item = copy.deepcopy(_as_item(raw))
        key = _content_key(item)
        if key in seen:
            continue
        seen.add(key)
        items.append(item)


def _item_key(item: dict) -> str:
    """逻辑内容身份不依赖历史指纹，避免算法迁移造成重复累积。"""
    return "|".join(re.sub(r"\s+", " ", str(item.get(k, ""))).strip().lower()
                    for k in ("text", "kind", "locator", "scope", "row_index", "group"))


def _dedup_items(items: list) -> list:
    """同视图内相同元素只保留一条。"""
    out: list = []
    by_key: dict[str, dict] = {}
    for raw in items or []:
        if not isinstance(raw, dict):
            out.append(raw)
            continue
        item = copy.deepcopy(raw)
        fp = str(item.get("fingerprint") or "")
        if fp:
            item["fingerprint"] = re.sub(r"#\d+$", "", fp)
        key = _item_key(item)
        if key in by_key:
            continue
        out.append(item)
        by_key[key] = item
    return out


def _group_context(list_key: str, group: dict) -> str:
    """下拉项指纹的分组上下文：列表类型 + 触发文本 + 菜单项摘要。"""
    trigger = str(group.get("trigger") or group.get("text") or "")
    texts = "|".join(
        str(i.get("text", "")) if isinstance(i, dict) else str(i)
        for i in (group.get("items") or []))
    digest = hashlib.sha1(texts.encode("utf-8")).hexdigest()[:8]
    return f"{list_key}:{trigger}:{digest}"


def _renumber_groups(groups: list, list_key: str,
                     path: str, view_key: str) -> list:
    """折叠组内重复项，并按所属分组重算下拉项指纹。"""
    out: list = []
    for raw in groups or []:
        if not isinstance(raw, dict):
            out.append(raw)
            continue
        group = copy.deepcopy(raw)
        trigger = str(group.get("trigger") or group.get("text") or "")
        group["items"] = _dedup_items([
            copy.deepcopy(_as_item(i)) for i in (group.get("items") or [])
        ])
        group_key = _group_context(list_key, group)
        for item in group["items"]:
            if isinstance(item, dict):
                item["group"] = group_key
                item["trigger"] = trigger
                if list_key == "row_dropdowns" and item.get("kind") == "dropdown_item":
                    item["kind"] = "row_dropdown_item"
                if not item.get("locator"):
                    item["locator"] = (
                        f'page.get_by_role("menuitem", name={str(item.get("text", ""))!r})')
                item["target_id"] = make_target_id(view_key, item)
                item["fingerprint"] = fingerprint(path, view_key, item)
        out.append(group)
    return out


def _dedup_groups(dropdowns: list, row_dropdowns: list) -> tuple[list, list]:
    """同一触发器的下拉只记录一组，菜单项取并集；行内同源组并入页面级。"""
    page_groups: dict[str, dict] = {}
    rows: dict[str, dict] = {}
    for group in dropdowns or []:
        if not isinstance(group, dict):
            group = {"text": str(group), "items": []}
        trigger = str(group.get("trigger") or group.get("text") or "")
        if trigger not in page_groups:
            merged = copy.deepcopy(group)
            merged["items"] = []
            page_groups[trigger] = merged
        _merge_group_items(page_groups[trigger], group)
    for group in row_dropdowns or []:
        if not isinstance(group, dict):
            group = {"text": str(group), "items": []}
        trigger = str(group.get("trigger") or group.get("text") or "")
        if trigger in page_groups:
            _merge_group_items(page_groups[trigger], group)
            continue
        if trigger not in rows:
            merged = copy.deepcopy(group)
            merged["items"] = []
            rows[trigger] = merged
        _merge_group_items(rows[trigger], group)
    return list(page_groups.values()), list(rows.values())


def _dedup_view(view: dict, path: str = "", view_key: str = "") -> dict:
    """单视图收敛：按钮、下拉项、下拉分组同类型只保留一条。"""
    out = copy.deepcopy(view)
    for key in ITEM_LIST_KEYS:
        if key in view:
            out[key] = _dedup_items(list(view.get(key) or []))
    deduped, rows = _dedup_groups(list(view.get("dropdowns") or []),
                                  list(view.get("row_dropdowns") or []))
    if "dropdowns" in view:
        out["dropdowns"] = _renumber_groups(
            deduped, "dropdowns", path, view_key)
    if "row_dropdowns" in view:
        out["row_dropdowns"] = _renumber_groups(
            rows, "row_dropdowns", path, view_key)
    return out


def _collect_actions(actions: list | None, path: str,
                     records: list, views: dict, prefix: str = "default") -> None:
    for idx, act in enumerate(actions or []):
        if not isinstance(act, dict):
            continue
        info = act.get("action", {}) if isinstance(act.get("action"), dict) else {}
        text = str(info.get("text", ""))
        depth = act.get("depth", 0)
        source_view = str(act.get("source_view") or prefix)
        view_key = str(act.get("view_key") or
                       f"action:{source_view}:{depth}:{idx}:{text}")
        records.append({
            "target_id": act.get("target_id"),
            "source_view": source_view,
            "text": text,
            "kind": info.get("kind"),
            "locator": info.get("locator"),
            "row_index": info.get("row_index"),
            "row_key": info.get("row_key"),
            "depth": depth,
            "mode": act.get("mode"),
            "outcome": act.get("outcome"),
            "click_status": act.get("click_status"),
            "restored": act.get("restored"),
            "ui_recovery": copy.deepcopy(act.get("ui_recovery")),
            "write_blocked": bool(act.get("write_blocked")),
            "url_before": act.get("url_before"),
            "url_after": act.get("url_after"),
            "error": act.get("error"),
            "view_key": view_key if act.get("view") else None,
        })
        if act.get("view"):
            views[view_key] = _view_to_yaml(act["view"], path, view_key)
        if act.get("actions"):
            _collect_actions(act["actions"], path, records, views, view_key)


def _inventory_summary(views: dict, records: list) -> dict:
    def active(view: dict):
        return (item for item in _iter_items(view) if not item.get("stale"))
    buttons = sum(1 for v in views.values() for _ in active(v))
    ambiguous = sum(1 for v in views.values() for i in active(v)
                    if i.get("ambiguous") or (i.get("locator_count") or 0) > 1)
    needs_review = sum(1 for v in views.values() for i in active(v)
                       if i.get("status") == "needs_review")
    return {
        "button_count": buttons,
        "view_count": len(views),
        "action_count": len(records),
        "ambiguous": ambiguous,
        "needs_review": needs_review,
        "risky": sum(1 for v in views.values() for i in active(v)
                     if i.get("risk") == "irreversible"),
    }


def page_to_inventory(page: dict, config: dict) -> tuple[str, dict]:
    """把扫描器单页结果转换为菜单级 inventory.yaml 数据。"""
    path, meta = menu_path(page.get("top_tab"), page.get("menu"), config)
    views: dict[str, Any] = {}
    records: list = []
    if page.get("default_view"):
        views["default"] = _view_to_yaml(page["default_view"], path, "default")
    _collect_actions(page.get("default_actions"), path, records, views, "default")

    tabs = []
    for tab in page.get("tabs", []) or []:
        if not isinstance(tab, dict):
            continue
        name = str(tab.get("text", ""))
        view_key = f"tab:{name}"
        entry = {k: copy.deepcopy(v) for k, v in tab.items()
                 if k not in ("view", "actions", "locator_info")}
        entry["view_key"] = view_key
        tabs.append(entry)
        if tab.get("view"):
            views[view_key] = _view_to_yaml(tab["view"], path, view_key)
        _collect_actions(tab.get("actions"), path, records, views, name)

    page_object = _ROOT / "pages" / path / "main_page.py"
    coverage = copy.deepcopy(page.get("coverage") or {
        "status": {"ok": "complete", "partial": "partial", "failed": "failed"}.get(
            page.get("scan_status", "ok"), "partial"),
        "pending_targets": [],
        "errors": [],
    })
    coverage.setdefault("mode", "tabs" if page.get("tabs_only") else "full")
    data = {
        "schema_version": 2,
        "menu": {
            "path": path,
            "top_tab": page.get("top_tab"),
            "menu": page.get("menu"),
            "platform": "primary",
            **meta,
            "page_object": f"pages/{path}/main_page.py" if page_object.is_file() else None,
        },
        "url": page.get("url"),
        "title": page.get("title"),
        "scan_status": page.get("scan_status", "ok"),
        "coverage": coverage,
        "tabs": tabs,
        "views": views,
        "actions": records,
        "flow_results": copy.deepcopy(page.get("flow_results", []) or []),
        "frames": copy.deepcopy(page.get("frames", []) or []),
        "summary": {},
    }
    data["summary"] = _inventory_summary(views, records)
    return path, data


def _merge_items(old_items: list, new_items: list) -> list:
    by_key = {_item_key(i): i for i in old_items if isinstance(i, dict)}
    for new in new_items:
        key = _item_key(new)
        old = by_key.get(key)
        if old is None:
            old_items.append(new)
            by_key[key] = new
        else:
            old.update(new)
            old.pop("stale", None)
    return old_items


def _merge_view(old_view: dict, new_view: dict,
                path: str = "", view_key: str = "",
                mark_stale: bool = True) -> dict:
    merged = copy.deepcopy(old_view)
    for key in ITEM_LIST_KEYS:
        if key in old_view or key in new_view:
            merged[key] = _merge_items(list(old_view.get(key, []) or []),
                                       list(new_view.get(key, []) or []))
    for key in GROUP_LIST_KEYS:
        if key not in old_view and key not in new_view:
            continue
        old_groups = list(old_view.get(key, []) or [])
        new_groups = list(new_view.get(key, []) or [])
        by_trigger = {g.get("text") or g.get("trigger"): g
                      for g in old_groups if isinstance(g, dict)}
        for group in new_groups:
            if not isinstance(group, dict):
                continue
            trigger = group.get("text") or group.get("trigger")
            if trigger in by_trigger:
                by_trigger[trigger]["items"] = _merge_items(
                    list(by_trigger[trigger].get("items", []) or []),
                    list(group.get("items", []) or []))
            else:
                old_groups.append(group)
        merged[key] = old_groups
    for key, value in new_view.items():
        if key not in ITEM_LIST_KEYS and key not in GROUP_LIST_KEYS:
            merged[key] = copy.deepcopy(value)
    merged = _dedup_view(merged, path, view_key)
    if mark_stale:
        fresh = {_item_key(i) for i in _iter_items(new_view)}
        for item in _iter_items(merged):
            if _item_key(item) not in fresh:
                item["stale"] = True
    return merged


def _merge_coverage(old: dict | None, new: dict | None,
                    actions: list, flow_results: list) -> dict:
    """部分续扫不能遗忘本轮未重新发现的旧 pending。"""
    if not new:
        return copy.deepcopy(old or {})
    if new.get("status") == "complete":
        return copy.deepcopy(new)
    merged = copy.deepcopy(new)
    pending = list(merged.get("pending_targets") or [])
    attempted = {str(action.get("target_id")) for action in actions
                 if action.get("target_id")}
    covered = {str(target) for flow in flow_results
               if flow.get("status") == "ok" for target in (flow.get("covers") or [])}
    known = {str(item.get("target_id")) for item in pending if item.get("target_id")}
    for item in (old or {}).get("pending_targets") or []:
        tid = str(item.get("target_id") or "")
        if tid and tid not in attempted and tid not in covered and tid not in known:
            pending.append({**copy.deepcopy(item), "outcome": "not_rediscovered"})
            known.add(tid)
    merged["pending_targets"] = pending
    return merged


def merge_inventory(old: dict, new: dict) -> dict:
    """按内容合并扫描事实；partial 合并保留未完成队列。"""
    if not old:
        return new
    merged = copy.deepcopy(old)
    for key in ("schema_version", "menu", "url", "title", "scan_status", "coverage",
                "tabs", "frames", "actions", "flow_results"):
        merged[key] = copy.deepcopy(new.get(key))
    path = str((new.get("menu") or {}).get("path") or "")
    complete = new.get("scan_status") == "ok"
    views = copy.deepcopy(old.get("views") or {})
    for view_key, view in (new.get("views") or {}).items():
        views[view_key] = (_merge_view(views[view_key], view, path, view_key,
                                      mark_stale=complete)
                           if view_key in views else view)
    fresh = {_item_key(i) for v in (new.get("views") or {}).values()
             for i in _iter_items(v)}
    for view_key, view in views.items():
        if not complete or view_key in (new.get("views") or {}):
            continue
        for item in _iter_items(view):
            if _item_key(item) not in fresh:
                item["stale"] = True
    merged["views"] = views
    merged["coverage"] = _merge_coverage(
        old.get("coverage"), new.get("coverage"),
        new.get("actions") or [], new.get("flow_results") or [])
    merged["summary"] = _inventory_summary(views, merged.get("actions") or [])
    return merged


def _digest(data: dict) -> str:
    fps = sorted(i.get("fingerprint", "") for v in (data.get("views") or {}).values()
                 for i in _iter_items(v))
    return hashlib.sha1("|".join(fps).encode("utf-8")).hexdigest()[:16]


def record_page(page: dict) -> tuple[str, dict]:
    """原子写入页面事实和平台投影；状态只取本轮 coverage。"""
    with write_lock():
        config = load_config()
        path, data = page_to_inventory(page, config)
        target = AI_SCAN / path / "inventory.yaml"
        old = yaml_load(target) if target.exists() else {}
        data = merge_inventory(old, data)
        yaml_save(target, data)

        manifest = load_manifest()
        coverage = data.get("coverage") or {}
        manifest.setdefault("pages", {})[path] = {
            "top_tab": page.get("top_tab"),
            "menu": page.get("menu"),
            "status": data["scan_status"],
            "pending_count": len(coverage.get("pending_targets") or []),
            "button_count": data["summary"]["button_count"],
            "fingerprint_digest": _digest(data),
        }
        key = f"{page.get('top_tab')}/{page.get('menu')}"
        unmapped = [item for item in manifest.get("unmapped", []) if item != key]
        if not data["menu"]["mapped"]:
            unmapped.append(key)
        manifest["unmapped"] = sorted(set(unmapped))
        yaml_save(MANIFEST_FILE, manifest)
        return path, data


def save_manifest_state(menus: list, errors: list,
                        possible_menus: list, summary: dict,
                        failed: list | None = None) -> None:
    """manifest 只保留平台投影；本轮日志和断点状态写 runtime/state.yaml。"""
    with write_lock():
        manifest = load_manifest()
        manifest["menus"] = copy.deepcopy(menus)
        calibration = (manifest.get("summary") or {}).get("calibration")
        manifest["summary"] = {"calibration": calibration} if calibration else {}
        for key in ("errors", "possible_menus", "failed"):
            manifest.pop(key, None)
        yaml_save(MANIFEST_FILE, manifest)
        yaml_save(RUNTIME_STATE, {
            "version": 1,
            "menus": copy.deepcopy(menus),
            "errors": copy.deepcopy(errors),
            "possible_menus": copy.deepcopy(possible_menus),
            "summary": copy.deepcopy(summary),
            "failed": copy.deepcopy(failed or []),
        })


def load_finished_pages() -> set[tuple[str, Any]]:
    """仅新版 full + complete 可跳过；旧 ok 和 tabs-only 必须重扫。"""
    manifest = load_manifest()
    finished = set()
    for path, meta in (manifest.get("pages") or {}).items():
        if not isinstance(meta, dict) or meta.get("status") != "ok":
            continue
        target = AI_SCAN / path / "inventory.yaml"
        if not target.is_file():
            continue
        coverage = yaml_load(target).get("coverage") or {}
        if coverage.get("status") == "complete" and coverage.get("mode") == "full":
            finished.add((meta.get("top_tab"), meta.get("menu")))
    return finished


def load_pending_targets() -> dict[tuple[str, Any], set[str]]:
    """按页面读取上轮未完成动作，下一轮优先处理而非从头卡住。"""
    result = {}
    manifest = load_manifest()
    for path, meta in (manifest.get("pages") or {}).items():
        if not isinstance(meta, dict) or meta.get("status") == "ok":
            continue
        target = AI_SCAN / path / "inventory.yaml"
        if not target.is_file():
            continue
        coverage = yaml_load(target).get("coverage") or {}
        targets = {str(item.get("target_id")) for item in
                   coverage.get("pending_targets") or []
                   if isinstance(item, dict) and item.get("target_id")}
        if targets:
            result[(meta.get("top_tab"), meta.get("menu"))] = targets
    return result


def init_files() -> None:
    config = build_config()
    yaml_save(CONFIG_FILE, config)
    yaml_save(INDEX_FILE, build_index(config))
    if not MANIFEST_FILE.exists():
        yaml_save(MANIFEST_FILE, empty_manifest())
    print(f"[init] config.yaml: {len(config['menus'])} 条菜单映射，"
          f"{len(config['sections'])} 个一级板块")
    print(f"[init] index.yaml: {len(build_index(config)['platforms'])} 个平台")
    print(f"[init] manifest.yaml 已就绪")


def _legacy_button_count(page: dict) -> int:
    def count(view: dict) -> int:
        n = len(view.get("buttons") or []) + len(view.get("row_buttons") or [])
        n += sum(len(g.get("items") or []) for g in (view.get("dropdowns") or []))
        n += sum(len(g.get("items") or []) for g in (view.get("row_dropdowns") or []))
        return n
    total = count(page.get("default_view") or {})
    for tab in page.get("tabs") or []:
        total += count(tab.get("view") or {})
    for act in page.get("default_actions") or []:
        total += count(act.get("view") or {})
        for child in act.get("actions") or []:
            total += count(child.get("view") or {})
    return total


def migrate() -> None:
    """把根 explore_results.json 按菜单切分进 ai_scan，校验通过后删除原文件。"""
    if not LEGACY_RESULTS.exists():
        print("[migrate] 根目录无 explore_results.json，跳过")
        return
    raw = json.loads(LEGACY_RESULTS.read_text(encoding="utf-8"))
    config = load_config()
    pages = raw.get("pages", []) or []
    print(f"[migrate] 旧结果 {len(pages)} 个页面，"
          f"summary.buttons_collected={raw.get('summary', {}).get('buttons_collected')}")

    expected = 0
    actual = 0
    for page in pages:
        path, data = record_page(page)
        exp = _legacy_button_count(page)
        got = data["summary"]["button_count"]
        expected += exp
        actual += got
        print(f"  {path}: 旧口径(含重复) {exp} / inventory(去重后) {got}")
        if got > exp:
            raise RuntimeError(f"迁移多出数据：{path} 旧 {exp} 新 {got}")

    failed = []
    for err in raw.get("errors", []) or []:
        entry = err.get("entry", {}) if isinstance(err, dict) else {}
        failed.append({"top_tab": entry.get("top_tab"),
                       "menu": entry.get("menu"), "error": err.get("error")})
    save_manifest_state(
        menus=raw.get("menus", []) or [],
        errors=raw.get("errors", []) or [],
        possible_menus=raw.get("possible_menus", []) or [],
        summary={"migrated_pages": len(pages), "legacy_buttons": expected,
                 "inventory_buttons": actual, "legacy_summary": raw.get("summary", {})},
        failed=failed,
    )
    if not verify(quiet=True):
        raise RuntimeError("迁移后校验失败，保留原文件")
    LEGACY_RESULTS.unlink()
    print(f"[migrate] 校验通过：{len(pages)} 页 / 旧口径 {expected} 按钮 / "
          f"inventory {actual} 按钮，已删除根目录 explore_results.json")


def verify(quiet: bool = False) -> bool:
    """校验 inventory.yaml：字段、指纹唯一、无重复元素与同源下拉分组。

    重复项门禁：规范化指纹冲突、历史 #N 后缀残留、同视图重复元素、
    同源下拉分组，任一命中即返回 False；改动扫描结果后必跑。
    """
    files = sorted(AI_SCAN.rglob("inventory.yaml"))
    if not files:
        raise RuntimeError("未找到任何 inventory.yaml")
    total = 0
    seen_conflict = 0
    suffix_left = 0
    duplicate_items = 0
    duplicate_groups = 0
    for path in files:
        data = yaml_load(path)
        for key in ("menu", "views", "summary", "actions"):
            if key not in data:
                raise RuntimeError(f"{path} 缺少字段 {key}")
        coverage = data.get("coverage")
        if coverage is not None:
            status = coverage.get("status")
            if status not in {"complete", "partial", "failed"}:
                raise RuntimeError(f"{path} coverage.status 非法: {status}")
            expected = {"complete": "ok", "partial": "partial", "failed": "failed"}[status]
            if data.get("scan_status") != expected:
                raise RuntimeError(f"{path} scan_status 与 coverage 不一致")
            if not isinstance(coverage.get("pending_targets"), list) \
                    or not isinstance(coverage.get("errors"), list):
                raise RuntimeError(f"{path} coverage.pending_targets/errors 必须是列表")
            if status == "complete" and (coverage["pending_targets"] or coverage["errors"]):
                raise RuntimeError(f"{path} complete 不能包含 pending 或 errors")
        fps: dict[str, int] = {}
        for view_key, view in (data.get("views") or {}).items():
            item_keys: set[str] = set()
            for item in _iter_items(view):
                fp = str(item.get("fingerprint") or "")
                if not fp or not item.get("text"):
                    raise RuntimeError(f"{path} {view_key} 有按钮缺 fingerprint 或 text")
                base = re.sub(r"#\d+$", "", fp)
                if base != fp:
                    suffix_left += 1
                fps[base] = fps.get(base, 0) + 1
                key = _item_key(item)
                if key in item_keys:
                    duplicate_items += 1
                item_keys.add(key)
            group_keys: set[str] = set()
            for key in GROUP_LIST_KEYS:
                for group in (view.get(key) or []):
                    if not isinstance(group, dict):
                        continue
                    trigger = str(group.get("trigger") or group.get("text") or "")
                    gkey = trigger or repr(_group_key(group))
                    if gkey in group_keys:
                        duplicate_groups += 1
                    group_keys.add(gkey)
        seen_conflict += sum(1 for n in fps.values() if n > 1)
        total += data["summary"].get("button_count", 0)
    for flow_file in sorted(AI_SCAN.rglob("flows.yaml")):
        flow_data = yaml_load(flow_file)
        if not isinstance(flow_data.get("flows"), list):
            raise RuntimeError(f"{flow_file} flows 必须是列表")
        for flow in flow_data["flows"]:
            if not flow.get("id") or not isinstance(flow.get("steps"), list):
                raise RuntimeError(f"{flow_file} 存在缺少 id/steps 的场景")
            if not flow.get("mutating") and flow.get("allow_writes"):
                raise RuntimeError(f"{flow_file} 非写场景禁止 allow_writes")
            if flow.get("mutating") and (not flow.get("cleanup")
                                         or not flow.get("allow_writes")):
                raise RuntimeError(f"{flow_file} 写场景必须声明 cleanup 和 allow_writes")
    json_leftovers = [p for p in AI_SCAN.rglob("*.json") if p.name != "package.json"]
    manifest = load_manifest()
    if not quiet:
        print(f"[verify] inventory 文件 {len(files)} 个，按钮 {total} 条，"
              f"重复指纹 {seen_conflict} 处，重复元素 {duplicate_items} 条，"
              f"重复下拉分组 {duplicate_groups} 组，#N 指纹残留 {suffix_left} 条，"
              f"manifest 已记录 {len(manifest.get('pages') or {})} 个页面")
        print(f"[verify] ai_scan 内残留 JSON: {len(json_leftovers)} 个")
    return (not json_leftovers and seen_conflict == 0
            and suffix_left == 0 and duplicate_items == 0
            and duplicate_groups == 0)


def normalize_paths() -> None:
    """把早期 fallback 的中文菜单目录迁移到与 pages 一致的英文路径。"""
    config = build_config()
    yaml_save(CONFIG_FILE, config)
    yaml_save(INDEX_FILE, build_index(config))
    manifest = load_manifest()
    pages = manifest.get("pages") or {}
    moved = 0
    for inv in sorted(AI_SCAN.rglob("inventory.yaml")):
        data = yaml_load(inv)
        menu = data.get("menu") or {}
        target_rel, meta = menu_path(menu.get("top_tab"), menu.get("menu"), config)
        current_rel = str(inv.parent.relative_to(AI_SCAN)).replace("\\", "/")
        test_dir = f"tests/po/{target_rel}"
        if target_rel == current_rel:
            if menu.get("test_dir") != test_dir:
                menu["test_dir"] = test_dir
                yaml_save(inv, data)
            continue
        target = AI_SCAN / target_rel / "inventory.yaml"
        if target.is_file():
            data = merge_inventory(yaml_load(target), data)
        page_object = _ROOT / "pages" / target_rel / "main_page.py"
        data["menu"].update({
            "path": target_rel,
            "cn_path": meta["cn_path"],
            "nav_key": meta["nav_key"],
            "mapped": meta["mapped"],
            "page_object": (f"pages/{target_rel}/main_page.py"
                            if page_object.is_file() else None),
            "test_dir": test_dir,
        })
        yaml_save(target, data)
        cal = inv.parent / "calibration.yaml"
        if cal.is_file():
            cal_data = yaml_load(cal)
            cal_data["menu"] = target_rel
            yaml_save(target.parent / "calibration.yaml", cal_data)
            cal.unlink()
        inv.unlink()
        parent = inv.parent
        while parent != AI_SCAN and not any(parent.iterdir()):
            parent.rmdir()
            parent = parent.parent
        if current_rel in pages:
            entry = pages.pop(current_rel)
            entry["fingerprint_digest"] = _digest(data)
            pages[target_rel] = entry
        moved += 1
        print(f"[normalize] {current_rel} -> {target_rel}")
    manifest["pages"] = pages
    yaml_save(MANIFEST_FILE, manifest)
    print(f"[normalize] 迁移 {moved} 个菜单目录")


def dedup_fingerprints() -> None:
    """折叠存量 inventory.yaml 的重复元素与同源下拉分组。

    旧版给重复指纹补 #N 后缀，跨轮按指纹合并时无法收敛；这里按新规则
    重算下拉项指纹、删除重复项，并同步 summary 与 manifest 摘要。
    """
    manifest = load_manifest()
    fixed_files = 0
    fixed_items = 0
    fixed_groups = 0
    for inv in sorted(AI_SCAN.rglob("inventory.yaml")):
        data = yaml_load(inv)
        path = str((data.get("menu") or {}).get("path") or "")
        views = data.get("views") or {}
        before_items = sum(1 for v in views.values() for _ in _iter_items(v))
        before_groups = sum(len(v.get(k) or []) for v in views.values()
                            for k in GROUP_LIST_KEYS)
        cleaned = {key: _dedup_view(view, path, key)
                   for key, view in views.items()}
        if cleaned == views:
            continue
        after_items = sum(1 for v in cleaned.values() for _ in _iter_items(v))
        after_groups = sum(len(v.get(k) or []) for v in cleaned.values()
                           for k in GROUP_LIST_KEYS)
        data["views"] = cleaned
        data["summary"] = _inventory_summary(cleaned, data.get("actions") or [])
        yaml_save(inv, data)
        rel = str(inv.parent.relative_to(AI_SCAN)).replace("\\", "/")
        entry = (manifest.get("pages") or {}).get(rel)
        if isinstance(entry, dict):
            entry["fingerprint_digest"] = _digest(data)
            entry["button_count"] = data["summary"]["button_count"]
        fixed_items += before_items - after_items
        fixed_groups += before_groups - after_groups
        fixed_files += 1
    yaml_save(MANIFEST_FILE, manifest)
    print(f"[dedup] 折叠 {fixed_items} 条重复元素、"
          f"{fixed_groups} 个重复下拉分组，涉及 {fixed_files} 个文件")


def strip_coords() -> None:
    """从已有 inventory.yaml 中移除坐标字段，保留控件与数据列表节点。"""
    manifest = load_manifest()
    pages = manifest.get("pages") or {}
    removed = 0
    files = 0
    for inv in sorted(AI_SCAN.rglob("inventory.yaml")):
        data = yaml_load(inv)
        changed = False
        for view in (data.get("views") or {}).values():
            if view.pop("viewport", None) is not None:
                changed = True
            table = view.get("table")
            if isinstance(table, dict) and table.pop("box", None) is not None:
                removed += 1
                changed = True
            for item in _iter_items(view):
                if item.pop("box", None) is not None:
                    removed += 1
                    changed = True
            for control in view.get("controls") or []:
                if isinstance(control, dict) and control.pop("box", None) is not None:
                    removed += 1
                    changed = True
        summary = data.get("summary")
        if isinstance(summary, dict) and summary.pop("positioned", None) is not None:
            changed = True
        if changed:
            yaml_save(inv, data)
            rel = str(inv.parent.relative_to(AI_SCAN)).replace("\\", "/")
            if rel in pages:
                pages[rel]["fingerprint_digest"] = _digest(data)
            files += 1
    yaml_save(MANIFEST_FILE, manifest)
    print(f"[strip-coords] 清理 {removed} 个坐标字段，涉及 {files} 个文件")


def _verify_or_exit() -> None:
    """校验失败时以非零退出码结束，供命令行门禁使用。"""
    if not verify():
        raise SystemExit("[verify] 校验未通过：重复项门禁或残留 JSON 未清理")


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 扫描结果目录工具")
    parser.add_argument("cmd", choices=["init", "migrate", "verify",
                                        "normalize", "dedup", "strip-coords"])
    args = parser.parse_args()
    if args.cmd == "init":
        init_files()
    elif args.cmd == "migrate":
        init_files()
        migrate()
        _verify_or_exit()
    elif args.cmd == "normalize":
        with write_lock():
            normalize_paths()
            _verify_or_exit()
    elif args.cmd == "dedup":
        with write_lock():
            dedup_fingerprints()
            _verify_or_exit()
    elif args.cmd == "strip-coords":
        with write_lock():
            strip_coords()
            _verify_or_exit()
    else:
        _verify_or_exit()


if __name__ == "__main__":
    main()
