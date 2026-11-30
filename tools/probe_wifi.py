import os
import subprocess

HOME = os.path.join(os.environ["APPDATA"], "CQUPT-Net")


def run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           stdin=subprocess.DEVNULL)
        out = p.stdout or b""
        for enc in ("gbk", "utf-8"):
            try:
                return f"rc={p.returncode} :: " + out.decode(enc).strip().replace("\r\n", " | ")[:220]
            except UnicodeDecodeError:
                continue
        return f"rc={p.returncode} :: <decode fail>"
    except Exception as e:
        return f"FAIL {type(e).__name__}: {e}"


PS = ["powershell", "-NoProfile", "-NonInteractive", "-Command"]

results = {}
os.makedirs(HOME, exist_ok=True)

# 1) 现有方案：netsh 查接口
results["1_netsh_interfaces"] = run(["netsh", "wlan", "show", "interfaces"])
# 2) netsh 扫描
results["2_netsh_networks"] = run(["netsh", "wlan", "show", "networks"])
# 3) netsh 列已保存配置（不发扫描）
results["3_netsh_profiles"] = run(["netsh", "wlan", "show", "profiles"])
# 4) NLM：网络连接配置文件的名字（WiFi 时就是 SSID）
results["4_nlm_profile"] = run(PS + ["(Get-NetConnectionProfile).Name -join ';'"])
# 5) NLM + 接口类型
results["5_nlm_detail"] = run(
    PS + ["Get-NetConnectionProfile | ForEach-Object { $_.Name + '/' + $_.InterfaceAlias }"])
# 6) 直接发起连接（已在连 CQUPT，重复连接应当无害）
results["6_netsh_connect"] = run(["netsh", "wlan", "connect", "name=CQUPT", "ssid=CQUPT"])
# 7) WMI 网卡状态
results["7_nic_status"] = run(PS + ["Get-NetAdapter -Physical | Where-Object Status -eq 'Up' | Select-Object -ExpandProperty Name -join ';'"])

with open(os.path.join(HOME, "probe-wifi.txt"), "w", encoding="utf-8") as f:
    for k, v in results.items():
        f.write(f"{k}\n    {v}\n")
