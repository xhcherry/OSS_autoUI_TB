import logging
from pathlib import Path

from flask import Blueprint, Response, jsonify, send_from_directory

from ..config import REPORT_ROOT
from ..core.report_utils import find_latest_report_dir

logger = logging.getLogger(__name__)
reports_bp = Blueprint("reports", __name__, url_prefix="/api/reports")


def _list_all_reports() -> list[dict[str, object]]:
    """列出所有历史 allure 报告目录（按时间倒序）。"""
    reports: list[dict[str, object]] = []
    for d in sorted(REPORT_ROOT.iterdir(), key=lambda x: x.name, reverse=True):
        if d.is_dir() and d.name.startswith("allure-results-"):
            html = d / "index.html"
            if html.exists():
                reports.append({
                    "dir_name": d.name,
                    "label": d.name.replace("allure-results-", ""),
                    "mtime": html.stat().st_mtime,
                    "exists": True,
                })
    return reports


def _validate_dir_name(dir_name: str) -> bool:
    """校验目录名是否安全（只允许 allure-results- 前缀）。"""
    return dir_name.startswith("allure-results-") and ".." not in dir_name


@reports_bp.route("/<report_dir>/<path:filename>", methods=["GET"])
def serve_report_file(report_dir: str, filename: str) -> Response:
    """静态服务指定 allure 报告目录下的文件。"""
    if not _validate_dir_name(report_dir):
        return jsonify({"code": 400, "msg": "无效的报告目录名"}), 400

    target_dir = REPORT_ROOT / report_dir
    if not (target_dir / "index.html").exists():
        return jsonify({"code": 404, "msg": "报告目录不存在"}), 404

    return send_from_directory(str(target_dir), filename)


@reports_bp.route("/view", methods=["GET"])
def get_report_view_url() -> Response:
    """获取最新 Allure 报告入口 URL。"""
    report_dir = find_latest_report_dir()
    if report_dir and (report_dir / "index.html").exists():
        return jsonify({
            "code": 0,
            "data": {
                "url": f"/api/reports/{report_dir.name}/index.html",
                "exists": True,
                "dir_name": report_dir.name,
            },
        })
    return jsonify({"code": 0, "data": {"url": "", "exists": False}})


@reports_bp.route("/list", methods=["GET"])
def list_reports() -> Response:
    """列出所有历史报告。"""
    reports = _list_all_reports()
    return jsonify({"code": 0, "data": reports})
