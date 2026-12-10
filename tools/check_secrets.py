# -*- coding: utf-8 -*-
"""排查本工具的所有产出物里是否残留真实账号/密码。

查找串从本机配置里取（含 DPAPI 解密后的明文密码），只在内存里比对，
**不会打印任何凭据**，只输出命中次数和文件位置。
"""
import io
import os
import subprocess
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import cqupt_login as c  # noqa: E402

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKIP_DIRS = {".git", "dist", "__pycache__", ".build", "build", ".selftest-home",
             ".watchtest-home", "_internal", "node_modules"}


def needles():
    cfg = c.load_config()
    acct = (cfg.get("username") or "").strip()
    pw = c.get_password(cfg) or ""
    out = []
    if acct:
        out.append(("账号", acct.encode()))
    if pw:
        out.append(("密码", pw.encode()))
    return out, acct, bool(pw)


def scan_bytes(label, data, pats, where):
    hits = []
    for name, pat in pats:
        if pat and pat in data:
            hits.append(f"{where}: {name}")
    return hits


def scan_file(label, path, pats):
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception:
        return []
    try:
        where = os.path.relpath(path, HERE)
    except ValueError:
        where = path
    return scan_bytes(label, data, pats, where)


def scan_tree(label, root, pats):
    hits = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            hits += scan_file(label, os.path.join(dirpath, fn), pats)
    return hits


def scan_zip(label, path, pats):
    hits = []
    if not os.path.exists(path):
        return [f"{label}: 文件不存在"]
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            try:
                data = z.read(info.filename)
            except Exception:
                continue
            hits += scan_bytes(label, data, pats, f"{os.path.basename(path)}!{info.filename}")
    return hits


def scan_git_history(pats):
    """扫所有历史提交的 blob —— 历史里一旦提交过就删不掉了，必须查。"""
    hits = []
    try:
        objs = subprocess.run(["git", "rev-list", "--all", "--objects"],
                              cwd=HERE, capture_output=True,
                              text=True, encoding="utf-8", errors="replace").stdout
    except Exception as e:
        return [f"git 历史扫描失败：{e}"]
    seen = set()
    for line in objs.splitlines():
        sha = line.split()[0]
        if sha in seen:
            continue
        seen.add(sha)
        try:
            data = subprocess.run(["git", "cat-file", "-p", sha], cwd=HERE,
                                  capture_output=True).stdout
        except Exception:
            continue
        parts = line.split(maxsplit=1)
        name = parts[1] if len(parts) > 1 else sha[:8]
        hits += scan_bytes("历史", data, pats, f"commit-obj:{name}")
    return hits, len(seen)


def main():
    pats, acct, has_pw = needles()
    print(f"查找串：账号 {'已取得' if acct else '无'}，密码 {'已取得(明文)' if has_pw else '无'}")
    print(f"账号长度 {len(acct)}，密码长度 {len(pats[-1][1]) if has_pw else 0}\n")

    all_hits = []

    print("【1】工作区文件")
    h = scan_tree("工作区", HERE, pats)
    print(f"    命中 {len(h)}")

    print("【2】发布用的 zip")
    h2 = scan_zip("zip", os.path.join(HERE, "重邮校园网助手.zip"), pats)
    print(f"    命中 {len(h2)}")

    print("【3】桌面上的 zip")
    desk = os.path.join(os.path.expanduser("~"), "Desktop")
    h3 = scan_zip("桌面zip", os.path.join(desk, "重邮校园网助手.zip"), pats)
    print(f"    命中 {len(h3)}")

    print("【4】E:\\重邮校园网助手 安装目录")
    h4 = scan_tree("安装目录", r"E:\重邮校园网助手", pats)
    print(f"    命中 {len(h4)}")

    print("【5】git 全部历史")
    h5, n = scan_git_history(pats)
    print(f"    扫描 {n} 个对象，命中 {len(h5)}")

    print("【6】%APPDATA% 里的调试残留")
    appdata = os.path.join(os.environ.get("APPDATA", ""), "CQUPT-Net", "debug")
    h6 = scan_tree("debug", appdata, pats) if os.path.isdir(appdata) else []
    print(f"    命中 {len(h6)}")

    all_hits = h + h2 + h3 + h4 + h5 + h6
    print("\n" + "=" * 56)
    if all_hits:
        print(f"❌ 发现 {len(all_hits)} 处残留：")
        for x in all_hits[:40]:
            print("   -", x)
        return 1
    print("✅ 全部干净：账号/密码都没有出现在任何产出物里")
    return 0


if __name__ == "__main__":
    sys.exit(main())
