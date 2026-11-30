# -*- coding: utf-8 -*-
"""
生成两个 .bat（GBK 编码 + CRLF）。

为什么不用 UTF-8：中文 Windows 的 cmd 默认按 GBK 读批处理文件，
UTF-8 的中文会变成乱码，连 echo 里的括号都能把解析搞崩（踩过）。
"""
import io

BUILD_BAT = r"""@echo off
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================================
echo   打包 exe（onedir 模式，产物在 dist\ 和 重邮校园网助手.zip）
echo ============================================================
echo.

python "%~dp0tools\build_exe.py"
if errorlevel 1 (
    echo.
    echo [!] 打包失败，看上面的报错。
    pause
    exit /b 1
)

echo.
echo 完成。把 重邮校园网助手.zip 发给同学就行。
echo 提醒：火绒/杀毒软件可能会问一次，选"允许"。
echo.
pause
"""

LOGIN_BAT = r"""@echo off
setlocal
cd /d "%~dp0"
set PYTHONIOENCODING=utf-8

echo ============================================
echo   重邮校园网 - 命令行登录
echo ============================================
echo.

python "%~dp0cqupt_login.py" login -v
set RC=%errorlevel%

if "%RC%"=="0" (
    echo.
    echo 已连上。
    timeout /t 3 >nul
    exit /b 0
)

echo.
echo 登录没成功（退出码 %RC%）。下面这些可以直接发出来排查：
echo   - 本窗口的输出
echo   - %%APPDATA%%\CQUPT-Net\debug\ 目录里的 html
echo.
pause
exit /b %RC%
"""

FILES = [("打包exe.bat", BUILD_BAT), ("命令行登录.bat", LOGIN_BAT)]


def main():
    for name, text in FILES:
        data = text.replace("\n", "\r\n").encode("gbk")
        with open(name, "wb") as f:
            f.write(data)
        print(f"已写入 {name}，{len(data)} 字节（GBK + CRLF）")


if __name__ == "__main__":
    main()
