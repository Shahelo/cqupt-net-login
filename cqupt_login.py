#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
重邮（CQUPT）校园网 Dr.COM 门户自动登录工具
=========================================

适用场景
--------
浏览器被强制跳转到 http://192.168.200.2/a79.htm?wlanuserip=...&wlanacname=...&wlanacip=...&mac=...
这类页面的 Dr.COM 门户认证网络（Portal 认证）。

原理（跟 Selenium 自动化测试是同一类思路，只是层级更低）
-------------------------------------------------------
1. 先探测是否已经在线（请求 generate_204，正常应返回 204）。
2. 没在线就发一个"随便的" HTTP 请求，让网关把我们**劫持到登录页**，
   从跳转后的 URL 里把 wlanuserip / wlanacname / wlanacip / mac 抠出来。
   这就是为什么不用你手抄 URL —— 每次重连 IP 都会变，自动探测才行。
3. 照浏览器提交表单的格式 POST 那几个字段（DDDDD / upass / 0MKKey ...）。
4. **再探测一次 204**，只有真的通了才算成功（不靠页面文字判断，避免误判）。

之所以要"再探一次"，是因为 Dr.COM 的返回页面经常是 GBK 编码的模板页，
里面的"登录成功"字样并不可靠，而 204 探测是唯一硬证据 —— 这也是写自动化
测试的基本素养：断言要打在可观测的结果上，不要打在中间的提示文案上。

无第三方依赖，只用标准库（关键：未登录时 pip 装不了包）。
"""

from __future__ import annotations

import argparse
import base64
import ctypes
import ctypes.wintypes
import http.cookiejar
import json
import os
import random
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

APP_NAME = "CQUPT-Net"
APP_TITLE = "重邮校园网自动登录"

# ---- 门户相关常量（重邮 2026 年的实测值，可被配置文件覆盖） ----
DEFAULT_PORTAL_HOST = "192.168.200.2"
DEFAULT_PORTAL_URL = f"http://{DEFAULT_PORTAL_HOST}/a79.htm"
# eportal 接口。路径从门户自己的 a41.js / config.js 里挖出来的：
#   page.eportal = '//' + hostname + ':801/eportal/'
#   url = page.eportal + '?c=Portal&a=login'
# 注意不是 /eportal/portal/login（那是另一个版本的路径，重邮这里是 404）。
EPORTAL_PORT = 801
JS_VERSION = "3.3.3"          # 门户 a41.js 里 var jsVersion
LOGIN_METHOD = "1"            # config.js: ipPageAry[2] 的认证方式=1 即 PORTAL 协议
LOGOUT_URL = f"http://{DEFAULT_PORTAL_HOST}/F.htm"

# 认证生效慢是常态（实测重邮这次 RADIUS 联动用了 34 秒），
# 所以提交成功后要耐心轮询，而不是 4 秒没通就判失败。
DEFAULT_SETTLE_TIMEOUT = 60

# 运营商后缀。Dr.COM 的账号是全名：学号 + 后缀，例如 2024214532@telecom
ISP_MAP = {
    "电信": "@telecom",
    "移动": "@cmcc",
    "联通": "@unicom",
    "教师": "@xyw",
    "临时": "@xyw",
    "无后缀": "",
}
ISP_DEFAULT = "电信"

# 浏览器指纹：部分 Portal 会对 UA 做判断，用真实 Chrome 的
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)

# 连通性探测点：(URL, 在线时应出现的内容标记, 说明)
# generate_204 在已认证时应返回 204 空响应；未认证会被劫持成 200/302。
PROBE_URLS = [
    ("http://connect.rom.miui.com/generate_204", "204", "小米 204 探测"),
    ("http://www.gstatic.com/generate_204", "204", "Google 204 探测"),
    ("http://www.msftconnecttest.com/connecttest.txt", "Microsoft Connect Test", "微软 NCSI"),
    ("http://captive.apple.com/hotspot-detect.html", "Success", "苹果 CNA"),
]

# 判定"这确实是门户页"的特征
PORTAL_HINTS = ("a79.htm", "eportal", "/a0", "/a1", "/a2", "/a3", "/a4",
                "/a5", "/a6", "/a7", "/a8", "/a9", "wlanuserip")

# 失败时页面里常见的提示语（用于给出比"登录失败"更有用的信息）
ERROR_HINTS = [
    "密码错误", "账号或密码", "用户不存在", "该账号不存在", "验证码", "已欠费",
    "余额不足", "不在认证时段", "超过最大在线数", "不在线", "账号已停机",
    "用户名或密码", "认证失败", "用户已锁定", "IP 不在允许范围",
]

# 出现这些提示就不必再换提交方式了（凭据/账号状态问题，换个接口也一样）
HARD_ERROR_HINTS = [
    "密码错误", "账号或密码", "用户名或密码", "用户不存在", "该账号不存在",
    "已欠费", "余额不足", "账号已停机", "用户已锁定", "超过最大在线数",
]
PASSWORD_ERROR_HINTS = ["密码错误", "账号或密码", "用户名或密码"]

# ---- WiFi 自动连接 ----
# 只放学校自己的三个 SSID。注意 CQUPT-2778G 是个人路由器（WPA3 加密），
# 不能放进来 —— 没有 WiFi 密码连不上，强行尝试只会留下失败记录。
WIFI_TARGETS_DEFAULT = ("CQUPT", "CQUPT-5G", "CQUPT-2.4G")

# 自动连 WiFi 时的优先策略：auto = 信号最强；也可以指定某个 SSID 优先
WIFI_PREFER_AUTO = "auto"
WIFI_PREFER_LABELS = (
    ("自动（信号最强）", WIFI_PREFER_AUTO),
    ("CQUPT（普通）", "CQUPT"),
    ("CQUPT-5G（优先 5G）", "CQUPT-5G"),
    ("CQUPT-2.4G（优先 2.4G）", "CQUPT-2.4G"),
)


# =========================================================================
# 输出与文件路径
# =========================================================================

def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def data_dir() -> str:
    """配置/日志目录。可用环境变量 CQUPT_NET_HOME 覆盖（测试用）。"""
    override = os.environ.get("CQUPT_NET_HOME")
    if override:
        return override
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, APP_NAME)


def config_path() -> str:
    override = os.environ.get("CQUPT_NET_CONFIG")
    if override:
        return override
    return os.path.join(data_dir(), "config.json")


def log_path() -> str:
    return os.path.join(data_dir(), "login.log")


_LOG_SINK = None  # GUI 可以挂一个回调进来实时显示


def emit(text: str) -> None:
    """安全打印。

    打包成 --noconsole 的 exe 之后 sys.stdout 是 None，直接 print() 会抛
    AttributeError: 'NoneType' object has no attribute 'write'，所以必须兜住。
    """
    try:
        print(text, flush=True)
    except Exception:
        pass


def log(msg: str, quiet: bool = False) -> None:
    line = f"[{now_str()}] {msg}"
    if not quiet:
        emit(line)
    if _LOG_SINK:
        try:
            _LOG_SINK(line)
        except Exception:
            pass
    try:
        path = log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 简单滚动，避免日志无限长大
        if os.path.exists(path) and os.path.getsize(path) > 1024 * 1024:
            os.replace(path, path + ".old")
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception as e:
        # 不要静默吞掉：写日志失败本身也是要排查的事
        try:
            err = os.path.join(os.path.dirname(log_path()), "log-error.txt")
            with open(err, "a", encoding="utf-8") as f:
                f.write(f"{now_str()} 写日志失败 {type(e).__name__}: {e}\n")
        except Exception:
            pass


# =========================================================================
# 密码存储：Windows DPAPI（用户绑定的加密，配置文件里没有明文）
# =========================================================================

class _DATA_BLOB(ctypes.Structure):
    # 注意：pbData 必须声明成指针类型。若用 c_void_p，后面 LocalFree()
    # 会因为默认按 c_int 转换而抛 "int too long to convert"（踩过）。
    _fields_ = [("cbData", ctypes.wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    """构造 DATA_BLOB，并返回 (blob, 保活引用)。"""
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _blob_take(out_blob: "_DATA_BLOB") -> bytes:
    """取出输出 blob 的内容并释放它（LocalFree 的返回值是本地内存）。"""
    try:
        data = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        try:
            fn = ctypes.windll.kernel32.LocalFree
            fn.argtypes = [ctypes.c_void_p]
            fn.restype = ctypes.c_void_p
            fn(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
        except Exception:
            pass
    return data


def dpapi_encrypt(text: str):
    """用当前 Windows 用户的 DPAPI 加密，返回 base64 字符串；失败返回 None。"""
    if os.name != "nt":
        return None
    try:
        raw = text.encode("utf-8")
        in_blob, _keep = _make_blob(raw)
        out_blob = _DATA_BLOB()
        fn = ctypes.windll.crypt32.CryptProtectData
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB), ctypes.c_wchar_p,
                       ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.wintypes.DWORD,
                       ctypes.POINTER(_DATA_BLOB)]
        fn.restype = ctypes.wintypes.BOOL
        ok = fn(ctypes.byref(in_blob), ctypes.c_wchar_p("cqupt-net-login"),
                None, None, None, 0, ctypes.byref(out_blob))
        if not ok:
            return None
        return base64.b64encode(_blob_take(out_blob)).decode("ascii")
    except Exception:
        return None


def dpapi_decrypt(b64: str):
    """DPAPI 解密；失败（换了电脑/换了用户）返回 None。"""
    if os.name != "nt" or not b64:
        return None
    try:
        raw = base64.b64decode(b64)
        in_blob, _keep = _make_blob(raw)
        out_blob = _DATA_BLOB()
        descr = ctypes.c_wchar_p()
        fn = ctypes.windll.crypt32.CryptUnprotectData
        fn.argtypes = [ctypes.POINTER(_DATA_BLOB),
                       ctypes.POINTER(ctypes.c_wchar_p),
                       ctypes.POINTER(_DATA_BLOB), ctypes.c_void_p,
                       ctypes.c_void_p, ctypes.wintypes.DWORD,
                       ctypes.POINTER(_DATA_BLOB)]
        fn.restype = ctypes.wintypes.BOOL
        ok = fn(ctypes.byref(in_blob), ctypes.byref(descr), None, None, None, 0,
                ctypes.byref(out_blob))
        if not ok:
            return None
        return _blob_take(out_blob).decode("utf-8", "replace")
    except Exception:
        return None


# =========================================================================
# 配置读写
# =========================================================================

DEFAULT_CONFIG = {
    "username": "",
    "isp": ISP_DEFAULT,
    "password_enc": "",      # DPAPI 密文（base64）
    "password_plain": "",    # 仅当 DPAPI 不可用且用户选择保存时才写
    "remember": True,
    "portal_override": "",   # 高级：手动指定门户 URL，留空则自动探测
    "autostart": False,      # 开机后台保活
    "last_ok": "",           # 上次成功的策略名
    "check_interval": 30,    # 保活模式的检测间隔（秒）
    "check_timeout": 4,      # 单次探测超时（秒）
    "settle_timeout": DEFAULT_SETTLE_TIMEOUT,  # 提交后等网络生效的秒数
    "auto_connect_wifi": True,       # 没连 WiFi 时自己去连校园网
    "wifi_targets": list(WIFI_TARGETS_DEFAULT),   # 要去连的 SSID 白名单
    "wifi_prefer": WIFI_PREFER_AUTO,  # 优先连哪个：auto / CQUPT / CQUPT-5G / CQUPT-2.4G
    "wifi_wait": 15,                 # 发起连接后最多等几秒变已连接
    "jw_mode": "old",               # 教务在线按钮默认开新版还是旧版：new / old
    "sso_username": "",             # 教务登录用的账号（留空 = 跟校园网账号相同）
    "sso_password_enc": "",         # 教务密码（DPAPI 加密）
    "sso_password_plain": "",       # 仅当 DPAPI 不可用时
}


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = config_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                cfg.update({k: v for k, v in raw.items() if k in DEFAULT_CONFIG})
        except Exception as e:
            log(f"配置文件读不了（{e}），按默认值启动")
    return cfg


def save_config(cfg: dict) -> None:
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def get_password(cfg: dict) -> str:
    if cfg.get("password_enc"):
        pw = dpapi_decrypt(cfg["password_enc"])
        if pw is not None:
            return pw
        log("保存的密码用当前 Windows 账号解不开（可能换过电脑/用户），需要重新输入一次")
        return ""
    return cfg.get("password_plain", "") or ""


def set_password(cfg: dict, password: str) -> str:
    """写入密码，返回存储方式说明。"""
    enc = dpapi_encrypt(password) if password else None
    if enc:
        cfg["password_enc"] = enc
        cfg["password_plain"] = ""
        return "DPAPI 加密"
    cfg["password_enc"] = ""
    cfg["password_plain"] = password
    return "明文（DPAPI 不可用）"


def get_sso_password(cfg: dict) -> str:
    """教务（统一认证）用的密码。没单独设置就返回空。"""
    if cfg.get("sso_password_enc"):
        return dpapi_decrypt(cfg["sso_password_enc"]) or ""
    return cfg.get("sso_password_plain", "") or ""


def set_sso_password(cfg: dict, password: str) -> str:
    enc = dpapi_encrypt(password) if password else None
    if enc:
        cfg["sso_password_enc"] = enc
        cfg["sso_password_plain"] = ""
        return "DPAPI 加密"
    cfg["sso_password_enc"] = ""
    cfg["sso_password_plain"] = password
    return "明文（DPAPI 不可用）"


def sso_credentials(cfg: dict):
    """返回教务登录该用的 (账号, 密码)。

    单独设置过教务账号，就优先用它；否则回落到校园网那套。
    """
    user = (cfg.get("sso_username") or "").strip() or (cfg.get("username") or "").strip()
    pw = get_sso_password(cfg) or get_password(cfg)
    return user, pw


def full_account(cfg: dict) -> str:
    """把学号和运营商后缀拼成 Dr.COM 要的完整账号。"""
    user = (cfg.get("username") or "").strip()
    if not user:
        return ""
    if "@" in user:                      # 用户自己带了后缀就别再拼
        return user
    return user + ISP_MAP.get(cfg.get("isp") or ISP_DEFAULT, "")


# =========================================================================
# HTTP 会话
# =========================================================================

class Resp:
    __slots__ = ("status", "final_url", "headers", "body")

    def __init__(self, status: int, final_url: str, headers, body: bytes):
        self.status = status
        self.final_url = final_url
        self.headers = headers or {}
        self.body = body or b""

    @property
    def text(self) -> str:
        for enc in ("utf-8", "gb18030"):
            try:
                return self.body.decode(enc)
            except UnicodeDecodeError:
                continue
        return self.body.decode("utf-8", "replace")

    def header(self, name: str) -> str:
        for k, v in self.headers.items():
            if k.lower() == name.lower():
                return v
        return ""


class Session:
    """带 Cookie 的极简 HTTP 客户端（Portal 认证会种 cookie，必须带上）。"""

    def __init__(self, timeout: float = 8.0):
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )

    def _do(self, req: urllib.request.Request, timeout=None) -> Resp:
        try:
            with self.opener.open(req, timeout=timeout or self.timeout) as r:
                return Resp(r.status if hasattr(r, "status") else r.code,
                            r.geturl(), dict(r.headers), r.read())
        except urllib.error.HTTPError as e:
            # 4xx/5xx 也算"服务器有回应"，把 body 拿回来用于判断
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            return Resp(e.code, e.geturl() if hasattr(e, "geturl") else req.full_url,
                        dict(e.headers or {}), body)

    def get(self, url: str, timeout=None, headers=None) -> Resp:
        h = {"User-Agent": USER_AGENT, "Accept": "*/*"}
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, headers=h, method="GET")
        return self._do(req, timeout)

    def post(self, url: str, fields: dict, timeout=None, referer: str = "") -> Resp:
        body = urllib.parse.urlencode(fields, encoding="utf-8").encode("ascii")
        headers = {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Origin": _origin(url),
        }
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        return self._do(req, timeout)


def _origin(url: str) -> str:
    p = urllib.parse.urlsplit(url)
    return f"{p.scheme}://{p.netloc}" if p.netloc else url


# =========================================================================
# WiFi：检测当前状态 + 连回校园网
#
# 为什么需要这个：学校那三个 SSID 在这台机器上的 profile 是「手动连接」，
# Windows 自己永远不会去连。所以"点开程序就自动连上"必须由程序发起。
# CQUPT 系列是开放式网络（无 WiFi 密码），连它不需要任何凭据，
# netsh wlan connect 也不需要管理员权限，不会弹 UAC。
# =========================================================================

def _decode_out(data: bytes) -> str:
    for enc in ("gbk", "utf-8"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("gbk", "replace")


def _netsh(args, timeout: float = 15.0) -> str:
    """跑一条 netsh，返回文本（中文系统是 GBK 输出）。

    两条路，顺序不能反：
      1) 管道（正常情况下最快，console / pythonw 都能用）；
      2) 重定向到临时文件 —— 打包成 --noconsole 的 exe 后，进程没有标准句柄，
         subprocess 走管道会抛 "句柄无效"，只能靠文件句柄。
    这个 fallback 不是防御性编程，是实测踩出来的：同样的代码 .pyw 能读到
    WiFi，打包成 exe 就读到空字符串。
    """
    import shutil
    import subprocess
    import tempfile

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    cmd = ["netsh"] + args

    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           creationflags=flags, stdin=subprocess.DEVNULL)
        out = p.stdout or b""
        if out:
            return _decode_out(out)
    except Exception:
        pass

    tmpdir = tempfile.mkdtemp(prefix="cqupt-netsh-")
    try:
        path = os.path.join(tmpdir, "out.txt")
        with open(path, "wb") as f:
            subprocess.run(cmd, stdout=f, stderr=f, stdin=subprocess.DEVNULL,
                           timeout=timeout, creationflags=flags)
        with open(path, "rb") as f:
            return _decode_out(f.read())
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _split_kv(line: str) -> str:
    """'  状态 : 已连接' -> '已连接'"""
    for sep in (":", "："):
        if sep in line:
            return line.split(sep, 1)[1].strip()
    return ""


def parse_wifi_state(text: str) -> dict:
    """解析 `netsh wlan show interfaces`。

    返回 {interface, ssid, state, connected, has_radio}
    has_radio=False 表示没无线网卡或 WiFi 被关掉（此时只能提示，不该硬来）。
    """
    info = {"interface": "", "ssid": "", "state": "", "connected": False,
            "has_radio": False, "unavailable": not (text or "").strip()}
    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s:
            continue
        low = s.lower()
        if s.startswith("名称") or low.startswith("name"):
            info["interface"] = _split_kv(s)
        elif s.startswith("状态") or low.startswith("state"):
            info["state"] = _split_kv(s)
        elif low.startswith("ssid") and not low.startswith("bssid"):
            info["ssid"] = _split_kv(s)
    state_low = info["state"].lower()
    info["has_radio"] = bool(info["state"])
    info["connected"] = (
        bool(info["ssid"])
        and ("已连接" in info["state"] or "connected" in state_low)
        and not ("已断开" in info["state"] or "disconnected" in state_low)
    )
    return info


def wifi_state() -> dict:
    return parse_wifi_state(_netsh(["wlan", "show", "interfaces"], timeout=8))


def parse_wifi_scan(text: str) -> list:
    """解析 `netsh wlan show networks mode=bssid` -> [(ssid, 信号%), ...]"""
    out = []
    cur = None
    for raw in (text or "").splitlines():
        s = raw.strip()
        m = re.match(r"^SSID\s+\d+\s*[:：]\s*(.*)$", s)
        if m:
            cur = m.group(1).strip()
            continue
        if cur is None:
            continue
        m = re.match(r"^(?:信号|Signal)\s*[:：]\s*(.*)$", s)
        if m:
            v = re.search(r"(\d+)\s*%", m.group(1))
            out.append((cur, int(v.group(1)) if v else 0))
            cur = None
    return out


def wifi_scan() -> list:
    return parse_wifi_scan(_netsh(["wlan", "show", "networks", "mode=bssid"],
                                  timeout=20))


def connect_wifi(ssid: str) -> bool:
    """发起连接（profile 必须已保存过，否则 netsh 会返回失败）。"""
    text = _netsh(["wlan", "connect", f"name={ssid}", f"ssid={ssid}"], timeout=10)
    low = (text or "").lower()
    if "已成功" in text or "success" in low or "请求已成功" in text:
        return True
    # 有的系统只回一句"连接请求已发出"，不返回成功字样，交给后面轮询判断
    return not ("失败" in text or "fail" in low or "找不到" in text)


def wait_wifi(ssid: str, budget: float = 15.0) -> bool:
    """等真的连上（拿到 SSID 才算，光"请求已发出"不算）。"""
    deadline = time.time() + max(5.0, budget)
    while time.time() < deadline:
        st = wifi_state()
        if st["connected"] and st["ssid"] == ssid:
            return True
        time.sleep(1.0)
    st = wifi_state()
    return st["connected"] and st["ssid"] == ssid


def ensure_campus_wifi(cfg: dict, verbose: bool = True) -> str:
    """确保连在校园网上。返回一句人话的状态说明。

    规则（都是为了不把用户坑到）：
      · 已经连着白名单里的 SSID -> 什么都不做
      · 连着别的 WiFi          -> 不切网络（不抢），只提示
      · 完全没连 WiFi          -> 扫一遍，挑信号最好的校园网 SSID 连上
      · WiFi 关着/没网卡       -> 只提示，不去动硬件（开它要管理员权限）
    """
    targets = [s for s in (cfg.get("wifi_targets") or WIFI_TARGETS_DEFAULT) if s]

    budget = float(cfg.get("wifi_wait") or 15)

    st = wifi_state()
    if not st["has_radio"] and verbose:
        # 排查用：把 netsh 的原始输出记下来，免得"读不到"只有一个笼统结论
        raw = _netsh(["wlan", "show", "interfaces"], timeout=8)
        log(f"   netsh 原始输出：{(raw or '').strip()[:300]!r}")
    if st["connected"]:
        if st["ssid"] in targets:
            return f"当前 WiFi：{st['ssid']}（校园网）"
        return f"当前 WiFi：{st['ssid']}（不是校园网，不切换）"

    if not st["has_radio"]:
        if st.get("unavailable"):
            return "读不到无线网卡状态（netsh 无输出），跳过自动连接"
        return "未检测到无线网卡或 WiFi 已关闭，跳过自动连接"

    log("当前没有连接任何 WiFi，尝试自动连接校园网 …", quiet=not verbose)
    cands = [(s, sig) for s, sig in wifi_scan() if s in targets]
    if not cands:
        log(f"   附近没扫到 {'/'.join(targets)}，放弃", quiet=not verbose)
        return "附近没有校园网 WiFi"

    # 排序：先按「优先连接哪个」挑，剩下的按信号从强到弱
    prefer = (cfg.get("wifi_prefer") or WIFI_PREFER_AUTO).strip()
    if prefer in targets:
        cands.sort(key=lambda x: (0 if x[0] == prefer else 1, -x[1]))
        log(f"   优先连接 {prefer}（其余按信号排序）", quiet=not verbose)
    else:
        cands.sort(key=lambda x: -x[1])
    for ssid, sig in cands[:3]:
        log(f"   尝试连接 {ssid}（信号 {sig}%）", quiet=not verbose)
        if connect_wifi(ssid) and wait_wifi(ssid, budget):
            log(f"   已连接 {ssid}", quiet=not verbose)
            return f"已自动连接 {ssid}"
        log(f"   连 {ssid} 没成功，换下一个", quiet=not verbose)

    return "自动连接校园网 WiFi 失败"


# =========================================================================
# 探测：在线？被劫持到哪个门户？
# =========================================================================
class Probe:
    def __init__(self, online: bool, portal: str, note: str):
        self.online = online
        self.portal = portal
        self.note = note

    def __repr__(self):
        return f"Probe(online={self.online}, portal={self.portal!r}, note={self.note!r})"


def probe_targets():
    """连通性探测点。环境变量 CQUPT_NET_PROBES（逗号分隔 URL）可覆盖，
    主要给离线自测和探测点被墙的情况用。"""
    raw = os.environ.get("CQUPT_NET_PROBES")
    if raw:
        out = []
        for u in raw.split(","):
            u = u.strip()
            if u:
                out.append((u, "204" if "generate_204" in u else "", "自定义探测点"))
        if out:
            return out
    return PROBE_URLS


def _looks_like_portal_url(url: str) -> bool:
    if not url:
        return False
    low = url.lower()
    if any(h in low for h in PORTAL_HINTS):
        return True
    try:
        host = urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return False
    return bool(re.fullmatch(r"(10|127)\.\d+\.\d+\.\d+", host)
                or re.fullmatch(r"192\.168\.\d+\.\d+", host)
                or re.fullmatch(r"172\.(1[6-9]|2\d|3[01])\.\d+\.\d+", host))


def _looks_like_portal_body(text: str) -> bool:
    sample = text[:8000]
    return any(h in sample for h in PORTAL_HINTS) or ("Dr.COM" in sample)


def probe_network(sess: Session, timeout: float = 4.0, verbose: bool = False) -> Probe:
    """判断当前是否已认证；未认证时尽力找出门户 URL。"""
    portal = None
    last_note = "没有拿到任何探测响应"
    any_response = False

    for url, marker, name in probe_targets():
        try:
            r = sess.get(url, timeout=timeout)
        except (urllib.error.URLError, OSError, socket.timeout) as e:
            last_note = f"{name} 请求失败（{type(e).__name__}）"
            if verbose:
                log(f"  探测 {name} 失败：{e}")
            continue

        any_response = True
        if verbose:
            log(f"  探测 {name}: HTTP {r.status} -> {r.final_url}")

        if marker == "204":
            if r.status == 204:
                return Probe(True, None, f"{name} 返回 204")
            # 204 探测点返回了别的状态码，说明被劫持了
            if _looks_like_portal_url(r.final_url) or _looks_like_portal_body(r.text):
                portal = portal or r.final_url
                last_note = f"{name} 被劫持到 {r.final_url}"
            else:
                last_note = f"{name} 返回 HTTP {r.status}（未确认）"
            continue

        # 普通探测点：出现标记内容 = 在线
        if r.status == 200 and marker in r.text and not _looks_like_portal_body(r.text):
            return Probe(True, None, f"{name} 正常")
        if _looks_like_portal_url(r.final_url) or _looks_like_portal_body(r.text):
            portal = portal or r.final_url
            last_note = f"{name} 被劫持到 {r.final_url}"
        else:
            loc = r.header("Location")
            if loc and _looks_like_portal_url(loc):
                portal = portal or loc
                last_note = f"{name} 重定向到 {loc}"

    if not any_response:
        return Probe(False, None, f"无法访问外网探测点（{last_note}）——可能没连 WiFi")

    # 再直接摸一下门户地址，兜底拿参数
    if not portal:
        for cand in (f"http://{DEFAULT_PORTAL_HOST}/", DEFAULT_PORTAL_URL):
            try:
                r = sess.get(cand, timeout=timeout)
            except (urllib.error.URLError, OSError, socket.timeout):
                continue
            if _looks_like_portal_url(r.final_url) or _looks_like_portal_body(r.text):
                portal = r.final_url
                last_note = f"直连门户 {r.final_url}"
                break

    return Probe(False, portal, last_note)


# =========================================================================
# 登录策略
#
# 这里的每一个字段都是从门户自己的 JS 里挖出来的，不是猜的：
#   a41.js  ->  page.eportal = '//' + hostname + ':801/eportal/'
#               var jsVersion='3.3.3'
#   config.js -> ipPageAry[2]="benxiao|0.0.0.0|255.255.255.255|||1|1|admin"
#                第 7 段=认证方式，1 = PORTAL 协议 > 0 = 本地认证
#   a42.js  ->  login.login_portal() 构造的 data，就是下面这些参数
#               user_account = ','+0+',' + 账号 + 运营商后缀（PC 终端）
#               wlan_user_mac 是去掉冒号的小写 12 位
# =========================================================================

def drcom_form_fields(cfg: dict) -> dict:
    """经典 Dr.COM 门户表单（a79.htm 那个 <form name="f1"> 提交的内容）。

    实测这条也能认证成功（门户会返回「认证成功页」），留作兜底。
    """
    return {
        "DDDDD": full_account(cfg),
        "upass": get_password(cfg),
        "R1": "0",
        "R2": "",
        "R3": "0",
        "R6": "0",
        "R7": "0",
        "para": "00",
        "0MKKey": "123456",
        "v6ip": "",
        "C1": "on",
    }


def portal_query(portal_url: str) -> dict:
    """从门户 URL 里取 wlanuserip / mac / wlanacip / wlanacname。"""
    try:
        q = urllib.parse.urlsplit(portal_url).query
        return {k: v[0] for k, v in urllib.parse.parse_qs(q).items()}
    except Exception:
        return {}


def local_ip_for(host: str) -> str:
    """探测本机到门户所用的源地址 —— 那正好就是 wlanuserip。

    UDP connect 不会真的发包，只是让系统选出出口网卡，所以很快也不会失败。
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(1.0)
        s.connect((host, 80))
        return s.getsockname()[0]
    except Exception:
        return ""
    finally:
        s.close()


def eportal_base(portal_url: str) -> str:
    """拼出 eportal 接口根地址，跟随实际探测到的门户主机（而不是写死）。"""
    host = ""
    try:
        host = urllib.parse.urlsplit(portal_url or "").hostname or ""
    except ValueError:
        host = ""
    host = host or DEFAULT_PORTAL_HOST
    return f"http://{host}:{EPORTAL_PORT}/eportal/"


def normalize_mac(raw: str) -> str:
    """mac=aa:bb:cc:dd:ee:ff -> aabbccddeeff（门户要求不带分隔符的小写）。"""
    mac = re.sub(r"[^0-9a-fA-F]", "", raw or "").lower()
    return mac if len(mac) == 12 else "000000000000"


def parse_jsonp(text: str):
    """把 dr1003({...}) 这种 JSONP 拆成 dict；拆不出来返回 None。"""
    if not text:
        return None
    body = text.strip()
    m = re.match(r"^[\w$.]+\s*\((.*)\)\s*;?\s*$", body, re.S)
    if m:
        body = m.group(1)
    try:
        j = json.loads(body)
        return j if isinstance(j, dict) else None
    except Exception:
        return None


# eportal 的 ret_code 含义（从 a42.js 的错误提示映射里读出来的）
RET_CODE_MSG = {
    "1": "账号或密码不对",
    "2": "账号不存在/未开户",
}


def interpret_api(text: str):
    """解读 eportal login 接口的返回。

    返回 (state, message)：
      state = 'ok'      已经受理，接下来等网络生效
              'bad'     凭据问题，换接口也没用，直接失败
              'unknown' 没看懂（不是 JSONP 之类），可以试下一个策略
    """
    j = parse_jsonp(text)
    if j is None:
        return "unknown", ""
    result = str(j.get("result", ""))
    ret = str(j.get("ret_code", ""))
    msg = str(j.get("msg", "") or "")
    if result == "1" or result.lower() == "ok":
        return "ok", msg or "门户已受理"
    if ret in RET_CODE_MSG:
        return "bad", f"{RET_CODE_MSG[ret]}（ret_code={ret}）"
    if msg:
        return "bad", msg
    return "unknown", f"result={result} ret_code={ret}"


def api_login_params(cfg: dict, portal_url: str) -> dict:
    """portal 协议登录参数，逐字段对应 a42.js 里的 login_portal()。"""
    q = portal_query(portal_url)
    host = urllib.parse.urlsplit(portal_url or "").hostname or DEFAULT_PORTAL_HOST
    ip = q.get("wlanuserip") or q.get("ip") or local_ip_for(host)
    return {
        "c": "Portal",
        "a": "login",
        "login_method": LOGIN_METHOD,
        "user_account": ",0," + full_account(cfg),   # PC 终端前缀 ,0,
        "user_password": get_password(cfg),
        "wlan_user_ip": ip,
        "wlan_user_ipv6": "",
        "wlan_user_mac": normalize_mac(q.get("mac", "")),
        "wlan_ac_ip": q.get("wlanacip", ""),
        "wlan_ac_name": q.get("wlanacname", ""),
        "jsVersion": JS_VERSION,
        "callback": "dr" + str(random.randint(1000, 9999)),
        "v": str(random.randint(100, 9999)),
    }


def _api_login(portal_url: str):
    def run() -> Resp:
        cfg_ref = _CTX["cfg"]
        params = api_login_params(cfg_ref, portal_url)
        _CTX["last_params"] = params
        url = eportal_base(portal_url) + "?" + urllib.parse.urlencode(params)
        return _CTX["sess"].get(
            url, timeout=_CTX.get("timeout", 8),
            headers={"Referer": portal_url or DEFAULT_PORTAL_URL})
    return run


def _post_drcom(portal_url: str):
    def run() -> Resp:
        cfg_ref = _CTX["cfg"]
        return _CTX["sess"].post(portal_url, drcom_form_fields(cfg_ref),
                                 timeout=_CTX.get("timeout", 8),
                                 referer=portal_url)
    return run


def _post_drcom_bare(_portal_url: str):
    def run() -> Resp:
        cfg_ref = _CTX["cfg"]
        return _CTX["sess"].post(DEFAULT_PORTAL_URL, drcom_form_fields(cfg_ref),
                                 timeout=_CTX.get("timeout", 8),
                                 referer=DEFAULT_PORTAL_URL)
    return run


_CTX = {}  # 运行时上下文：cfg / sess / timeout / verbose / last_params


def _acsetting(portal_url: str):
    """新版 Dr.COM 4.x 的旁路登录协议（页面里 authexenable=1 那一套）。

    POST http://192.168.200.2:801/eportal/?c=ACSetting&a=Login&url=drappall
    body: DDDDD=<账号>&upass=<密码>

    不需要加密参数（新架构的 /eportal/portal/login 反而要求加密，
    明文发过去会回"解密请求参数方法出现异常"），所以这条最稳。

    账号后缀：新版门户页面里运营商的 suffix 全是空串，
    说明不再需要 @telecom 这种后缀；但保险起见先试不带后缀、
    失败再试带后缀（旧的 RADIUS realm 可能还在用）。
    """
def acsetting_note(text: str) -> str:
    """把 AC 返回页里的 Msg / msga 抠出来，方便看清它到底说了什么。"""
    if not text:
        return ""
    m = re.search(r"Msg\s*=\s*([^;\s]*)", text)
    m2 = re.search(r"msga\s*=\s*'([^']*)'", text)
    parts = []
    if m:
        parts.append(f"Msg={m.group(1)}")
    if m2:
        # resp.text 已经按 gbk 解过码了，这里直接用，别再转一次
        parts.append(m2.group(1).strip())
    return "，".join(p for p in parts if p)


def acsetting_logout(host: str, timeout: float = 8.0) -> str:
    """注销当前 IP 上的会话（ACSetting 旁路协议）。

    为什么需要：实测 AC 会留下"幽灵会话"——它认为这个 IP 已在线，
    于是后续登录一律回「终端IP已在线」然后什么都不做，而 ACL 并没有真正放开。
    这种情况必须先注销，再重新登录。
    """
    url = (f"http://{host}:801/eportal/"
           f"?c=ACSetting&a=Logout&ver=1.0&url=drappall")
    try:
        resp = _CTX["sess"].post(url, {"submit": "注销"}, timeout=timeout,
                                 referer=DEFAULT_PORTAL_URL)
    except Exception as e:
        return f"注销请求失败：{type(e).__name__}"
    return acsetting_note(resp.text) or "（无明确回复）"


def _acsetting(portal_url: str, use_suffix: bool = False):
    """新版 Dr.COM 4.x 的旁路登录协议（页面里 authexenable=1 那一套）。

    POST http://192.168.200.2:801/eportal/?c=ACSetting&a=Login&url=drappall
    body: DDDDD=<账号>&upass=<密码>（外加经典 Dr.COM 的 R1/R3/para/0MKKey）

    为什么拆成"带后缀/不带后缀"两个策略：
    新版门户页面里运营商的 suffix 全是空串，看着不需要 @telecom；
    但实测不带后缀时 AC 回的是 "Login succeed" 却始终没放行网络，
    说明 RADIUS 那边的 realm 可能仍然要后缀。所以两种都试，
    以"真的能上网"为准，而不是以 AC 那句 Login succeed 为准。
    """
    host = DEFAULT_PORTAL_HOST
    try:
        host = urllib.parse.urlsplit(portal_url or "").hostname or host
    except ValueError:
        pass
    url = f"http://{host}:801/eportal/?c=ACSetting&a=Login&url=drappall"

    def do_login(acct: str, pw: str) -> Resp:
        fields = {
            "DDDDD": acct,
            "upass": pw,
            "R1": "0",
            "R2": "",
            "R3": "0",
            "para": "00",
            "0MKKey": "123456",
        }
        resp = _CTX["sess"].post(
            url, fields, timeout=_CTX.get("timeout", 8),
            referer=portal_url or DEFAULT_PORTAL_URL)
        _CTX["last_params"] = dict(fields, upass="***")
        note = acsetting_note(resp.text)
        if note:
            log(f"   AC 回复：{note}")
        return resp

    def run() -> Resp:
        cfg_ref = _CTX["cfg"]          # 延迟到真正执行时再取，便于单独构造策略
        pw = get_password(cfg_ref)
        acct = full_account(cfg_ref) if use_suffix else \
            (cfg_ref.get("username") or "").strip()

        resp = do_login(acct, pw)
        # 「已在线」通常是幽灵会话：注销掉再登一次
        if "已在线" in acsetting_note(resp.text):
            log("   AC 认为这个 IP 已在线，先注销旧会话再重登")
            log(f"   注销回复：{acsetting_logout(host)}")
            time.sleep(0.5)
            resp = do_login(acct, pw)
        return resp
    return run


def build_strategies(portal_url: str):
    """按优先级返回 [(策略名, 说明, 类型, 可调用)]，类型是 api / page。"""
    target = portal_url or DEFAULT_PORTAL_URL
    api_url = eportal_base(target) + "?c=Portal&a=login"
    return [
        # 新版门户（4.x）：先试带运营商后缀（RADIUS 的 realm 可能还需要），
        # 再试不带后缀（页面里 suffix 已空）。
        ("acsetting-suffix",
         "POST /eportal/?c=ACSetting&a=Login（账号带运营商后缀）",
         "page", _acsetting(target, use_suffix=True)),
        ("acsetting",
         "POST /eportal/?c=ACSetting&a=Login（账号不带后缀）",
         "page", _acsetting(target, use_suffix=False)),
        # 旧版门户（3.x）走这两条做兜底
        ("eportal-api", f"GET {api_url}（旧版门户协议）", "api", _api_login(target)),
        ("drcom-portal", f"POST {target}（a79.htm 表单）", "page", _post_drcom(target)),
        ("drcom-bare", f"POST {DEFAULT_PORTAL_URL}（表单，不带参数）", "page",
         _post_drcom_bare(target)),
    ]


def page_login_ok(text: str) -> bool:
    """a79.htm 表单提交后，判断返回页是不是「认证成功页」。

    Dr.COM 的成功页特征很硬：<!--Dr.COMWebLoginID_3.htm--> / page.run(3) /
    Gno=0003 / UID 被填上了。比找中文字样可靠得多。
    """
    if not text:
        return False
    if "Dr.COMWebLoginID_3" in text or "Dr.COM1.0WebLoginID_3" in text:
        return True
    # 新版旁路协议：IP 已经在线时也算通了
    if "终端IP已在线" in text:
        return True
    if "page.run(3)" in text:
        return True
    if re.search(r"Gno\s*=\s*0?3\b", text):
        return True
    m = re.search(r"UID\s*=\s*'([^']*)'", text)
    return bool(m and m.group(1).strip())


def describe_body(text: str) -> str:
    """从返回页面里抠出有用的信息（成功/失败提示）。"""
    flat = re.sub(r"<[^>]+>", " ", text)
    flat = re.sub(r"\s+", " ", flat).strip()
    for kw in ERROR_HINTS:
        idx = flat.find(kw)
        if idx >= 0:
            return flat[max(0, idx - 10): idx + 40]
    for kw in ("登录成功", "认证成功", "注销", "success", "result\":\"1"):
        if kw in text:
            return f"命中成功标记「{kw}」"
    return ""


_SECRET_PARAM_RE = re.compile(
    r"\b(user_password|upass|password|passwd|pwd|captcha|"
    r"user_account|DDDDD|wlan_account)=([^&\s\"'<>]*)", re.I)


def redact(text: str) -> str:
    """把 URL / 表单里可能带的口令打码。

    eportal 接口的密码是放在查询串里的（user_password=xxx），
    存调试响应前必须先过这一层，否则明文就落到磁盘上了。
    """
    if not text:
        return text
    return _SECRET_PARAM_RE.sub(lambda m: f"{m.group(1)}=***", text)


def save_debug(name: str, resp: Resp) -> None:
    try:
        d = os.path.join(data_dir(), "debug")
        os.makedirs(d, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = os.path.join(d, f"{stamp}_{name}.html")
        url = redact(resp.final_url)
        body = redact(resp.text)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"URL: {url}\nSTATUS: {resp.status}\n\n{body}")
        log(f"  响应已存到 {path}")
    except Exception:
        pass


def wait_for_online(sess: Session, timeout: float, budget: float,
                    label: str = "等待认证生效",
                    campus_targets=None, expect_ssid: str = "",
                    retry=None, retry_every: float = 20.0) -> bool:
    """提交被受理之后，轮询等网络真正通。

    为什么要等这么久：认证是「门户 -> RADIUS -> 接入设备下发 ACL」的异步链路。
    实测重邮这次从 POST 成功到真正能上网花了 **34 秒**，4 秒就判失败必然误报。

    为什么还要「边等边重新提交」（retry）：实测在手动注销再登录的情况下，
    第一次提交后 ACL 可能 30~90 秒才打开；而再提交一次往往立刻就通了。
    所以每隔 retry_every 秒重新发一次登录请求，而不是干等。

    campus_targets 用来防假阳性：如果用户中途切到别的 WiFi（比如手机热点），
    204 探测也会通，但那是别人的网，不算我们认证成功。
    """
    targets = [s for s in (campus_targets or []) if s]
    # 只有「一开始确实连在校园网」时才做这个检查：
    # 否则（比如有线、或本来就在别处）不该因为 SSID 对不上就判失败。
    started_on_campus = bool(expect_ssid) and expect_ssid in targets

    def still_campus() -> bool:
        if not started_on_campus:
            return True
        st = wifi_state()
        if not st["connected"]:
            # 链路掉线不能立刻判死：AC 有时会先把客户端踢一下再放行，
            # Windows 会自己重连，继续等就好
            return True
        if st["ssid"] in targets:
            return True
        log(f"   注意：网络已切到「{st['ssid']}」，不算校园网认证成功")
        return False

    deadline = time.time() + max(5.0, budget)
    next_retry = time.time() + retry_every
    waited = 0
    while time.time() < deadline:
        if probe_network(sess, timeout=timeout).online:
            if waited:
                log(f"   {label}：{waited} 秒后网络已通")
            return still_campus()
        if not still_campus():
            return False
        # 到点就重新提交一次登录：比干等有效得多
        if retry is not None and time.time() >= next_retry:
            next_retry = time.time() + retry_every
            try:
                retry()
                log(f"   {label}… 已等 {waited} 秒，已重新提交一次登录")
            except Exception as e:
                log(f"   重新提交失败：{type(e).__name__}")
        time.sleep(3)
        waited += 3
        if waited % 15 == 0:
            log(f"   {label}… 已等 {waited} 秒（接入设备下发 ACL 通常要几十秒）")
    return probe_network(sess, timeout=timeout).online and still_campus()


class LoginResult:
    def __init__(self, ok: bool, message: str, strategy: str = "", detail: str = ""):
        self.ok = ok
        self.message = message
        self.strategy = strategy
        self.detail = detail

    def __bool__(self):
        return self.ok


def do_login(cfg: dict, verbose: bool = False, force_strategy: str = "",
             timeout: float = 8.0, allow_already_online: bool = True) -> LoginResult:
    """完整登录流程：探测 -> 提交 -> 等生效 -> 复查。"""
    global _CTX
    user = cfg.get("username", "").strip()
    if not user:
        return LoginResult(False, "还没填账号，先做一次初始设置")
    if not get_password(cfg):
        return LoginResult(False, "没有可用的密码，请重新输入一次")

    sess = Session(timeout=timeout)
    _CTX = {"cfg": cfg, "sess": sess, "timeout": timeout, "verbose": verbose}

    probe_timeout = float(cfg.get("check_timeout") or 4)
    budget = float(cfg.get("settle_timeout") or DEFAULT_SETTLE_TIMEOUT)
    targets = [s for s in (cfg.get("wifi_targets") or WIFI_TARGETS_DEFAULT) if s]

    # 第 0 步：没连 WiFi 就先连上校园网（学校那几个 SSID 的 profile 是「手动连接」，
    # Windows 自己不会去连，必须由程序发起）
    if cfg.get("auto_connect_wifi", True):
        note = ensure_campus_wifi(cfg, verbose=verbose)
        log(f"⓪ WiFi：{note}", quiet=not verbose)
        if "已自动连接" in note:
            time.sleep(1.0)      # 刚连上时 DHCP 可能还没就绪，给一点缓冲

    # 记下开始时的 SSID：只有本来就在校园网、后来被切走，才算"假在线"
    start_ssid = ""
    try:
        st0 = wifi_state()
        if st0.get("connected"):
            start_ssid = st0.get("ssid") or ""
    except Exception:
        pass

    log("① 检查当前网络状态 …", quiet=not verbose)
    p = probe_network(sess, timeout=probe_timeout, verbose=verbose)
    log(f"   {p.note}", quiet=not verbose)

    if p.online:
        if allow_already_online:
            log("✅ 已经在线，不需要重复登录")
            return LoginResult(True, "已经在线，无需登录")
        return LoginResult(True, "已经在线")

    portal = (cfg.get("portal_override") or "").strip() or p.portal or ""
    if portal:
        log(f"② 门户地址：{portal}", quiet=not verbose)
        q = portal_query(portal)
        if q:
            log(f"   参数：{q}", quiet=not verbose)
    else:
        log("② 没探测到门户参数，用默认门户地址逐个试", quiet=not verbose)
        portal = DEFAULT_PORTAL_URL

    strategies = build_strategies(portal)
    last = cfg.get("last_ok") or ""
    if last:
        strategies.sort(key=lambda s: 0 if s[0] == last else 1)
    if force_strategy:
        picked = [s for s in strategies if s[0] == force_strategy]
        if picked:
            strategies = picked

    tried = []
    for name, desc, kind, run in strategies:
        log(f"③ 尝试策略 [{name}]：{desc}", quiet=not verbose)
        try:
            resp = run()
        except (urllib.error.URLError, OSError, socket.timeout) as e:
            log(f"   请求失败：{type(e).__name__}: {e}")
            tried.append(f"{name}：连接失败")
            continue

        if verbose:
            save_debug(name, resp)
            if kind == "api" and _CTX.get("last_params"):
                shown = dict(_CTX["last_params"])
                shown["user_password"] = "***"
                log(f"   实际参数：{shown}")

        # ---------- 情况 A：门户协议接口，返回 JSONP ----------
        if kind == "api":
            state, msg = interpret_api(resp.text)
            log(f"   接口返回：{state} {msg}", quiet=not verbose and state != "ok")
            if state == "bad":
                text = f"{name}：{msg}"
                # msg 已经是人话（"账号或密码不对" / "账号不存在/未开户"）
                full = msg or "门户拒绝了登录"
                log(f"❌ {full}")
                return LoginResult(False, full, name, text)
            if state == "ok":
                log("   门户已受理，等接入设备放开网络 …")
                if wait_for_online(sess, probe_timeout, budget, campus_targets=targets,
                               expect_ssid=start_ssid, retry=run):
                    cfg["last_ok"] = name
                    try:
                        save_config(cfg)
                    except Exception as e:
                        log(f"（配置没能保存：{e}）")
                    log(f"✅ 登录成功（策略 {name}）")
                    return LoginResult(True, f"登录成功（{name}）", name, msg)
                tried.append(f"{name}：门户已受理但 {int(budget)} 秒内网络仍未通")
                log("   ✗ 等待超时，换下一个策略再试")
                continue
            # state == unknown：接口路径/格式不对，继续试
            if resp.status >= 400:
                tried.append(f"{name}：HTTP {resp.status}")
                log(f"   ✗ 接口不可用（HTTP {resp.status}），换下一个策略")
                continue
            tried.append(f"{name}：没看懂返回（{resp.text[:80]!r}）")
            log("   ✗ 返回不是预期的 JSONP，换下一个策略")
            continue

        # ---------- 情况 B：a79.htm 表单提交，返回静态页 ----------
        if resp.status >= 400:
            tried.append(f"{name}：HTTP {resp.status}")
            log(f"   ✗ HTTP {resp.status}，换下一个策略")
            continue

        hint = describe_body(resp.text)
        if page_login_ok(resp.text):
            log(f"   返回「认证成功页」{('：' + hint) if hint else ''}")
            log("   等接入设备放开网络 …")
            if wait_for_online(sess, probe_timeout, budget, campus_targets=targets,
                               expect_ssid=start_ssid, retry=run):
                cfg["last_ok"] = name
                try:
                    save_config(cfg)
                except Exception as e:
                    log(f"（配置没能保存：{e}）")
                log(f"✅ 登录成功（策略 {name}）")
                return LoginResult(True, f"登录成功（{name}）", name, hint)
            tried.append(f"{name}：门户说成功但 {int(budget)} 秒内仍未通")
            log("   ✗ 等待超时，换下一个策略")
            continue

        log(f"   HTTP {resp.status}，{('页面提示：' + hint) if hint else '（无明确提示）'}",
            quiet=not verbose and not hint)
        if any(k in hint for k in HARD_ERROR_HINTS):
            text = f"{name}：{hint}"
            msg = ("账号或密码不对（门户返回了密码错误提示）"
                   if any(k in hint for k in PASSWORD_ERROR_HINTS)
                   else f"门户拒绝了登录：{hint}")
            log(f"❌ {msg}")
            return LoginResult(False, msg, name, text)
        tried.append(f"{name}：{hint or 'HTTP ' + str(resp.status) + ' 未认证'}")
        log("   ✗ 没认证上，换下一个策略")

    detail = "；".join(tried)
    msg = "所有登录方式都没成功"
    if any(k in detail for k in ("密码错误", "用户名或密码", "账号或密码")):
        msg = "账号或密码不对"
    elif "验证码" in detail:
        msg = "门户要求输入验证码，请用「打开登录页」手动登录一次"
    elif "欠费" in detail or "余额" in detail:
        msg = "账号可能欠费/停机，去校园网自助服务查一下"
    elif "仍未通" in detail:
        msg = f"门户已受理登录，但 {int(budget)} 秒内网络仍未通（可能是接入设备慢，可再点一次）"
    log(f"❌ {msg}。详情：{detail}")
    return LoginResult(False, msg, "", detail)
    return LoginResult(False, msg, "", detail)


def do_logout(timeout: float = 6.0, verbose: bool = False) -> bool:
    """注销下线：把几种已知的注销方式都试一遍。

    为什么要试多种：AC 可能留下幽灵会话（AC 认为 IP 在线、ACL 却是关的），
    只打一个注销接口经常「无明确回复」，得把 ACSetting / Portal / F.htm 都试过。
    注销和「记住密码」是两件事，注销不会删本地保存的账号密码。
    """
    cfg = load_config()
    portal = (cfg.get("portal_override") or "").strip() or DEFAULT_PORTAL_URL
    q = portal_query(portal)
    host = urllib.parse.urlsplit(portal).hostname or DEFAULT_PORTAL_HOST
    ip = q.get("wlanuserip") or q.get("ip") or local_ip_for(host)
    acct = (cfg.get("username") or "").strip()

    sess = Session(timeout=timeout)
    targets = []

    ac_url = f"http://{host}:801/eportal/?c=ACSetting&a=Logout&ver=1.0&url=drappall"
    targets.append(("ACSetting Logout (GET)",
                    lambda: sess.get(ac_url, timeout=timeout)))
    targets.append(("ACSetting Logout (POST)",
                    lambda: sess.post(ac_url, {"DDDDD": acct, "upass": ""},
                                      timeout=timeout)))

    params = {
        "c": "Portal", "a": "logout",
        "login_method": LOGIN_METHOD,
        "user_account": acct or "drcom",
        "user_password": "123",
        "ac_logout": "1",
        "register_mode": "1",
        "wlan_user_ip": ip,
        "wlan_ac_ip": q.get("wlanacip", ""),
        "wlan_ac_name": q.get("wlanacname", ""),
        "wlan_user_mac": normalize_mac(q.get("mac", "")),
        "callback": "dr1004",
        "v": str(random.randint(100, 9999)),
    }
    targets.append(("Portal 注销",
                    lambda: sess.get(eportal_base(portal) + "?"
                                     + urllib.parse.urlencode(params),
                                     timeout=timeout)))
    targets.append(("F.htm", lambda: sess.get(LOGOUT_URL, timeout=timeout)))
    targets.append(("a79.htm?logout",
                    lambda: sess.get(f"http://{host}/a79.htm?logout=1",
                                     timeout=timeout)))

    any_ok = False
    for name, call in targets:
        try:
            r = call()
        except Exception as e:
            if verbose:
                log(f"   {name}：请求失败 {type(e).__name__}")
            continue
        note = acsetting_note(r.text) or describe_body(r.text)
        j = parse_jsonp(r.text)
        if j is not None and not note:
            note = f"result={j.get('result')}"
        if verbose:
            log(f"   {name}：HTTP {r.status}  {note[:60]}")
        if note:
            any_ok = True

    if not any_ok and verbose:
        log("   所有注销方式都没有明确回复")
    return any_ok


def do_status(cfg: dict, verbose: bool = False) -> bool:
    sess = Session(timeout=float(cfg.get("check_timeout") or 4))
    p = probe_network(sess, verbose=verbose)
    emit(f"在线：{'是' if p.online else '否'}")
    emit(f"依据：{p.note}")
    if p.portal:
        emit(f"门户：{p.portal}")
    return p.online


# =========================================================================
# 保活模式（--watch）：定时检查，掉线就自动重连
# =========================================================================

WATCH_LOCK_PORT = 47821


def _single_instance_lock():
    """用本地端口当锁，避免开两个守护进程互相打架。返回 socket 或 None。

    端口可以用环境变量 CQUPT_WATCH_PORT 覆盖 —— 测试时换个端口，
    就不会被用户正在跑的实例挡住。
    """
    port = int(os.environ.get("CQUPT_WATCH_PORT") or WATCH_LOCK_PORT)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return s
    except OSError:
        s.close()
        return None


def do_watch(cfg: dict, verbose: bool = False) -> None:
    lock = _single_instance_lock()
    if lock is None:
        log("已经有一个保活进程在跑了，这个直接退出")
        return
    interval = max(5, int(cfg.get("check_interval") or 30))
    log(f"进入保活模式，每 {interval} 秒检查一次（关掉这个窗口就停止）")
    failures = 0
    while True:
        try:
            r = do_login(cfg, verbose=verbose)
            if r.ok:
                failures = 0
            else:
                failures += 1
                if failures >= 3:
                    log("连续 3 次登录失败，sleep 到下一轮再说（检查账号密码或门户是否变了）")
        except KeyboardInterrupt:
            log("收到退出信号，保活结束")
            return
        except Exception as e:
            log(f"保活循环异常：{type(e).__name__}: {e}")
        try:
            time.sleep(interval)
        except KeyboardInterrupt:
            return


# =========================================================================
# 开机自启（注册表 HKCU\...\Run）
# =========================================================================

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "CQUPT-Net-AutoLogin"


def _pythonw() -> str:
    exe = sys.executable or "python.exe"
    cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return cand if os.path.exists(cand) else exe


def is_frozen() -> bool:
    """是不是 PyInstaller 打出来的 exe。"""
    return bool(getattr(sys, "frozen", False))


def app_launch_command(extra: str = "watch") -> str:
    """开机自启要执行的命令。

    打包成 exe 之后 __file__ 指向临时解包目录、sys.executable 才是 exe 本身，
    这里必须分开处理，否则自启项会指向一个不存在的 python.exe。
    注意 extra 是子命令（watch），不是 --watch —— 写成 --watch 会被 argparse 拒掉。
    """
    if is_frozen():
        return f'"{sys.executable}" {extra}'
    return f'"{_pythonw()}" "{os.path.abspath(__file__)}" {extra}'


def set_autostart(enable: bool, command: str = "") -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enable:
                winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ,
                                  command or app_launch_command())
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE)
                except FileNotFoundError:
                    pass
        return True
    except Exception as e:
        log(f"设置开机自启失败：{e}")
        return False


def get_autostart() -> bool:
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
        return True
    except Exception:
        return False


# =========================================================================
# 图形界面
# =========================================================================

APP_CREDIT = "本软件由重邮山狐无偿提供"

# 右栏的校内快捷入口：(按钮名, 目标地址, 是否需要先登录统一身份认证)
# 教务在线单独一处（带"新/旧"切换），不在这个列表里。
SHORTCUTS = (
    # 学在重邮走的是 Keycloak broker：service 里那个 state 绑定了「浏览器会话」。
    # 后台拿到的 ticket 交给浏览器时，浏览器没有对应的 cookie，
    # broker 会判定 state 无效、直接弹回登录页（实测就是那个空白登录框）。
    # 所以这里不做自动登录，只打开页面，让浏览器用自己的会话去登。
    ("学在重邮", "http://lms.tc.cqupt.edu.cn/user/index", False),
    ("个人服务", "https://jwzx.cqupt.edu.cn/user.php", True),
    ("考试安排", "https://jwzx.cqupt.edu.cn/student/ksap.php", True),
)

# 教务在线的两个版本
JW_NEW = "https://jw.cqupt.edu.cn/"
JW_OLD = "https://jwzx.cqupt.edu.cn/indexold.php"

# 教务系统在统一身份认证里注册的 service 地址（从它自己的登录跳转里抄来的）
SSO_SERVICE = "http://jwzx.cqupt.edu.cn/tysfrz/index.php"


def login_url_for(service: str) -> str:
    """统一身份认证登录页地址。"""
    return ("https://ids.cqupt.edu.cn/authserver/login?service="
            + urllib.parse.quote(service, safe=""))


def resolve_cas_service(url: str, timeout: float = 10.0):
    """跟着跳转找到这个系统在统一认证里的 service 地址。

    学在重邮这类系统，service 后面还挂着它自己的 state 参数，
    所以不能写死，必须现问。返回 None 表示它不需要登录。
    """
    opener = urllib.request.build_opener(_NoRedirect)
    cur = url
    for _ in range(5):
        req = urllib.request.Request(cur, headers={"User-Agent": USER_AGENT})
        try:
            opener.open(req, timeout=timeout)
            return None                     # 没有跳转 = 不需要登录
        except urllib.error.HTTPError as e:
            loc = e.headers.get("Location") or ""
        except Exception:
            return None
        if not loc:
            return None
        if "authserver/login" in loc and "service=" in loc:
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(loc).query)
            svc = (q.get("service") or [""])[0]
            return svc or None
        cur = urllib.parse.urljoin(cur, loc)
    return None

_MASCOT_REFS = []          # Tk 的 PhotoImage 必须留引用，否则会被 GC 掉变成空白


def asset_dir() -> str:
    """图片资源目录。打包成 exe 后在 sys._MEIPASS 里。"""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "assets")


def _place_mascots(parent, tk, scale: float, S, side: str = "right",
                   anchor: str = "e", padx=(0, 0), pady=(0, 0)) -> int:
    """摆吉祥物。

    图是预先按 1x/2x/3x 三档导出的（见 tools/prepare_assets.py），
    这里按屏幕缩放挑最合适的一档，避免运行时缩放变糊。
    """
    k = max(1, min(3, int(round(scale))))
    placed = 0
    for i in range(1, 4):                      # 最多 3 张，多了界面会乱
        path = os.path.join(asset_dir(), f"mascot{i}@{k}x.png")
        if not os.path.exists(path):
            continue
        try:
            img = tk.PhotoImage(file=path)
        except Exception:
            continue
        _MASCOT_REFS.append(img)
        ttk_label = tk.Label(parent, image=img, borderwidth=0,
                             highlightthickness=0)
        ttk_label.pack(side=side, anchor=anchor, padx=padx, pady=pady)
        placed += 1
    return placed


# =========================================================================
# 统一身份认证（ids.cqupt.edu.cn）自动登录
#
# 教务在线 / 个人界面 / 考试安排 都要过这道认证。摸清的流程：
#   1. GET 登录页，页面上带一个每次会话都不同的 pwdEncryptSalt（16 字符）
#   2. 密码用 AES-128-CBC 加密后放进隐藏字段 password：
#        明文 = 64 位随机字符 + 密码
#        key  = pwdEncryptSalt
#        iv   = 随机（CBC 只有第一块受影响，而前 64 字符都是填充，密码不受影响）
#   3. POST 带上 username / password / execution / _eventId 等
#   4. 成功会 302 到 service?ticket=ST-xxx，这个 ticket 可以交给浏览器换会话
#
# 图片验证码在首次尝试时不强制（只有连续失败后 needCaptcha 才置位），
# 所以账号登录是可以自动化的；一旦服务端要验证码，这里会明确报错并让人工登录。
# =========================================================================

_AES_SBOX = None


def _gmul(a: int, b: int) -> int:
    """GF(2^8) 乘法（AES 用）。"""
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p


def _sbox() -> list:
    """按定义算 S 盒，避免手抄 256 个常量出错。"""
    global _AES_SBOX
    if _AES_SBOX is not None:
        return _AES_SBOX
    table = [0] * 256
    for x in range(256):
        if x == 0:
            inv = 0
        else:                       # 逆元 = x^254
            inv = 1
            base, exp = x, 254
            while exp:
                if exp & 1:
                    inv = _gmul(inv, base)
                base = _gmul(base, base)
                exp >>= 1
        s = inv
        for shift in range(1, 5):
            r = ((inv << shift) | (inv >> (8 - shift))) & 0xFF
            s ^= r
        table[x] = s ^ 0x63
    _AES_SBOX = table
    return table


def _expand_key(key: bytes) -> list:
    sb = _sbox()
    if len(key) != 16:
        raise ValueError("只支持 AES-128")
    w = [list(key[i * 4:i * 4 + 4]) for i in range(4)]
    rcon = 1
    for i in range(4, 44):
        temp = list(w[i - 1])
        if i % 4 == 0:
            temp = temp[1:] + temp[:1]                 # RotWord
            temp = [sb[b] for b in temp]               # SubWord
            temp[0] ^= rcon
            rcon = _gmul(rcon, 2)
        w.append([w[i - 4][j] ^ temp[j] for j in range(4)])
    return [sum(w[r * 4:r * 4 + 4], []) for r in range(11)]


def _encrypt_block(block: bytes, rk: list) -> bytes:
    sb = _sbox()
    state = [block[i] ^ rk[0][i] for i in range(16)]
    for rnd in range(1, 11):
        state = [sb[b] for b in state]
        # ShiftRows（按列存储：state[c*4+r]）
        state = [state[(i + 4 * (i % 4)) % 16] for i in range(16)]
        if rnd != 10:
            mixed = []
            for c in range(4):
                a = state[c * 4:c * 4 + 4]
                mixed += [
                    _gmul(a[0], 2) ^ _gmul(a[1], 3) ^ a[2] ^ a[3],
                    a[0] ^ _gmul(a[1], 2) ^ _gmul(a[2], 3) ^ a[3],
                    a[0] ^ a[1] ^ _gmul(a[2], 2) ^ _gmul(a[3], 3),
                    _gmul(a[0], 3) ^ a[1] ^ a[2] ^ _gmul(a[3], 2),
                ]
            state = mixed
        state = [state[i] ^ rk[rnd][i] for i in range(16)]
    return bytes(state)


def aes_encrypt(plain: bytes, key: bytes, iv: bytes) -> bytes:
    """AES-128-CBC + PKCS7 加密。"""
    rk = _expand_key(key)
    pad = 16 - len(plain) % 16
    plain = plain + bytes([pad]) * pad
    out = bytearray()
    prev = iv
    for i in range(0, len(plain), 16):
        chunk = bytes(a ^ b for a, b in zip(plain[i:i + 16], prev))
        prev = _encrypt_block(chunk, rk)
        out += prev
    return bytes(out)


def encrypt_sso_password(password: str, salt: str) -> str:
    """复刻页面里的 encryptPassword()：返回 base64 密文。"""
    chars = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"
    prefix = "".join(random.choice(chars) for _ in range(64))
    iv = "".join(random.choice(chars) for _ in range(16))
    data = (prefix + password).encode("utf-8")
    raw = aes_encrypt(data, salt.encode("utf-8")[:16], iv.encode("utf-8")[:16])
    return base64.b64encode(raw).decode("ascii")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """拿 302 的 Location 用（ticket 就在里面），不要自动跟过去。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def sso_login(service: str, username: str, password: str, timeout: float = 15.0):
    """登录统一身份认证，返回 (ok, 带 ticket 的跳转地址 或 错误信息)。"""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar), _NoRedirect)
    login_url = ("https://ids.cqupt.edu.cn/authserver/login?service="
                 + urllib.parse.quote(service, safe=""))
    try:
        req = urllib.request.Request(login_url, headers={"User-Agent": USER_AGENT})
        with opener.open(req, timeout=timeout) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:
        return False, f"打不开登录页：{type(e).__name__}"

    salt = _html_value(html, "pwdEncryptSalt") or ""
    execution = _html_value(html, "execution") or "e1s1"
    lt = _html_value(html, "lt")
    uid = _html_value(html, "uuid")

    fields = {
        "username": username,
        "password": encrypt_sso_password(password, salt) if salt else password,
        "captcha": "",
        "rememberMe": "on",
        "lt": lt,
        "execution": execution,
        "cllt": "userNameLogin",
        "dllt": "generalLogin",
        "_eventId": "submit",
    }
    if uid:
        fields["uuid"] = uid

    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(
        login_url, data=body,
        headers={"User-Agent": USER_AGENT, "Referer": login_url,
                 "Content-Type": "application/x-www-form-urlencoded"})
    try:
        with opener.open(req, timeout=timeout) as r:
            location = r.headers.get("Location") or ""
            if "ticket=" in location:
                return True, location
            page = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        location = e.headers.get("Location") or ""
        if "ticket=" in location:
            return True, location
        page = (e.read() or b"").decode("utf-8", "replace")
    except Exception as e:
        return False, f"提交登录请求失败：{type(e).__name__}"

    tip = _cas_error(page)
    return False, tip or "登录没有通过（没拿到 ticket）"


def _html_value(html: str, name: str) -> str:
    """取 `id|name="xxx" ... value="yyy"` 里的值。"""
    for attr in ("id", "name"):
        m = re.search(r'%s\s*=\s*"%s"[^>]*?value\s*=\s*"([^"]*)"'
                      % (attr, re.escape(name)), html)
        if m:
            return m.group(1)
    return ""


def _cas_error(html: str) -> str:
    """从返回的登录页里抠出错误提示。"""
    m = re.search(r'id="showErrorTip"[^>]*>\s*<span>([^<]{2,80})</span>', html)
    if m:
        return m.group(1).strip()
    if "验证码" in html and "captcha" in html:
        return "服务端要求输入图片验证码，请手动登录一次"
    return ""


def _enable_dpi_awareness() -> None:
    """必须赶在创建 Tk 之前调用。

    否则 Windows 会把窗口当成 96 DPI 的位图再放大，125%/150% 缩放下字会糊。
    依次降级：Per-Monitor V2 -> Per-Monitor -> 系统级。
    """
    if os.name != "nt":
        return
    try:
        # PER_MONITOR_AWARE_V2 = -4，Win10 1703+
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # Win8.1+
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def screen_scale(root) -> float:
    """算缩放比例 = 当前 DPI / 96。

    允许用环境变量 CQUPT_GUI_SCALE 强制指定（用于在不同缩放下跑自测截图）。
    """
    try:
        dpi = float(root.winfo_fpixels("1i") or 96.0)
    except Exception:
        dpi = 96.0
    try:
        forced = float(os.environ.get("CQUPT_GUI_SCALE") or 0)
    except ValueError:
        forced = 0.0
    scale = forced if forced > 0 else dpi / 96.0
    return max(0.8, min(scale, 3.0))


def run_gui(smoke_test: bool = False) -> int:
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import ttk, messagebox

    _enable_dpi_awareness()
    cfg = load_config()
    root = tk.Tk()
    root.title(APP_TITLE)

    # 所有尺寸都过 S()，字号交给 tk scaling 统一放大，两者用同一个 scale
    scale = screen_scale(root)
    root.tk.call("tk", "scaling", 4.0 * scale / 3.0)   # 像素/磅

    def S(v: float) -> int:
        return int(round(v * scale))

    # 统一中文字体，避免 Tk 默认字体在中文下变成难看的点阵
    family = "Microsoft YaHei UI" if os.name == "nt" else "Helvetica"
    for name, size in (("TkDefaultFont", 10), ("TkTextFont", 10),
                       ("TkMenuFont", 10), ("TkHeadingFont", 10),
                       ("TkTooltipFont", 9), ("TkSmallCaptionFont", 9)):
        try:
            tkfont.nametofont(name).configure(family=family, size=size)
        except Exception:
            pass

    # 窗口尺寸跟着屏幕走，别在小屏/高缩放下顶出屏幕外
    sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
    win_w = min(S(860), int(sw * 0.92))
    win_h = min(S(600), int(sh * 0.85))
    # 显式居中：不指定位置时 Tk 会按级联偏移摆放，高缩放下窗口会跑出屏幕
    pos_x = max(0, (sw - win_w) // 2)
    pos_y = max(0, (sh - win_h) // 3)
    root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
    root.minsize(min(S(700), win_w), min(S(380), win_h))

    # 右栏：快捷入口。先建好容器，等 append 回调就绪后再往里放按钮。
    sides = ttk.Frame(root)
    sides.pack(side="right", fill="y", padx=(0, S(14)), pady=S(14))

    outer = ttk.Frame(root, padding=S(14))
    outer.pack(side="left", fill="both", expand=True)

    # 标题栏：左边标题+副标题，右边吉祥物。
    # 图片塞进这一行，就不额外占一行（否则会撑出一条空白带，把下面隔开）。
    header = ttk.Frame(outer)
    header.pack(fill="x")

    title_box = ttk.Frame(header)
    title_box.pack(side="left", anchor="n", fill="x", expand=True)
    ttk.Label(title_box, text="重邮校园网自动登录",
              font=(family, 14, "bold")).pack(anchor="w")
    ttk.Label(title_box,
              text="首次填好账号密码 → 以后双击这个程序就自动连上（不用再手动输）",
              foreground="#666").pack(anchor="w", pady=(S(2), 0))

    _place_mascots(header, tk, scale, S, side="right", anchor="ne",
                   padx=(S(10), 0), pady=(0, 0))

    # 标题与表单之间的呼吸感统一交给下面这个 spacer
    ttk.Frame(outer, height=S(12)).pack(fill="x")

    # 表单：第一列放标签，第二列吃满剩余宽度（窗口拉宽时输入框跟着长）
    form = ttk.Frame(outer)
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)

    ttk.Label(form, text="学号/账号").grid(row=0, column=0, sticky="w", pady=S(4))
    var_user = tk.StringVar(value=cfg.get("username", ""))
    ent_user = ttk.Entry(form, textvariable=var_user)
    ent_user.grid(row=0, column=1, columnspan=3, sticky="ew",
                  padx=(S(8), 0), pady=S(4))

    ttk.Label(form, text="密码").grid(row=1, column=0, sticky="w", pady=S(4))
    var_pw = tk.StringVar()
    ent_pw = ttk.Entry(form, textvariable=var_pw, show="●")
    ent_pw.grid(row=1, column=1, columnspan=3, sticky="ew",
                padx=(S(8), 0), pady=S(4))
    saved_pw = get_password(cfg)
    if saved_pw:
        ent_pw.insert(0, saved_pw)

    # 运营商 与 WiFi 优先 并排（WiFi 优先原来在高级设置里，挪出来更顺手）
    row2 = ttk.Frame(form)
    row2.grid(row=2, column=0, columnspan=4, sticky="w", pady=S(4))
    ttk.Label(row2, text="运营商").pack(side="left")
    var_isp = tk.StringVar(value=cfg.get("isp", ISP_DEFAULT))
    cmb_isp = ttk.Combobox(row2, textvariable=var_isp, state="readonly",
                           values=list(ISP_MAP.keys()), width=8)
    cmb_isp.pack(side="left", padx=(S(8), S(22)))

    ttk.Label(row2, text="WiFi 优先").pack(side="left")
    var_prefer_label = tk.StringVar(
        value=next((lab for lab, val in WIFI_PREFER_LABELS
                    if val == (cfg.get("wifi_prefer") or WIFI_PREFER_AUTO)),
                   WIFI_PREFER_LABELS[0][0]))
    cmb_prefer = ttk.Combobox(
        row2, textvariable=var_prefer_label, state="readonly", width=16,
        values=[lab for lab, _v in WIFI_PREFER_LABELS])
    cmb_prefer.pack(side="left", padx=(S(8), 0))

    # 两个常用开关放主区域，不藏进「高级」
    var_auto = tk.BooleanVar(value=get_autostart())
    ttk.Checkbutton(outer, text="开机后在后台自动保活（掉线自动重连）",
                    variable=var_auto).pack(anchor="w", pady=(S(10), 0))

    var_wifi = tk.BooleanVar(value=bool(cfg.get("auto_connect_wifi", True)))
    ttk.Checkbutton(outer, text="没连 WiFi 时自动连接校园网（CQUPT）",
                    variable=var_wifi).pack(anchor="w", pady=(S(4), 0))

    # 高级区默认折叠：只留基本不用改的门户地址
    adv = ttk.LabelFrame(outer, text=" 高级设置 ", padding=S(10))
    adv.columnconfigure(1, weight=1)

    ttk.Label(adv, text="门户地址").grid(row=0, column=0, sticky="w")
    var_portal = tk.StringVar(value=cfg.get("portal_override", ""))
    ttk.Entry(adv, textvariable=var_portal).grid(row=0, column=1,
                                                 sticky="ew", padx=(S(8), 0))
    ttk.Label(adv, text="留空 = 自动探测（推荐）。换网络环境才需要填。",
              foreground="#888", font=(family, 8)).grid(
        row=1, column=1, sticky="w", padx=(S(8), 0))

    var_adv = tk.BooleanVar(value=False)

    def _toggle_adv():
        if var_adv.get():
            adv.pack(fill="x", pady=(S(8), 0), before=btns)
        else:
            adv.pack_forget()

    ttk.Checkbutton(outer, text="高级设置（门户地址）", variable=var_adv,
                    command=_toggle_adv).pack(anchor="w", pady=(S(6), 0))

    # 按钮行：用 grid 让"清除密码"始终贴右边，窄窗口下也不会挤在一起
    btns = ttk.Frame(outer)
    btns.pack(fill="x", pady=(S(10), S(6)))
    btns.columnconfigure(3, weight=1)

    btn_connect = ttk.Button(btns, text="保存并连接")
    btn_connect.grid(row=0, column=0, sticky="w")
    btn_retry = ttk.Button(btns, text="重新连接")
    btn_retry.grid(row=0, column=1, sticky="w", padx=(S(8), 0))
    btn_open = ttk.Button(btns, text="打开登录页", command=lambda: _open_portal())
    btn_open.grid(row=0, column=2, sticky="w", padx=(S(8), 0))
    btn_clear = ttk.Button(btns, text="清除保存的密码")
    btn_clear.grid(row=0, column=4, sticky="e")

    # 调试/截图用：让高级区默认展开（需要 btns 已存在，所以放这里）
    if os.environ.get("CQUPT_GUI_EXPAND_ADV"):
        var_adv.set(True)
        _toggle_adv()

    var_status = tk.StringVar(value="就绪")
    lbl_status = ttk.Label(outer, textvariable=var_status,
                           font=(family, 10, "bold"), wraplength=win_w - S(40))
    lbl_status.pack(anchor="w", pady=(S(4), S(2)))

    box = ttk.Frame(outer)
    box.pack(fill="both", expand=True)
    # 只"要"5 行，实际高度靠 expand 吃满剩余空间：
    # 这样窗口矮（高缩放下）也不会把日志区顶出窗口外，窗口高就自动变长。
    txt = tk.Text(box, height=5, wrap="word", state="disabled",
                  font=("Consolas", 9), background="#fbfbfb",
                  padx=S(6), pady=S(4), relief="flat", borderwidth=1,
                  highlightthickness=1, highlightbackground="#ddd")
    scroll = ttk.Scrollbar(box, command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    txt.pack(side="left", fill="both", expand=True)

    # 署名：贴在窗口右下角（先 pack side=bottom，才会压到日志区下面）
    footer = ttk.Label(outer, text=APP_CREDIT, foreground="#9aa0a6",
                       font=(family, 8), anchor="e")
    footer.pack(side="bottom", fill="x", pady=(S(6), 0))

    # 窗口变宽/变高时，只有日志区和输入框跟着长，其它保持原样
    def _on_resize(event=None):
        try:
            lbl_status.configure(wraplength=max(S(200), root.winfo_width() - S(40)))
        except Exception:
            pass

    root.bind("<Configure>", _on_resize)
    busy = {"flag": False}

    def append(line: str):
        try:
            txt.configure(state="normal")
            txt.insert("end", line + "\n")
            txt.see("end")
            txt.configure(state="disabled")
        except Exception:
            pass

    global _LOG_SINK
    _LOG_SINK = lambda line: root.after(0, append, line)

    def _open_portal():
        import webbrowser
        url = (var_portal.get().strip() or cfg.get("portal_override", "")
               or DEFAULT_PORTAL_URL)
        append(f"用浏览器打开：{url}")
        webbrowser.open(url)

    def _open_url(label: str, url: str, need_login: bool = False):
        """打开校内系统；需要登录的先自动过一遍统一身份认证。

        自动登录只尝试**一次**，失败就退回普通登录页 —— 因为实测服务端在
        一次失败之后就会强制图片验证码（连续 4 次都被要求"图形动态码"），
        硬刷没有意义，还会把账号往锁定方向推。
        """
        import webbrowser

        def open_raw(u: str, why: str = ""):
            append(f"{why}打开 {label}：{u}")
            if not webbrowser.open(u):
                append("  （没能调起浏览器，可以手动复制地址）")

        if not need_login:
            open_raw(url)
            return

        # 教务账号优先：单独设置过就用它，否则用校园网那套
        c_now = dict(cfg, username=var_user.get().strip())
        if var_use_sso.get():
            c_now["sso_username"] = var_sso_user.get().strip()
            if var_sso_pw.get():
                c_now = dict(c_now)
                c_now["sso_password_plain"] = var_sso_pw.get()
                c_now["sso_password_enc"] = ""
        user, pw = sso_credentials(c_now)
        if not user or not pw:
            open_raw(url, "没保存账号密码，")
            return

        append(f"正在登录统一身份认证（{user}）…")

        def work():
            # 学在重邮这类系统的 service 里带自己的 state，必须现问一次
            service = SSO_SERVICE
            if "jwzx.cqupt.edu.cn" not in url:
                service = resolve_cas_service(url) or SSO_SERVICE
            ok, info = sso_login(service, user, pw)
            if ok:
                # info 是带 ticket 的地址，浏览器打开后对方站点会拿 ticket 换自己的会话
                append("  ✅ 认证成功，正在跳转")
                open_raw(info, "已登录，")
                # 拿到会话后再开目标页（第二个标签），否则会重新跳登录
                root.after(2500, lambda: open_raw(url, "直达目标页，"))
            else:
                append(f"  ⚠ 自动登录没成功：{info}")
                append("  → 已打开登录页，手动登一次即可；之后的点击浏览器会记住")
                open_raw(login_url_for(service), "")
        threading.Thread(target=work, daemon=True).start()

    # ---- 右栏：校内快捷入口 ----
    quick = ttk.LabelFrame(sides, text=" 校内入口 ", padding=S(10))
    quick.pack(fill="x")

    # 第一行：教务在线 + 新/旧 切换
    jw_row = ttk.Frame(quick)
    jw_row.pack(fill="x", pady=(0, S(6)))
    jw_row.columnconfigure(0, weight=1)

    state = {"jw_old": (cfg.get("jw_mode") or "new") == "old"}

    def _open_jw():
        if state["jw_old"]:
            _open_url("教务在线（旧版）", JW_OLD, True)
        else:
            _open_url("教务在线（新版）", JW_NEW, False)

    var_jw_main = tk.StringVar()
    ttk.Button(jw_row, textvariable=var_jw_main, command=_open_jw).grid(
        row=0, column=0, sticky="ew")
    var_jw_main.set("旧版教务在线" if state["jw_old"] else "新版教务在线")

    def _toggle_jw():
        state["jw_old"] = not state["jw_old"]
        var_jw_main.set("旧版教务在线" if state["jw_old"] else "新版教务在线")
        append(f"教务在线已切到{'旧版' if state['jw_old'] else '新版'}")

    # 小按钮固定显示「切换」，当前是哪一版看左边按钮标题
    ttk.Button(jw_row, text="切换", width=6, command=_toggle_jw).grid(
        row=0, column=1, sticky="e", padx=(S(6), 0))

    for label, url, need_login in SHORTCUTS:
        ttk.Button(quick, text=label,
                   command=lambda l=label, u=url, n=need_login: _open_url(l, u, n)
                   ).pack(fill="x", pady=(0, S(6)))

    ttk.Label(sides, text="点「切换」换教务新版/\n旧版；带登录的会先过\n统一身份认证。",
              foreground="#888", font=(family, 8), justify="left"
              ).pack(fill="x", pady=(S(8), 0))

    # ---- 教务账号（可选）：校园卡账号与校园网账号不一致时才用 ----
    ttk.Label(sides,
              text="注意：若校园卡账号密码与校园账号密码不同请点击下方设置，"
                   "登入老版教务在线会优先以设置为主",
              foreground="#c0392b", font=(family, 8), justify="left",
              wraplength=S(150)).pack(fill="x", pady=(S(10), 0))

    var_use_sso = tk.BooleanVar(
        value=bool((cfg.get("sso_username") or "").strip()
                   or cfg.get("sso_password_enc") or cfg.get("sso_password_plain")))
    sso_box = ttk.LabelFrame(sides, text=" 教务账号 ", padding=S(8))
    var_sso_user = tk.StringVar(value=cfg.get("sso_username", ""))
    var_sso_pw = tk.StringVar(value=get_sso_password(cfg))

    def _toggle_sso():
        if var_use_sso.get():
            sso_box.pack(fill="x", pady=(S(6), 0))
        else:
            sso_box.pack_forget()

    ttk.Checkbutton(sides, text="设置教务账号密码", variable=var_use_sso,
                    command=_toggle_sso).pack(anchor="w", pady=(S(6), 0))

    sso_form = ttk.Frame(sso_box)
    sso_form.pack(fill="x")
    sso_form.columnconfigure(1, weight=1)
    ttk.Label(sso_form, text="账号").grid(row=0, column=0, sticky="w", pady=S(2))
    ttk.Entry(sso_form, textvariable=var_sso_user, width=12).grid(
        row=0, column=1, sticky="ew", padx=(S(6), 0), pady=S(2))
    ttk.Label(sso_form, text="密码").grid(row=1, column=0, sticky="w", pady=S(2))
    ttk.Entry(sso_form, textvariable=var_sso_pw, show="●", width=12).grid(
        row=1, column=1, sticky="ew", padx=(S(6), 0), pady=S(2))
    if var_use_sso.get():
        sso_box.pack(fill="x", pady=(S(6), 0))

    def collect() -> dict:
        c = dict(cfg)
        c["username"] = var_user.get().strip()
        c["isp"] = var_isp.get() or ISP_DEFAULT
        c["portal_override"] = var_portal.get().strip()
        c["auto_connect_wifi"] = bool(var_wifi.get())
        c["wifi_prefer"] = dict(WIFI_PREFER_LABELS).get(
            var_prefer_label.get(), WIFI_PREFER_AUTO)
        c["jw_mode"] = "old" if state["jw_old"] else "new"
        # 教务账号：留空表示跟校园网账号一致
        sso_user = var_sso_user.get().strip() if var_use_sso.get() else ""
        sso_pw = var_sso_pw.get() if var_use_sso.get() else ""
        c["sso_username"] = sso_user
        if sso_pw and sso_pw != get_sso_password(c):
            mode = set_sso_password(c, sso_pw)
            append(f"教务密码已保存（{mode}）")
        elif not sso_user and not sso_pw:
            c["sso_password_enc"] = ""
            c["sso_password_plain"] = ""
        # 只有密码真的变了才重新加密、才提示。
        # 否则每点一次都会重新加密一遍（DPAPI 带随机盐，密文每次都不同），
        # 文件被无谓改写，还会刷出误导人的"密码已保存"。
        pw = var_pw.get()
        if pw and pw != get_password(c):
            mode = set_password(c, pw)
            append(f"密码已保存（{mode}）")
        return c

    def connect_worker(c: dict, save_first: bool):
        try:
            if save_first:
                save_config(c)
            res = do_login(c, verbose=True)
            root.after(0, finish, res)
        except Exception as e:
            root.after(0, lambda: finish(LoginResult(False, f"程序出错：{e}")))

    def finish(res: LoginResult):
        busy["flag"] = False
        btn_connect.configure(state="normal")
        btn_retry.configure(state="normal")
        if res.ok:
            var_status.set("✅ " + res.message)
        else:
            var_status.set("❌ " + res.message)
        append("—— 结束：" + res.message)

    def start(save_first: bool):
        if busy["flag"]:
            var_status.set("正在连接，稍等…")
            return
        c = collect()
        if not c["username"].strip():
            messagebox.showwarning(APP_TITLE, "先填账号")
            return
        if not get_password(c) and not var_pw.get():
            messagebox.showwarning(APP_TITLE, "先填密码")
            return
        busy["flag"] = True
        btn_connect.configure(state="disabled")
        btn_retry.configure(state="disabled")
        var_status.set("连接中…")

        # 开机自启只在用户真的改了勾选时才动注册表，避免每次点都去写注册表
        want = var_auto.get()
        if want != get_autostart():
            if set_autostart(want):
                append("已开启开机后台保活" if want else "已关闭开机后台保活")
            else:
                append("⚠ 开机自启设置失败（可能被安全软件拦了），手动登录不受影响")

        threading.Thread(target=connect_worker, args=(c, save_first),
                         daemon=True).start()

    btn_connect.configure(command=lambda: start(True))
    # 两个按钮都保存配置：避免"改了密码点重新连接却没用上"的困惑
    btn_retry.configure(command=lambda: start(True))

    def clear_saved():
        c = dict(cfg)
        c["password_enc"] = ""
        c["password_plain"] = ""
        save_config(c)
        cfg.update({"password_enc": "", "password_plain": ""})
        var_pw.delete(0, "end")
        append("已清除保存的密码")
        var_status.set("密码已清除")

    btn_clear.configure(command=clear_saved)

    append(f"配置文件：{config_path()}")
    append(f"日志文件：{log_path()}")
    if cfg.get("username"):
        append(f"已保存账号：{cfg['username']}（{cfg.get('isp')}），直接点「保存并连接」")

    # 有配置就自动连一次，做到"双击就上网"
    if cfg.get("username") and get_password(cfg) and not smoke_test:
        root.after(300, lambda: start(False))

    if smoke_test:
        root.after(600, root.destroy)
    root.mainloop()
    _LOG_SINK = None
    return 0


# =========================================================================
# 命令行入口
# =========================================================================

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cqupt_login",
        description="重邮校园网 Dr.COM 门户自动登录（纯标准库，无需装依赖）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""常用：
  python cqupt_login.py                 # 打开图形界面（首次设置 / 一键连接）
  python cqupt_login.py login -v        # 命令行登录，并打印每一步
  python cqupt_login.py status          # 只查现在有没有在线
  python cqupt_login.py watch           # 挂后台保活，掉线自动重连
  python cqupt_login.py login -v --strategy drcom-portal
""")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("-u", "--user", help="账号（不填用配置里的）")
        sp.add_argument("-p", "--password", help="密码（不填用配置里的；不推荐写在命令行，会留在历史记录）")
        sp.add_argument("--isp", choices=list(ISP_MAP.keys()), help="运营商")
        sp.add_argument("--portal", help="手动指定门户 URL（含 ?wlanuserip=... 那串）")
        sp.add_argument("-v", "--verbose", action="store_true", help="打印详细过程并存响应")
        sp.add_argument("--timeout", type=float, default=8.0, help="请求超时秒数")

    c = sub.add_parser("login", help="登录一次")
    common(c)
    c.add_argument("--strategy",
                   help="只试某个策略：eportal-api（门户协议主接口）/ drcom-portal（a79 表单）/ drcom-bare")

    s = sub.add_parser("status", help="查看在线状态")
    s.add_argument("-v", "--verbose", action="store_true")

    w = sub.add_parser("watch", help="后台保活，掉线自动重连")
    common(w)

    o = sub.add_parser("logout", help="注销（下线）")

    d = sub.add_parser("debug", help="诊断：打印探测结果 + 每个策略的原始响应")
    common(d)

    sub.add_parser("gui", help="打开图形界面（默认）")
    return p


def main(argv=None) -> int:
    # 输出用 replace 兜底，避免 GBK 控制台遇到生僻字符直接抛 UnicodeEncodeError
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass

    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        return run_gui()
    args = build_parser().parse_args(argv)
    cfg = load_config()

    def apply_overrides():
        if getattr(args, "user", None):
            cfg["username"] = args.user.strip()
        if getattr(args, "isp", None):
            cfg["isp"] = args.isp
        if getattr(args, "portal", None):
            cfg["portal_override"] = args.portal.strip()
        if getattr(args, "password", None):
            set_password(cfg, args.password)

    if args.cmd in (None, "gui"):
        return run_gui()

    if args.cmd == "status":
        return 0 if do_status(cfg, verbose=args.verbose) else 1

    if args.cmd == "logout":
        ok = do_logout(verbose=True)
        emit("已注销" if ok else "注销请求没成功（可能本来就没在线）")
        return 0 if ok else 1

    apply_overrides()

    if args.cmd == "login":
        res = do_login(cfg, verbose=args.verbose, timeout=args.timeout,
                       force_strategy=getattr(args, "strategy", "") or "")
        emit(res.message)
        return 0 if res.ok else 2

    if args.cmd == "debug":
        emit("=" * 60)
        emit(f"配置文件：{config_path()}")
        emit(f"账号全名：{full_account(cfg)}")
        emit(f"密码可用：{'是' if get_password(cfg) else '否'}")
        emit("=" * 60)
        res = do_login(cfg, verbose=True, timeout=args.timeout)
        emit("=" * 60)
        if not res.ok:
            emit("全部失败。请把 debug 目录里的 html 和上面的输出发出来，")
            emit("或者按 README 的「抓包对照」步骤核对一下表单字段。")
        return 0 if res.ok else 2

    if args.cmd == "watch":
        do_watch(cfg, verbose=args.verbose)
        return 0

    build_parser().print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
