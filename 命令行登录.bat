@echo off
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
