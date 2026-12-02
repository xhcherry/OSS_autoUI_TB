import ast
import logging
from pathlib import Path
from typing import Any

import yaml

from config.priority_rules import forced_priority

from ..config import PROJECT_ROOT

logger = logging.getLogger(__name__)

# 用例来源类型常量
SOURCE_HANDWRITTEN = 1  # 手写 Pytest 用例

# 同步 + 异步测试函数节点（async def test_xxx 同样需要被识别）
_FUNC_NODES = (ast.FunctionDef, ast.AsyncFunctionDef)

# 扫描结果缓存：signature 为 (路径, mtime, size) 元组集合，cases 为上次结果
_cache: dict[str, Any] = {"signature": None, "cases": []}

# 一级菜单映射：key = tests/ 顶级目录名，value = 一级菜单名称。
# dict 的先后顺序即一级菜单展示顺序。
_TOP_MENU_MAP: dict[str, str] = {
    "po": "Web UI (PO)",
    "midscene": "Midscene AI",
    "api": "接口测试",
}

# 菜单挂载映射：key = 待挂载节点 id，value = 目标目录 id。
# 仅调整平台用例树的展示归组，不移动 tests/ 实际目录。
_ATTACH_MAP: dict[str, str] = {}

# ── 目录 → 中文名称映射 ──
# key = tests/ 下的相对目录路径，value = 中文名称（按业务模块自行扩展）
_DIR_CN_MAP: dict[str, str] = {
    **_TOP_MENU_MAP,
    "po/primary": "主平台",
    "po/admin": "管理后台",
    "po/sub": "子系统",
    "po/e2e": "端到端测试",
    "midscene/web": "Web巡检",
    "midscene/app": "APP客户端",
    "midscene/web_app": "WEB-APP串联测试",
    "test_main.py": "冒烟测试",
}

# 菜单登记顺序索引：tests/ 目录节点排序依据
_DIR_ORDER: dict[str, int] = {k: i for i, k in enumerate(_DIR_CN_MAP)}

# ── 文件级中文名称映射（兜底） ──
# key = tests/ 下的相对文件路径，value = 中文名称。
_FILE_CN_MAP: dict[str, str] = {
    "tests/test_main.py": "冒烟测试",
}

def _load_group_marks() -> tuple[dict[str, str], dict[str, str]]:
    """读主项目 config/business_groups.yaml，返回（目录前缀 → 组短名 / 组全名）两个映射。

    短名（如 "A"）用于树目录节点标注，全名（如 "A组"）用于用例详情业务组字段。
    直接读文件而非 import 主项目模块，保持 qa_platform 与主项目零代码耦合，
    数据源双方共用同一 YAML；读取失败时返回空映射（树不带组标注、用例详情
    业务组为空，不影响扫描）。
    """
    yaml_path = PROJECT_ROOT / "config" / "business_groups.yaml"
    try:
        raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    except OSError:
        logger.warning("业务组配置读取失败: %s", yaml_path)
        return {}, {}
    marks: dict[str, str] = {}
    labels: dict[str, str] = {}
    for group, cfg in (raw.get("groups") or {}).items():
        label = str((cfg or {}).get("label", group))
        short = label.removesuffix("组")
        for prefix in (cfg or {}).get("prefixes") or []:
            key = str(prefix).strip().rstrip("/")
            marks[key] = short
            labels[key] = label
    return marks, labels


# 组标注映射：目录前缀（tests/ 相对项目根）→ 组短名，模块加载时读取一次
_GROUP_MARKS, _GROUP_LABELS = _load_group_marks()


def scan_tests_directory(force_refresh: bool = False) -> list[dict[str, Any]]:
    """扫描 tests/ 目录下的测试文件并解析用例 NodeID 与 Docstring。

    基于 (相对路径, mtime, size) 签名缓存结果：文件未变动时直接复用上次扫描结果，
    避免前端每 30s 静默刷新触发的全量 AST 重扫。force_refresh=True 可强制重扫。
    """
    tests_dir = PROJECT_ROOT / "tests"
    if not tests_dir.exists():
        return []

    signature = _dir_signature(tests_dir)
    if not force_refresh and signature == _cache["signature"]:
        return list(_cache["cases"])

    cases = _parse_tests(tests_dir)

    _cache["signature"] = signature
    _cache["cases"] = list(cases)
    return cases


def _dir_signature(tests_dir: Path) -> tuple[tuple[str, int, int], ...]:
    """生成 tests/ 测试文件与优先级规则文件的变更签名（路径 + mtime + 大小）。"""
    rule_file = PROJECT_ROOT / "config" / "priority_rules.py"
    entries = [
        (
            str(p.relative_to(PROJECT_ROOT)).replace("\\", "/"),
            p.stat().st_mtime_ns,
            p.stat().st_size,
        )
        for p in tests_dir.rglob("test_*.py")
    ]
    if rule_file.exists():
        entries.append(("config/priority_rules.py", rule_file.stat().st_mtime_ns, rule_file.stat().st_size))
    return tuple(sorted(entries))


def _parse_tests(tests_dir: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []

    for py_file in tests_dir.rglob("test_*.py"):
        rel_path = str(py_file.relative_to(PROJECT_ROOT)).replace("\\", "/")

        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            module_markers = _extract_module_markers(tree)
            file_title = _extract_module_title(tree)

            for node in tree.body:
                if isinstance(node, _FUNC_NODES) and node.name.startswith("test_"):
                    _add_case(cases, node, rel_path, node.name,
                              module_markers=module_markers, file_title=file_title)
                elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                    for item in node.body:
                        if isinstance(item, _FUNC_NODES) and item.name.startswith("test_"):
                            func_name = f"{node.name}::{item.name}"
                            nodeid = f"{rel_path}::{func_name}"
                            _add_case(cases, item, rel_path, func_name,
                                      nodeid, module_markers=module_markers,
                                      file_title=file_title)
        except Exception:
            logger.warning("解析文件失败: %s", rel_path, exc_info=True)

    return cases


def _extract_marker_name(node: ast.AST) -> str | None:
    """从单个 AST 节点提取 marker 名（支持 @pytest.mark.p1 与 @pytest.mark.p1()）。"""
    target = node.func if isinstance(node, ast.Call) else node
    if (
            isinstance(target, ast.Attribute)
            and isinstance(target.value, ast.Attribute)
            and target.value.attr == "mark"
    ):
        return target.attr
    return None


def _extract_markers(func_node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    """从 AST 装饰器中提取 pytest marker 名（如 @pytest.mark.p1 → p1）。"""
    marks: list[str] = []
    for dec in func_node.decorator_list:
        mark = _extract_marker_name(dec)
        if mark:
            marks.append(mark)
    return ",".join(marks)


def _extract_module_markers(tree: ast.Module) -> str:
    """从模块级 pytestmark 提取 pytest marker 名（如 pytestmark = [pytest.mark.p1] → p1）。"""
    marks: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if not (len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id == "pytestmark"):
                continue
            items = node.value.elts if isinstance(node.value, ast.List) else [node.value]
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.target.id == "pytestmark"):
            if node.value is None:
                continue
            items = node.value.elts if isinstance(node.value, ast.List) else [node.value]
        else:
            continue
        for item in items:
            mark = _extract_marker_name(item)
            if mark and mark not in marks:
                marks.append(mark)
    return ",".join(marks)


def _extract_module_title(tree: ast.Module) -> str:
    """从模块 docstring 首行提取文件级中文标题。

    约定格式为「板块 - 模块 - 功能描述」，目录层级已表达板块/模块前缀，
    故取 '-' 分隔的最后一段作为文件标题，避免与目录名重复冗余。
    无 '-' 分隔时返回首行；无 docstring 时返回空串（由 _FILE_CN_MAP / 文件名兜底）。
    """
    doc = ast.get_docstring(tree)
    if not doc:
        return ""
    first = doc.split("\n")[0].strip()
    if not first:
        return ""
    return first.rsplit("-", 1)[-1].strip() or first


# 平台仅展示优先级标记；模块标记（resource/sales/academic/dim 等）属于运行时
# 账号池选择配置，不作为用例信息展示，避免在详情页出现 pytestmark 字段信息
_PRIORITY_MARKERS = {"p0", "p1", "p2", "p3"}


def _merge_markers(*marker_sources: str) -> str:
    """合并多来源 markers 并去重（如函数级 + 模块级）。"""
    merged: list[str] = []
    for source in marker_sources:
        for m in source.split(","):
            if m and m not in merged:
                merged.append(m)
    return ",".join(merged)


def _filter_priority_markers(markers: str) -> str:
    """只保留优先级 marker（p0/p1/p2/p3），过滤模块标记等非优先级信息。"""
    return ",".join(m for m in markers.split(",") if m in _PRIORITY_MARKERS)


def _online_status(markers: str) -> str:
    """判定线上执行状态：no_online 一票否决，其余用例必须显式带 online。

    与 tests/conftest.py 收集期归一化口径一致：函数级 no_online 可覆盖模块级 pytestmark 里的 online。
    """
    names = markers.split(",")
    if "no_online" in names:
        return "不可执行"
    return "可执行" if "online" in names else "不可执行"


def _case_group(file_path: str) -> str:
    """按目录前缀匹配用例所属业务组，返回组全名（如 "A组"），未命中返回空串。

    与 conftest pytest_collection_modifyitems 的收集期自动打标口径一致：
    前缀匹配所有子孙目录下的用例，多组命中时按 YAML 登记顺序取首个。
    """
    for prefix, label in _GROUP_LABELS.items():
        if file_path == prefix or file_path.startswith(f"{prefix}/"):
            return label
    return ""


def _add_case(
        cases: list[dict[str, Any]],
        func_node: ast.FunctionDef | ast.AsyncFunctionDef,
        rel_path: str,
        func_name: str,
        nodeid: str | None = None,
        module_markers: str = "",
        file_title: str = "",
) -> None:
    """将单个 AST 函数节点转为用例字典并追加到列表。"""
    doc = ast.get_docstring(func_node) or func_name
    title = doc.split("\n")[0].strip()
    if nodeid is None:
        nodeid = f"{rel_path}::{func_name}"
    merged_markers = _merge_markers(_extract_markers(func_node), module_markers)
    priority = forced_priority(rel_path)
    markers = priority or _filter_priority_markers(merged_markers)
    cases.append({
        "nodeid": nodeid,
        "file_path": rel_path,
        "func_name": func_name,
        "title": title,
        "description": doc,
        "file_title": file_title,
        "markers": markers,
        "group": _case_group(rel_path),
        "online": _online_status(merged_markers),
        "source_type": SOURCE_HANDWRITTEN,
    })


def _annotate_last_runs(
        nodes: list[dict[str, Any]],
        last_results: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """自底向上为树节点附加最近执行信息，返回子树内全部执行记录。

    case 节点回填自身最近一次执行的 status / finished_at；
    dir / file 节点的 caseCount 为子树用例数，lastStatus 取子树内最近一次运行
    （按 finished_at 判断同次任务）整体聚合：该次运行有失败即 failed，
    全过为 passed，否则 skipped。
    """
    records: list[dict[str, Any]] = []
    for node in nodes:
        if node["type"] == "case":
            node["caseCount"] = 1
            info = last_results.get(node.get("nodeid", ""))
            if info:
                node["lastStatus"] = info["status"]
                node["lastRunAt"] = info["finished_at"]
                records.append(info)
        else:
            sub = _annotate_last_runs(node.get("children", []), last_results)
            node["caseCount"] = sum(c.get("caseCount", 0) for c in node.get("children", []))
            records.extend(sub)
            if sub:
                latest_at = max(r["finished_at"] for r in sub)
                statuses = {r["status"] for r in sub if r["finished_at"] == latest_at}
                node["lastStatus"] = (
                    "failed" if "failed" in statuses
                    else "passed" if "passed" in statuses
                    else "skipped"
                )
                node["lastRunAt"] = latest_at
    return records


def _remount_top_level(nodes: list[dict[str, Any]]) -> None:
    """按挂载映射调整展示归组，并排列顶级技术栈菜单。"""
    node_by_id: dict[str, dict[str, Any]] = {}
    parent_children: dict[str, list[dict[str, Any]]] = {}

    def _index(children: list[dict[str, Any]]) -> None:
        for node in children:
            node_by_id[node["id"]] = node
            parent_children[node["id"]] = children
            _index(node.get("children", []))

    _index(nodes)
    for child_id, host_id in _ATTACH_MAP.items():
        child = node_by_id.get(child_id)
        host = node_by_id.get(host_id)
        if child is None or host is None:
            continue
        host["children"].append(child)
        siblings = parent_children[child_id]
        siblings[:] = [n for n in siblings if n["id"] != child_id]

    nodes[:] = [n for n in nodes if n["type"] != "dir" or n.get("children")]
    nodes[:] = sorted(
        nodes,
        key=lambda n: (
            list(_TOP_MENU_MAP).index(n["id"])
            if n["id"] in _TOP_MENU_MAP
            else len(_TOP_MENU_MAP)
        ),
    )


def build_case_tree(
        cases: list[dict[str, Any]],
        last_results: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """将用例列表按 tests/ 实际目录结构构建为「目录 → 文件 → 用例」的树形结构。

    目录节点优先使用 _DIR_CN_MAP 中的中文名称，未匹配则剥离技术栈前缀
    复用规范菜单键，最后回退到原文目录名；排序使用同一套键回退规则。
    po/test_main.py 被包裹在虚拟的「冒烟测试」目录中，并与 po/wjgl 一起
    挂到 po/oss 下；其他跨目录展示归组由 _ATTACH_MAP 统一配置，不移动实际目录。
    传入 last_results（nodeid → 最近一次执行记录）时为各节点附加
    caseCount / lastStatus / lastRunAt。
    """
    # Group cases by file_path
    file_cases: dict[str, list[dict[str, Any]]] = {}
    for c in cases:
        fp = c["file_path"]
        file_cases.setdefault(fp, []).append(c)

    tests_dir = PROJECT_ROOT / "tests"

    def _menu_keys(rel_path: str):
        """生成实际路径与规范菜单键，保持 ai_scan 所需 oss/... 注册表不变。"""
        yield rel_path
        for prefix in ("po/", "midscene/web/"):
            if rel_path.startswith(prefix):
                yield rel_path.removeprefix(prefix)
                break

    def _cn_label(rel_path: str) -> str | None:
        """优先查实际路径，未命中时回退到规范菜单键。"""
        for key in _menu_keys(rel_path):
            label = _DIR_CN_MAP.get(key)
            if label is not None:
                return label
        return None

    def _build_tree(path: Path, parent_rel: str) -> list[dict[str, Any]]:
        """递归遍历目录，构建树节点。"""
        nodes: list[dict[str, Any]] = []
        # 目录排序：已登记菜单目录按 _DIR_CN_MAP 登记顺序（与实际页面
        # 菜单顺序一致），未登记目录按字母序排后；文件排在目录之后
        def _sort_key(entry: Path):
            if entry.is_dir():
                rel = f"{parent_rel}/{entry.name}" if parent_rel else entry.name
                for key in _menu_keys(rel):
                    idx = _DIR_ORDER.get(key)
                    if idx is not None:
                        return (0, 0, idx, "")
                return (0, 1, 0, entry.name.lower())
            return (1, 0, 0, entry.name.lower())

        entries = sorted(path.iterdir(), key=_sort_key)

        for entry in entries:
            if entry.is_dir():
                child_rel = f"{parent_rel}/{entry.name}" if parent_rel else entry.name
                children = _build_tree(entry, child_rel)
                if children:
                    label = _cn_label(child_rel) or entry.name
                    # 业务组标注：命中组前缀的目录节点显示「中文名(A)」，子目录不重复标注
                    group = _GROUP_MARKS.get(f"tests/{child_rel}")
                    if group:
                        label = f"{label}({group})"
                    nodes.append({
                        "id": child_rel,
                        "label": label,
                        "type": "dir",
                        "children": children,
                    })
            elif entry.name.startswith("test_") and entry.suffix == ".py":
                file_rel = f"tests/{parent_rel}/{entry.name}" if parent_rel else f"tests/{entry.name}"
                if file_rel in file_cases:
                    case_nodes = [{
                        "id": c["nodeid"],
                        "label": f"{c['title']} ({c['func_name']})",
                        "nodeid": c["nodeid"],
                        "description": c.get("description", ""),
                        "markers": c.get("markers", ""),
                        "group": c.get("group", ""),
                        "online": c.get("online", ""),
                        "type": "case",
                    } for c in file_cases[file_rel]]
                    # 文件中文标题：手动映射 > docstring 首行 > 虚拟目录映射 > 文件名
                    file_title = file_cases[file_rel][0].get("file_title", "")
                    virtual_rel = f"{parent_rel}/{entry.name}" if parent_rel else entry.name
                    virtual_label = _cn_label(virtual_rel)
                    label = (
                        _FILE_CN_MAP.get(file_rel)
                        or file_title
                        or virtual_label
                        or entry.name
                    )
                    file_group = _GROUP_MARKS.get(file_rel)
                    file_label = f"{label}({file_group})" if file_group and not virtual_label else label
                    file_node = {
                        "id": file_rel,
                        "label": file_label,
                        "fileName": entry.name,
                        "type": "file",
                        "children": case_nodes,
                    }
                    if virtual_label:
                        v_group = _GROUP_MARKS.get(f"tests/{virtual_rel}")
                        v_label = f"{virtual_label}({v_group})" if v_group else virtual_label
                        nodes.append({
                            "id": virtual_rel,
                            "label": v_label,
                            "type": "dir",
                            "children": [file_node],
                        })
                    else:
                        nodes.append(file_node)

        return nodes

    tree = _build_tree(tests_dir, "")
    _remount_top_level(tree)
    _annotate_last_runs(tree, last_results or {})
    return {"tree": tree, "total": len(cases)}
