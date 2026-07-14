"""
EmbView 一键打包脚本（Windows / macOS / Linux）

用法：
    python build.py            # 默认打包
    python build.py --onefile  # 打包成单文件（启动稍慢但分发方便）
    python build.py --no-pkg   # 仅安装 PyInstaller 不执行打包
"""
import os
import sys
import shutil
import subprocess
import platform
from pathlib import Path

ROOT = Path(__file__).parent.resolve()


def run(cmd, **kwargs):
    """执行命令并打印"""
    print(f"\n>>> {' '.join(cmd) if isinstance(cmd, list) else cmd}\n")
    return subprocess.run(cmd, shell=isinstance(cmd, str), check=True, **kwargs)


def check_pyinstaller():
    try:
        import PyInstaller
        print(f"✅ PyInstaller 已安装: {PyInstaller.__version__}")
        return True
    except ImportError:
        print("⚠️  PyInstaller 未安装")
        return False


def install_pyinstaller():
    print("📦 安装 PyInstaller ...")
    pip = [sys.executable, "-m", "pip", "install", "pyinstaller", "-i",
           "https://pypi.tuna.tsinghua.edu.cn/simple", "--no-cache-dir"]
    run(pip)


def clean_build_dirs():
    """清理旧的打包产物"""
    print("🧹 清理旧产物 ...")
    for d in ["build", "dist", "__pycache__"]:
        path = ROOT / d
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    # 清理 backend 子目录的缓存
    for path in ROOT.rglob("__pycache__"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def build(onefile=False):
    """执行打包"""
    print(f"\n🚀 开始打包（{'单文件' if onefile else '单目录'}模式）\n")

    args = ["pyinstaller", "EmbView.spec", "--clean", "--noconfirm"]
    run(args, cwd=ROOT)

    # 复制 .env.example 到输出目录
    out_dir = ROOT / "dist" / "EmbView"
    if (ROOT / ".env.example").exists():
        shutil.copy2(ROOT / ".env.example", out_dir / ".env.example")
    if (ROOT / ".env").exists():
        shutil.copy2(ROOT / ".env", out_dir / ".env")

    # 输出位置
    system = platform.system()
    if system == "Windows":
        exe_path = out_dir / "EmbView.exe"
    else:
        exe_path = out_dir / "EmbView"

    print("\n" + "=" * 60)
    print(f"  ✅ 打包完成！")
    print(f"  📦 输出目录: {out_dir}")
    print(f"  🚀 可执行文件: {exe_path}")
    if exe_path.exists():
        size_mb = sum(f.stat().st_size for f in out_dir.rglob('*') if f.is_file()) / 1024 / 1024
        print(f"  💾 总体积: {size_mb:.1f} MB")
    print("=" * 60)
    print(f"\n运行方式：")
    print(f"  - 直接双击 {exe_path.name}")
    print(f"  - 或在终端执行: {exe_path}")
    print(f"\n首次运行会自动打开浏览器，访问 http://localhost:8000")


def main():
    onefile = "--onefile" in sys.argv
    no_pkg = "--no-pkg" in sys.argv

    if not check_pyinstaller():
        install_pyinstaller()

    if no_pkg:
        print("\n✅ PyInstaller 已就绪，跳过打包")
        return

    clean_build_dirs()
    build(onefile=onefile)


if __name__ == "__main__":
    main()
