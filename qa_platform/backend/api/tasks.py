import logging
import os
import uuid
from datetime import datetime
from pathlib import Path

from flask import Blueprint, Response, jsonify, request

from ..config import LOGS_DIR
from ..core.env_profiles import resolve_env_key
from ..core.executor import cancel_task, submit_task
from ..db.storage import create_task, get_recent_tasks, get_task_by_id

logger = logging.getLogger(__name__)
tasks_bp = Blueprint("tasks", __name__, url_prefix="/api/tasks")

# 终态状态集：进入终态后前端停止日志轮询
TERMINAL_STATUSES = frozenset({
    "FINISHED", "FAILED", "ERROR", "INTERRUPTED", "CANCELLED",
})
# 历史记录单次返回上限，防止超大 limit 拖垮查询
MAX_HISTORY_LIMIT = 100


def _generate_task_id() -> str:
    """生成唯一任务 ID。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    uid = uuid.uuid4().hex[:6]
    return f"task_{ts}_{uid}"


@tasks_bp.route("/run", methods=["POST"])
def run_task() -> tuple[Response, int]:
    """提交任务运行。"""
    data = request.get_json(silent=True) or {}
    exec_type = data.get("exec_type", "DIRECT")
    targets: list[str] = data.get("targets", [])
    extra_params: dict = data.get("extra_params", {})
    env_key = resolve_env_key(data.get("env"))

    # RUNNER 全量回归已下线：显式拒绝旧模式，避免静默降级成有头慢放运行
    if exec_type != "DIRECT":
        return jsonify({"code": 400, "msg": f"不支持的执行模式: {exec_type}（仅支持 DIRECT）"}), 400

    if not targets:
        return jsonify({"code": 400, "msg": "未选择任何运行目标"}), 400

    task_id = _generate_task_id()
    log_file_rel = f"report/logs/{task_id}.log"
    report_dir_rel = "report/allure-results"

    # 保存任务记录到数据库
    create_task(task_id, exec_type, targets, log_file_rel, report_dir_rel, env_key)

    # 启动后台异步线程调度 pytest
    submit_task(task_id, targets, extra_params, env_key)

    return jsonify({
        "code": 0,
        "msg": "任务创建成功",
        "data": {"task_id": task_id, "exec_type": exec_type},
    })


@tasks_bp.route("", methods=["GET"])
def list_tasks() -> Response:
    """获取任务历史记录。"""
    # request.args.get(..., type=int) 遇到非法值会回退默认值，避免 int() 直接抛 500
    limit = min(max(request.args.get("limit", 20, type=int) or 20, 1), MAX_HISTORY_LIMIT)
    tasks = get_recent_tasks(limit)
    return jsonify({"code": 0, "data": tasks})


@tasks_bp.route("/<task_id>", methods=["GET"])
def get_task_detail(task_id: str) -> tuple[Response, int]:
    """获取指定任务详情。"""
    task = get_task_by_id(task_id)
    if not task:
        return jsonify({"code": 404, "msg": "任务不存在"}), 404
    return jsonify({"code": 0, "data": task})


def _read_log_chunk(log_path: Path, offset: int, final: bool = False) -> tuple[str, int]:
    """从字节 offset 处增量读取日志内容，返回 (内容, 下一次 offset)。

    任务仍在运行时，若尾部存在被截断的 UTF-8 多字节字符，则只回退到截断边界，
    把残缺字节留给下一次读取拼回，避免控制台出现乱码；
    任务已终结（final=True）时一次读完，容忍末尾残留。
    """
    with log_path.open("rb") as f:
        f.seek(0, os.SEEK_END)
        file_size = f.tell()
        # offset 超过当前文件大小（日志被截断/重建）时从头重读
        if offset > file_size:
            offset = 0
        f.seek(offset)
        chunk = f.read()

    if not chunk:
        return "", offset

    try:
        return chunk.decode("utf-8"), offset + len(chunk)
    except UnicodeDecodeError as exc:
        # 终态，或起始字节即非法（无法安全回退）时跳过残片，
        # 避免 offset 停滞不动导致前端轮询卡死
        if final or exc.start == 0:
            return chunk.decode("utf-8", errors="ignore"), offset + len(chunk)
        return chunk[:exc.start].decode("utf-8"), offset + exc.start


@tasks_bp.route("/<task_id>/log", methods=["GET"])
def get_task_log(task_id: str) -> Response:
    """增量轮询获取任务控制台日志（seek 定位，避免每 800ms 全量读取日志文件）。"""
    offset = max(request.args.get("offset", 0, type=int) or 0, 0)
    log_path = LOGS_DIR / f"{task_id}.log"

    task = get_task_by_id(task_id)
    status = task["status"] if task else "UNKNOWN"
    finished = status in TERMINAL_STATUSES

    if not log_path.exists():
        return jsonify({
            "code": 0,
            "data": {
                "content": "",
                "next_offset": 0,
                "finished": finished,
                "status": status,
            },
        })

    content, next_offset = _read_log_chunk(log_path, offset, final=finished)

    return jsonify({
        "code": 0,
        "data": {
            "content": content,
            "next_offset": next_offset,
            "finished": finished,
            "status": status,
        },
    })


@tasks_bp.route("/<task_id>/cancel", methods=["POST"])
def cancel_running_task(task_id: str) -> tuple[Response, int]:
    """手动取消正在运行的任务。"""
    success = cancel_task(task_id)
    if success:
        return jsonify({"code": 0, "msg": "任务取消成功"})
    return jsonify({"code": 400, "msg": "任务未在运行或取消失败"}), 400
