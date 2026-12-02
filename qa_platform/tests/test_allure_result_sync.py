import json
from datetime import datetime
from pathlib import Path

from qa_platform.backend.core import report_utils
from qa_platform.backend.core.result_parser import parse_allure_results

CREATE_EXAM = "tests.po.oss.home_school.report_card.test_exam_create#test_new_exam_dialog_fields[chromium]"
EXAM_LIST = "tests.po.oss.home_school.report_card.test_exam_list.TestExamList#test_exam_list_filters"
IMPORT_RECORD = "tests.po.oss.home_school.report_card.test_import_record#test_import_record_drawer"


def _write_result(path: Path, full_name: str, status: str, stop_ms: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({
            "name": full_name.split("#")[-1],
            "fullName": full_name,
            "status": status,
            "stop": stop_ms,
        }, ensure_ascii=False),
        encoding="utf-8",
    )


def test_parse_allure_results_maps_nodeids_and_keeps_latest_result(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("report", encoding="utf-8")
    source = tmp_path / "source"
    _write_result(source / "old-result.json", CREATE_EXAM, "failed", 1000)
    _write_result(source / "new-result.json", CREATE_EXAM, "passed", 2000)
    _write_result(source / "broken-result.json", EXAM_LIST, "broken", 3000)
    _write_result(tmp_path / "skipped-result.json", IMPORT_RECORD, "skipped", 4000)
    (source / "container.json").write_text(json.dumps({"children": []}), encoding="utf-8")

    result = parse_allure_results(tmp_path)

    assert result["cases"] == [
        {
            "nodeid": "tests/po/oss/home_school/report_card/test_exam_create.py::test_new_exam_dialog_fields",
            "status": "passed",
        },
        {
            "nodeid": "tests/po/oss/home_school/report_card/test_exam_list.py::TestExamList::test_exam_list_filters",
            "status": "failed",
        },
        {
            "nodeid": "tests/po/oss/home_school/report_card/test_import_record.py::test_import_record_drawer",
            "status": "skipped",
        },
    ]
    assert datetime.strptime(result["finished_at"], "%Y-%m-%d %H:%M:%S")


def test_sync_latest_allure_case_results_only_once(monkeypatch, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("report", encoding="utf-8")
    _write_result(tmp_path / "source" / "result.json", CREATE_EXAM, "passed", 2000)
    calls: list[tuple[tuple, dict]] = []

    monkeypatch.setattr(report_utils, "_last_synced_allure_key", None)
    monkeypatch.setattr(report_utils, "find_latest_report_dir", lambda: tmp_path)
    monkeypatch.setattr(
        report_utils,
        "save_case_results",
        lambda *args, **kwargs: calls.append((args, kwargs)),
    )

    assert report_utils.sync_latest_allure_case_results() == 1
    assert report_utils.sync_latest_allure_case_results() == 0
    assert len(calls) == 1
    assert calls[0][0][0] == tmp_path.name
    assert calls[0][0][1] == [{
        "nodeid": "tests/po/oss/home_school/report_card/test_exam_create.py::test_new_exam_dialog_fields",
        "status": "passed",
    }]
    assert calls[0][0][2]
