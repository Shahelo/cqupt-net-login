# -*- coding: utf-8 -*-
"""
保活模式（--watch）的行为测试：
  1) 起来之后掉线会自动重连；
  2) 第二个实例会被端口锁挡住（不会两个进程互相打架）。

  python tests/watch_test.py
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import mock_portal  # noqa: E402
import cqupt_login  # noqa: E402

PORT = 801

def cleanup_home():
    """跑完清掉临时配置，别把带凭据的文件留在工程目录里。"""
    import shutil
    shutil.rmtree(os.path.join(ROOT, HOME_NAME), ignore_errors=True)

HOME_NAME = ".watchtest-home"
failures = []


def check(name, cond, extra=""):
    print(("  [PASS] " if cond else "  [FAIL] ") + name + (f"  {extra}" if extra else ""))
    if not cond:
        failures.append(name)


def main():
    home = os.path.join(ROOT, HOME_NAME)
    os.makedirs(home, exist_ok=True)
    for f in os.listdir(home):
        if f.endswith((".json", ".log")):
            os.remove(os.path.join(home, f))
    os.environ["CQUPT_NET_HOME"] = home
    os.environ["CQUPT_NET_PROBES"] = f"http://127.0.0.1:{PORT}/generate_204"
    # 用独立的锁端口，避免被用户正在运行的保活实例挡住
    os.environ["CQUPT_WATCH_PORT"] = "47822"

    srv = mock_portal.ThreadingHTTPServer(("127.0.0.1", PORT), mock_portal.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    time.sleep(0.3)

    cfg = cqupt_login.load_config()
    cfg["username"] = mock_portal.GOOD_USER
    cfg["isp"] = "电信"
    cqupt_login.set_password(cfg, mock_portal.GOOD_PASS)
    cfg["check_interval"] = 5          # 测起来快一点
    cfg["check_timeout"] = 2
    cfg["settle_timeout"] = 15

    print("① 启动保活，首轮应当自动登录")
    threading.Thread(target=cqupt_login.do_watch, args=(cfg,), daemon=True).start()
    time.sleep(3)
    check("保活首轮已认证", mock_portal.STATE["authed"])

    print("\n② 第二个实例应被单实例锁挡住")
    before = len([h for h in mock_portal.STATE["hits"]])
    threading.Thread(target=cqupt_login.do_watch, args=(cfg,), daemon=True).start()
    time.sleep(1.5)
    after = len([h for h in mock_portal.STATE["hits"]])
    check("第二个实例没发请求", after == before, f"{before} -> {after}")

    print("\n③ 模拟掉线，保活应在下一轮自动重连")
    mock_portal.STATE["authed"] = False
    ok = False
    for _ in range(12):                # 最多等 12 秒
        time.sleep(1)
        if mock_portal.STATE["authed"]:
            ok = True
            break
    check("掉线后自动重连成功", ok)

    srv.shutdown()
    print("\n" + "=" * 56)
    if failures:
        print(f"失败 {len(failures)} 项：{failures}")
        return 1
    print("全部通过 ✅")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        cleanup_home()

