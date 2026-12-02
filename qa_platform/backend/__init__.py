import logging

from flask import Flask, send_from_directory

from .api import register_blueprints
from .config import PROJECT_ROOT, WEB_DIST_DIR
from .core.report_utils import backfill_case_results
from .db.storage import close_db, init_db, recover_orphaned_tasks

logger = logging.getLogger(__name__)


def create_app() -> Flask:
    """Flask 应用工厂。"""
    # 托管 Vue3 构建产物（web/dist）
    if not (WEB_DIST_DIR / "index.html").exists():
        logger.warning("前端构建产物缺失: %s，请安装 Node.js 后重启（run.py 会自动构建）", WEB_DIST_DIR)
    logger.info("前端静态目录: %s", WEB_DIST_DIR)
    app = Flask(
        __name__,
        static_folder=str(WEB_DIST_DIR),
        static_url_path="",
    )

    # 1. 初始化 SQLite 数据库与建表
    init_db()

    # 2. 修复开机/重启遗留的 RUNNING 孤儿任务
    recover_orphaned_tasks()

    # 3. 从历史 junit XML 回填逐用例最近执行结果（仅首次为空时）
    backfill_case_results()

    # 4. 注册 REST API 蓝图
    register_blueprints(app)

    # 5. 请求结束后自动关闭 DB 连接
    app.teardown_appcontext(close_db)

    # 6. 主页路由 → SPA index.html
    @app.route("/")
    def index():
        return app.send_static_file("index.html")

    # 7. 静态服务 assets 目录（头像等资源）
    assets_dir = PROJECT_ROOT / "assets"

    @app.route("/assets/<path:filename>")
    def serve_assets(filename: str):
        return send_from_directory(str(assets_dir), filename)

    return app
