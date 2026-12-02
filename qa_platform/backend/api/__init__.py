from flask import Flask

from .ai_scan import ai_scan_bp
from .cases import cases_bp
from .envs import envs_bp
from .reports import reports_bp
from .tasks import tasks_bp


def register_blueprints(app: Flask) -> None:
    """统一挂载注册所有 REST API 蓝图。"""
    app.register_blueprint(cases_bp)
    app.register_blueprint(ai_scan_bp)
    app.register_blueprint(tasks_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(envs_bp)
