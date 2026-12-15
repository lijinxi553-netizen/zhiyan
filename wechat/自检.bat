@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
set "PY=..\runtime\python\python.exe"
if not exist "%PY%" set "PY=..\..\runtime\python\python.exe"
if not exist "%PY%" set "PY=python"

echo ============================================
echo   微信自动化 · 引擎自检
echo   前提：微信已启动并登录，窗口不要最小化
echo ============================================
echo.

"%PY%" -X utf8 -m versions.generic
echo.
echo --------------------------------------------
echo   测一条真实消息（发到「文件传输助手」）
echo --------------------------------------------
choice /c YN /n /m "要发送一条测试消息吗？(Y/N) "
if errorlevel 2 goto end
"%PY%" -X utf8 -m versions.generic --send "文件传输助手" "自检消息：如果你看到这条，说明自动发送正常。"
echo.

:end
echo.
pause
