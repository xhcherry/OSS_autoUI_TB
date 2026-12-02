"""表单控件与数据列表采集；不读取输入值，不记录坐标。

表格单元格按表头脱敏，手机号、账号、密码等默认不进入 YAML。
"""
from __future__ import annotations

import json

from playwright.sync_api import Page, Locator, Error as PlaywrightError

CONTENT_SCOPE = ".el-main, main, .app-main"

_CONTROLS_JS = r"""
(scopeOrSelector) => {
    const scope = typeof scopeOrSelector === 'string'
        ? (document.querySelector(scopeOrSelector) || document.body)
        : scopeOrSelector;
    const SEL = 'input, textarea, select, [role="textbox"], '
        + '[role="combobox"], [contenteditable="true"], .el-textarea__inner';
    const out = [];
    for (const el of scope.querySelectorAll(SEL)) {
        const rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) continue;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') continue;
        const placeholder = el.getAttribute('placeholder') || '';
        const aria = el.getAttribute('aria-label') || '';
        let label = '';
        if (el.labels && el.labels.length) label = (el.labels[0].innerText || '').trim();
        const text = (placeholder || aria || label || el.getAttribute('name') || '')
            .trim().slice(0, 40);
        if (!text) continue;
        let inDialog = false;
        for (let p = el; p; p = p.parentElement) {
            if (p.classList && (p.classList.contains('el-dialog__wrapper')
                || p.classList.contains('el-drawer__wrapper')
                || p.classList.contains('el-drawer')
                || p.classList.contains('ls-drawer-component')
                || (p.getAttribute && p.getAttribute('role') === 'dialog'))) {
                inDialog = true;
                break;
            }
        }
        out.push({
            tag: el.tagName.toLowerCase(),
            type: (el.getAttribute('type') || '').toLowerCase(),
            text: text,
            placeholder: placeholder,
            aria: aria,
            label: label,
            name: el.getAttribute('name') || '',
            cls: typeof el.className === 'string'
                ? el.className.split(/\s+/).filter(Boolean).slice(0, 6) : [],
            disabled: Boolean(el.disabled)
                || el.getAttribute('aria-disabled') === 'true',
            inDialog: inDialog,
        });
    }
    return out;
}
"""


def _control_kind(item: dict) -> str:
    tag = item.get("tag", "")
    classes = " ".join(item.get("cls") or [])
    typ = (item.get("type") or "").lower()
    text = f"{item.get('text', '')} {item.get('placeholder', '')}".lower()
    if tag == "textarea" or "el-textarea" in classes:
        return "textarea"
    if tag == "select" or "el-select" in classes:
        return "select"
    if typ in ("date", "datetime-local") or "el-date" in classes:
        return "date"
    if typ == "search" or any(k in text for k in ("搜索", "查询", "关键字")):
        return "search"
    return "input"


def collect_controls(page: Page, root: Locator | None = None,
                     errors: list[str] | None = None) -> list[dict]:
    """收集控件并保存结构化定位，flows 不执行定位器字符串。"""
    try:
        if root is not None:
            items = root.evaluate(_CONTROLS_JS) or []
        else:
            items = page.evaluate(_CONTROLS_JS, CONTENT_SCOPE) or []
    except PlaywrightError as e:
        if errors is not None:
            errors.append(f"控件采集失败: {e}")
        return []

    out: list[dict] = []
    seen: set[tuple] = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        placeholder = item.get("placeholder") or ""
        aria = item.get("aria") or ""
        kind = _control_kind(item)
        key = (text, kind, placeholder, aria)
        if key in seen:
            continue
        seen.add(key)
        scope = "dialog" if item.get("inDialog") else "page"
        locator = None
        locator_info = None
        if placeholder:
            locator = f'page.get_by_placeholder({json.dumps(placeholder, ensure_ascii=False)})'
            locator_info = {"type": "placeholder", "text": placeholder, "scope": scope}
        elif aria:
            locator = f'page.get_by_label({json.dumps(aria, ensure_ascii=False)})'
            locator_info = {"type": "label", "text": aria, "scope": scope}
        elif item.get("label"):
            label = item["label"]
            locator = f'page.get_by_label({json.dumps(label, ensure_ascii=False)})'
            locator_info = {"type": "label", "text": label, "scope": scope}
        elif item.get("name"):
            css = f'[name={json.dumps(item["name"], ensure_ascii=False)}]'
            locator = f'page.locator({json.dumps(css, ensure_ascii=False)})'
            locator_info = {"type": "css", "css": css, "scope": scope}
        out.append({
            "text": text,
            "kind": kind,
            "scope": scope,
            "placeholder": placeholder or None,
            "locator": locator,
            "locator_info": locator_info,
            "disabled": bool(item.get("disabled")),
        })
    return out


def sanitize_cells(headers: list[str], cells: list[str]) -> list[str]:
    """所有表格采集路径共用同一套敏感列脱敏。"""
    sensitive = ("手机号", "电话", "身份证", "密码", "账号", "邮箱")
    return ["***" if index < len(headers)
            and any(key in headers[index] for key in sensitive)
            else value for index, value in enumerate(cells)]


def row_key(cells: list[str], native_key: str = "") -> str:
    if native_key:
        return native_key[:200]
    return next((value[:200] for value in cells
                 if value and value != "***"), "")


def collect_table_region(page: Page, root: Locator | None,
                         row_buttons: list[dict],
                         row_dropdowns: list[dict],
                         max_rows: int = 10,
                         errors: list[str] | None = None) -> dict | None:
    """记录表头、可见行业务内容和行内动作；敏感表头默认脱敏。"""
    try:
        scope = root or page
        table = scope.locator(".el-table:visible").first
        if table.count() == 0:
            if scope.locator(".el-table__row:visible").first.count() == 0:
                return None
            table = scope.locator(".el-table").first
        headers = [(text or "").strip().replace("\n", " ")
                   for text in table.locator(".el-table__header th").all_inner_texts()]
        rows = []
        visible_rows = table.locator(".el-table__body .el-table__row:visible").all()
        if len(visible_rows) > max_rows and errors is not None:
            errors.append(f"表格内容仅采集前 {max_rows}/{len(visible_rows)} 行")
        for row_index, row in enumerate(visible_rows[:max_rows]):
            cells = [(text or "").strip().replace("\n", " ")[:500]
                     for text in row.locator("td").all_inner_texts()]
            safe_cells = sanitize_cells(headers, cells)
            native_key = row.get_attribute("data-row-key") or ""
            rows.append({"row_index": row_index, "row_key": row_key(safe_cells, native_key),
                         "cells": safe_cells})
    except (PlaywrightError, ValueError, TypeError) as e:
        if errors is not None:
            errors.append(f"表格内容采集失败: {e}")
        return None

    actions: list[str] = []
    for item in row_buttons or []:
        text = str(item.get("text", "")).strip()
        if text and text not in actions:
            actions.append(text)
    for group in row_dropdowns or []:
        if not isinstance(group, dict):
            continue
        for raw in group.get("items") or []:
            text = str(raw.get("text") if isinstance(raw, dict) else raw).strip()
            if text and text not in actions:
                actions.append(text)
    return {
        "note": "数据列表",
        "headers": headers,
        "rows": rows,
        "row_actions": actions[:50],
    }
