"""平台多环境档案配置。

切换原理：config/settings.py 的 load_dotenv() 默认不覆盖已存在的环境变量，
因此 executor 启动 pytest 子进程前，将目标环境的变量注入子进程 env 即可生效，
测试代码与 .env 均无需改动。

注意：
- vars 值为空字符串表示"显式清空"该变量（例如清空账号池使其回退到单账号）。
- 其余未在 vars 中出现的变量沿用 .env 中的值。
"""

# 环境档案：key -> {label, vars}
# 请按实际测试环境维护 URL 与账号（或留空 vars 沿用 .env 配置）
ENV_PROFILES: dict[str, dict] = {
    "default": {
        "label": "默认环境 (.env)",
        "vars": {},
    },
    "staging": {
        "label": "预发环境 (示例)",
        "vars": {
            # "BASE_URL": "https://staging.example.com/#/login",
            # "USERNAME": "staging_user",
            # "PASSWORD": "staging_password",
            # "ADMIN_BASE_URL": "https://admin-staging.example.com/#/login",
            # "ADMIN_USERNAME": "staging_admin",
            # "ADMIN_PASSWORD": "staging_admin_password",
        },
    },
    "prod": {
        "label": "线上环境 (示例)",
        "vars": {
            # "BASE_URL": "https://prod.example.com/#/login",
            # "USERNAME": "prod_user",
            # "PASSWORD": "prod_password",
        },
    },
}

# 默认环境 key（前端未指定时使用）
DEFAULT_ENV: str = "default"


def get_env_vars(env_key: str) -> dict[str, str]:
    """返回目标环境的环境变量字典。"""
    profile = ENV_PROFILES.get(env_key) or ENV_PROFILES[DEFAULT_ENV]
    return dict(profile["vars"])


def resolve_env_key(env_key: str | None) -> str:
    """将请求传入的 env 规范化为合法环境 key，非法或为空时回退默认环境。"""
    if env_key and env_key in ENV_PROFILES:
        return env_key
    return DEFAULT_ENV
