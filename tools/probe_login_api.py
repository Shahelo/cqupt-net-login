# -*- coding: utf-8 -*-
"""试探新版 Dr.COM 4.x 门户的登录接口（只用假账号，不会影响真实会话）。"""
import base64
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
IP = "10.20.243.141"
MAC = "c0bfbe472e36"
ACIP = "192.168.200.1"
ACNAME = "NE40E-X16A"


def b64(s):
    return base64.b64encode(s.encode()).decode()


def show(label, req):
    try:
        r = urllib.request.urlopen(req, timeout=12)
        body = r.read()
        code = r.status
    except urllib.error.HTTPError as e:
        body = e.read() or b""
        code = e.code
    except Exception as e:
        print(f"- {label}: 连接失败 {type(e).__name__}: {e}")
        return
    text = body.decode("utf-8", "replace")
    print(f"- {label}: HTTP {code}, {len(body)} 字节")
    print(f"    {text[:180].strip()[:180]}")


def get(label, url):
    show(label, urllib.request.Request(url, headers={"User-Agent": UA}))


def post(label, url, fields):
    data = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    show(label, req)


print("=== A. /eportal/portal/login（新架构，参数 base64 + MAC 大写）===")
q = urllib.parse.urlencode({
    "user_account": "0000000000",
    "user_password": "x",
    "wlan_user_ip": b64(IP),
    "wlan_user_ipv6": "",
    "wlan_user_mac": MAC.upper(),
    "wlan_ac_ip": b64(ACIP),
    "wlan_ac_name": ACNAME,
    "jsVersion": "4.X",
    "login_method": "1",
    "callback": "dr1003",
    "v": "1234",
})
get("A1 :803/eportal/portal/login", f"http://192.168.200.2:803/eportal/portal/login?{q}")
get("A2 :801/eportal/portal/login", f"http://192.168.200.2:801/eportal/portal/login?{q}")

print("\n=== B. ACSetting 旁路协议（页面里写的那套）===")
post("B1 :801/?c=ACSetting&a=Login&url=drappall",
     f"http://192.168.200.2:801/eportal/?c=ACSetting&a=Login&url=drappall",
     {"DDDDD": "0000000000", "upass": "x"})
post("B2 :80/?c=ACSetting&a=Login&url=drappall",
     "http://192.168.200.2/eportal/?c=ACSetting&a=Login&url=drappall",
     {"DDDDD": "0000000000", "upass": "x"})

print("\n=== C. 老接口（当前代码用的，已知 500）===")
q2 = urllib.parse.urlencode({
    "c": "Portal", "a": "login", "login_method": "1",
    "user_account": ",0,0000000000@telecom", "user_password": "x",
    "wlan_user_ip": IP, "wlan_user_mac": MAC,
    "wlan_ac_ip": ACIP, "wlan_ac_name": ACNAME,
    "jsVersion": "3.3.3", "callback": "dr1003", "v": "1",
})
get("C1 :801/eportal/?c=Portal&a=login", f"http://192.168.200.2:801/eportal/?{q2}")
