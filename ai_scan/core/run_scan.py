"""
AI 扫描守护执行器：多轮启动扫描器并断点续扫，直到目标板块全部完成。

用法（在项目根目录执行）：
  python -m ai_scan.core.run_scan --only 销售,教务,教学 --rounds 20
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from ai_scan.core import inventory

_ROOT = Path(__file__).resolve().parents[2]
LOG = inventory.RUNTIME_DIR / "logs" / "scan_master.log"
SECRET_RE = re.compile(r"输入 「[^」]*」→ 「请输入(账号|密码)」")


def _log(line: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    print(line, flush=True)


def _sanitize(line: str) -> str:
    return SECRET_RE.sub(
        lambda m: f"输入 「***」→ 「请输入{m.group(1)}」", line)


def _done(sections: set[str]) -> int:
    manifest = inventory.load_manifest()
    return sum(
        1 for v in (manifest.get("pages") or {}).values()
        if isinstance(v, dict) and v.get("top_tab") in sections
        and v.get("status") == "ok"
    )


def _pending(sections: set[str]) -> int:
    manifest = inventory.load_manifest()
    return sum(
        int(v.get("pending_count") or 0)
        for v in (manifest.get("pages") or {}).values()
        if isinstance(v, dict) and v.get("top_tab") in sections
    )


def _expected(sections: set[str]) -> int:
    manifest = inventory.load_manifest()
    return sum(
        len(menu.get("items") or [])
        for menu in (manifest.get("menus") or [])
        if menu.get("top_tab") in sections
    )


def _run_once(sections: list[str], headless: bool) -> int:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["AI_SCAN_HEADLESS"] = "1" if headless else "0"
    cmd = [sys.executable, "-m", "ai_scan.core.simple_explorer",
           "--only", ",".join(sections)]
    proc = subprocess.Popen(
        cmd, cwd=str(_ROOT), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        for line in proc.stdout:
            f.write(_sanitize(line.rstrip()) + "\n")
            f.flush()
    return proc.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description="AI 扫描守护执行器")
    parser.add_argument("--only", default="销售,教务,教学")
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--headless", default="1")
    parser.add_argument("--sleep", type=int, default=8)
    args = parser.parse_args()
    if args.rounds < 1 or args.sleep < 0:
        parser.error("--rounds 必须大于 0，--sleep 不能为负数")

    sections = [s.strip() for s in args.only.split(",") if s.strip()]
    if not sections:
        parser.error("--only 至少包含一个一级板块")
    section_set = set(sections)
    headless = args.headless.strip().lower() in ("1", "true", "yes")
    _log(f"=== 守护启动 sections={sections} headless={headless} "
         f"rounds={args.rounds} ===")

    expected = 0
    no_progress = 0
    for round_no in range(1, args.rounds + 1):
        before = _done(section_set)
        before_pending = _pending(section_set)
        returncode = _run_once(sections, headless)
        after = _done(section_set)
        after_pending = _pending(section_set)
        discovered = _expected(section_set)
        if discovered:
            expected = discovered
        target = expected
        _log(f"[round {round_no}/{args.rounds}] rc={returncode} "
             f"done {before}->{after}/{target} pending {before_pending}->{after_pending} "
             f"menus={expected}")
        if expected and after >= target and returncode == 0:
            _log("=== 全部目标页面完成 ===")
            return 0
        made_progress = after > before or after_pending < before_pending
        no_progress = 0 if made_progress else no_progress + 1
        if no_progress >= 3:
            _log("=== 连续 3 轮无进展，停止并保留现场 ===")
            break
        if round_no < args.rounds:
            time.sleep(args.sleep)
    else:
        _log("=== 达到最大轮次，停止 ===")
    _log(f"=== 未全部完成 done={_done(section_set)}/{expected} ===")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
