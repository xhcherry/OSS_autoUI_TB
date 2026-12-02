import shutil
import subprocess
import sys
from pathlib import Path

# 将项目根目录放入 sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from qa_platform.backend import create_app
from qa_platform.backend.config import WEB_DIR

app = create_app()

BANNER = "=" * 60
HOST = "0.0.0.0"
PORT = 5000


def ensure_frontend_built() -> None:
    """确保 Vue 前端构建产物存在。

    web/dist 缺失时自动执行 npm install + npm run build。
    设置 PLATFORM_SKIP_BUILD=1 可跳过自动构建。
    """
    import os

    if os.environ.get("PLATFORM_SKIP_BUILD") == "1":
        return
    dist_index = WEB_DIR / "dist" / "index.html"
    if dist_index.exists() or not (WEB_DIR / "package.json").exists():
        return

    npm = shutil.which("npm") or shutil.which("npm.cmd")
    if not npm:
        print("[WARN] 未检测到 Node.js，跳过前端构建（界面将不可用，API 正常）")
        print("       安装 Node.js 20.19+（20 系列）或 22.12+ 后重新启动即可自动构建 Vue3 前端")
        return

    print(BANNER)
    print("[BUILD] 首次启动：正在构建 Vue3 前端（约 1-2 分钟）...")
    print(BANNER)
    is_win = sys.platform == "win32"
    try:
        install_cmd = [npm, "ci"] if (WEB_DIR / "package-lock.json").exists() else [npm, "install"]
        subprocess.run(install_cmd, cwd=WEB_DIR, check=True, shell=is_win)
        subprocess.run([npm, "run", "build"], cwd=WEB_DIR, check=True, shell=is_win)
        print("[BUILD] 前端构建完成")
    except subprocess.CalledProcessError as e:
        print(f"[WARN] 前端构建失败（{e}），界面将不可用，API 正常")


if __name__ == "__main__":
    ensure_frontend_built()

    if "--dev" in sys.argv:
        print(BANNER)
        print("[DEV] QA Platform — http://127.0.0.1:5000")
        print("      前端热更新: cd qa_platform/web && npm run dev (端口 5173)")
        print(BANNER)
        app.run(host=HOST, port=PORT, debug=True)
    else:
        try:
            from waitress import serve

            print(BANNER)
            print(f"[PROD] QA Platform (Waitress) — http://0.0.0.0:{PORT}")
            print(BANNER)
            serve(app, host=HOST, port=PORT, threads=16)
        except ImportError:
            print("[WARN] Waitress 未安装，回退到 Flask 开发服务器")
            app.run(host=HOST, port=PORT, debug=False)
