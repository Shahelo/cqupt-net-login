@echo off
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
