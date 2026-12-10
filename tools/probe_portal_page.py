# -*- coding: utf-8 -*-
"""看现在门户页 a79.htm 的结构：引用了哪些脚本、表单怎么提交。只读。"""
import re
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

SRC_RE = re.compile(r"""<script[^>]*src\s*=\s*["']?([^"'\s>]+)""", re.I)
FORM_RE = re.compile(r"<form[^>]*>", re.I)


def main():
    req = urllib.request.Request("http://192.168.200.2/a79.htm",
                                 headers={"User-Agent": UA})
    html = urllib.request.urlopen(req, timeout=12).read().decode("gbk", "replace")
    print(f"页面长度 {len(html)}")
    print("\n=== 引用的脚本 ===")
    for m in SRC_RE.finditer(html):
        print("  ", m.group(1))

    print("\n=== 表单 ===")
    for m in FORM_RE.finditer(html):
        print("  ", m.group(0)[:180])

    print("\n=== 关键变量 ===")
    for kw in ("Gno=", "portalver", "zxopt=", "vlanid", "ss5=", "jsVersion"):
        m = re.search(re.escape(kw) + r"[^;\n]{0,60}", html)
        if m:
            print("  ", m.group(0)[:120])

    print("\n=== 提交相关片段 ===")
    for kw in ("ee(", "document.f1", ".submit(", "action="):
        for m in re.finditer(re.escape(kw), html):
            seg = re.sub(r"\s+", " ", html[max(0, m.start() - 80):m.start() + 140])
            print(f"  [{kw}] ...{seg}...")
            break


if __name__ == "__main__":
    main()
