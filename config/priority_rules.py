"""优先级规则：目录级强制优先级，供 pytest 收集期与 qa_platform scanner 共用。

用例文件里的 p0-p3 marker 仍是普通写法，但命中下列前缀时统一以规则值为准；
调整规则只改本模块，避免测试运行与平台展示各写一份。
"""
from __future__ import annotations

PRIORITY_MARKERS = ("p0", "p1", "p2", "p3")

# nodeid / 用例文件相对项目根的路径前缀（统一 / 分隔）
# 示例：_LOW_PRIORITY_PREFIXES = ("tests/po/admin/",)
_LOW_PRIORITY_PREFIXES: tuple[str, ...] = ()


def forced_priority(path: str) -> str:
    """返回目录级强制优先级；未命中返回空串（沿用用例自身 marker）。"""
    normalized = path.replace("\\", "/")
    if _LOW_PRIORITY_PREFIXES and normalized.startswith(_LOW_PRIORITY_PREFIXES):
        return "p3"
    return ""
