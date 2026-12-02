"""midscene Web 桥：Python 自动登录 → CDP 交接 → TS 巡检 → 结果回收。

与 App 桥（app_mids_bridge.py）同构：subprocess 调 midscene/runner/run_web_task.ts，
回读 result.json。差异在登录——Web 端由 Python 复用 LoginPage 自动完成（含滑块），
CDP 仅作跨进程共享浏览器的通道，全程无需人工登录。

使用前提：Node.js 可用（npx 在 PATH）、根 .env 已配置 MIDSCENE_MODEL_* 与 OSS 基础账号。
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from config.settings import Config
from pages.primary.login_page import LoginPage

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIDSCENE_DIR = PROJECT_ROOT / "midscene"

CDP_PORT = int(os.getenv("MIDSCENE_WEB_CDP_PORT", "9222"))
# 条目级基线复位后每条都要 reload + AI 交互，37 个入口通常需要 40~70 分钟；
# 默认值给足，避免直接跑 pytest 时任务被 30 分钟超时掐断（外部 env 仍可覆盖）
TASK_TIMEOUT = int(os.getenv("MIDSCENE_WEB_TASK_TIMEOUT", "7200"))
# Midscene 默认规划循环上限 20，复杂弹窗容易卡死；外部 env 优先
REPLANNING_CYCLE_LIMIT = os.getenv("MIDSCENE_REPLANNING_CYCLE_LIMIT", "40")


def run_web_task(
    task: str,
    timeout: int = TASK_TIMEOUT,
    playwright=None,
) -> dict:
    """自动登录后台并执行 Web 巡检任务，返回 result.json 内容。

    使用基础 OSS 账号；混合PO回放时传pytest的playwright fixture，
    避免在已运行的同步API事件循环中再次启动驱动。独立调用仍自行管理驱动。
    """
    if playwright is not None:
        return _run_with_playwright(playwright, task, timeout)
    with sync_playwright() as p:
        return _run_with_playwright(p, task, timeout)


def _run_with_playwright(playwright, task: str, timeout: int) -> dict:
    """只关闭桥接创建的浏览器，不停止调用方提供的pytest驱动。"""
    browser = playwright.chromium.launch(
        headless=False, args=[f"--remote-debugging-port={CDP_PORT}"]
    )
    try:
        context = browser.new_context()
        page = context.new_page()
        page.set_default_timeout(10000)
        page.goto(Config.BASE_URL, wait_until="domcontentloaded", timeout=30000)
        LoginPage(page).login(Config.USERNAME, Config.PASSWORD)
        return _run_ts(task, timeout)
    finally:
        browser.close()


def _run_ts(task: str, timeout: int) -> dict:
    npx = shutil.which("npx")
    if npx is None:
        return {"ok": False, "task": task, "summary": {}, "results": [
            {"name": "环境检查", "status": "fail",
             "error": "未找到 npx 命令，请确认 Node.js 已安装并加入 PATH"}]}

    out_fd, out_path = tempfile.mkstemp(suffix=".json", prefix="web_mids_result_")
    os.close(out_fd)
    cmd = [npx, "tsx", "runner/run_web_task.ts", "--task", task, "--out", out_path]
    env = os.environ.copy()
    env.setdefault("MIDSCENE_REPLANNING_CYCLE_LIMIT", REPLANNING_CYCLE_LIMIT)
    try:
        # stdout/stderr 直接继承 pytest，TS 步骤实时进入测试平台日志
        process = subprocess.Popen(
            cmd,
            cwd=MIDSCENE_DIR,
            env=env,
            stdout=None,
            stderr=None,
        )
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise
        return json.loads(Path(out_path).read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        return {"ok": False, "task": task, "summary": {}, "results": [
            {"name": "任务超时", "status": "fail",
             "error": f"任务超时（{timeout}s，MIDSCENE_WEB_TASK_TIMEOUT 可调）"}]}
    finally:
        Path(out_path).unlink(missing_ok=True)
