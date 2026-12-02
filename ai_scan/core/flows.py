"""受控视图探索、显式业务场景执行与覆盖完成度计算。"""
from __future__ import annotations

import copy
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yaml
from playwright.sync_api import Page, Locator, Error as PlaywrightError

from ai_scan.core.policy import ActionPolicy, target_id, validate_write_patterns
from ai_scan.core.runtime import ScanRuntime, TargetError, visible_dialogs

AI_SCAN = Path(__file__).resolve().parents[1]
_INCOMPLETE = {
    "requires_flow", "needs_review", "blocked_environment", "blocked_target",
    "click_failed", "isolated_setup_failed", "collection_failed",
    "time_budget_exhausted", "truncated", "recovery_failed", "blocked_write",
    "flow_failed", "flow_blocked",
}


def _public_action(action: dict) -> dict:
    return {key: copy.deepcopy(action[key]) for key in (
        "text", "kind", "locator", "row_index", "row_key", "row_text", "trigger",
    ) if key in action}


def _dropdown_candidates(view: dict) -> list[dict]:
    result = []
    for list_key, row in (("dropdowns", False), ("row_dropdowns", True)):
        for group in view.get(list_key) or []:
            if not isinstance(group, dict):
                continue
            for raw in group.get("items") or []:
                item = raw if isinstance(raw, dict) else {"text": str(raw)}
                text = str(item.get("text") or "").strip()
                if not text:
                    continue
                action = {
                    "text": text,
                    "kind": "row_dropdown_item" if row else "dropdown_item",
                    "locator": f'page.get_by_role("menuitem", name={text!r})',
                    "locator_info": {"type": "role", "role": "menuitem", "name": text},
                    "trigger": group.get("trigger"),
                    "trigger_index": group.get("trigger_index"),
                }
                if row:
                    action.update({
                        "row_index": group.get("row_index"),
                        "row_key": group.get("row_key"),
                        "row_text": group.get("row_text"),
                    })
                result.append(action)
    return result


def candidates(view: dict) -> list[dict]:
    return list(view.get("buttons") or []) + list(view.get("row_buttons") or []) \
        + _dropdown_candidates(view)


def explore_view(runtime: ScanRuntime, view: dict, policy: ActionPolicy,
                 scan_view: Callable[[Page, Locator | None], dict],
                 source_view: str = "default", depth: int = 0,
                 deadline: float | None = None,
                 visited: set[tuple[str, str]] | None = None,
                 resume: set[str] | None = None) -> list[dict]:
    """探索一个视图；顶层动作隔离 Context，子动作在隔离分支内恢复。"""
    visited = visited if visited is not None else set()
    resume = resume or set()
    unique: list[tuple[str, dict, str, str]] = []
    seen: set[str] = set()
    for action in candidates(view):
        tid = target_id(source_view, action)
        if tid in seen:
            continue
        seen.add(tid)
        decision = policy.decision(action, source_view)
        unique.append((tid, action, decision.mode, decision.reason))
    unique.sort(key=lambda item: item[0] not in resume)

    records: list[dict] = []
    if len(unique) > policy.max_actions:
        overflow = unique[policy.max_actions:]
        records.append({
            "target_id": None,
            "source_view": source_view,
            "action": {},
            "depth": depth,
            "outcome": "truncated",
            "restored": True,
            "pending_targets": [tid for tid, _, _, _ in overflow],
            "total": len(unique),
            "limit": policy.max_actions,
        })
        unique = unique[:policy.max_actions]

    for index, (tid, action, mode, reason) in enumerate(unique):
        if deadline is not None and time.time() >= deadline:
            remaining = unique[index:]
            records.append({
                "target_id": None,
                "source_view": source_view,
                "action": {},
                "depth": depth,
                "outcome": "time_budget_exhausted",
                "restored": True,
                "pending_targets": [item[0] for item in remaining],
            })
            break
        visit_key = (source_view, tid)
        if visit_key in visited:
            continue
        visited.add(visit_key)
        record = {
            "target_id": tid,
            "source_view": source_view,
            "action": _public_action(action),
            "depth": depth,
            "mode": mode,
            "reason": reason,
            "url_before": runtime.page.url,
            "restored": True,
            "click_status": "not_attempted",
            "ui_recovery": {"status": "not_required" if depth == 0 else "not_needed"},
        }
        if mode in {"disabled", "close"}:
            continue
        if mode == "scenario":
            record["outcome"] = "requires_flow"
            records.append(record)
            continue
        if mode == "manual":
            record["outcome"] = "needs_review"
            records.append(record)
            continue
        if not policy.environment_allowed:
            record["outcome"] = "blocked_environment"
            record["error"] = "当前 URL 主机不在 policy.allowed_hosts"
            records.append(record)
            continue

        task = runtime
        clicked = False
        before = None
        try:
            if depth == 0:
                task = runtime.fork()
            dialogs = visible_dialogs(task.page)
            origin_root = dialogs[-1] if dialogs else None
            before = task.capture_state()
            blocked_before = len(task.blocked_requests)
            task.click(action, origin_root, policy.action_timeout_ms)
            clicked = True
            record["click_status"] = "succeeded"
            transition = task.observe(before)
            record["outcome"] = transition["outcome"]
            record["url_after"] = task.page.url
            blocked = task.blocked_requests[blocked_before:]
            if blocked:
                record["write_blocked"] = True
                record["blocked_requests"] = blocked

            if transition["outcome"] != "no_change":
                view_key = f"action:{source_view}:{tid}"
                record["view_key"] = view_key
                record["view"] = scan_view(task.page, transition["root"])
                if depth < policy.max_depth:
                    record["actions"] = explore_view(
                        task, record["view"], policy, scan_view,
                        source_view=view_key, depth=depth + 1,
                        deadline=deadline, visited=visited, resume=resume,
                    )
                else:
                    record["depth_limit"] = True
            elif blocked:
                record["outcome"] = "blocked_write"
        except TargetError as e:
            record["outcome"] = "blocked_target"
            record["error"] = str(e)[:300]
        except (PlaywrightError, ValueError, RuntimeError) as e:
            record["outcome"] = "isolated_setup_failed" if depth == 0 and not clicked \
                else "click_failed"
            record["error"] = str(e)[:300]
        finally:
            if depth > 0 and clicked and before is not None:
                try:
                    recovery = task.restore(before)
                    record["ui_recovery"] = recovery
                    record["restored"] = recovery["status"] == "restored"
                except (PlaywrightError, ValueError, RuntimeError) as e:
                    record["restored"] = False
                    record["ui_recovery"] = {"status": "failed", "reason": str(e)[:300]}
            if depth == 0 and task is not runtime:
                task.close()
        records.append(record)
        if not record["restored"]:
            records.append({
                "target_id": tid,
                "source_view": source_view,
                "action": _public_action(action),
                "depth": depth,
                "outcome": "recovery_failed",
                "restored": False,
                "error": (record.get("ui_recovery") or {}).get("reason"),
            })
            break
    return records


def _collect_view_targets(view: dict, view_key: str, targets: dict[str, dict]) -> None:
    for action in candidates(view):
        targets[target_id(view_key, action)] = action
    for control in view.get("controls") or []:
        if isinstance(control, dict) and isinstance(control.get("locator_info"), dict):
            targets[str(control.get("target_id") or target_id(view_key, control))] = control


def flow_targets(page: dict) -> dict[str, dict]:
    """为 flows 建立目标索引，不执行 YAML 中的定位器字符串。"""
    targets: dict[str, dict] = {}
    _collect_view_targets(page.get("default_view") or {}, "default", targets)
    for tab in page.get("tabs") or []:
        if not isinstance(tab, dict):
            continue
        _collect_view_targets(tab.get("view") or {}, f"tab:{tab.get('text', '')}", targets)
        if isinstance(tab.get("locator_info"), dict):
            targets[target_id("tabs", tab)] = tab

    def walk(actions: list | None) -> None:
        for action in actions or []:
            if not isinstance(action, dict):
                continue
            view_key = action.get("view_key")
            if view_key and action.get("view"):
                _collect_view_targets(action["view"], view_key, targets)
            walk(action.get("actions"))
    walk(page.get("default_actions"))
    for tab in page.get("tabs") or []:
        if isinstance(tab, dict):
            walk(tab.get("actions"))
    return targets


def load_flows(menu_path: str) -> list[dict]:
    root = AI_SCAN.resolve()
    path = (AI_SCAN / menu_path / "flows.yaml").resolve()
    if not path.is_relative_to(root):
        raise ValueError("flows 路径越界")
    if not path.is_file():
        return []
    try:
        with path.open(encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as e:
        raise ValueError(f"{path} 读取失败: {e}") from e
    flows = data.get("flows") or []
    if not isinstance(flows, list):
        raise ValueError(f"{path} 的 flows 必须是列表")
    if data.get("menu_path") not in {None, menu_path}:
        raise ValueError(f"{path} 的 menu_path 与目录不一致")
    for flow in flows:
        if not isinstance(flow, dict):
            raise ValueError(f"{path} 每个 flow 必须是对象")
        for key in ("covers", "steps", "validate", "cleanup", "allow_writes"):
            if key in flow and not isinstance(flow[key], list):
                raise ValueError(f"{path} flow.{key} 必须是列表")
        if any(not isinstance(step, dict) for key in ("steps", "validate", "cleanup")
               for step in (flow.get(key) or [])):
            raise ValueError(f"{path} flow 步骤必须是对象")
        if not flow.get("mutating") and flow.get("allow_writes"):
            raise ValueError(f"{path} 非写场景禁止 allow_writes")
        validate_write_patterns(list(flow.get("allow_writes") or []))
    return flows


def validate_all_flows() -> None:
    """启动浏览器前完成全部配置校验，配置错误与扫描 partial 分开。"""
    for path in AI_SCAN.rglob("flows.yaml"):
        load_flows(str(path.parent.relative_to(AI_SCAN)).replace("\\", "/"))


def _run_steps(runtime: ScanRuntime, steps: list[dict], targets: dict[str, dict],
               variables: dict[str, str]) -> list[dict]:
    results = []
    for step in steps:
        results.append(runtime.execute_step(step, targets, variables))
    return results


def run_flow(runtime: ScanRuntime, flow: dict, targets: dict[str, dict],
             policy: ActionPolicy, variables: dict[str, str]) -> dict:
    """执行显式场景；业务清理由 cleanup 单独声明和判定。"""
    flow_id = str(flow.get("id") or "")
    mutating = bool(flow.get("mutating"))
    raw_covers = flow.get("covers") or []
    covers = raw_covers if isinstance(raw_covers, list) else []
    result = {
        "flow_id": flow_id,
        "covers": list(covers),
        "mutating": mutating,
        "status": "failed",
        "steps": [],
        "validations": [],
        "ui_recovery": {"status": "not_required", "strategy": "isolated_context"},
        "business_cleanup": {"status": "not_required" if not mutating else "pending"},
    }
    if not flow_id or not isinstance(flow.get("steps"), list) or not flow["steps"]:
        result["error"] = "flow 必须包含 id 和非空 steps"
        return result
    if not isinstance(raw_covers, list) or any(
            not isinstance(step, dict) for key in ("steps", "validate", "cleanup")
            for step in (flow.get(key) or [])):
        result["error"] = "covers 和全部步骤必须使用列表/对象结构"
        return result
    if not mutating and flow.get("allow_writes"):
        result["error"] = "非写场景禁止声明 allow_writes"
        return result
    if not policy.environment_allowed:
        result["error"] = "当前主机不在测试环境白名单"
        return result
    if mutating and (not policy.mutations_allowed or not flow.get("cleanup")
                     or not flow.get("allow_writes")):
        result["error"] = "写场景需要 AI_SCAN_ALLOW_MUTATIONS=1、cleanup 和 allow_writes"
        return result
    try:
        cleanup_after = int(flow.get("cleanup_after", len(flow["steps"])))
    except (TypeError, ValueError):
        cleanup_after = 0
    if not 1 <= cleanup_after <= len(flow["steps"]):
        result["error"] = "cleanup_after 必须位于 steps 范围内"
        return result
    try:
        result["steps"] = _run_steps(runtime, flow["steps"], targets, variables)
        validations = flow.get("validate") or []
        if any(step.get("op") not in {"wait_text", "wait_hidden"} for step in validations):
            raise ValueError("validate 只允许 wait_text / wait_hidden")
        result["validations"] = _run_steps(runtime, validations, targets, variables)
        result["status"] = "ok"
    except (PlaywrightError, TargetError, ValueError, RuntimeError) as e:
        result["error"] = str(e)[:300]
    if mutating and len(result["steps"]) >= cleanup_after:
        try:
            cleanup_results = _run_steps(runtime, flow["cleanup"], targets, variables)
            result["business_cleanup"] = {"status": "succeeded", "steps": cleanup_results}
        except (PlaywrightError, TargetError, ValueError, RuntimeError) as e:
            result["business_cleanup"] = {"status": "failed", "error": str(e)[:300]}
            result["status"] = "failed"
    elif mutating:
        result["business_cleanup"] = {
            "status": "not_needed",
            "reason": f"仅完成 {len(result['steps'])} 步，未达到 cleanup_after={cleanup_after}",
        }
    return result


def run_page_flows(runtime: ScanRuntime, flows: list[dict], targets: dict[str, dict],
                   policy: ActionPolicy,
                   entry_views: dict[str, dict | None] | None = None) -> list[dict]:
    results = []
    variables = dict(os.environ)
    entry_views = entry_views or {"default": None}
    for flow in flows:
        task = None
        try:
            write_patterns = list(flow.get("allow_writes") or []) \
                if flow.get("mutating") else []
            task = runtime.fork(write_patterns)
            entry_view = str(flow.get("entry_view") or "default")
            if entry_view != "default":
                tab = entry_views.get(entry_view)
                if tab is None:
                    raise ValueError(f"不支持的 entry_view: {entry_view}")
                task.click(tab, timeout_ms=policy.action_timeout_ms)
                task.ready(task.page)
            results.append(run_flow(task, flow, targets, policy, variables))
        except (PlaywrightError, ValueError, RuntimeError) as e:
            results.append({
                "flow_id": flow.get("id"),
                "covers": list(flow.get("covers") or []),
                "status": "failed",
                "error": str(e)[:300],
                "business_cleanup": {"status": "pending"} if flow.get("mutating")
                else {"status": "not_required"},
            })
        finally:
            if task is not None:
                task.close()
    return results


def _walk_actions(actions: list | None):
    for action in actions or []:
        if not isinstance(action, dict):
            continue
        yield action
        yield from _walk_actions(action.get("actions"))


def page_coverage(page: dict) -> dict:
    """完成度只来自实际覆盖；按钮数量和 UI 返回原页都不代表成功。"""
    pending: list[dict] = []
    errors: list[dict] = []

    def add_view(view: dict, view_key: str) -> None:
        for error in view.get("collection_errors") or []:
            errors.append({"view": view_key, "error": str(error)[:300]})

    add_view(page.get("default_view") or {}, "default")
    for error in (page.get("collection_errors") or []) + (page.get("tab_discovery_errors") or []):
        errors.append({"view": "page", "error": str(error)[:300]})
    actions = list(_walk_actions(page.get("default_actions")))
    for tab in page.get("tabs") or []:
        if not isinstance(tab, dict):
            continue
        view_key = f"tab:{tab.get('text', '')}"
        if tab.get("error"):
            pending.append({"target_id": None, "outcome": "tab_failed",
                            "view": view_key})
        for sub_tab in tab.get("sub_tabs") or []:
            pending.append({"target_id": None, "outcome": "sub_tab_pending",
                            "view": f"{view_key}/{sub_tab.get('text', '')}"})
        add_view(tab.get("view") or {}, view_key)
        actions.extend(_walk_actions(tab.get("actions")))

    for action in actions:
        outcome = str(action.get("outcome") or "")
        tid = action.get("target_id")
        if outcome in _INCOMPLETE:
            pending.append({"target_id": tid, "outcome": outcome})
        for extra in action.get("pending_targets") or []:
            pending.append({"target_id": extra, "outcome": outcome})
        if action.get("write_blocked"):
            pending.append({"target_id": tid, "outcome": "blocked_write"})
        if action.get("restored") is False:
            pending.append({"target_id": tid, "outcome": "recovery_failed"})
        if action.get("view_key"):
            add_view(action.get("view") or {}, action["view_key"])

    successful_covers: set[str] = set()
    for flow in page.get("flow_results") or []:
        if flow.get("status") == "ok" \
                and (flow.get("business_cleanup") or {}).get("status") != "failed":
            successful_covers.update(flow.get("covers") or [])
        else:
            pending.append({"target_id": None, "outcome": "flow_failed",
                            "flow_id": flow.get("flow_id")})
    pending = [item for item in pending
               if item.get("target_id") not in successful_covers]
    unique_pending = {}
    for item in pending:
        key = (item.get("target_id"), item.get("outcome"),
               item.get("flow_id"), item.get("view"))
        unique_pending[key] = item
    pending = list(unique_pending.values())
    if page.get("fatal_error"): 
        status = "failed"
        errors.append({"error": str(page["fatal_error"])[:300]})
    else:
        status = "partial" if pending or errors else "complete"
    return {
        "status": status,
        "pending_targets": pending,
        "errors": errors,
        "successful_flows": [flow.get("flow_id") for flow in page.get("flow_results") or []
                             if flow.get("status") == "ok"],
    }
