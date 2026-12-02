import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..config import LOGS_DIR, MAX_CONCURRENCY, PROJECT_ROOT, REPORT_ROOT, TMP_ROOT
from ..db.storage import finish_task, save_case_results, update_task_status
from .env_profiles import DEFAULT_ENV, ENV_PROFILES, get_env_vars
from .report_utils import record_latest_report
from .result_parser import parse_junit_xml

logger = logging.getLogger(__name__)

_semaphore = threading.Semaphore(MAX_CONCURRENCY)
_active_processes: dict[str, subprocess.Popen] = {}
_processes_lock = threading.Lock()
# 已取消的任务 ID：任务线程结束时不得用 finish_task 覆盖 CANCELLED 状态
_cancelled_tasks: set[str] = set()

# 线程池，限制总线程数
_executor = ThreadPoolExecutor(max_workers=MAX_CONCURRENCY * 2, thread_name_prefix="task-")


def _flag_on(params: dict[str, Any] | None, key: str) -> bool:
    """解析前端传来的字符串布尔开关（'true'/'false'），未传时默认关闭。"""
    return str((params or {}).get(key, "false")).strip().lower() == "true"


def _workers(params: dict[str, Any] | None) -> int:
    """解析并发进程数，非法值或未传按 1（不并发）处理。"""
    try:
        return max(1, int(str((params or {}).get("workers", "1")).strip()))
    except ValueError:
        return 1


def _reruns(params: dict[str, Any] | None) -> int:
    """解析失败重跑次数，非法值或未传按 0（不重跑）处理。"""
    try:
        return max(0, int(str((params or {}).get("reruns", "0")).strip()))
    except ValueError:
        return 0


def build_cmd(
    task_id: str,
    targets: list[str],
    extra_params: dict[str, Any] | None = None,
) -> tuple[list[str], Path, Path]:
    """构建子进程执行命令与路径。

    注意：不传 --alluredir，由 conftest.py 的 pytest_configure 自动生成带时间戳的目录，
    并在 pytest_unconfigure 中自动调用 allure awesome 生成单文件 HTML。
    每个任务用独立 --basetemp：避免 xdist 并发退出时清理共享 pytest-current 目录在 Windows 上
    报 PermissionError，导致用例全过而退出码为 1。
    """
    extra_params = extra_params or {}
    junit_path = REPORT_ROOT / f"junit-{task_id}.xml"
    log_file = LOGS_DIR / f"{task_id}.log"

    # 直调调试默认有头 + 慢放，与本地 pyproject.toml 调试行为一致；
    # 平台开关开启无头时去掉 --headed/--slowmo（推送开关在 _run_task_thread 注入环境变量）
    headed_args = "" if _flag_on(extra_params, "headless") else "--headed --slowmo=500 "
    cmd = [
        sys.executable, "-m", "pytest",
        *targets,
        f"--junitxml={junit_path}",
        "-p", "no:cacheprovider",
        # -s：关闭 stdout 捕获，让 base_page 的步骤日志输出到平台控制台
        "-o", f"addopts=-s {headed_args}-v --tb=short --strict-markers --import-mode=importlib --color=no",
    ]

    # 失败重跑（pytest-rerunfailures）：0 或未传不追加
    reruns = _reruns(extra_params)
    if reruns:
        cmd.append(f"--reruns={reruns}")

    # 并发（pytest-xdist）：1 表示不并发，不传 -n
    workers = _workers(extra_params)
    if workers > 1:
        cmd.append(f"-n={workers}")
    cmd.append(f"--basetemp={TMP_ROOT / task_id}")

    return cmd, log_file, junit_path


def _run_task_thread(
    task_id: str,
    cmd: list[str],
    log_file: Path,
    junit_path: Path,
    env_key: str = "",
    extra_params: dict[str, Any] | None = None,
) -> None:
    extra_params = extra_params or {}
    start_time = time.time()
    with _semaphore:
        try:
            update_task_status(task_id, "RUNNING")
        except Exception:
            # 状态更新失败也要留下现场，避免线程静默死亡导致任务卡在 PENDING
            logger.exception("任务状态更新失败 [%s]", task_id)
            try:
                log_file.write_text(
                    f"=== 任务启动失败 [{task_id}] ===\n执行命令: {' '.join(cmd)}\n"
                    "状态更新异常，请查看平台后端日志\n",
                    encoding="utf-8",
                )
            except Exception:
                pass
            finish_task(task_id, "ERROR", 0, 0, 0, 0, round(time.time() - start_time, 2))
            return

        # 配置子进程环境变量
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        # 注入目标测试环境变量（load_dotenv 不覆盖已存在变量，子进程内优先生效）
        effective_env_key = env_key if env_key in ENV_PROFILES else DEFAULT_ENV
        env_label = f"{effective_env_key} - {ENV_PROFILES[effective_env_key]['label']}" if env_key else ENV_PROFILES[DEFAULT_ENV]["label"]
        if env_key:
            env.update(get_env_vars(env_key))
        env["QA_ENV_KEY"] = effective_env_key
        env["QA_ENV_LABEL"] = ENV_PROFILES[effective_env_key]["label"]

        # 平台推送开关：经子进程环境变量注入（settings.Config 读取），默认关闭，本地直跑 pytest 不受影响
        wecom_on = _flag_on(extra_params, "wecom_notify")
        if wecom_on:
            env["WECOM_NOTIFY"] = "1"

        creationflags = (
            subprocess.CREATE_NEW_PROCESS_GROUP if sys.platform == "win32" else 0
        )

        try:
            with open(log_file, "w", encoding="utf-8") as f:
                f.write(f"=== 任务启动 [{task_id}] ===\n")
                f.write(f"目标环境: {env_label}\n")
                headless_on = _flag_on(extra_params, "headless")
                f.write(
                    f"运行开关: 无头={headless_on} 并发={_workers(extra_params)} 重跑={_reruns(extra_params)} "
                    f"群聊推送={wecom_on}\n"
                )
                f.write(f"执行命令: {' '.join(cmd)}\n\n")
                f.flush()

                proc = subprocess.Popen(
                    cmd,
                    cwd=str(PROJECT_ROOT),
                    stdout=f,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                    env=env,
                    creationflags=creationflags,
                )

                with _processes_lock:
                    _active_processes[task_id] = proc

                exit_code = proc.wait()

            with _processes_lock:
                _active_processes.pop(task_id, None)

            duration = round(time.time() - start_time, 2)
            stats = parse_junit_xml(junit_path)

            if task_id in _cancelled_tasks:
                # 已取消的任务保持 CANCELLED，不覆盖为 FAILED/ERROR
                _cancelled_tasks.discard(task_id)
                return

            match exit_code:
                case 0:
                    final_status = "FINISHED"
                case 1:
                    final_status = "FAILED"
                case _:
                    final_status = "ERROR"

            # 保存逐用例最近执行结果（供用例树展示最后一次成功/失败状态）
            save_case_results(task_id, stats.get("cases", []))

            # 记录最新报告目录路径（供 reports API 直接读取，避免每次全目录扫描）
            record_latest_report()

            # 结果和报告先落盘，最后再置任务终态，避免前端提前刷新到旧状态
            finish_task(
                task_id=task_id,
                status=final_status,
                total=stats["total"],
                passed=stats["passed"],
                failed=stats["failed"],
                skipped=stats["skipped"],
                duration=duration,
            )

        except Exception:
            duration = round(time.time() - start_time, 2)
            logger.exception("任务执行异常 [%s]", task_id)
            finish_task(task_id, "ERROR", 0, 0, 0, 0, duration)
        finally:
            # 任务独立的 pytest --basetemp 用完即删，避免 report/tmp 堆积
            shutil.rmtree(TMP_ROOT / task_id, ignore_errors=True)


def submit_task(
    task_id: str,
    targets: list[str],
    extra_params: dict[str, Any] | None = None,
    env_key: str = "",
) -> None:
    """提交任务到线程池异步后台调度。"""
    cmd, log_file, junit_path = build_cmd(task_id, targets, extra_params)
    _executor.submit(_run_task_thread, task_id, cmd, log_file, junit_path, env_key, extra_params)


def cancel_task(task_id: str) -> bool:
    """强制中止正在运行的任务进程树。"""
    with _processes_lock:
        proc = _active_processes.get(task_id)

    if proc is None or proc.poll() is not None:
        return False

    try:
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
            )
        else:
            proc.kill()
        _cancelled_tasks.add(task_id)
        update_task_status(task_id, "CANCELLED")
        return True
    except Exception:
        logger.exception("中止任务失败 [%s]", task_id)
        return False
