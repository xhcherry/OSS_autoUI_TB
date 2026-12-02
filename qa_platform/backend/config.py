import os
from pathlib import Path

# ── 项目根目录：以 config.py 为锚点向上查找 pyproject.toml + tests/ ──
_CONFIG_FILE = Path(__file__).resolve()
_PLATFORM_DIR = _CONFIG_FILE.parent.parent  # qa_platform/ 目录

_PROJECT_ROOT = _PLATFORM_DIR.parent  # 默认回退值
for parent in _PLATFORM_DIR.parents:
    if (parent / "pyproject.toml").exists() and (parent / "tests").is_dir():
        _PROJECT_ROOT = parent.resolve()
        break

PROJECT_ROOT: Path = _PROJECT_ROOT

# ── 路径常量 ──
PLATFORM_DIR: Path = PROJECT_ROOT / "qa_platform"
# Vue3 + Vite 前端工程与构建产物（Flask 托管的唯一前端）
WEB_DIR: Path = PLATFORM_DIR / "web"
WEB_DIST_DIR: Path = WEB_DIR / "dist"
DB_PATH: Path = PLATFORM_DIR / "platform.db"
REPORT_ROOT: Path = PROJECT_ROOT / "report"
LOGS_DIR: Path = REPORT_ROOT / "logs"
# 每个任务独立的 pytest --basetemp 父目录（任务结束即删除子目录）
TMP_ROOT: Path = REPORT_ROOT / "tmp"

# 确保必要的目录存在（pytest --basetemp 不会创建父目录）
LOGS_DIR.mkdir(parents=True, exist_ok=True)
TMP_ROOT.mkdir(parents=True, exist_ok=True)

# ── 平台配置 ──
MAX_CONCURRENCY: int = int(os.environ.get("PLATFORM_MAX_CONCURRENCY", "2"))
