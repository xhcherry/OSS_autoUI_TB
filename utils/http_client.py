"""项目统一同步 HTTP 客户端工厂（基于 httpx）。

集中配置四段细粒度超时、连接池复用、传输层连接重试以及测试用 transport 注入，
避免各工具模块各自拼装底层 HTTP 细节。
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import httpx

DEFAULT_TIMEOUT = httpx.Timeout(connect=5.0, read=20.0, write=10.0, pool=5.0)
DEFAULT_LIMITS = httpx.Limits(
    max_connections=20,
    max_keepalive_connections=10,
    keepalive_expiry=30.0,
)
DEFAULT_RETRIES = 2


def create_http_client(
    *,
    base_url: str = "",
    auth: httpx.Auth | tuple[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: httpx.Timeout | float | None = None,
    limits: httpx.Limits | None = None,
    retries: int = DEFAULT_RETRIES,
    follow_redirects: bool = False,
    trust_env: bool = True,
    transport: httpx.BaseTransport | None = None,
    event_hooks: Mapping[str, list[Any]] | None = None,
) -> httpx.Client:
    """构造带连接池与连接级重试的同步 httpx.Client。

    transport 非空时（如单元测试传入 httpx.MockTransport）直接使用该传输层，
    不再额外包装 HTTPTransport；retries 仅作用于建连失败，不重试已发出的写请求。
    """
    effective_transport = transport or httpx.HTTPTransport(
        retries=retries,
        limits=limits or DEFAULT_LIMITS,
    )
    kwargs: dict[str, Any] = {
        "timeout": DEFAULT_TIMEOUT if timeout is None else timeout,
        "follow_redirects": follow_redirects,
        "trust_env": trust_env,
        "transport": effective_transport,
    }
    if base_url:
        kwargs["base_url"] = base_url
    if auth is not None:
        kwargs["auth"] = auth
    if headers:
        kwargs["headers"] = dict(headers)
    if event_hooks:
        kwargs["event_hooks"] = dict(event_hooks)
    return httpx.Client(**kwargs)
