# -*- coding: utf-8 -*-
"""快速探测校内几个系统的登录形态（只读，不提交任何账号）。"""
import http.cookiejar
import re
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")

PW_RE = re.compile(r"type\s*=\s*[\"']?password", re.I)
CAP_RE = re.compile(r"captcha|checkCode|verifyCode|验证码", re.I)
TITLE_RE = re.compile(r"<title>(.*?)</title>", re.S | re.I)


def probe(url, label):
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", UA)]
    try:
        r = op.open(url, timeout=15)
        html = r.read().decode("utf-8", "replace")
        m = TITLE_RE.search(html)
        title = m.group(1).strip()[:50] if m else "（无标题）"
        print(f"--- {label}")
        print(f"    最终 URL : {r.geturl()}")
        print(f"    长度     : {len(html)}")
        print(f"    标题     : {title}")
        print(f"    有密码框 : {bool(PW_RE.search(html))}")
        print(f"    有验证码 : {bool(CAP_RE.search(html))}")
    except Exception as e:
        print(f"--- {label}: 失败 {type(e).__name__}: {e}")


if __name__ == "__main__":
    probe("https://jwzx.cqupt.edu.cn/login.php", "教务 login.php")
    probe("http://lms.tc.cqupt.edu.cn/user/index", "学在重邮 lms")
    probe("https://jw.cqupt.edu.cn/", "新教务 jw")
