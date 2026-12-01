# -*- coding: utf-8 -*-
"""把统一身份认证登录页拆开看：表单、脚本、验证码、密码加密方式。只读。"""
import http.cookiejar
import re
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
SVC = "http://jwzx.cqupt.edu.cn/tysfrz/index.php"
URL = ("https://ids.cqupt.edu.cn/authserver/login?service="
       + urllib.parse.quote(SVC, safe=""))

jar = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
op.addheaders = [("User-Agent", UA)]
html = op.open(URL, timeout=20).read().decode("utf-8", "replace")

print(f"页面长度 {len(html)}")

# 1) 表单
for m in re.finditer(r"<form[^>]*>", html, re.I):
    print("\n[表单]", m.group(0))

# 2) 所有 input
print("\n[输入框]")
for m in re.finditer(r"<input[^>]*>", html, re.I):
    tag = m.group(0)
    name = re.search(r'name\s*=\s*"([^"]*)"', tag)
    typ = re.search(r'type\s*=\s*"([^"]*)"', tag)
    if name:
        print(f"  {name.group(1):16s} type={typ.group(1) if typ else '?':10s} "
              f"id={(re.search(chr(39)+'id'+chr(39), tag) or [''])[0]}")

# 3) 验证码相关
print("\n[验证码]")
for m in re.finditer(r".{0,80}(captcha|checkCode|verifyCode|验证码).{0,80}", html, re.I):
    s = re.sub(r"\s+", " ", m.group(0)).strip()
    if s:
        print("  ", s[:150])

# 4) 引入的脚本
print("\n[脚本]")
for m in re.finditer(r'<script[^>]*src="([^"]+)"', html, re.I):
    print("  ", m.group(1))

# 5) 密码加密线索
print("\n[密码处理]")
for kw in ("passwordText", "encrypt", "RSA", "publicKey", "JSEncrypt", "sm2", "aes"):
    hits = [m.start() for m in re.finditer(kw, html, re.I)]
    if hits:
        print(f"  {kw}: {len(hits)} 处")
        for h in hits[:2]:
            s = re.sub(r"\s+", " ", html[max(0, h - 100):h + 150])
            print("     ...", s.strip()[:220])
