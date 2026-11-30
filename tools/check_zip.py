# -*- coding: utf-8 -*-
"""
发布前自检：确认分享包里没有你的账号密码。

设计原则：本脚本**不写死任何个人信息**（否则它自己就成了泄露源）。
运行时去读 %APPDATA%\\CQUPT-Net\\config.json，把你真实的账号取出来当搜索词。

分级：
  致命  DPAPI 密文特征（AQAAANCMnd8）、真实账号 —— 出现即视为泄露，退出码 2
  提示  password_enc 这类**配置字段名** —— 源码里本来就有，不算泄露

用法：
    python tools/check_zip.py                  # 检查 重邮校园网助手.zip
    python tools/check_zip.py 别的.zip          # 检查指定 zip
    python tools/check_zip.py --dir .           # 检查整个目录（发源码前用）
"""
import json
import os
import sys
import zipfile

CRITICAL = [b"AQAAANCMnd8"]                        # DPAPI 密文固定开头
INFO_ONLY = [b"password_enc", b"password_plain"]   # 配置字段名，正常

SUSPECT_EXT = (".json", ".log", ".ini", ".pcap", ".key", ".db")
SKIP_DIRS = {"dist", "build-deps", "__pycache__", ".git",
             ".selftest-home", ".watchtest-home"}
SELF_REL = os.path.join("tools", "check_zip.py")


def personal_needles():
    """从本机配置读真实账号当搜索词。"""
    path = os.path.join(os.environ.get("APPDATA", ""), "CQUPT-Net", "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            user = (json.load(f).get("username") or "").strip()
    except Exception:
        return []
    return [user.encode("utf-8")] if len(user) >= 4 else []


def scan(data, needles):
    return [n.decode("utf-8", "replace") for n in needles if n and n in data]


def check_zip(path, needles):
    hits, suspects, infos = [], [], []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        for name in names:
            if name.endswith("/"):
                continue
            if name.lower().endswith(SUSPECT_EXT):
                suspects.append(name)
            data = z.read(name)
            hits += [(name, s) for s in scan(data, needles)]
            infos += scan(data, INFO_ONLY)
    n = len([x for x in names if not x.endswith("/")])
    print(f"压缩包: {path}")
    print(f"条目数: {n}")
    print(f"顶层  : {sorted({x.split('/')[0] for x in names})}")
    return hits, suspects, infos


def check_dir(root, needles):
    hits, suspects, infos = [], [], []
    total = 0
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, root)
            if rel == SELF_REL:
                continue          # 扫描器自己必然含搜索词，跳过
            total += 1
            if name.lower().endswith(SUSPECT_EXT):
                suspects.append(rel)
            try:
                with open(full, "rb") as f:
                    data = f.read()
            except OSError:
                continue
            hits += [(rel, s) for s in scan(data, needles)]
            infos += scan(data, INFO_ONLY)
    print(f"目录: {root}")
    print(f"文件数: {total}")
    return hits, suspects, infos


def report(hits, suspects, infos):
    print()
    if infos:
        print(f"提示：源码里出现配置字段名 {sorted(set(infos))}，属正常。")
    print(f"可疑文件（配置/日志类）: {suspects or '无'}")
    print()
    if hits:
        print("!!! 命中敏感内容（这个不能发）：")
        for name, needle in hits[:50]:
            print(f"     {name}  <-  {needle!r}")
        return 2
    print("结果：干净 —— 没有账号、没有 DPAPI 密文、没有凭据数据。")
    return 0


def main():
    args = sys.argv[1:]
    personal = personal_needles()
    if not personal:
        print("（提示：没读到本机配置，只做了通用特征检查）")
    needles = CRITICAL + personal

    if args and args[0] == "--dir":
        hits, suspects, infos = check_dir(args[1] if len(args) > 1 else ".", needles)
    else:
        path = args[0] if args else "重邮校园网助手.zip"
        if not os.path.exists(path):
            print(f"找不到 {path}")
            return 1
        hits, suspects, infos = check_zip(path, needles)
    return report(hits, suspects, infos)


if __name__ == "__main__":
    sys.exit(main())
