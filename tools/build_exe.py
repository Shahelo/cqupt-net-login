# -*- coding: utf-8 -*-
"""
打包 exe 的完整脚本（推荐用这个，别直接敲 pyinstaller）。

为什么不用纯命令行：
  中文程序名经 cmd -> PyInstaller 传下去会被编码搞乱，
  实测会生成 `dist\\����У԰������` 这种乱码目录。
  所以这里先用纯 ASCII 名 CQUPTNetLogin 构建，构建完再用 Python
  改名成中文 —— Python 内部路径都是 Unicode，不会出这种问题。

用法：
    python tools/build_exe.py
"""
import os
import shutil
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEPS = os.path.join(ROOT, "build-deps", "libs")

APP_ASCII = "CQUPTNetLogin"
APP_NAME = "重邮校园网助手"
EXE_ASCII = APP_ASCII + ".exe"
EXE_NAME = APP_NAME + ".exe"
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, ".build")
ZIP_PATH = os.path.join(ROOT, APP_NAME + ".zip")


def ensure_deps():
    if os.path.isdir(os.path.join(DEPS, "PyInstaller")):
        return True
    print("[!] 没找到打包工具，先下载 PyInstaller …")
    sys.path.insert(0, HERE)
    import fetch_pyinstaller
    if fetch_pyinstaller.main() != 0:
        return False
    return os.path.isdir(os.path.join(DEPS, "PyInstaller"))


def ensure_icon():
    icon = os.path.join(ROOT, "icon.ico")
    if os.path.exists(icon):
        return icon
    print("[!] 生成图标 …")
    sys.path.insert(0, HERE)
    import make_icon
    cwd = os.getcwd()
    os.chdir(ROOT)
    try:
        make_icon.main()
    finally:
        os.chdir(cwd)
    return icon


def build(icon):
    sys.path.insert(0, DEPS)          # 让 PyInstaller 的依赖能被 import
    from PyInstaller.__main__ import run as pyi_run

    assets = os.path.join(ROOT, "assets")
    args = [
        "--noconfirm",
        "--clean",
        "--onedir",
        "--noconsole",
        "--name", APP_ASCII,
        "--icon", icon,
        "--distpath", DIST,
        "--workpath", BUILD,
        "--specpath", BUILD,
    ]
    if os.path.isdir(assets) and os.listdir(assets):
        # 吉祥物图片要一起打进去（exe 运行时从 sys._MEIPASS/assets 读）
        args += ["--add-data", f"{assets}{os.pathsep}assets"]
    else:
        print("[!] assets 目录是空的，界面里不会有吉祥物")
        print("    先跑：python tools\\prepare_assets.py")
    args.append(os.path.join(ROOT, "cqupt_login.py"))

    print("[1/3] 调用 PyInstaller …")
    try:
        pyi_run(args)
    except SystemExit as e:
        if e.code not in (0, None):
            print(f"[!] PyInstaller 退出码 {e.code}")
            return False
    return True


def rename_output():
    src_dir = os.path.join(DIST, APP_ASCII)
    dst_dir = os.path.join(DIST, APP_NAME)
    if not os.path.isdir(src_dir):
        print(f"[!] 找不到构建输出 {src_dir}")
        return False

    if os.path.isdir(dst_dir):
        shutil.rmtree(dst_dir)
    print("[2/3] 改中文名 …")
    os.rename(src_dir, dst_dir)

    src_exe = os.path.join(dst_dir, EXE_ASCII)
    if os.path.exists(src_exe):
        os.replace(src_exe, os.path.join(dst_dir, EXE_NAME))

    # 内部目录里也可能有同名文件，一并改掉（_internal 里没有，保险起见）
    for base, _dirs, files in os.walk(dst_dir):
        for name in files:
            if name == EXE_ASCII:
                os.replace(os.path.join(base, name),
                           os.path.join(base, EXE_NAME))
    return True


def make_zip():
    src_dir = os.path.join(DIST, APP_NAME)
    if os.path.exists(ZIP_PATH):
        os.remove(ZIP_PATH)
    print("[3/3] 打包 zip …")
    n = 0
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, _dirs, files in os.walk(src_dir):
            for name in files:
                full = os.path.join(base, name)
                z.write(full, os.path.relpath(full, src_dir))
                n += 1
    size = os.path.getsize(ZIP_PATH) / 1024 / 1024
    print(f"       {n} 个文件，{size:.1f} MB")
    return True


def main():
    if not ensure_deps():
        return 1
    icon = ensure_icon()

    if os.path.isdir(DIST):
        shutil.rmtree(DIST, ignore_errors=True)
    if os.path.isdir(BUILD):
        shutil.rmtree(BUILD, ignore_errors=True)

    if not build(icon):
        return 1
    if not rename_output():
        return 1
    if not make_zip():
        return 1

    print()
    print("完成：")
    print(f"  exe 目录  : {os.path.join(DIST, APP_NAME)}")
    print(f"  分享用 zip: {ZIP_PATH}")
    print("  注意：zip 里必须带上 _internal 整个文件夹，只拷 exe 跑不起来。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
