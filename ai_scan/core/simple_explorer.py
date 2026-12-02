"""主平台页面受控扫描入口。

菜单、Tab、按钮、下拉、表格行和 iframe 由本模块编排采集；业务动作统一经过：
- policy.ActionPolicy：测试主机白名单、动作分类和扫描预算；
- runtime.ScanRuntime：唯一定位、隔离 Context、写请求拦截和 UI 恢复；
- flows：有限递归探索、显式业务场景、coverage 完成度。

自动探索只执行 probe 动作。保存、删除、支付等写操作必须由页面 flows.yaml
显式声明，并同时满足环境授权、cleanup 和 allow_writes。

用法：
  python -m ai_scan.core.simple_explorer [--only 营销,教务,教学] [入口 URL]
  python -m ai_scan.core.simple_explorer --menus
  python -m ai_scan.core.simple_explorer --tabs

输出 inventory.yaml 为可评审事实；运行日志和断点状态写入 ai_scan/runtime/。
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from playwright.sync_api import sync_playwright, Page, Locator, Error as PlaywrightError

from config.settings import Config
from pages.primary.header import Header
from pages.primary.login_page import LoginPage
from ai_scan.core import controls, flows as scan_flows, inventory
from ai_scan.core.policy import ActionPolicy
from ai_scan.core.runtime import ScanRuntime, locator_from_info as runtime_locator_from_info

# 配置
CDP_PORT = 9222                         # 常驻浏览器调试端口（复用登录态）
BROWSER_PROFILE = _ROOT / ".explore_browser"  # 持久用户目录（cookie/登录态）
SETTLE_WAIT = 0.5     # 菜单展开 / hover 渐显动画等待（工具脚本，非测试用例等待）
MAX_DROPDOWNS = 12     # 单视图最多展开的 dropdown 数，重复动作类型会去重
MENU_TOP_LIMIT = 700   # 二级菜单面板 y 上限（长面板底部条目也在视口上部）
CONTENT_SCOPE = ".el-main, main, .app-main"  # 主内容区（排除顶部导航）


def _ensure_browser(p):
    """确保常驻 CDP 浏览器已启动并连接。

    首次调用启动独立 Chromium 进程（detached、--user-data-dir 持久化
    登录态），脚本退出不关闭浏览器进程；后续调用直接 connect_over_cdp
    复用会话，无需重复登录。
    """
    version_url = f"http://localhost:{CDP_PORT}/json/version"

    def _alive() -> bool:
        try:
            # 绕过系统代理，避免本机代理软件劫持 localhost CDP 探测请求
            with httpx.Client(timeout=httpx.Timeout(1.0), trust_env=False) as client:
                return client.get(version_url).is_success
        except httpx.HTTPError:
            return False

    if not _alive():
        exe = p.chromium.executable_path
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0)
                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        subprocess.Popen(
            [str(exe),
             f"--remote-debugging-port={CDP_PORT}",
             f"--user-data-dir={BROWSER_PROFILE}",
             "--window-size=1600,900"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
        )
        for _ in range(30):
            if _alive():
                break
            time.sleep(1)

    return p.chromium.connect_over_cdp(f"http://localhost:{CDP_PORT}")


def _logged_in(page: Page) -> bool:
    """检测持久会话是否已登录（任一一级 tab 可见）。"""
    for name in ("工作台", "采购市场", "增值服务"):
        try:
            if page.get_by_text(name).first.is_visible():
                return True
        except Exception:
            pass
    return False

# 交互态 class 前缀（不稳定，不参与 css 兜底定位器）
_STATE_CLS_PREFIX = (
    "is-", "hover-", "focus-", "active", "router-link", "el-tooltip",
    "el-fade", "el-zoom", "el-popover", "el-dropdown",
)


# 1. DOM 快照（一次 JS 调用采集全部可见交互元素）

_SNAPSHOT_JS = r"""
(scopeOrSelector) => {
    const scope = typeof scopeOrSelector === 'string'
        ? (document.querySelector(scopeOrSelector) || document.body)
        : scopeOrSelector;
    const SEL = 'button, [role="button"], [role="tab"], a[href], [role="link"], '
        + '[role="menuitem"], .el-menu-item, .el-dropdown-link, .el-link, '
        + '.el-radio-button__inner, .el-radio__label, [data-action], [tabindex="0"]';
    const out = [];
    const push = (el, sideBar) => {
        const rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        const cs = getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden') return;
        if (!sideBar && el.closest('.el-pagination')) return;
        let inDialog = false;
        for (let p = el; p; p = p.parentElement) {
            if (p.classList && (p.classList.contains('el-dialog__wrapper')
                    || p.classList.contains('el-drawer__wrapper')
                    || p.classList.contains('el-drawer')
                    || p.classList.contains('ls-drawer-component')
                    || p.classList.contains('el-modal-drawer')
                    || (p.getAttribute && p.getAttribute('role') === 'dialog'))) {
                inDialog = true;
                break;
            }
        }
        const group = el.closest('.el-radio-group');
        const text = (el.innerText || el.textContent || '')
            .replace(/\s+/g, ' ').trim().slice(0, 30);
        const aria = el.getAttribute('aria-label') || '';
        const title = el.getAttribute('title') || el.getAttribute('data-original-title') || '';
        if (!(text || aria || title)) return;
        const cls = typeof el.className === 'string'
            ? el.className.split(/\s+/).filter(Boolean).slice(0, 8) : [];
        const disabled = Boolean(el.disabled)
            || el.getAttribute('aria-disabled') === 'true'
            || cls.includes('is-disabled');
        out.push({
            tag: el.tagName.toLowerCase(),
            role: sideBar ? '' : (el.getAttribute('role') || ''),
            text: text,
            aria: aria,
            title: title,
            cls: cls,
            disabled: disabled,
            radioLabel: group ? (group.getAttribute('aria-label') || '') : '',
            inDialog: inDialog,
            top: Math.round(rect.top),
            left: Math.round(rect.left),
            sideBar: sideBar,
        });
    };
    for (const el of scope.querySelectorAll(SEL)) push(el, false);
    // 板块级侧栏菜单面板（直播/家长通等板块的自定义 div 菜单，非 el-menu
    // 结构）：布局级 aside 容器且贴视口左缘；排除 el-menu 结构的元素
    // （li.el-menu-item 由 menuitem 规则采集，el-sub-menu__title 是分组
    // 标题不是页面入口）；容器内只认 cursor:pointer 的可点击项
    for (const bar of document.querySelectorAll(
            'aside.sideBar-content, .el-aside.sideBar-content')) {
        if (bar.closest('.el-main, main, .app-main')) continue;
        if (bar.getBoundingClientRect().left > 130) continue;
        for (const el of bar.querySelectorAll('*')) {
            if (getComputedStyle(el).cursor !== 'pointer') continue;
            // 排除 el-menu 结构子树（li 项与分组标题及其后代，
            // cursor 会从 el-sub-menu__title 继承到子 span）
            let inMenuStruct = false;
            for (let p = el.parentElement; p && p !== bar; p = p.parentElement) {
                const pc = p.classList;
                if (pc.contains('el-menu-item')
                        || pc.contains('el-sub-menu__title')) {
                    inMenuStruct = true;
                    break;
                }
            }
            if (inMenuStruct) continue;
            push(el, true);
        }
    }
    return out;
}
"""


def _snapshot(page: Page, scope_selector: str = CONTENT_SCOPE,
              root: Locator | None = None,
              errors: list[str] | None = None) -> list[dict]:
    """采集作用域内全部可见交互元素，支持页面、弹窗和抽屉。"""
    try:
        if root is not None:
            return root.evaluate(_SNAPSHOT_JS) or []
        return page.evaluate(_SNAPSHOT_JS, scope_selector) or []
    except PlaywrightError as e:
        if errors is not None:
            errors.append(f"DOM 快照失败: {e}")
        return []


def _item_key(it: dict) -> tuple:
    """快照条目去重键（不含 class：active/hover/router-link 态 class
    变化是同一元素的状态迁移，不应被 diff 判定为新元素）。"""
    return (it.get("tag"), it.get("role"), it.get("text"))


def _dedup_items(items: list[dict]) -> list[dict]:
    """按去重键合并快照条目，附带出现次数 _occ（同文本多实例折叠为一条）。"""
    merged: dict = {}
    for it in items:
        key = _item_key(it)
        if key in merged:
            merged[key]["_occ"] += 1
        else:
            it = dict(it)
            it["_occ"] = 1
            merged[key] = it
    return list(merged.values())


# 2. 定位器生成（符合项目 POM 规范：get_by_role / get_by_text 优先）

def locator_from_item(it: dict) -> dict:
    """快照条目 → 规范定位器信息。

    优先级：
      get_by_role(name=...) > radio-group 组合 > get_by_text(exact) > locator(css)
    """
    tag = it.get("tag", "")
    role = it.get("role", "")
    text = it.get("text") or ""
    name = text or it.get("aria") or it.get("title") or ""
    scope = "dialog" if it.get("inDialog") else "page"
    cls = it.get("cls", [])

    if "el-radio-button__inner" in cls or "el-radio__label" in cls:
        return {"type": "radio", "group": it.get("radioLabel") or "radio-group",
                "text": text, "scope": scope}
    if it.get("sideBar"):
        return {"type": "side_menu", "text": text, "scope": scope}
    if tag == "button" or role == "button":
        return {"type": "role", "role": "button", "name": name, "scope": scope}
    if role == "tab":
        return {"type": "role", "role": "tab", "name": name, "scope": scope}
    if role == "menuitem":
        return {"type": "role", "role": "menuitem", "name": name, "scope": scope}
    if tag == "a" or role == "link":
        return {"type": "role", "role": "link", "name": name, "scope": scope}
    if "el-dropdown-link" in cls:
        return {"type": "css_filter", "css": ".el-dropdown-link",
                "text": text, "scope": scope}
    if text:
        return {"type": "text", "text": text, "exact": len(text) <= 8, "scope": scope}
    stable = [c for c in cls[:4] if not c.startswith(_STATE_CLS_PREFIX)]
    css = tag + ("".join(f".{c}" for c in stable[:2]))
    return {"type": "css", "css": css or tag, "scope": scope, "stable": False}


def locator_to_str(info: dict) -> str:
    """定位器信息 → Playwright Python 代码字符串。

    示例输出：
      page.get_by_role("button", name="新建")
      page.get_by_label("radio-group").get_by_text("全部")
      page.get_by_role("dialog").last.get_by_role("button", name="确认")
      page.locator(".el-dropdown-link").filter(has_text="跟进")
    """
    prefix = ('page.get_by_role("dialog").last'
              if info.get("scope") == "dialog" else "page")
    q = lambda value: json.dumps(str(value), ensure_ascii=False)
    t = info.get("type")
    if t == "role":
        name = info.get("name", "")
        if name:
            return f'{prefix}.get_by_role({q(info["role"])}, name={q(name)})'
        return f'{prefix}.get_by_role({q(info["role"])})'
    if t == "radio":
        return (f'{prefix}.get_by_label({q(info.get("group", "radio-group"))})'
                f'.get_by_text({q(info["text"])})')
    if t == "side_menu":
        return (f'{prefix}.locator(".sideBar-content")'
                f'.get_by_text({q(info["text"])}, exact=True)')
    if t == "text":
        exact = ", exact=True" if info.get("exact") else ""
        return f'{prefix}.get_by_text({q(info["text"])}{exact})'
    if t == "css_filter":
        return (f'{prefix}.locator({q(info["css"])})'
                f'.filter(has_text={q(info["text"])})')
    if t == "css":
        return f'{prefix}.locator({q(info["css"])})'
    return prefix


def locator_from_info(page: Page, info: dict,
                      root: Locator | None = None) -> Locator:
    """兼容采集层调用；实际定位统一由 runtime 执行。"""
    return runtime_locator_from_info(page, info, root=root)


def locator_count(page: Page, info: dict) -> int:
    """定位器在当前 DOM 的匹配数（-1 表示无法解析）。

    count>1 说明裸定位器不唯一，生成 POM 时需加作用域
    （如 .first、dialog 作用域或行 filter）。
    """
    try:
        return locator_from_info(page, info).count()
    except (PlaywrightError, ValueError):
        return -1


def _kind_of(it: dict) -> str:
    tag, role = it.get("tag", ""), it.get("role", "")
    cls = it.get("cls", [])
    if tag == "button" or role == "button":
        return "button"
    if tag == "a" or role == "link":
        return "link"
    if "el-dropdown-link" in cls:
        return "dropdown_trigger"
    return "clickable"


def _header_tab(page: Page, tab_text: str) -> Locator:
    """header 一级 tab 定位：精确文本 + 顶部区域坐标过滤。

    板块页面（wujie 微应用）内常出现同名文本元素，get_by_text 的 first
    匹配可能落进页面主体并被 iframe 拦截（hover/click 超时），故按
    bounding_box 的 y 坐标过滤出位于顶部 header 区域的候选。
    """
    cands = page.get_by_text(tab_text, exact=True)
    try:
        n = cands.count()
    except PlaywrightError:
        n = 0
    for i in range(n):
        el = cands.nth(i)
        try:
            box = el.bounding_box()
        except PlaywrightError:
            continue
        if box and box.get("y", 999) < 80:
            return el
    return cands.first


def _menu_confidence(it: dict, url_changed: bool, tab_names: frozenset) -> str:
    """菜单候选置信度。

    侧栏型（click 一级 tab 后展开的左侧 el-menu 面板，实证形态）：
    role=menuitem / .el-menu-item 且位于左栏。
    下拉型（hover 展开的 a 链接面板）：仅在 URL 未变时采信——板块切换后
    页面主体新增大量链接，无法与下拉菜单区分。
    """
    text = it.get("text") or ""
    if not (1 <= len(text) <= 12):
        return "none"
    if text in tab_names:
        return "none"  # 一级 tab 名（状态迁移产生的 diff 噪音）
    if it.get("inDialog"):
        return "none"
    if it.get("sideBar"):
        # el-menu 结构元素（分组标题等，实证 div.el-sub-menu__title 会带
        # sideBar 标记）不是自定义菜单项
        cls = it.get("cls", [])
        if any(c.startswith(("el-menu", "el-sub-menu"))
               for c in cls):
            return "none"
        return "high"  # 侧栏菜单面板内的自定义菜单项（直播/家长通等板块）
    if len(text.split()) >= 3:
        return "low"  # innerText 拼接特征（相邻元素文本合并），降级人工核对
    cls = it.get("cls", [])
    if it.get("role") == "menuitem" or "el-menu-item" in cls:
        # el-sub-menu 分组容器也注册 role=menuitem（innerText 为整组拼接），
        # 连同分组标题一并排除——分组不是页面入口
        if any(c.startswith(("el-sub-menu", "el-submenu"))
               for c in cls):
            return "none"
        # 面板贴左缘（实证菜单项 left=0，页面主体 left>=130）
        return "high" if it.get("left", 9999) < 130 else "low"
    if url_changed:
        return "none"
    if it.get("top", 9999) > MENU_TOP_LIMIT:
        return "none"
    if it.get("tag") == "a" or any("router-link" in c for c in cls):
        return "high"
    return "low"


def _content_root(page: Page) -> Locator:
    """主内容区 Locator（排除顶部导航）；不存在时回退 body。"""
    try:
        root = page.locator(CONTENT_SCOPE).first
        if root.count() > 0:
            return root
    except PlaywrightError:
        pass
    return page.locator("body")


# 3. 视图扫描（tab 结构 / 可见按钮 / dropdown 项 / 行内按钮 / iframe）

def find_page_tabs(page: Page, errors: list[str] | None = None) -> list[dict]:
    """扫描页面内视图切换器：el-tabs / radio-group / el-menu 侧边子菜单。

    排除顶部 header 一级 tab（y<50 区域，实证 header 高 56、tab 位于
    y=-2~12）与板块左侧菜单面板（sideBar 菜单项与 left<130 区域的
    el-menu），避免把导航元素误判为页内 tab；页面 el-tabs 紧贴 header
    （y>=56）不在此列。
    """
    tabs = []
    seen = set()
    for it in _snapshot(page, CONTENT_SCOPE, errors=errors):
        if it.get("sideBar"):
            continue
        if it.get("left", 9999) < 130:
            continue
        if it.get("top", 9999) < 50:
            continue
        label = it.get("text") or it.get("aria")
        if not label:
            continue
        cls = it.get("cls", [])
        is_el_tab = it.get("role") == "tab"
        is_radio = "el-radio-button__inner" in cls or "el-radio__label" in cls
        is_menu = "el-menu-item" in cls
        if not (is_el_tab or is_radio or is_menu):
            continue
        key = (label, it.get("radioLabel") or "")
        if key in seen:
            continue
        seen.add(key)
        info = locator_from_item(it)
        tabs.append({
            "text": label,
            "kind": "el_tab" if is_el_tab else ("radio" if is_radio else "menu"),
            "locator": locator_to_str(info),
            "locator_info": info,
        })
    return tabs


def collect_view_buttons(page: Page, root: Locator | None = None,
                         errors: list[str] | None = None) -> list[dict]:
    """收集当前视图所有可见按钮、链接、图标按钮和 dropdown trigger。"""
    out = []
    for it in _dedup_items(_snapshot(page, root=root, errors=errors)):
        if it.get("sideBar"):
            continue  # 板块侧栏菜单不是页面按钮
        label = it.get("text") or it.get("aria") or it.get("title")
        if not label:
            continue
        cls = it.get("cls", [])
        if it.get("role") == "tab":
            continue  # tab 归 tabs 层
        if "el-menu-item" in cls or it.get("role") == "menuitem":
            continue  # 侧边子菜单归 tabs 层，dropdown 菜单项由展开收集
        if "el-radio-button__inner" in cls or "el-radio__label" in cls:
            continue  # radio-group 归 tabs 层
        info = locator_from_item(it)
        out.append({
            "text": label,
            "kind": _kind_of(it),
            "scope": info.get("scope", "page"),
            "occurrences": it["_occ"],
            "disabled": bool(it.get("disabled")),
            "locator": locator_to_str(info),
            "locator_info": info,
        })
    return out


def _visible_dropdown_items(page: Page) -> list[str]:
    """收集当前展开的 dropdown 菜单项文本。

    Element Plus 同一时刻只展开一个 popper。旧实现遍历全页所有可见菜单，
    会把上一次尚未收起的菜单项一并并入，导致每次 hover 都拿到同一份
    「操作」菜单；这里只取最后展开的那个菜单，并按文本去重。
    """
    items = []
    try:
        menus = page.locator(
            ".el-dropdown-menu:visible, .el-dropdown__popper:visible"
        ).all()
        if not menus:
            return []
        for li in menus[-1].locator(
            ".el-dropdown-menu__item:visible, li:visible"
        ).all():
            t = li.inner_text().strip()
            if t:
                items.append(t.replace("\n", " "))
    except PlaywrightError:
        pass
    return sorted(set(items))


def collect_dropdown_items(page: Page, root: Locator | None = None,
                           errors: list[str] | None = None) -> list[dict]:
    """hover 展开 dropdown，并保留可受控回放的触发器位置。"""
    out = []
    root = root or _content_root(page)
    try:
        dropdowns = root.locator(".el-dropdown:visible").all()
    except PlaywrightError as e:
        if errors is not None:
            errors.append(f"dropdown 列表读取失败: {e}")
        return []
    if len(dropdowns) > MAX_DROPDOWNS and errors is not None:
        errors.append(f"dropdown 数量 {len(dropdowns)} 超过上限 {MAX_DROPDOWNS}，结果不完整")
    seen: set[tuple] = set()
    for trigger_index, dd in enumerate(dropdowns[:MAX_DROPDOWNS]):
        try:
            trigger = (dd.inner_text() or "").strip().replace("\n", " ")[:20]
            dd.hover()
            time.sleep(SETTLE_WAIT)
            items = _visible_dropdown_items(page)
            page.mouse.move(0, 0)
            time.sleep(0.2)
            key = (trigger, tuple(items))
            if key in seen:
                continue
            seen.add(key)
            if trigger or items:
                out.append({"trigger": trigger or "(图标下拉)", "items": items,
                            "trigger_index": trigger_index})
        except PlaywrightError as e:
            if errors is not None:
                errors.append(f"dropdown[{trigger_index}] 展开失败: {e}")
    return out


def collect_row_buttons(page: Page, root: Locator | None = None,
                        max_rows: int = 10,
                        errors: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """直接扫描行作用域并补充 hover 动作，保留行身份用于准确回放。"""
    scope = root or page
    try:
        rows = scope.locator(".el-table__row:visible")
        total_rows = rows.count()
        row_count = min(total_rows, max_rows)
        if total_rows > max_rows and errors is not None:
            errors.append(f"表格行数量 {total_rows} 超过扫描上限 {max_rows}，结果不完整")
        if row_count == 0:
            return [], []
    except PlaywrightError as e:
        if errors is not None:
            errors.append(f"表格行读取失败: {e}")
        return [], []

    row_buttons: list[dict] = []
    row_dropdowns: list[dict] = []
    seen_buttons: set[tuple] = set()
    seen_dropdowns: set[tuple] = set()
    for row_index in range(row_count):
        row = rows.nth(row_index)
        try:
            row_data = row.evaluate(r"""el => {
                const table = el.closest('.el-table');
                return {
                    nativeKey: el.getAttribute('data-row-key') || '',
                    headers: table ? Array.from(table.querySelectorAll('.el-table__header th'))
                        .map(th => (th.innerText || '').trim()) : [],
                    cells: Array.from(el.querySelectorAll('td'))
                        .map(td => (td.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 500)),
                };
            }""")
            safe_cells = controls.sanitize_cells(row_data["headers"], row_data["cells"])
            row_key = controls.row_key(safe_cells, row_data["nativeKey"])
            row_text = " | ".join(safe_cells)[:500]
            row.hover()
            time.sleep(SETTLE_WAIT)
            row_items = _snapshot(page, root=row, errors=errors)
        except PlaywrightError as e:
            if errors is not None:
                errors.append(f"表格行[{row_index}] 扫描失败: {e}")
            continue

        for it in _dedup_items(row_items):
            label = it.get("text") or it.get("aria") or it.get("title")
            if not label or it.get("role") == "tab":
                continue
            info = locator_from_item(it)
            kind = "row_" + _kind_of(it)
            key = (kind, label, locator_to_str(info))
            if key in seen_buttons:
                continue
            seen_buttons.add(key)
            row_buttons.append({
                "text": label,
                "kind": kind,
                "occurrences": it["_occ"],
                "disabled": bool(it.get("disabled")),
                "row_index": row_index,
                "row_key": row_key,
                "row_text": row_text,
                "locator": locator_to_str(info),
                "locator_info": info,
                "note": "行内按钮，回放时优先按 row_key 限定行作用域",
            })

        try:
            dds = row.locator(".el-dropdown:visible").all()
            for trigger_index, dd in enumerate(dds):
                trigger = (dd.inner_text() or "").strip().replace("\n", " ")[:20]
                dd.hover()
                time.sleep(SETTLE_WAIT)
                items = _visible_dropdown_items(page)
                page.mouse.move(0, 0)
                key = (trigger, tuple(items))
                if (trigger or items) and key not in seen_dropdowns:
                    seen_dropdowns.add(key)
                    row_dropdowns.append({
                        "trigger": trigger,
                        "trigger_index": trigger_index,
                        "items": items,
                        "row_index": row_index,
                        "row_key": row_key,
                        "row_text": row_text,
                    })
        except PlaywrightError as e:
            if errors is not None:
                errors.append(f"表格行[{row_index}] 下拉扫描失败: {e}")
    return row_buttons, row_dropdowns


def scan_frames(page: Page, errors: list[str] | None = None) -> list[dict]:
    """扫描 iframe 内嵌应用的可见按钮（如精品课程、课文习题等）。"""
    out = []
    for frame in page.frames:
        if frame is page.main_frame:
            continue
        try:
            items = frame.evaluate(_SNAPSHOT_JS, "body") or []
        except PlaywrightError as e:
            if errors is not None:
                errors.append(f"iframe 采集失败 {frame.url}: {e}")
            continue
        buttons = []
        for it in _dedup_items(items):
            label = it.get("text") or it.get("aria") or it.get("title")
            if not label or it.get("role") == "tab":
                continue
            info = locator_from_item(it)
            buttons.append({
                "text": label,
                "kind": _kind_of(it),
                "locator": locator_to_str(info),
                "locator_info": info,
            })
        if buttons:
            out.append({
                "frame_url": frame.url,
                "buttons": buttons,
                "note": "iframe 内应用，POM 需 page.frame_locator() 包裹",
            })
    return out


def _annotate_counts(page: Page, entries: list[dict]):
    """为按钮条目标注定位器全页匹配数；>1 提示生成 POM 需加作用域限定。"""
    for e in entries:
        info = e.get("locator_info")
        if not info or info.get("scope") == "dialog":
            e["locator_count"] = None  # 弹窗未打开时无法评估
            continue
        e["locator_count"] = locator_count(page, info)
        if e["locator_count"] > 1:
            e["ambiguous"] = True


def scan_current_view(page: Page, root: Locator | None = None,
                      max_table_rows: int = 10) -> dict:
    """完整扫描当前视图；任何局部采集失败都进入 collection_errors。"""
    collection_errors: list[str] = []
    buttons = collect_view_buttons(page, root=root, errors=collection_errors)
    dropdowns = collect_dropdown_items(page, root=root, errors=collection_errors)
    row_buttons, row_dropdowns = collect_row_buttons(
        page, root=root, max_rows=max_table_rows, errors=collection_errors)
    table_dropdowns = list(row_dropdowns)
    if dropdowns:
        seen = {(str(g.get("trigger") or ""), tuple(g.get("items") or []))
                for g in dropdowns}
        row_dropdowns = [
            g for g in row_dropdowns
            if (str(g.get("trigger") or ""), tuple(g.get("items") or []))
            not in seen
        ]
    _annotate_counts(page, buttons)
    return {
        "buttons": buttons,
        "dropdowns": dropdowns,
        "row_buttons": row_buttons,
        "row_dropdowns": row_dropdowns,
        "controls": controls.collect_controls(
            page, root=root, errors=collection_errors),
        "table": controls.collect_table_region(
            page, root, row_buttons, table_dropdowns,
            max_rows=max_table_rows, errors=collection_errors),
        "collection_errors": collection_errors,
    }


# 动作探索统一由 flows.explore_view + runtime.ScanRuntime 执行。


def _count_view_buttons(view: dict) -> int:
    n = len(view.get("buttons", [])) + len(view.get("row_buttons", []))
    n += sum(len(d.get("items", [])) for d in view.get("dropdowns", []))
    n += sum(len(d.get("items", [])) for d in view.get("row_dropdowns", []))
    return n


def _action_stats(actions: list[dict]) -> tuple[int, int]:
    """返回动作尝试数及动作新视图发现的按钮数。"""
    attempts = 0
    buttons = 0
    for action in actions:
        if action.get("outcome") in {"truncated", "recovery_failed"}:
            continue
        attempts += 1
        buttons += _count_view_buttons(action.get("view", {}))
        child_attempts, child_buttons = _action_stats(action.get("actions", []))
        attempts += child_attempts
        buttons += child_buttons
    return attempts, buttons


# 4. 页面级辅助（加载等待 / 引导遮罩清理）

def wait_page_ready(page: Page):
    """等待页面加载：load 事件 + loading 遮罩消失。"""
    try:
        page.wait_for_load_state("load", timeout=8000)
    except PlaywrightError:
        pass
    try:
        mask = page.locator(".el-loading-mask").first
        mask.wait_for(state="visible", timeout=400)
        mask.wait_for(state="hidden", timeout=8000)
    except PlaywrightError:
        pass
    time.sleep(0.3)  # Vue 渲染缓冲（工具脚本固定缓冲，非测试用例）


def wait_content_ready(page: Page):
    """页面导航后等待主内容区出现可交互元素，只在每页入口调用一次。"""
    try:
        content = page.locator(CONTENT_SCOPE).first
        if content.count() > 0:
            content.locator("button, .el-table__row, a, [role='button']").first.wait_for(
                state="visible", timeout=3000)
    except PlaywrightError:
        pass


def dismiss_guide_overlays(page: Page):
    """尽力关闭新手引导/遮罩层（自定义引导组件不在 el-dialog 体系内，
    全屏遮罩会拦截 header tab 点击，如营销板块「一键生成招生方案」引导）。
    """
    # 文本按钮优先（跳过指引 / 跳过 / 我知道了）
    for text in ("跳过指引", "跳过", "我知道了"):
        try:
            btn = page.get_by_text(text, exact=True).first
            if btn.is_visible():
                btn.click(force=True, timeout=1500)
                time.sleep(0.3)
        except PlaywrightError:
            continue
    # 引导组件的关闭图标
    for sel in (
        ".v-tour [aria-label='Close'], .v-tour .close, .driver-close-btn",
        "[class*='tour'] [class*='close'], [class*='guide'] [class*='close'], "
        "[class*='guide'] [class*='skip']",
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                loc.click(force=True, timeout=1500)
                time.sleep(0.3)
        except PlaywrightError:
            continue


# 5. 扫描器主流程

class Explorer:
    """菜单 → 页面 → Tab → 业务动作的分层扫描器。

    页面结构按线性流程扫描；业务按钮在有限深度内点击并进入弹窗、
    抽屉或子路由，动作类型去重，每次尝试后恢复原视图。
    """

    def __init__(self, page: Page, header: Header, base_page, entry_url: str,
                 tabs_only: bool = False, only_sections: set[str] | None = None):
        self.page = page
        self.header = header
        self.base = base_page  # BasePage 实例，弹窗统一走 dismiss_dialog_if_present
        self.entry_url = entry_url
        self.policy = ActionPolicy.load(entry_url)
        self.tabs_only = tabs_only  # 只扫 tab 结构，不收集按钮/下拉/行内/iframe
        self.only = only_sections  # 限定扫描的一级板块名（None = 全部）
        self.menu_entries: list[dict] = []
        self.pages: list[dict] = []
        self.pending_targets: dict[tuple[str, str | None], set[str]] = {}
        self.possible_menus: list[dict] = []
        self.errors: list[dict] = []

    def run(self, menus_only: bool = False) -> dict:
        # 断点续扫：先读旧结果（必须先于任何 flush，否则空结果覆盖旧数据）
        done_keys = self._load_finished_pages()
        self.pending_targets = inventory.load_pending_targets()
        if done_keys:
            print(f"\n[续扫] 已有 {len(done_keys)} 个页面结果，跳过重扫")
        if self.pending_targets:
            print(f"[续扫] {len(self.pending_targets)} 个页面将优先处理上轮未完成动作")

        print("\n[Phase 1] 菜单发现")
        entries = self.discover_menus()
        if not entries:
            raise RuntimeError("未发现任何页面入口，不能判定扫描成功")
        self.menu_entries = entries
        self.flush()
        if menus_only:
            print(f"[模式] 仅菜单扫描：共 {len(entries)} 个页面入口，跳过页面深扫")
            return self._summary()

        print(f"[Phase 1] 共 {len(entries)} 个页面入口")

        print("[Phase 2] 逐页面扫描（tab 结构 + 按钮收集）")
        for i, entry in enumerate(entries, 1):
            if (entry["top_tab"], entry["menu"]) in done_keys:
                continue
            label = f"{entry['top_tab']} / {entry['menu'] or '(一级直达)'}"
            print(f"[{i}/{len(entries)}] {label}")
            try:
                self.pages.append(self.scan_page(entry))
            except (PlaywrightError, ValueError, RuntimeError) as e:
                self.errors.append({"entry": entry, "error": str(e)[:200]})
                print(f"    [!] 扫描失败: {str(e)[:120]}")
            self.flush()
        return self._summary()

    def _load_finished_pages(self) -> set[tuple[str, str | None]]:
        """断点续扫只跳过 state/manifest.yaml 中的新版完整页面。"""
        return inventory.load_finished_pages()

    def discover_menus(self) -> list[dict]:
        """逐个点击一级 tab 收集二级菜单；无任何菜单的 tab 视作直达页面。

        实证交互形态（2026-10-22 诊断截图）：
        - 侧栏型：click 一级 tab 后左侧展开 el-menu 面板，同时导航进板块
          默认页（URL 变化是板块切换副作用，不代表无菜单）
        - 下拉型：hover 展开的 a 链接面板（如品牌），click 前后 URL 不变
        """
        entries: list[dict] = []
        for tab_text, tab_key in self.header.tab_items:
            if self.only and tab_text not in self.only:
                continue  # 限定板块模式：未指定板块不点击不发现
            tab_loc = _header_tab(self.page, tab_text)
            self.base.dismiss_dialog_if_present()
            dismiss_guide_overlays(self.page)
            before_keys = {_item_key(it) for it in _snapshot(self.page, "body")}

            # 侧栏型菜单（click 展开，只认左栏 menuitem，页面主体链接不算）
            menus = self._click_tab_and_diff(tab_loc, before_keys, tab_text)

            if not menus:
                # 下拉型菜单（hover 展开）：复位鼠标后重新取 before，diff 干净
                try:
                    self.page.mouse.move(0, 0)
                    time.sleep(0.3)
                    hover_before = {_item_key(it)
                                    for it in _snapshot(self.page, "body")}
                    tab_loc.hover(timeout=3000)
                    time.sleep(SETTLE_WAIT)
                    menus = self._diff_menus(hover_before, tab_text,
                                             url_changed=False)
                except PlaywrightError:
                    pass

            if menus:
                for m in menus:
                    entries.append({"top_tab": tab_text, "menu": m})
                print(f"  [菜单] {tab_text} -> {'、'.join(menus)}")
            else:
                entries.append({"top_tab": tab_text, "menu": None})
                print(f"  [菜单] {tab_text} -> (一级直达)")
                self._shot_evidence(tab_key, tab_text)
        return entries

    def _shot_evidence(self, tab_key: str, tab_text: str):
        """一级直达板块只记录提示，不再创建独立证据目录。"""
        print(f"    [证据] {tab_text}({tab_key}) 为一级直达板块，无二级菜单")

    def _click_tab_and_diff(self, tab_loc: Locator, before_keys: set,
                            tab_text: str) -> list[str]:
        """点击一级 tab 并轮询收集侧栏菜单。

        before 基线在点击前采集且不重采——菜单渲染慢的板块靠轮询覆盖，
        重采会把延迟渲染出的菜单吞进基线导致误判直达。
        点击被遮挡超时（hit-target 检查失败）时：清理弹层后常规重点击，
        仍失败则 JS 点击兜底（DOM click 不受遮挡影响）。
        """
        try:
            tab_loc.click(timeout=5000)
        except PlaywrightError:
            dismiss_guide_overlays(self.page)
            self.base.dismiss_dialog_if_present()
            try:
                tab_loc.click(timeout=3000)
            except PlaywrightError:
                try:
                    tab_loc.evaluate("el => el.click()")
                except PlaywrightError as e:
                    raise RuntimeError(f"一级板块 {tab_text} 点击失败: {e}") from e
        menus: list[str] = []
        poll_deadline = time.time() + 8.0
        while time.time() < poll_deadline:
            menus = self._diff_menus(before_keys, tab_text, url_changed=True)
            if menus:
                break
            time.sleep(1.0)
        return menus

    def _diff_menus(self, before_keys: set, tab_text: str,
                    url_changed: bool = False) -> list[str]:
        """diff 快照提取菜单文本；低置信候选记入 possible_menus 供人工核对。

        只认强特征（menuitem / el-menu-item）与未导航时的下拉 a 链接，
        页面主体的按钮/页签（left 也可能 <400）不采信。
        """
        menus: list[str] = []
        low_hits: list[str] = []
        for it in _snapshot(self.page, "body"):
            if _item_key(it) in before_keys:
                continue
            text = it.get("text") or ""
            if (not (1 <= len(text) <= 12) or text in self.header.tab_names
                    or len(text.split()) >= 3):
                continue
            conf = _menu_confidence(it, url_changed, self.header.tab_names)
            if conf == "high" and text not in menus:
                menus.append(text)
            elif conf == "low" and text not in low_hits:
                low_hits.append(text)
        for text in low_hits:
            self.possible_menus.append({"top_tab": tab_text, "text": text})
        return menus

    def _ensure_logged_in(self):
        """检测 session 是否过期（页面跳转到登录页），过期则自动重登。

        扫描过程中 session 可能因时间过长而失效，导致后续所有导航失败。
        在每个页面导航前和子路由恢复后调用，确保扫描不中断。
        """
        if "/login" not in self.page.url:
            return
        print("    [!] 检测到 session 过期，自动重新登录...")
        try:
            self.page.goto(Config.BASE_URL)
            wait_page_ready(self.page)
            login_page = LoginPage(self.page)
            login_page.login()
            print("    [!] 重新登录完成")
        except Exception as e:
            print(f"    [!] 重新登录失败: {e}")
            raise

    def _runtime(self, base_url: str, tab: dict | None = None) -> ScanRuntime:
        """定义隔离会话如何重建源页面和源 Tab。"""
        def prepare(page: Page) -> None:
            page.goto(base_url)
            wait_page_ready(page)
            wait_content_ready(page)
            dismiss_guide_overlays(page)
            if tab is not None:
                try:
                    target = ScanRuntime.unique_visible(
                        locator_from_info(page, tab["locator_info"]))
                except RuntimeError:
                    target = ScanRuntime.unique_visible(
                        page.get_by_text(tab["text"], exact=True))
                target.click(timeout=self.policy.action_timeout_ms)
                wait_page_ready(page)
        return ScanRuntime(self.page, self.base, wait_page_ready,
                           prepare=prepare, dismiss_guides=dismiss_guide_overlays)

    def _scan_view(self, page: Page, root: Locator | None = None) -> dict:
        return scan_current_view(page, root=root, max_table_rows=self.policy.table_rows)

    def _explore_view_actions(self, view: dict, source_view: str,
                              base_url: str, tab: dict | None = None) -> list[dict]:
        deadline = getattr(self, "_action_deadline", None)
        if deadline is not None and time.time() > deadline:
            return [{"target_id": None, "source_view": source_view, "action": {},
                     "depth": 0, "outcome": "time_budget_exhausted", "restored": True}]
        return scan_flows.explore_view(
            self._runtime(base_url, tab), view, self.policy, self._scan_view,
            source_view=source_view, deadline=deadline,
            resume=getattr(self, "_resume_targets", set()),
        )

    def scan_page(self, entry: dict) -> dict:
        """扫描默认视图、Tab、受控动作视图和显式业务场景。"""
        self._action_deadline = time.time() + self.policy.page_seconds
        self._ensure_logged_in()
        top_tab, menu_text = entry["top_tab"], entry["menu"]
        self._resume_targets = self.pending_targets.get((top_tab, menu_text), set())
        tab_loc = _header_tab(self.page, top_tab)
        self.base.dismiss_dialog_if_present()
        dismiss_guide_overlays(self.page)

        if menu_text:
            menu_loc = self.page.get_by_text(menu_text, exact=True)
            self.header.navigate_to_menu(tab_loc, menu_loc)
        else:
            self.header.navigate_to_tab(tab_loc)
        wait_page_ready(self.page)
        wait_content_ready(self.page)
        dismiss_guide_overlays(self.page)

        base_url = self.page.url
        collection_errors: list[str] = []
        tab_discovery_errors: list[str] = []
        result = {
            "top_tab": top_tab,
            "menu": menu_text,
            "url": base_url,
            "title": "",
            "tabs": [],
            "tabs_only": self.tabs_only,
            "collection_errors": collection_errors,
            "tab_discovery_errors": tab_discovery_errors,
            "default_view": {} if self.tabs_only else self._scan_view(self.page),
            "frames": [] if self.tabs_only else scan_frames(
                self.page, errors=collection_errors),
        }
        try:
            result["title"] = self.page.title()
        except PlaywrightError:
            pass
        if not self.tabs_only:
            result["default_actions"] = self._explore_view_actions(
                result["default_view"], "default", base_url)

        for tab in find_page_tabs(self.page, errors=tab_discovery_errors):
            tab_result = dict(tab)
            try:
                try:
                    loc = ScanRuntime.unique_visible(
                        locator_from_info(self.page, tab["locator_info"]))
                except RuntimeError:
                    loc = ScanRuntime.unique_visible(
                        self.page.get_by_text(tab["text"], exact=True))
                loc.click(timeout=self.policy.action_timeout_ms)
            except (PlaywrightError, ValueError, RuntimeError) as e:
                tab_result["error"] = f"tab 点击失败: {str(e)[:120]}"
                result["tabs"].append(tab_result)
                continue

            wait_page_ready(self.page)
            parent_texts = {t["text"] for t in result["tabs"]} | {tab["text"]}
            sub_tabs = [t for t in find_page_tabs(self.page, errors=tab_discovery_errors)
                        if t["text"] not in parent_texts]
            if sub_tabs:
                tab_result["sub_tabs"] = sub_tabs

            if self.tabs_only:
                if self.page.url != base_url:
                    tab_result["url"] = self.page.url
                    self._return_to(base_url)
                result["tabs"].append(tab_result)
                continue

            if self.page.url != base_url:
                tab_result["url"] = self.page.url
            tab_result["view"] = self._scan_view(self.page)
            if self.page.url != base_url:
                tab_result["frames"] = scan_frames(self.page, errors=collection_errors)
            tab_result["actions"] = self._explore_view_actions(
                tab_result["view"], f"tab:{tab['text']}", base_url, tab=tab)
            if self.page.url != base_url:
                self._return_to(base_url)
            result["tabs"].append(tab_result)
            print(f"    tab: {tab['text']} ({tab['kind']}) "
                  f"按钮 {len(tab_result['view'].get('buttons', []))}")

        if not self.tabs_only:
            path, _ = inventory.menu_path(
                top_tab, menu_text, inventory.load_config())
            page_flows = scan_flows.load_flows(path)
            if page_flows:
                result["flow_results"] = scan_flows.run_page_flows(
                    self._runtime(base_url), page_flows,
                    scan_flows.flow_targets(result), self.policy,
                    entry_views={"default": None, **{
                        f"tab:{tab['text']}": tab for tab in result["tabs"]
                        if isinstance(tab.get("locator_info"), dict)
                    }})
        result["coverage"] = scan_flows.page_coverage(result)
        result["scan_status"] = {
            "complete": "ok", "partial": "partial", "failed": "failed",
        }[result["coverage"]["status"]]
        return result

    def _return_to(self, base_url: str):
        """子路由扫描后恢复父页面：go_back 优先，goto 兜底。"""
        if self.page.url == base_url:
            return
        try:
            self.page.go_back()
            wait_page_ready(self.page)
        except PlaywrightError:
            pass
        if self.page.url != base_url:
            try:
                self.page.goto(base_url)
                wait_page_ready(self.page)
                dismiss_guide_overlays(self.page)
            except PlaywrightError:
                pass
        self._ensure_logged_in()

    def flush(self):
        """每页扫完调用：按菜单增量写 inventory.yaml，状态写 manifest.yaml。"""
        for page in self.pages:
            if page.get("_written"):
                continue
            path, data = inventory.record_page(page)
            page["_written"] = True
            print(f"    [结果] {path}/inventory.yaml "
                  f"按钮 {data['summary']['button_count']} 状态 {data['scan_status']}")
        inventory.save_manifest_state(
            menus=self._menu_tree(),
            errors=self.errors,
            possible_menus=self.possible_menus,
            summary=self._summary(),
        )

    def _menu_tree(self) -> list[dict]:
        """扁平菜单清单 → 按一级 tab 分组的树（menu=None 表示一级直达）。"""
        grouped: dict = {}
        for e in self.menu_entries:
            grouped.setdefault(e["top_tab"], []).append(e["menu"])
        return [{"top_tab": k, "items": v} for k, v in grouped.items()]

    def _summary(self) -> dict:
        total_tabs = sum(len(p.get("tabs", [])) for p in self.pages)
        total_buttons = 0
        total_actions = 0
        for p in self.pages:
            total_buttons += _count_view_buttons(p.get("default_view", {}))
            attempts, buttons = _action_stats(p.get("default_actions", []))
            total_actions += attempts
            total_buttons += buttons
            for t in p.get("tabs", []):
                total_buttons += _count_view_buttons(t.get("view", {}))
                attempts, buttons = _action_stats(t.get("actions", []))
                total_actions += attempts
                total_buttons += buttons
        return {
            "pages_scanned": len(self.pages),
            "pages_ok": sum(p.get("scan_status") == "ok" for p in self.pages),
            "pages_partial": sum(p.get("scan_status") == "partial" for p in self.pages),
            "pages_failed": sum(p.get("scan_status") == "failed" for p in self.pages),
            "tabs_found": total_tabs,
            "buttons_collected": total_buttons,
            "actions_attempted": total_actions,
            "possible_menus": len(self.possible_menus),
            "errors": len(self.errors),
        }


# 6. 入口

def run_explorer(entry_url: str | None = None, menus_only: bool = False,
                 tabs_only: bool = False, only_sections: set[str] | None = None) -> int:
    """运行扫描并返回可供 CI/守护进程使用的退出码。"""
    entry_url = entry_url or Config.BASE_URL
    if not entry_url:
        print("[错误] 未指定 URL，且 Config.BASE_URL 为空")
        return 2
    try:
        ActionPolicy.load(entry_url)
        scan_flows.validate_all_flows()
    except (OSError, ValueError) as e:
        print(f"[配置错误] {e}")
        return 2

    print("=" * 60)
    print("  UI 页面受控扫描器")
    print(f"  入口 URL : {entry_url}")
    print("  输出目录 : ai_scan/<platform>/<section>/<module>/inventory.yaml")
    if menus_only:
        print("  运行模式 : 仅菜单扫描")
    elif tabs_only:
        print("  运行模式 : 仅 tab 结构扫描")
    if only_sections:
        print(f"  限定板块 : {'、'.join(sorted(only_sections))}")
    print("=" * 60)

    browser = None
    explorer = None
    exit_code = 0
    with sync_playwright() as p:
        try:
            headless = os.getenv("AI_SCAN_HEADLESS", "").strip().lower() in {
                "1", "true", "yes"}
            browser = p.chromium.launch(headless=headless)
            context = browser.new_context(viewport={"width": 1600, "height": 900})
            page = context.new_page()
            login_url = Config.BASE_URL or entry_url
            page.goto(login_url)
            wait_page_ready(page)
            login_page = LoginPage(page)
            login_page.login()
            print("[登录] 自动登录完成")
            if entry_url != login_url:
                page.goto(entry_url)

            explorer = Explorer(page, Header(page), login_page, entry_url,
                                tabs_only=tabs_only, only_sections=only_sections)
            explorer.run(menus_only=menus_only)
            if explorer.errors or any(
                    page.get("scan_status") != "ok" for page in explorer.pages):
                exit_code = 1
        except KeyboardInterrupt:
            print("\n[!] 用户手动中断，已保存当前进度")
            exit_code = 130
        except Exception as e:
            print(f"\n[!] 运行异常: {e}")
            exit_code = 1
        finally:
            if explorer is not None:
                try:
                    explorer.flush()
                    print("\n" + "=" * 60)
                    print("  扫描结束" if exit_code else "  扫描成功")
                    for key, value in explorer._summary().items():
                        print(f"  {key} : {value}")
                    print(f"  结果目录 : {inventory.AI_SCAN}")
                    print("=" * 60)
                except Exception as e:
                    print(f"[!] 结果写盘失败: {e}")
                    exit_code = 1
            if browser is not None:
                browser.close()
    return exit_code


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 页面受控扫描器")
    parser.add_argument("entry_url", nargs="?", help="入口 URL，默认 Config.BASE_URL")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--menus", action="store_true", help="只扫描菜单")
    mode.add_argument("--tabs", action="store_true", help="只扫描 Tab 结构")
    parser.add_argument("--only", help="限定一级板块，逗号分隔")
    args = parser.parse_args()
    sections = ({item.strip() for item in args.only.split(",") if item.strip()}
                if args.only else None)
    return run_explorer(args.entry_url, menus_only=args.menus,
                        tabs_only=args.tabs, only_sections=sections)


if __name__ == "__main__":
    raise SystemExit(main())
