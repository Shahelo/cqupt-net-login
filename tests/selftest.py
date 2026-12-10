# -*- coding: utf-8 -*-
"""
离线自测：起一个假门户，跑完整的"探测 -> 提交 -> 等生效 -> 复查"流程。
不需要连校园网，也不用你输真实密码。

  python tests/selftest.py
"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import mock_portal  # noqa: E402
import cqupt_login  # noqa: E402

PORT = 801                      # 门户的 eportal 接口固定在 :801
GOOD_USER = mock_portal.GOOD_USER
GOOD_PASS = mock_portal.GOOD_PASS


def cleanup_home():
    """跑完清掉临时配置，别把带凭据的文件留在工程目录里。"""
    import shutil
    shutil.rmtree(os.path.join(ROOT, HOME_NAME), ignore_errors=True)

HOME_NAME = ".selftest-home"
failures = []


def check(name, cond, extra=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  {extra}" if extra else ""))
    if not cond:
        failures.append(name)


def reset(authed=False, delay=0.0):
    mock_portal.STATE["authed"] = authed
    mock_portal.STATE["auth_at"] = time.time()
    mock_portal.STATE["auth_delay"] = delay
    mock_portal.STATE["hits"] = []


def main():
    home = os.path.join(ROOT, HOME_NAME)
    os.makedirs(home, exist_ok=True)
    for f in ("config.json", "login.log"):
        try:
            os.remove(os.path.join(home, f))
        except FileNotFoundError:
            pass
    os.environ["CQUPT_NET_HOME"] = home
    os.environ["CQUPT_NET_PROBES"] = f"http://127.0.0.1:{PORT}/generate_204"

    mock_portal.start(PORT)
    time.sleep(0.4)
    print(f"假门户已启动 127.0.0.1:{PORT}，配置目录：{home}\n")

    reset()
    print("① 未认证：应当走新版旁路协议（?c=ACSetting&a=Login）并成功")
    rc = cqupt_login.main(["login", "-u", GOOD_USER, "--isp", "电信",
                           "-p", GOOD_PASS, "-v"])
    check("login 返回 0", rc == 0, f"rc={rc}")
    check("服务端已认证", mock_portal.now_authed())
    ac_hits = [h for h in mock_portal.STATE["hits"]
               if h[0] == "POST" and "ACSetting" in h[1]]
    check("走了 ACSetting 旁路协议", bool(ac_hits), str(ac_hits[:1]))
    if ac_hits:
        form = ac_hits[0][2]
        check("表单里带 DDDDD", "DDDDD" in form, str(form.get("DDDDD")))
        check("表单里带 upass", form.get("upass") == GOOD_PASS)
    bogus = [h for h in mock_portal.STATE["hits"]
             if h[0] == "POST" and "/a79.htm" in h[1]]
    check("没有再去裸 POST a79.htm", not bogus, str(bogus[:1]))

    print("\n② 已在线时应直接返回，不发任何登录请求")
    reset(authed=True)
    check("前置：现在已在线", mock_portal.now_authed())
    rc = cqupt_login.main(["login", "-v"])
    check("判定已在线", rc == 0, f"rc={rc}")
    check("没有请求 eportal",
          not any("/eportal/" in h[1] for h in mock_portal.STATE["hits"] if h[0] == "GET"))

    print("\n③ 认证生效很慢（6 秒）时，也应等到网络通了才返回成功")
    reset(authed=False, delay=6)
    cfg = cqupt_login.load_config()
    cfg["settle_timeout"] = 30
    t0 = time.time()
    res = cqupt_login.do_login(cfg, verbose=True)
    cost = time.time() - t0
    check("最终成功", res.ok, res.message)
    check("真的等到了生效（耗时 > 5s）", cost > 5, f"{cost:.1f}s")
    check("服务端确实已生效", mock_portal.now_authed())

    print("\n④ 密码错误：接口返回 ret_code=1，应立刻失败且提示可读")
    reset(authed=False)
    cfg = cqupt_login.load_config()
    cqupt_login.set_password(cfg, "wrong-pass")
    cqupt_login.save_config(cfg)
    res = cqupt_login.do_login(cfg)
    check("返回失败", not res.ok, res.message)
    check("提示说密码不对", "密码" in res.message, res.message)
    check("没有误判成在线", not mock_portal.now_authed())

    print("\n⑤ 账号不存在：ret_code=2 也要能识别")
    reset(authed=False)
    cfg = cqupt_login.load_config()
    cfg["username"] = "9999999"
    cqupt_login.set_password(cfg, GOOD_PASS)
    res = cqupt_login.do_login(cfg)
    check("返回失败", not res.ok, res.message)
    check("提示提到账号", "账号" in res.message, res.message)

    print("\n⑥ 兜底策略：强制走 a79.htm 表单也要能认证")
    reset(authed=False)
    cfg = cqupt_login.load_config()
    cfg["username"] = GOOD_USER
    cqupt_login.set_password(cfg, GOOD_PASS)
    res = cqupt_login.do_login(cfg, verbose=True, force_strategy="drcom-portal")
    check("兜底策略成功", res.ok, res.message)
    check("确实用了 POST 表单",
          any(h[0] == "POST" for h in mock_portal.STATE["hits"]))

    print("\n⑦ 账号没填时应给出明确提示而不是崩")
    empty = dict(cfg)
    empty["username"] = ""
    res = cqupt_login.do_login(empty)
    check("提示先填账号", "账号" in res.message, res.message)

    print("\n⑧ 解析工具本身：JSONP / MAC / ret_code")
    j = cqupt_login.parse_jsonp('dr1003({"result":"1","msg":"\\u6210\\u529f"})')
    check("能解析 JSONP", isinstance(j, dict) and j.get("result") == "1", str(j))
    check("MAC 规范化", cqupt_login.normalize_mac("aa:bb:cc:dd:ee:ff") == "aabbccddeeff")
    check("大写的 MAC 也认", cqupt_login.normalize_mac("AA-BB-CC-DD-EE-FF") == "aabbccddeeff")
    check("成功页识别", cqupt_login.page_login_ok(mock_portal.SUCCESS_PAGE))
    check("登录页不误判为成功页", not cqupt_login.page_login_ok(mock_portal.LOGIN_PAGE))
    check("ret_code=1 判为凭据错误",
          cqupt_login.interpret_api('dr1({"result":"0","ret_code":"1"})')[0] == "bad")

    test_wifi_parse()
    test_wifi_decisions()
    test_password_no_noise()
    test_aes_and_sso()
    test_debug_redaction()

    print("\n" + "=" * 56)
    if failures:
        print(f"失败 {len(failures)} 项：{failures}")
        return 1
    print("全部通过 ✅")
    return 0


# --- netsh 输出的解析（用真实格式的样本文本） ---------------------------

NETSH_CONNECTED = """
    名称                   : WLAN
    描述                   : Intel(R) Wi-Fi 6 AX201 160MHz
    GUID                   : 11111111-2222-3333-4444-555555555555
    物理地址               : aa:bb:cc:dd:ee:01
    接口类型               : 主要
    状态                   : 已连接
    SSID                   : CQUPT
    AP BSSID               : 30:f5:27:93:ee:50
    网络类型               : 结构
    无线电类型             : 802.11ac
    身份验证               : 开放式
    密码                   : 不存在
"""

NETSH_DISCONNECTED = """
    名称                   : WLAN
    描述                   : Intel(R) Wi-Fi 6 AX201 160MHz
    状态                   : 已断开
"""

NETSH_SCAN = """
SSID 1 : CQUPT
    网络类型               : 结构
    身份验证               : 开放式
    加密                   : 无
    BSSID 1                : 30:f5:27:93:ee:50
         信号            : 51%
SSID 2 : CQUPT-5G
    网络类型               : 结构
    BSSID 1                : 30:f5:27:93:ee:51
         信号            : 84%
SSID 3 : CQUPT-2778G
    网络类型               : 结构
    BSSID 1                : 30:f5:27:93:ee:52
         信号            : 90%
"""


def test_wifi_parse():
    print("\n⑨ WiFi 状态/扫描解析（喂真实格式的 netsh 输出）")
    st = cqupt_login.parse_wifi_state(NETSH_CONNECTED)
    check("解析出网卡名", st["interface"] == "WLAN", st["interface"])
    check("解析出 SSID", st["ssid"] == "CQUPT", st["ssid"])
    check("判定为已连接", st["connected"])
    check("识别到无线网卡在", st["has_radio"])

    st2 = cqupt_login.parse_wifi_state(NETSH_DISCONNECTED)
    check("断线状态不算已连接", not st2["connected"])
    check("断线时仍有网卡", st2["has_radio"])

    st3 = cqupt_login.parse_wifi_state("")
    check("没有输出时不算已连接", not st3["connected"])
    check("没有输出说明 WiFi 关着/无网卡", not st3["has_radio"])

    scan = dict(cqupt_login.parse_wifi_scan(NETSH_SCAN))
    check("扫描解析出 3 个", len(scan) == 3, str(scan))
    check("信号百分比解析正确", scan.get("CQUPT-5G") == 84, str(scan))


def test_wifi_decisions():
    """打桩测 ensure_campus_wifi 的四条分支，不动真实网络。"""
    print("\n⑩ 自动连 WiFi 的决策分支（打桩，不发真实 netsh 连接）")

    cfg = {"wifi_targets": list(cqupt_login.WIFI_TARGETS_DEFAULT), "wifi_wait": 5}
    calls = []

    def patch(state, scan=None, connect_ok=True):
        calls.clear()
        cqupt_login.wifi_state = lambda: state
        cqupt_login.wifi_scan = lambda: (scan or [])
        cqupt_login.connect_wifi = lambda s: (calls.append(s), True)[1]
        cqupt_login.wait_wifi = lambda s, b=0: connect_ok

    connected = {"interface": "WLAN", "ssid": "CQUPT", "state": "已连接",
                 "connected": True, "has_radio": True}
    other = dict(connected, ssid="TP-LINK_4B90")
    offline = {"interface": "WLAN", "ssid": "", "state": "已断开",
               "connected": False, "has_radio": True}
    no_radio = {"interface": "", "ssid": "", "state": "", "connected": False,
                "has_radio": False}

    patch(connected)
    note = cqupt_login.ensure_campus_wifi(cfg)
    check("已连校园网：不重复连接", not calls and "校园网" in note, note)

    patch(other)
    note = cqupt_login.ensure_campus_wifi(cfg)
    check("连着别的 WiFi：不抢网络", not calls and "不切换" in note, note)

    patch(no_radio)
    note = cqupt_login.ensure_campus_wifi(cfg)
    check("WiFi 关着：只提示不硬开", not calls and "跳过" in note, note)

    scan = [("CQUPT", 40), ("CQUPT-5G", 80), ("CQUPT-2778G", 95), ("Xiaomi 14", 99)]
    patch(offline, scan)
    note = cqupt_login.ensure_campus_wifi(cfg)
    check("没连 WiFi：挑信号最好的白名单 SSID",
          calls == ["CQUPT-5G"], str(calls))
    check("不会去连私有路由器 CQUPT-2778G", "CQUPT-2778G" not in calls, str(calls))
    check("返回已自动连接", "已自动连接" in note, note)

    patch(offline, [("Xiaomi 14", 99)])
    note = cqupt_login.ensure_campus_wifi(cfg)
    check("附近没有校园网：不去尝试连接", not calls, str(calls))
    check("提示附近没有", "没有校园网" in note, note)

    # ---- WiFi 优先策略 ----
    print("\n⑩-2 WiFi 优先：指定 SSID 时要盖过信号强弱")
    three = [("CQUPT", 40), ("CQUPT-2.4G", 60), ("CQUPT-5G", 90)]

    def run_pref(prefer):
        patch(offline, three)
        c2 = dict(cfg, wifi_prefer=prefer)
        cqupt_login.ensure_campus_wifi(c2)
        return list(calls)

    check("auto：选信号最强的 CQUPT-5G", run_pref("auto") == ["CQUPT-5G"])
    check("优先 CQUPT-2.4G：即使 5G 信号更强也连 2.4G",
          run_pref("CQUPT-2.4G") == ["CQUPT-2.4G"])
    check("优先 CQUPT：连普通 CQUPT",
          run_pref("CQUPT") == ["CQUPT"])
    check("未知取值按 auto 处理", run_pref("垃圾值") == ["CQUPT-5G"])

    patch(offline, scan, connect_ok=False)
    note = cqupt_login.ensure_campus_wifi(cfg)
    # 扫描里白名单只有 CQUPT(40) 和 CQUPT-5G(84)，CQUPT-2778G 不该被试
    check("连不上时会把白名单候选都试一遍", len(calls) == 2, str(calls))
    check("按信号从强到弱试", calls == ["CQUPT-5G", "CQUPT"], str(calls))
    check("提示连接失败", "失败" in note, note)


def test_password_no_noise():
    """同一密码再存一次，密文不该被重写（避免每次点击都提示"密码已保存"）。"""
    print("\n⑪ 密码重复保存不应反复改写")
    cfg = cqupt_login.load_config()
    cfg["username"] = "2024000001"
    cqupt_login.set_password(cfg, "same-pass")
    first = cfg["password_enc"]
    cqupt_login.save_config(cfg)

    # 模拟 collect()：读回来比较，一样就不重新加密
    same = cqupt_login.get_password(cfg) == "same-pass"
    check("能读回原文用于比较", same)
    if same:
        cqupt_login.set_password(cfg, "same-pass")
        check("重新加密会得到不同密文（所以必须靠比较来跳过）",
              cfg["password_enc"] != first)


def test_aes_and_sso():
    """AES 用标准向量验，SSO 只验离线可验的部分（不发真实登录请求）。"""
    print("\n⑫ AES 加密与统一认证参数（离线）")
    import base64 as _b64

    # FIPS-197 C.1 单块
    key = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    pt = bytes.fromhex("00112233445566778899aabbccddeeff")
    ct = cqupt_login._encrypt_block(pt, cqupt_login._expand_key(key)).hex()
    check("AES-128 单块对 FIPS-197 向量",
          ct == "69c4e0d86a7b0430d8cdb78070b4c55a", ct)

    # NIST SP800-38A F.2.1 CBC
    k2 = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    iv = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
    p2 = bytes.fromhex("6bc1bee22e409f96e93d7e117393172a")
    c2 = cqupt_login.aes_encrypt(p2, k2, iv).hex()[:32]
    check("AES-CBC 对 NIST 向量", c2 == "7649abac8119b246cee98e9b12e9197d", c2)

    salt = "mnmAYWrbQhT6bxbB"
    e1 = cqupt_login.encrypt_sso_password("123456", salt)
    e2 = cqupt_login.encrypt_sso_password("123456", salt)
    raw = _b64.b64decode(e1)
    check("密文是 16 字节对齐的 base64", len(raw) % 16 == 0, str(len(raw)))
    check("两次密文不同（前缀和 IV 随机）", e1 != e2)
    check("明文长度 = 64 前缀 + 密码", len(raw) >= 64 + 6, str(len(raw)))

    html = ('<input type="hidden" id="pwdEncryptSalt" value="abc123" />'
            '<input type="hidden" name="execution" value="e1s1" />')
    check("从页面取到 salt", cqupt_login._html_value(html, "pwdEncryptSalt") == "abc123")
    check("从页面取到 execution", cqupt_login._html_value(html, "execution") == "e1s1")
    check("取不到时返回空串", cqupt_login._html_value(html, "no-such") == "")

    u = cqupt_login.login_url_for("http://a/b.php")
    check("service 被 URL 编码", "service=http%3A%2F%2Fa%2Fb.php" in u, u[:60])

    err = cqupt_login._cas_error(
        '<span id="showErrorTip" class="form-error"><span>该账号非常用账号或用户名密码有误</span></span>')
    check("能抠出认证错误提示", "用户名密码有误" in err, err)

    need = [n for n, _u, need_login in cqupt_login.SHORTCUTS if need_login]
    check("个人服务 / 考试安排 需要登录", need == ["个人服务", "考试安排"], str(need))
    check("学在重邮不自动登录（Keycloak state 绑浏览器会话）",
          all(n != "学在重邮" for n in need), str(need))
    check("教务在线提供新旧两个地址",
          cqupt_login.JW_NEW.startswith("https://jw.cqupt.edu.cn")
          and "indexold.php" in cqupt_login.JW_OLD,
          cqupt_login.JW_OLD)


def test_debug_redaction():
    """调试响应落盘时必须打码，不能把明文口令写出来。"""
    print("\n⑬ 调试响应打码（口令不能落盘）")
    url = ("http://192.168.200.2:801/eportal/?c=Portal&a=login"
           "&user_password=PLAINTEXT-PW&upass=OTHER-PW&wlan_user_ip=1.2.3.4")
    out = cqupt_login.redact(url)
    check("URL 里的口令被打码",
          "PLAINTEXT-PW" not in out and "OTHER-PW" not in out, out)
    check("非敏感参数保留", "wlan_user_ip=1.2.3.4" in out, out)
    acct_url = "a=login&user_account=%2C0%2C2024000001%40telecom&DDDDD=2024000001"
    check("账号也被打码",
          "2024000001" not in cqupt_login.redact(acct_url), cqupt_login.redact(acct_url))
    check("空串安全", cqupt_login.redact("") == "")

    # 真实落盘路径也检查一遍
    import os
    resp = cqupt_login.Resp(500, url, {}, b"<html>err</html>")
    cqupt_login.save_debug("selftest-redact", resp)
    d = os.path.join(cqupt_login.data_dir(), "debug")
    hit = False
    for name in os.listdir(d):
        if name.endswith("_selftest-redact.html"):
            data = open(os.path.join(d, name), encoding="utf-8").read()
            hit = "PLAINTEXT-PW" not in data and "user_password=***" in data
            os.remove(os.path.join(d, name))
    check("写到磁盘的调试文件里没有明文口令", hit)


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        cleanup_home()
