import json
import logging
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# parametrize 多实例聚合优先级：有失败即 failed，否则有通过即 passed，全 skip 才是 skipped
_STATUS_PRIORITY = {"failed": 0, "passed": 1, "skipped": 2}
_ALLURE_STATUS_MAP = {
    "passed": "passed",
    "failed": "failed",
    "broken": "failed",
    "skipped": "skipped",
}


def _junit_nodeid(classname: str, name: str) -> str | None:
    """将 junitxml 的 classname + name 转为与用例树一致的 nodeid。

    classname 为点分模块路径（类用例额外含 Test 类段），name 为函数名，
    可能带 [param] 参数化后缀；树扫描基于 AST，nodeid 不含参数后缀，需剥离。
    测试类名约定大写 Test 开头，故从右向左第一个小写 test_ 开头的段即文件模块名。
    """
    parts = classname.split(".")
    file_idx = None
    for i in range(len(parts) - 1, -1, -1):
        if parts[i].startswith("test_"):
            file_idx = i
            break
    if file_idx is None:
        return None
    prefix = "/".join([*parts[:file_idx], f"{parts[file_idx]}.py"])
    if file_idx + 1 < len(parts):
        prefix += "::" + "::".join(parts[file_idx + 1:])
    return f"{prefix}::{name.split('[', 1)[0]}"


def _collect_case_results(testsuite: ET.Element) -> list[dict[str, Any]]:
    """从 testsuite 收集逐用例执行结果，parametrize 多实例按 nodeid 聚合。"""
    by_nodeid: dict[str, str] = {}
    for case in testsuite.findall("testcase"):
        nodeid = _junit_nodeid(
            case.attrib.get("classname", ""), case.attrib.get("name", "")
        )
        if not nodeid:
            continue
        if case.find("failure") is not None or case.find("error") is not None:
            status = "failed"
        elif case.find("skipped") is not None:
            status = "skipped"
        else:
            status = "passed"
        prev = by_nodeid.get(nodeid)
        if prev is None or _STATUS_PRIORITY[status] < _STATUS_PRIORITY[prev]:
            by_nodeid[nodeid] = status
    return [{"nodeid": n, "status": s} for n, s in by_nodeid.items()]


def parse_junit_xml(xml_path: Path) -> dict[str, Any]:
    """解析 Pytest 生成的 junitxml 报表，获取测试统计、逐用例结果与失败明细。"""
    result: dict[str, Any] = {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "skipped": 0,
        "duration": 0.0,
        "failures_detail": [],
        "cases": [],
    }

    if not xml_path.exists():
        return result

    try:
        # ElementTree 默认不加载外部 DTD/实体（无外部实体解析），可安全解析本地报表
        tree = ET.parse(xml_path)
        root = tree.getroot()

        # 匹配 <testsuites> 或 <testsuite>
        testsuite = root if root.tag == "testsuite" else root.find("testsuite")
        if testsuite is not None:
            result["total"] = int(testsuite.attrib.get("tests", 0))
            result["failed"] = (
                int(testsuite.attrib.get("failures", 0))
                + int(testsuite.attrib.get("errors", 0))
            )
            result["skipped"] = int(testsuite.attrib.get("skipped", 0))
            result["duration"] = float(testsuite.attrib.get("time", 0.0))
            result["passed"] = max(
                0, result["total"] - result["failed"] - result["skipped"]
            )

            # 逐用例执行结果（nodeid 级，供用例树展示最近一次成功/失败）
            result["cases"] = _collect_case_results(testsuite)

            # 收集失败用例明细
            for case in testsuite.findall("testcase"):
                classname = case.attrib.get("classname", "")
                name = case.attrib.get("name", "")
                failure = case.find("failure") or case.find("error")
                if failure is not None:
                    result["failures_detail"].append({
                        "case": f"{classname}::{name}",
                        "message": failure.attrib.get("message", ""),
                        "traceback": failure.text or "",
                    })

    except Exception:
        logger.warning("解析 Junit XML 失败: %s", xml_path, exc_info=True)

    return result


def _allure_nodeid(full_name: str) -> str | None:
    """将 Allure fullName 转为与用例树一致的 nodeid。"""
    module_path, sep, test_name = full_name.partition("#")
    if not sep:
        module_path, _, test_name = full_name.rpartition(".")
    return _junit_nodeid(module_path, test_name)


def _allure_stop_ms(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def parse_allure_results(report_dir: Path) -> dict[str, Any]:
    """解析 Allure 结果目录，返回报告完成时间与逐用例最新状态。

    同一 nodeid 存在多次结果时按 stop 时间保留最新一次；同一时间的
    rerun 结果沿用 failed > passed > skipped 的聚合优先级。附件、
    container 以及无 fullName / status 的 JSON 会被忽略。
    """
    result: dict[str, Any] = {"finished_at": "", "cases": []}
    if not report_dir.is_dir():
        return result

    html = report_dir / "index.html"
    finished_ts = html.stat().st_mtime if html.is_file() else report_dir.stat().st_mtime
    by_nodeid: dict[str, dict[str, Any]] = {}

    for result_file in sorted(report_dir.rglob("*.json")):
        try:
            payload = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            logger.debug("跳过无法解析的 Allure JSON: %s", result_file)
            continue
        if not isinstance(payload, dict):
            continue

        status = _ALLURE_STATUS_MAP.get(str(payload.get("status", "")).lower())
        nodeid = _allure_nodeid(str(payload.get("fullName", "")))
        if not status or not nodeid:
            continue

        stop_ms = _allure_stop_ms(payload.get("stop"))
        finished_ts = max(finished_ts, stop_ms / 1000)
        item = {"status": status, "stop_ms": stop_ms}
        prev = by_nodeid.get(nodeid)
        if prev is None:
            by_nodeid[nodeid] = item
            continue
        current_key = (stop_ms, -_STATUS_PRIORITY[status])
        prev_key = (prev["stop_ms"], -_STATUS_PRIORITY[prev["status"]])
        if current_key > prev_key:
            by_nodeid[nodeid] = item

    result["finished_at"] = datetime.fromtimestamp(finished_ts).strftime("%Y-%m-%d %H:%M:%S")
    result["cases"] = [
        {"nodeid": nodeid, "status": by_nodeid[nodeid]["status"]}
        for nodeid in sorted(by_nodeid)
    ]
    return result
