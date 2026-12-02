"""浏览器动作执行、写请求保护、隔离会话与 UI 恢复。"""
from __future__ import annotations

import hashlib
import json
import re
import time
from collections.abc import Callable
from typing import Any

from playwright.sync_api import Page, Locator, Error as PlaywrightError

from pages.base_page import BasePage


class TargetError(RuntimeError):
    """目标缺失或不唯一，禁止用 first 消歧后继续点击。"""


def locator_from_info(page: Page, info: dict,
                      root: Locator | None = None) -> Locator:
    if root is None:
        root = (page.get_by_role("dialog").last
                if info.get("scope") == "dialog" else page)
    kind = info.get("type")
    if kind == "role":
        name = info.get("name", "")
        return (root.get_by_role(info["role"], name=name) if name
                else root.get_by_role(info["role"]))
    if kind == "radio":
        return (root.get_by_label(info.get("group", "radio-group"))
                .get_by_text(info["text"]))
    if kind == "side_menu":
        return root.locator(".sideBar-content").get_by_text(
            info["text"], exact=True)
    if kind == "text":
        return root.get_by_text(info["text"], exact=info.get("exact", False))
    if kind == "placeholder":
        return root.get_by_placeholder(info["text"])
    if kind == "label":
        return root.get_by_label(info["text"])
    if kind == "css_filter":
        return root.locator(info["css"]).filter(has_text=info["text"])
    if kind == "css":
        return root.locator(info["css"])
    raise ValueError(f"未知定位器类型: {kind}")


def visible_dialogs(page: Page) -> list[Locator]:
    candidates = page.locator(
        '[role="dialog"], .el-drawer, .ls-drawer-component, '
        '.ls-invite-dialog-component'
    )
    result = []
    for index in range(candidates.count()):
        candidate = candidates.nth(index)
        if candidate.is_visible():
            result.append(candidate)
    return result


_STATE_JS = r"""
() => {
    const visible = (el) => {
        const r = el.getBoundingClientRect();
        const s = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && s.display !== 'none'
            && s.visibility !== 'hidden';
    };
    const label = (el) => (el.getAttribute('aria-label')
        || el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 120);
    const structure = [];
    for (const el of document.querySelectorAll(
            'button, [role="button"], [role="tab"], a[href], [role="menuitem"]')) {
        if (visible(el)) structure.push([el.getAttribute('role') || el.tagName, label(el)]);
    }
    const dialogs = [];
    for (const el of document.querySelectorAll(
            '[role="dialog"], .el-drawer, .ls-drawer-component, .ls-invite-dialog-component')) {
        if (visible(el)) dialogs.push(label(el));
    }
    const tabs = [];
    for (const el of document.querySelectorAll(
            '[role="tab"][aria-selected="true"], .is-active[role="tab"]')) {
        if (visible(el)) tabs.push(label(el));
    }
    return {structure, dialogs, tabs};
}
"""


class ScanRuntime:
    """一个页面源的运行时；顶层动作可派生独立 Context。"""

    def __init__(self, page: Page, base_page: BasePage,
                 ready: Callable[[Page], None],
                 prepare: Callable[[Page], None] | None = None,
                 dismiss_guides: Callable[[Page], None] | None = None,
                 owns_context: bool = False):
        self.page = page
        self.base = base_page
        self.ready = ready
        self.prepare = prepare
        self.dismiss_guides = dismiss_guides
        self.owns_context = owns_context
        self.blocked_requests: list[dict] = []

    def fork(self, write_patterns: list[str] | None = None) -> "ScanRuntime":
        """复制登录态创建隔离会话，准备源视图后启用写请求守门。"""
        browser = self.page.context.browser
        if browser is None:
            raise RuntimeError("当前浏览器不支持派生隔离 Context")
        state = self.page.context.storage_state()
        context = browser.new_context(
            viewport={"width": 1600, "height": 900}, storage_state=state)
        try:
            page = context.new_page()
            child = ScanRuntime(
                page, BasePage(page), self.ready, self.prepare,
                self.dismiss_guides, owns_context=True)
            if child.prepare:
                child.prepare(page)
            else:
                page.goto(self.page.url)
            child.ready(page)
            if child.dismiss_guides:
                child.dismiss_guides(page)
            child.guard_writes(write_patterns or [])
            return child
        except Exception:
            context.close()
            raise

    def close(self) -> None:
        if self.owns_context:
            self.page.context.close()

    def guard_writes(self, allowed_patterns: list[str]) -> None:
        """默认拒绝所有非读请求；只有场景显式声明的 URL 正则例外。"""
        def guard(route) -> None:
            request = route.request
            if request.method.upper() in {"GET", "HEAD", "OPTIONS"}:
                route.continue_()
                return
            if any(re.search(pattern, request.url) for pattern in allowed_patterns):
                route.continue_()
                return
            self.blocked_requests.append({
                "method": request.method.upper(),
                "url": request.url.split("?")[0],
            })
            route.abort("blockedbyclient")
        self.page.context.route("**/*", guard)

    @staticmethod
    def unique_visible(locator: Locator) -> Locator:
        try:
            count = locator.count()
        except PlaywrightError as e:
            raise TargetError(f"定位器读取失败: {e}") from e
        if count == 0:
            raise TargetError("没有匹配元素")
        if count > 100:
            raise TargetError(f"匹配元素过多: {count}")
        visible = []
        for index in range(count):
            candidate = locator.nth(index)
            try:
                if candidate.is_visible():
                    visible.append(candidate)
            except PlaywrightError:
                continue
        if len(visible) != 1:
            raise TargetError(f"可见目标不唯一: {len(visible)} 个")
        return visible[0]

    @staticmethod
    def wait_unique(locator: Locator, timeout_ms: int = 5000) -> Locator:
        """有界等待异步渲染；真实歧义立即失败，不靠重试掩盖。"""
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            try:
                return ScanRuntime.unique_visible(locator)
            except TargetError as e:
                transient = "没有匹配元素" in str(e) or "可见目标不唯一: 0 个" in str(e)
                if not transient or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)

    def _row_scope(self, action: dict, root: Locator | None) -> Locator:
        scope = root or self.page
        rows = scope.locator(".el-table__row:visible")
        row_key = str(action.get("row_key") or "").strip()
        if row_key:
            return self.unique_visible(rows.filter(has_text=row_key))
        index = action.get("row_index")
        if index is None:
            raise TargetError("行动作缺少 row_key 和 row_index")
        try:
            if rows.count() <= int(index):
                raise TargetError(f"表格行不存在: {index}")
        except PlaywrightError as e:
            raise TargetError(f"表格行读取失败: {e}") from e
        return rows.nth(int(index))

    def resolve(self, action: dict, root: Locator | None = None,
                timeout_ms: int = 5000) -> Locator:
        kind = str(action.get("kind") or "")
        is_row = kind.startswith("row_")
        scope = self._row_scope(action, root) if is_row else (root or self.page)
        if is_row:
            scope.hover()
        if kind in {"dropdown_item", "row_dropdown_item"}:
            dropdowns = scope.locator(".el-dropdown:visible")
            trigger_index = action.get("trigger_index")
            trigger = str(action.get("trigger") or "")
            candidate = None
            if trigger_index is not None and dropdowns.count() > int(trigger_index):
                indexed = dropdowns.nth(int(trigger_index))
                text = (indexed.inner_text() or "").strip().replace("\n", " ")
                if not trigger or trigger == "(图标下拉)" or trigger in text:
                    candidate = indexed
            if candidate is None:
                if not trigger or trigger == "(图标下拉)":
                    raise TargetError("图标下拉缺少可靠触发器序号")
                candidate = self.unique_visible(dropdowns.filter(has_text=trigger))
            candidate.hover()
            menus = self.page.locator(
                ".el-dropdown-menu, .el-dropdown__popper")
            try:
                menus.last.wait_for(state="visible", timeout=timeout_ms)
            except PlaywrightError as e:
                raise TargetError(f"下拉菜单未展开: {e}") from e
            menu = menus.last
            item = menu.get_by_text(str(action.get("text") or ""), exact=True)
            return self.wait_unique(item, timeout_ms)
        info = action.get("locator_info")
        if not isinstance(info, dict):
            raise TargetError("动作缺少结构化 locator_info")
        return self.wait_unique(
            locator_from_info(self.page, info, root=scope), timeout_ms)

    def click(self, action: dict, root: Locator | None = None,
              timeout_ms: int = 5000) -> None:
        self.resolve(action, root, timeout_ms).click(timeout=timeout_ms)

    def capture_state(self) -> dict:
        data = self.page.evaluate(_STATE_JS) or {}
        serialized = json.dumps(data, ensure_ascii=False, sort_keys=True)
        return {
            "url": self.page.url,
            "signature": hashlib.sha1(serialized.encode("utf-8")).hexdigest(),
            "dialog_count": len(data.get("dialogs") or []),
            "tabs": data.get("tabs") or [],
            "page_ids": [id(item) for item in self.page.context.pages],
            "page": self.page,
        }

    def observe(self, before: dict) -> dict:
        new_pages = [item for item in self.page.context.pages
                     if id(item) not in before["page_ids"]]
        popup = new_pages[-1] if new_pages else None
        if popup is not None:
            self.page = popup
            self.base = BasePage(popup)
        self.ready(self.page)
        after = self.capture_state()
        root = None
        dialogs = visible_dialogs(self.page)
        if popup is not None:
            outcome = "popup"
        elif after["dialog_count"] > before["dialog_count"]:
            outcome = "dialog"
            root = dialogs[-1]
        elif after["url"] != before["url"]:
            outcome = "navigation"
        elif after["signature"] != before["signature"]:
            outcome = "dom_change"
        else:
            outcome = "no_change"
        return {"outcome": outcome, "before": before, "after": after, "root": root}

    def _return_to(self, url: str) -> None:
        if self.page.url == url:
            return
        try:
            self.page.go_back()
            self.ready(self.page)
        except PlaywrightError:
            pass
        if self.page.url != url:
            self.page.goto(url)
            self.ready(self.page)

    def restore(self, before: dict) -> dict:
        """只声明 UI 恢复，不把返回原页面当作业务数据回滚。"""
        try:
            if self.page is not before["page"]:
                self.page.close()
                self.page = before["page"]
                self.base = BasePage(self.page)
                self.ready(self.page)
            for _ in range(3):
                if self.capture_state()["dialog_count"] <= before["dialog_count"]:
                    break
                self.base.dismiss_dialog_if_present()
            self.ready(self.page)
            self._return_to(before["url"])
            after = self.capture_state()
            if after["signature"] == before["signature"]:
                return {"status": "restored"}
            if before["dialog_count"] == 0 and after["url"] == before["url"]:
                self.page.reload()
                self.ready(self.page)
                after = self.capture_state()
                if after["signature"] == before["signature"]:
                    return {"status": "restored", "strategy": "reload"}
            return {"status": "failed", "reason": "URL、弹层或活动视图未恢复"}
        except (PlaywrightError, RuntimeError, ValueError) as e:
            return {"status": "failed", "reason": str(e)[:300]}

    def wait_text_visibility(self, text: str, visible: bool,
                             timeout_ms: int) -> None:
        """wait_hidden 要求所有同名文本消失，避免 first 造成假成功。"""
        locator = self.page.get_by_text(text, exact=False)
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            visible_count = 0
            for index in range(locator.count()):
                if locator.nth(index).is_visible():
                    visible_count += 1
            if (visible and visible_count > 0) or (not visible and visible_count == 0):
                return
            if time.monotonic() >= deadline:
                state = "出现" if visible else "全部消失"
                raise TargetError(f"等待文本{state}超时: {text}")
            time.sleep(0.1)

    def execute_step(self, step: dict, targets: dict[str, dict],
                     variables: dict[str, str]) -> dict:
        """执行 flows.yaml 的受限步骤；返回结果不包含填写值。"""
        op = str(step.get("op") or "")
        target_ref = step.get("target") or {}
        target_id = str(target_ref.get("target_id") or "") if isinstance(target_ref, dict) else ""
        if target_id:
            if target_id not in targets:
                raise TargetError(f"flows 引用了未知 target_id: {target_id}")
            action = dict(targets[target_id])
            for key in ("row_key", "row_index"):
                if key in target_ref:
                    action[key] = target_ref[key]
        elif isinstance(target_ref, dict) and isinstance(target_ref.get("locator_info"), dict):
            action = dict(target_ref)
        elif op in {"wait_text", "wait_hidden"}:
            action = {}
        else:
            raise TargetError("step.target 必须引用 target_id 或提供结构化 locator_info")

        def value(raw: Any) -> str:
            text = "" if raw is None else str(raw)
            matches = re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", text)
            for name in matches:
                if name not in variables:
                    raise ValueError(f"缺少场景变量: {name}")
                text = text.replace("${" + name + "}", str(variables[name]))
            return text

        for key in ("row_key", "row_index"):
            if key in target_ref:
                action[key] = value(target_ref[key])

        if op == "click":
            before = self.capture_state()
            self.click(action, timeout_ms=int(step.get("timeout_ms", 5000)))
            self.observe(before)
        elif op == "fill":
            self.wait_unique(locator_from_info(
                self.page, action["locator_info"])).fill(value(step.get("value")))
        elif op == "select_option":
            self.wait_unique(locator_from_info(
                self.page, action["locator_info"])).select_option(value(step.get("value")))
        elif op == "wait_text":
            self.wait_text_visibility(value(step.get("text")), True,
                                      int(step.get("timeout_ms", 10000)))
        elif op == "wait_hidden":
            self.wait_text_visibility(value(step.get("text")), False,
                                      int(step.get("timeout_ms", 10000)))
        else:
            raise ValueError(f"不支持的 flow 操作: {op}")
        return {"op": op, "target_id": target_id or None, "status": "ok"}
