"""测试运行结束的通知编排：企微群摘要。

从 tests/conftest.py 下沉的编排逻辑：conftest 只保留 pytest hook 声明，
统计过滤、通道推送与日志输出全部内聚在此。
"""
from config.settings import Config
from utils.wecom_notifier import WeComNotifier, build_test_report_markdown


def collect_group_stats(stats: dict, group: str | None, failed_tests: list[dict]) -> dict:
    """按分组过滤本次统计（group=None 表示不过滤，返回全量）。

    依赖 report.keywords 中的组 marker（与严重级别统计同一机制）；
    失败明细按 failed_tests 元素的 groups 字段过滤。
    """
    result = {
        "total": 0, "passed": 0, "failed": 0, "skipped": 0, "error": 0,
        "severity_failures": {"p0": 0, "p1": 0, "p2": 0, "p3": 0},
        "failures": [],
    }
    seen: set[str] = set()
    for category in ("passed", "failed", "skipped", "error"):
        for report in stats.get(category, []):
            if not hasattr(report, "keywords"):
                continue  # 跳过 CollectReport 等非 TestReport 对象
            if report.nodeid in seen:
                continue
            if group is not None and group not in report.keywords:
                continue
            seen.add(report.nodeid)
            result[category] += 1
            if category in ("failed", "error"):
                for sev in result["severity_failures"]:
                    if sev in report.keywords:
                        result["severity_failures"][sev] += 1
                        break

    for item in failed_tests:
        if group is None or group in item.get("groups", []):
            result["failures"].append(item)

    result["total"] = result["passed"] + result["failed"] + result["skipped"] + result["error"]
    return result


class RunNotifier:
    """运行结束通知器：持有本次运行的上下文，notify() 触发各通道推送。

    write_line 为日志输出回调（conftest 传 terminalreporter.write_line），
    failed_tests 为失败用例明细（含 groups 字段），duration / report_dir_name
    为本次运行耗时与 allure 结果目录名。
    """

    def __init__(self, write_line, failed_tests: list[dict],
                 duration: float, report_dir_name: str):
        self._write_line = write_line
        self._failed_tests = failed_tests
        self._duration = duration
        self._report_dir_name = report_dir_name

    def notify(self, stats: dict) -> None:
        """按开关推送企微群摘要。"""
        if Config.WECOM_NOTIFY and Config.WECOM_WEBHOOK_URL:
            self._notify_wecom(stats)

    def _notify_wecom(self, stats: dict) -> None:
        """推送企微群机器人摘要（全量统计，不分组）。"""
        data = collect_group_stats(stats, None, self._failed_tests)
        markdown = build_test_report_markdown(
            total=data["total"],
            passed=data["passed"],
            failed=data["failed"],
            skipped=data["skipped"],
            error=data["error"],
            severity_failures=data["severity_failures"],
            duration_seconds=self._duration,
            report_dir=self._report_dir_name,
        )
        try:
            WeComNotifier(Config.WECOM_WEBHOOK_URL).send_markdown(markdown)
            self._write_line("\n[WeCom] 测试报告已推送至企业微信群机器人\n")
        except Exception as e:
            self._write_line(f"\n[WeCom] 推送测试报告失败: {e}\n")
