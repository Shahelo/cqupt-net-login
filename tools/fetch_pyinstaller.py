# -*- coding: utf-8 -*-
"""
把 PyInstaller 及其依赖下到本地并解压（绕开 pip）。

为什么不用 pip：这个目录在受限沙箱里跑 pip 时，pip 往临时目录写
`*.whl.metadata` 会被 ACL 拒绝（PermissionError WinError 5）。
改成本脚本：urllib 直接下 wheel，zipfile 直接解压，全程标准库。

用法：
    python tools/fetch_pyinstaller.py

成功后 PYTHONPATH 指向 build-deps\\libs 就能 `python -m PyInstaller`。
"""
import json
import os
import sys
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WHEEL_DIR = os.path.join(ROOT, "build-deps", "wheels")
LIB_DIR = os.path.join(ROOT, "build-deps", "libs")

# 包名 -> 挑选 wheel 的偏好（pyinstaller 自己的 wheel 带平台标记）
DEPS = [
    ("pyinstaller", ("win_amd64",)),
    ("pyinstaller-hooks-contrib", ("none-any",)),
    ("altgraph", ("none-any",)),
    ("packaging", ("none-any",)),
    ("pefile", ("none-any",)),
    ("pywin32-ctypes", ("none-any",)),
    ("setuptools", ("none-any",)),
]


def pick_wheel(files, prefer):
    cands = [f for f in files if f["filename"].endswith(".whl")]
    # 先按偏好匹配平台标记，再退化为任意 wheel
    for tag in prefer:
        hit = [f for f in cands if tag in f["filename"]]
        if hit:
            return hit[-1]
    return cands[-1] if cands else None


def download(url, dest):
    if os.path.exists(dest):
        print(f"  已存在，跳过 {os.path.basename(dest)}")
        return dest
    req = urllib.request.Request(url, headers={"User-Agent": "cqupt-net-build/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        f.write(r.read())
    print(f"  下载 {os.path.basename(dest)} ({os.path.getsize(dest) // 1024} KB)")
    return dest


def main():
    os.makedirs(WHEEL_DIR, exist_ok=True)
    os.makedirs(LIB_DIR, exist_ok=True)

    wheels = []
    for name, prefer in DEPS:
        print(f"解析 {name} …")
        url = f"https://pypi.org/pypi/{name}/json"
        req = urllib.request.Request(url, headers={"User-Agent": "cqupt-net-build/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            meta = json.load(r)
        w = pick_wheel(meta["urls"], prefer)
        if not w:
            print(f"  !! {name} 没有找到 wheel")
            return 1
        wheels.append(download(w["url"], os.path.join(WHEEL_DIR, w["filename"])))

    print("解压到 build-deps\\libs …")
    for path in wheels:
        with zipfile.ZipFile(path) as z:
            z.extractall(LIB_DIR)
        print(f"  {os.path.basename(path)}")

    print(f"\n完成。运行方式：\n  set PYTHONPATH={LIB_DIR}\n  python -m PyInstaller --version")
    return 0


if __name__ == "__main__":
    sys.exit(main())

