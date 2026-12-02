"""扫描动作授权、稳定目标 ID 与扫描预算。

自动探索只执行 probe 动作；保存、删除等写操作必须由 flows.yaml 显式声明。
"""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import yaml

AI_SCAN = Path(__file__).resolve().parents[1]
POLICY_FILE = AI_SCAN / "config" / "policy.yaml"

_CLOSE_TEXTS = {"取消", "关闭", "我知道了", "返回", "上一步"}
_SCENARIO_WORDS = (
    "提交", "保存", "确定", "确认", "发送", "支付", "删除", "审核", "审批",
    "批量", "停课", "结课", "退课", "转课", "续费", "上架", "下架", "发布",
)
_PROBE_EXACT = {
    "新增", "添加", "新建", "创建", "编辑", "修改", "查看", "详情", "展开",
    "搜索", "查询", "筛选", "重置", "下一步", "导入", "上传",
}
_PROBE_WORDS = (
    "新增", "添加", "新建", "创建", "编辑", "修改", "查看", "详情",
)


@dataclass(frozen=True)
class ActionDecision:
    mode: str
    reason: str


class ActionPolicy:
    """从 policy.yaml 加载授权；环境变量只能扩大主机白名单和写操作开关。"""

    def __init__(self, data: dict, entry_url: str = ""):
        self.data = data
        self.entry_url = entry_url
        self.allowed_hosts = {
            str(host).strip().lower()
            for host in (data.get("allowed_hosts") or []) if str(host).strip()
        }
        extra = os.getenv("AI_SCAN_ALLOWED_HOSTS", "")
        self.allowed_hosts.update(
            host.strip().lower() for host in extra.split(",") if host.strip()
        )
        limits = data.get("limits") or {}
        self.max_depth = int(limits.get("max_depth", 2))
        self.max_actions = int(limits.get("max_actions_per_view", 25))
        self.page_seconds = int(limits.get("page_action_seconds", 120))
        self.table_rows = int(limits.get("table_rows", 10))
        self.action_timeout_ms = int(limits.get("action_timeout_ms", 5000))
        if self.max_depth < 0 or self.max_actions < 1 or self.page_seconds < 1:
            raise ValueError("policy limits 必须为正数，max_depth 可以为 0")
        if self.table_rows < 1:
            raise ValueError("policy limits.table_rows 必须大于 0")

    @classmethod
    def load(cls, entry_url: str = "") -> "ActionPolicy":
        if POLICY_FILE.is_file():
            try:
                with POLICY_FILE.open(encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
            except (OSError, yaml.YAMLError) as e:
                raise ValueError(f"policy.yaml 读取失败: {e}") from e
        else:
            data = {"version": 1, "allowed_hosts": [], "limits": {}}
        if not isinstance(data, dict):
            raise ValueError("policy.yaml 根节点必须是对象")
        return cls(data, entry_url)

    @property
    def environment_allowed(self) -> bool:
        host = (urlparse(self.entry_url).hostname or "").lower()
        return bool(host and host in self.allowed_hosts)

    @property
    def mutations_allowed(self) -> bool:
        enabled = os.getenv("AI_SCAN_ALLOW_MUTATIONS", "").strip().lower()
        return self.environment_allowed and enabled in {"1", "true", "yes"}

    def decision(self, action: dict, source_view: str) -> ActionDecision:
        kind = str(action.get("kind") or "")
        text = str(action.get("text") or "").strip()
        if action.get("disabled"):
            return ActionDecision("disabled", "元素处于禁用状态")
        if kind == "dropdown_trigger" or text in _CLOSE_TEXTS:
            return ActionDecision("close", "关闭或导航辅助动作不重复探索")
        target = target_id(source_view, action)
        override = str((self.data.get("overrides") or {}).get(target) or "").strip()
        if override in {"probe", "scenario", "manual", "close"}:
            return ActionDecision(override, f"policy.yaml 显式覆盖为 {override}")
        if text in _PROBE_EXACT:
            return ActionDecision("probe", "明确的打开、查询或视图切换动作")
        if any(word in text for word in _SCENARIO_WORDS):
            return ActionDecision("scenario", "可能产生业务写入，需要显式 flow")
        if any(word in text for word in _PROBE_WORDS):
            return ActionDecision("probe", "按打开视图动作探索")
        return ActionDecision("manual", "无法安全推断动作类型")


def target_id(source_view: str, action: dict) -> str:
    """生成跨轮稳定目标 ID；行号不参与，避免同名行动作重复探索。"""
    raw = "|".join(str(value or "") for value in (
        source_view,
        action.get("kind"),
        action.get("text"),
        action.get("locator"),
        action.get("trigger"),
    ))
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return f"target:{digest}"


def validate_write_patterns(patterns: list[str]) -> None:
    import re
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as e:
            raise ValueError(f"非法写接口匹配规则 {pattern!r}: {e}") from e
