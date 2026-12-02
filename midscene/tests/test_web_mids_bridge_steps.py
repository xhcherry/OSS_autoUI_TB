"""Midscene Web 桥步骤日志的离线单元测试。"""
import json
from pathlib import Path

from utils import web_mids_bridge


def test_web_bridge_inherits_stdout_and_returns_steps(monkeypatch):
    """TS 步骤实时进入 pytest，并保留在巡检结果中。"""
    popen_kwargs = {}

    class FakeProcess:
        def wait(self, timeout=None):
            return 0

    def fake_popen(cmd, **kwargs):
        popen_kwargs.update(kwargs)
        out = Path(cmd[cmd.index("--out") + 1])
        out.write_text(
            json.dumps({
                "ok": True,
                "task": "demo",
                "steps": ["[步骤] 09:00:00 执行 点击「创建考试」"],
            }),
            encoding="utf-8",
        )
        return FakeProcess()

    monkeypatch.setattr(web_mids_bridge.shutil, "which", lambda _: "npx")
    monkeypatch.setattr(web_mids_bridge.subprocess, "Popen", fake_popen)

    result = web_mids_bridge._run_ts("demo", timeout=1)

    assert result["steps"] == ["[步骤] 09:00:00 执行 点击「创建考试」"]
    assert popen_kwargs["stdout"] is None
    assert popen_kwargs["stderr"] is None
