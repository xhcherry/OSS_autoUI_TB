"""Midscene App 桥步骤日志的离线单元测试。"""
import json
import subprocess
from contextlib import nullcontext
from pathlib import Path

from utils import app_mids_bridge


def test_run_once_inherits_stdout_and_reads_steps(monkeypatch):
    """子进程步骤实时进入 pytest，并随结果回传。"""
    popen_kwargs = {}

    class FakeProcess:
        def communicate(self, timeout):
            return None, ""

    def fake_popen(cmd, **kwargs):
        popen_kwargs.update(kwargs)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_text(
            json.dumps({
                "ok": True,
                "task": "demo",
                "steps": ["[步骤] 09:00:00 执行 打开系统设置"],
            }),
            encoding="utf-8",
        )
        return FakeProcess()

    monkeypatch.setattr(app_mids_bridge.shutil, "which", lambda _: "npx")
    monkeypatch.setattr(app_mids_bridge, "device_lock", lambda: nullcontext())
    monkeypatch.setattr(app_mids_bridge.subprocess, "Popen", fake_popen)

    result = app_mids_bridge.MidsRunner()._run_once("demo", {})

    assert result.steps == ["[步骤] 09:00:00 执行 打开系统设置"]
    assert popen_kwargs["stdout"] is None
    assert popen_kwargs["stderr"] is subprocess.PIPE


def test_steps_are_attached_to_allure(monkeypatch):
    """App 步骤作为文本附件进入 Allure 报告。"""
    attachments = []
    monkeypatch.setattr(
        app_mids_bridge.allure,
        "attach",
        lambda content, **kwargs: attachments.append((content, kwargs)),
    )
    result = app_mids_bridge.MidsResult(
        ok=True,
        task="demo",
        steps=["[步骤] 09:00:00 执行 第一步", "[步骤] 09:00:01 断言 第二步"],
    )

    app_mids_bridge._attach_to_allure(result)

    assert len(attachments) == 1
    content, kwargs = attachments[0]
    assert content.splitlines() == result.steps
    assert kwargs["name"] == "Midscene操作步骤-demo"
