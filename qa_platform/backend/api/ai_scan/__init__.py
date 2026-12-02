"""AI 扫描预览 API 包。

只读 ai_scan/ 下的 YAML，返回按钮元数据与校准状态；不连业务系统、
不执行用例、不写任何文件。
"""
from flask import Blueprint

from . import menu, tree

ai_scan_bp = Blueprint("ai_scan", __name__, url_prefix="/api/ai-scan")
ai_scan_bp.add_url_rule("/tree", view_func=tree.get_tree, methods=["GET"])
ai_scan_bp.add_url_rule("/menu", view_func=menu.get_menu, methods=["GET"])

__all__ = ["ai_scan_bp"]
