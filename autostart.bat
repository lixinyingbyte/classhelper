@echo off
chcp 65001 >nul
setlocal
rem 573Helper 开机自启管理脚本
rem   双击              -> 安装开机自启（默认使用 dist\573Helper.exe，没有则回退 pythonw main.py）
rem   autostart.bat install [exe路径]   -> 安装/更新；可指定任意位置的 573Helper.exe
rem   autostart.bat status              -> 查看当前自启状态
rem   autostart.bat uninstall           -> 取消开机自启
rem 原理：在当前用户“启动”文件夹写入 573Helper.lnk 快捷方式，登录后自动运行；不需要管理员权限。

set "ACTION=%~1"
set "EXE_ARG=%~2"
if "%ACTION%"=="" (
    set "ACTION=install"
    set "DOUBLE_CLICK=1"
)

rem 注意：未指定 exe 时不传 -Exe 参数（空字符串在部分调用方式下会被丢弃）
if "%EXE_ARG%"=="" (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\autostart.ps1" -Action "%ACTION%"
) else (
    powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\autostart.ps1" -Action "%ACTION%" -Exe "%EXE_ARG%"
)
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
    echo [失败] 开机自启设置未完成，请查看上方错误信息。
    echo        常见原因：找不到 dist\573Helper.exe 且未安装 Python；指定的 exe 路径不存在。
    if defined DOUBLE_CLICK pause
    exit /b %RC%
)

if /i "%ACTION%"=="install" echo [完成] 已加入开机自启：登录 Windows 后会自动启动 573Helper（托盘 + 悬浮窗）。
if /i "%ACTION%"=="uninstall" echo [完成] 已取消开机自启，573Helper 不会再随 Windows 自动启动。
if /i "%ACTION%"=="status" echo [提示] 以上为当前开机自启状态。
if defined DOUBLE_CLICK pause
exit /b 0
