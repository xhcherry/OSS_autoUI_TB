from flask import Blueprint, jsonify

from ..core.env_profiles import DEFAULT_ENV, list_envs

envs_bp = Blueprint("envs", __name__, url_prefix="/api/envs")


@envs_bp.route("", methods=["GET"])
def get_envs() -> tuple:
    """获取可切换的测试环境列表（供顶部环境切换下拉框渲染）。"""
    return jsonify({
        "code": 0,
        "data": {"envs": list_envs(), "default": DEFAULT_ENV},
    })
