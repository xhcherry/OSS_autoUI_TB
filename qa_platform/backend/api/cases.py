from flask import Blueprint, Response, jsonify

from ..core.report_utils import sync_latest_allure_case_results
from ..core.scanner import build_case_tree, scan_tests_directory
from ..db.storage import get_last_case_results, save_cases_batch

cases_bp = Blueprint("cases", __name__, url_prefix="/api/cases")


@cases_bp.route("/tree", methods=["GET"])
def get_cases_tree() -> Response:
    """获取用例树（始终实时扫描，附带各节点用例数与最近执行状态）。"""
    sync_latest_allure_case_results()
    cases_list = scan_tests_directory()
    if cases_list:
        save_cases_batch(cases_list)

    tree_data = build_case_tree(cases_list, get_last_case_results())
    return jsonify({"code": 0, "data": tree_data})


@cases_bp.route("/sync", methods=["POST"])
def sync_cases() -> Response:
    """手动强制全量扫描并更新用例树入库。"""
    sync_latest_allure_case_results()
    cases_list = scan_tests_directory(force_refresh=True)
    save_cases_batch(cases_list)
    tree_data = build_case_tree(cases_list, get_last_case_results())
    return jsonify({
        "code": 0,
        "msg": f"成功同步 {len(cases_list)} 条用例",
        "data": tree_data,
    })
