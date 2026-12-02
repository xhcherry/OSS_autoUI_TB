"""midscene 桥：pytest 联合用例调用 App 任务的唯一通道。

架构与契约见《Midscene移动端落地方案.md》第五章：
subprocess 调 midscene/runner/run_app_task.ts，回读 result.json，暴露 mids fixture。

失败语义（方案 5.2/红线 6）：
- model_not_found：模型没找到元素，偶发性失败，有界重试（默认 2 次，MIDSCENE_MODEL_RETRY 可调）；
- assert_failed / device_error / unknown：不重试，直接返回，由测试层断言定夺。
测试层只允许出现任务名 + 参数，自然语言指令全部收在 midscene/tasks/（POM 铁律跨语言映射）。
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import allure
import pytest
from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIDSCENE_DIR = PROJECT_ROOT / "midscene"

MODEL_RETRY_LIMIT = int(os.getenv("MIDSCENE_MODEL_RETRY", "2"))
TASK_TIMEOUT = int(os.getenv("MIDSCENE_TASK_TIMEOUT", "600"))
LOCK_WAIT_TIMEOUT = int(os.getenv("MIDSCENE_LOCK_WAIT", "600"))

RETRYABLE_KINDS = {"model_not_found"}

_LOCK_PATH = MIDSCENE_DIR / "midscene_run" / ".device.lock"


@dataclass
class MidsResult:
    ok: bool
    task: str
    data: dict | None = None
    error: str | None = None
    error_kind: str | None = None
    retried: int = 0
    cached: int = 0
    report_path: str | None = None
    screenshots: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    usage: Any = None


def _set_file_lock(fh, lock: bool) -> None:
    if sys.platform == "win32":
        import msvcrt

        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK if lock else msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB if lock else fcntl.LOCK_UN)


@contextmanager
def device_lock():
    """设备文件锁：任务执行期间独占真机（方案红线 5）。

    简单文件锁，本机单机场景；等待超 LOCK_WAIT_TIMEOUT 秒仍拿不到锁则报错，
    防止本地手工调试与平台调度并发抢设备。
    """
    _LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    fh = open(_LOCK_PATH, "a+")
    deadline = time.monotonic() + LOCK_WAIT_TIMEOUT
    try:
        while True:
            try:
                _set_file_lock(fh, True)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"等待设备锁超时（{LOCK_WAIT_TIMEOUT}s），另一任务正在占用真机"
                    )
                time.sleep(1)
        yield
    finally:
        try:
            _set_file_lock(fh, False)
        finally:
            fh.close()


def _attach_to_allure(result: MidsResult) -> None:
    """Midscene 步骤、报告与截图 attach Allure（方案红线 4：Allure 为主报告）。

    报告为内嵌截图的单文件 HTML（20MB+），每次 attach 本体会让 Allure 结果
    迅速膨胀，故成功时仅 attach 路径文本（报告留档于 midscene_run/report/），
    失败时 attach 本体供逐步回放排查。
    """
    try:
        if result.steps:
            allure.attach(
                "\n".join(result.steps),
                name=f"Midscene操作步骤-{result.task}",
                attachment_type=allure.attachment_type.TEXT,
            )
        if result.report_path and Path(result.report_path).exists():
            if result.ok:
                allure.attach(
                    result.report_path,
                    name=f"Midscene报告路径-{result.task}",
                    attachment_type=allure.attachment_type.TEXT,
                )
            else:
                allure.attach.file(
                    result.report_path,
                    name=f"Midscene报告-{result.task}",
                    attachment_type=allure.attachment_type.HTML,
                )
        for shot in result.screenshots:
            if Path(shot).exists():
                allure.attach.file(shot, name="App截图", attachment_type=allure.attachment_type.PNG)
    except Exception as e:
        print(f"[mids] Allure attach 失败（不影响用例结果）: {e}")


class MidsRunner:
    """App 任务执行器：mids fixture 返回的实例，run() 是唯一公开方法。"""

    def run(self, task: str, **params) -> MidsResult:
        """执行一个 App 任务。

        参数进：**params 透传给 TS 任务；数据出：result.data 供 Web 侧后续断言。
        retried 为模型侧重试次数，缓存命中为 cached（两者均单列，不冒充一次通过）。
        """
        retried = 0
        while True:
            result = self._run_once(task, params)
            result.retried = retried
            if (
                result.ok
                or result.error_kind not in RETRYABLE_KINDS
                or retried >= MODEL_RETRY_LIMIT
            ):
                _attach_to_allure(result)
                return result
            retried += 1
            print(f"[mids] model_not_found，第 {retried}/{MODEL_RETRY_LIMIT} 次重试: {task}")

    def _run_once(self, task: str, params: dict) -> MidsResult:
        npx = shutil.which("npx")
        if npx is None:
            return MidsResult(
                ok=False, task=task, error="未找到 npx 命令，请确认 Node.js 已安装并加入 PATH",
                error_kind="unknown",
            )

        out_fd, out_path = tempfile.mkstemp(suffix=".json", prefix="mids_result_")
        os.close(out_fd)
        cmd = [
            npx, "tsx", "runner/run_app_task.ts",
            "--task", task,
            "--params", json.dumps(params, ensure_ascii=False),
            "--out", out_path,
        ]
        process = None
        stderr = ""
        try:
            with device_lock():
                process = subprocess.Popen(
                    cmd,
                    cwd=MIDSCENE_DIR,
                    env=os.environ.copy(),
                    # stdout 直接继承 pytest，步骤在执行过程中实时进入测试平台日志
                    stdout=None,
                    stderr=subprocess.PIPE,
                    # Node 输出为 UTF-8，Windows 下显式解码避免中文报错丢失
                    encoding="utf-8",
                    errors="replace",
                )
                try:
                    _, stderr = process.communicate(timeout=TASK_TIMEOUT)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise
            return MidsResult(**json.loads(Path(out_path).read_text(encoding="utf-8")))
        except subprocess.TimeoutExpired:
            return MidsResult(
                ok=False, task=task,
                error=f"任务超时（{TASK_TIMEOUT}s，MIDSCENE_TASK_TIMEOUT 可调）",
                error_kind="device_error",
            )
        except (json.JSONDecodeError, OSError) as e:
            tail = stderr[-1500:]
            return MidsResult(
                ok=False, task=task,
                error=f"result.json 读取失败: {e}\n{tail}",
                error_kind="unknown",
            )
        finally:
            Path(out_path).unlink(missing_ok=True)


@pytest.fixture(scope="session")
def mids():
    """移动端联合用例入口（方案 5.3）：环境不具备时统一 skip，不产生假失败。"""
    if os.getenv("MIDSCENE_ENABLED", "").strip().lower() not in ("1", "true", "yes"):
        pytest.skip("MIDSCENE_ENABLED 未开启，移动端联合用例跳过")
    if not os.getenv("MIDSCENE_MODEL_API_KEY"):
        pytest.skip("未配置 MIDSCENE_MODEL_API_KEY，移动端联合用例跳过")
    return MidsRunner()
