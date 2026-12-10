# -*- coding: utf-8 -*-
"""
本地假门户 —— 按重邮真实协议模拟，用来离线验证 cqupt_login.py。

模拟的行为（都是实测到的）：
  1. 未认证时任何请求被重定向到 a79.htm?wlanuserip=...&wlanacname=...&wlanacip=...&mac=...
  2. a79.htm 收 POST 表单也能认证（返回 Dr.COM 的「认证成功页」page.run(3)）
  3. :801/eportal/?c=Portal&a=login 是正经的门户协议接口，返回 JSONP
     dr1234({"result":"1"}) 成功 / {"result":"0","ret_code":"1"} 密码错
  4. 认证成功后要过 auth_delay 秒网络才真正通（模拟 RADIUS -> AC 下发 ACL 慢）

用法：
  python mock_portal.py           # 监听 127.0.0.1:801
"""
import argparse
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_USER = "2024000001"
GOOD_PASS = "test123456"
GOOD_FULL = f",0,{GOOD_USER}@telecom"      # 门户要的完整账号（PC 前缀 + 后缀）

STATE = {
    "authed": False,
    "auth_at": 0.0,
    "auth_delay": 0.0,      # 认证生效延迟（秒）
    "hits": [],
}

PORTAL_QUERY = (
    "wlanuserip=10.20.1.23&wlanacname=NE40E-X16A"
    "&wlanacip=192.168.200.1&mac=aa:bb:cc:dd:ee:ff"
)

LOGIN_PAGE = """<html><head><meta charset="gbk"><title>Dr.COM</title>
<script>Gno=0000;</script></head>
<body><form name="f1" onsubmit="return ee(1)">
<input name="DDDDD"><input name="upass" type="password">
<input name="0MKKey" type="submit" value="登录">
</form></body></html>"""

SUCCESS_PAGE = """<html><head><meta charset="gb2312"><title>认证成功页</title>
<!--Dr.COMWebLoginID_3.htm-->
<script>
Gno=03;UID='2024000001@telecom           ';m=0;mcode="FFFF";
v4serip='192.168.200.2';v46ip='10.20.1.23';gid=3;
</script></head><body></body>
<script type="text/javascript">page.run(3);</script></html>"""


def _jsonp(cb, obj, code=200):
    import json
    return f'{cb}({json.dumps(obj, ensure_ascii=False)})'.encode("utf-8"), code


def now_authed():
    """认证是否已生效（考虑延迟）。"""
    if not STATE["authed"]:
        return False
    return time.time() - STATE["auth_at"] >= STATE["auth_delay"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *a):
        pass

    def _send(self, code, body=b"", ctype="text/html; charset=gbk", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _portal_redirect(self):
        self._send(302, b"", headers={"Location": f"/a79.htm?{PORTAL_QUERY}"})

    def _query(self):
        p = urllib.parse.urlsplit(self.path)
        return p.path, {k: v[0] for k, v in urllib.parse.parse_qs(p.query).items()}

    # ------------------------------------------------------------------
    def do_GET(self):
        path, q = self._query()
        STATE["hits"].append(("GET", self.path))

        if path == "/generate_204":
            if now_authed():
                self._send(204, b"")
            else:
                self._portal_redirect()
            return

        if path == "/a79.htm":
            self._send(200, (SUCCESS_PAGE if now_authed() else LOGIN_PAGE).encode("gbk"))
            return

        if path in ("/eportal/", "/eportal"):
            self._eportal(q)
            return

        self._portal_redirect()

    def _eportal(self, q):
        cb = q.get("callback") or "dr1003"
        action = q.get("a", "")
        if action == "login":
            account = q.get("user_account", "")
            password = q.get("user_password", "")
            if account != GOOD_FULL:
                body, code = _jsonp(cb, {"result": "0", "msg": "", "ret_code": "2"})
            elif password != GOOD_PASS:
                body, code = _jsonp(cb, {"result": "0", "msg": "", "ret_code": "1"})
            else:
                STATE["authed"] = True
                STATE["auth_at"] = time.time()
                body, code = _jsonp(cb, {"result": "1", "msg": "认证成功",
                                         "uid": "2024000001@telecom"})
            self._send(code, body, "application/javascript; charset=utf-8")
            return
        if action == "online_list":
            if now_authed():
                obj = {"result": "1", "msg": "成功",
                       "list": [{"online_ip": "10.20.1.23",
                                 "user_account": "2024000001@telecom",
                                 "is_owner_ip": "1"}]}
            else:
                obj = {"result": "0", "msg": ""}
            body, code = _jsonp(cb, obj)
            self._send(code, body, "application/javascript; charset=utf-8")
            return
        body, code = _jsonp(cb, {"result": "1", "msg": "成功"})
        self._send(code, body, "application/javascript; charset=utf-8")

    # ------------------------------------------------------------------
    def do_POST(self):
        path, q = self._query()
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8", "replace")
        form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
        STATE["hits"].append(("POST", self.path, form))

        # 新版 Dr.COM 4.x 的旁路协议：/eportal/?c=ACSetting&a=Login
        if path in ("/eportal/", "/eportal") and q.get("c") == "ACSetting":
            user = form.get("DDDDD", "")
            pw = form.get("upass", "")
            ok = (user in (GOOD_USER, f"{GOOD_USER}@telecom")) and pw == GOOD_PASS
            if ok:
                STATE["authed"] = True
                STATE["auth_at"] = time.time()
                body = (f'<html><head><script><!--Dr.COMWebLoginID_3.htm-->'
                        f'Msg=00;time=0;</script></head><body>Login ok.</body></html>')
            else:
                body = ("<html><head><script><!--Dr.COMWebLoginID_2.htm-->"
                        "Msg=01;time=0;msga='密码错误';</script></head>"
                        "<body>Login fail.</body></html>")
            self._send(200, body.encode("gbk"))
            return

        if path == "/a79.htm":
            user = form.get("DDDDD", "")
            pw = form.get("upass", "")
            if user == f"{GOOD_USER}@telecom" and pw == GOOD_PASS:
                STATE["authed"] = True
                STATE["auth_at"] = time.time()
                self._send(200, SUCCESS_PAGE.encode("gbk"))
            elif user != f"{GOOD_USER}@telecom":
                self._send(200, "<html>用户不存在</html>".encode("gbk"))
            else:
                self._send(200, "<html>密码错误</html>".encode("gbk"))
            return
        self._portal_redirect()


def serve(port=801):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.serve_forever()


def start(port=801):
    """给测试用：起在后台线程里，返回 server。"""
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=801)
    ap.add_argument("--delay", type=float, default=0.0, help="认证生效延迟秒数")
    a = ap.parse_args()
    STATE["auth_delay"] = a.delay
    print(f"假门户跑在 http://127.0.0.1:{a.port}/  "
          f"（账号 {GOOD_USER}@telecom / 密码 {GOOD_PASS}，生效延迟 {a.delay}s）")
    serve(a.port)
