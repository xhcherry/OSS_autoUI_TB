"""Allure 报告目录定位与用例结果同步工具。

executor 在任务结束时调用 record_latest_report() 写入元文件，
reports API 通过 find_latest_report_dir() 优先读元文件，避免每次全目录扫描。
直接 pytest 没有 JUnit XML 时，用例树仍从最新有效 Allure 报告同步逐用例状态。
"""
import logging
from datetime import datetime
from pathlib import Path

from ..config import REPORT_ROOT
from ..db.storage import has_case_results, save_case_results
from .result_parser import parse_allure_results, parse_junit_xml

logger = logging.getLogger(__name__)

ALLURE_DIR_PREFIX = "allure-results-"
_LATEST_META_FILE = REPORT_ROOT / ".latest_report"
_last_synced_allure_key: tuple[str, float] | None = None


def _is_valid_report_dir(d: Path) -> bool:
    return d.is_dir() and d.name.startswith(ALLURE_DIR_PREFIX) and (d / "index.html").exists()


def _scan_latest() -> Path | None:
    """全目录扫描，按 index.html mtime 找最新的 allure 报告目录。"""
    best_dir: Path | None = None
    best_time = 0.0
    for d in REPORT_ROOT.iterdir():
        if _is_valid_report_dir(d):
            mtime = (d / "index.html").stat().st_mtime
            if mtime > best_time:
                best_time = mtime
                best_dir = d
    return best_dir


def find_latest_report_dir() -> Path | None:
    """定位最新 allure 报告目录：优先读元文件，失效时回退全目录扫描。"""
    try:
        meta = _LATEST_META_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        meta = ""
    if meta:
        candidate = Path(meta)
        if _is_valid_report_dir(candidate):
            return candidate
    return _scan_latest()


def record_latest_report() -> Path | None:
    """任务结束后调用：扫描最新报告目录并写入元文件，返回该目录。"""
    latest = _scan_latest()
    try:
        _LATEST_META_FILE.write_text(
            str(latest) if latest else "", encoding="utf-8"
        )
    except OSError:
        logger.warning("写入最新报告元文件失败", exc_info=True)
    return latest


def sync_latest_allure_case_results() -> int:
    """将最新有效 Allure 报告的逐用例状态同步到结果表，同一报告仅处理一次。

    finished_at 取报告完成时间，配合 save_case_results 的时间比较语义，
    历史报告不会覆盖之后由 JUnit XML 写入的更新结果。
    """
    global _last_synced_allure_key
    report_dir = find_latest_report_dir()
    if report_dir is None:
        return 0

    html = report_dir / "index.html"
    sync_key = (str(report_dir), html.stat().st_mtime)
    if sync_key == _last_synced_allure_key:
        return 0

    parsed = parse_allure_results(report_dir)
    case_results = parsed["cases"]
    if case_results:
        save_case_results(report_dir.name, case_results, parsed["finished_at"])
        logger.info("已从 Allure 报告 %s 同步 %s 条用例执行结果", report_dir.name, len(case_results))
    _last_synced_allure_key = sync_key
    return len(case_results)


def backfill_case_results() -> None:
    """启动时回填逐用例最近执行结果。

    JUnit 历史结果仅在结果表为空时导入；最新有效 Allure 报告始终同步一次，
    以覆盖平台外直接 pytest 没有生成 junit XML 的场景。
    """
    if not has_case_results():
        xml_files = sorted(
            (p for p in REPORT_ROOT.glob("junit-*.xml") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
        )
        total = 0
        for xml in xml_files:
            stats = parse_junit_xml(xml)
            if not stats["cases"]:
                continue
            finished_at = datetime.fromtimestamp(
                xml.stat().st_mtime
            ).strftime("%Y-%m-%d %H:%M:%S")
            save_case_results(
                xml.stem.removeprefix("junit-"), stats["cases"], finished_at
            )
            total += len(stats["cases"])
        if total:
            logger.info("已从 %s 个历史 junit XML 回填 %s 条用例执行结果", len(xml_files), total)

    sync_latest_allure_case_results()
