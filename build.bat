@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ==========================================
echo   573Helper 打包脚本（PyInstaller 单文件）
echo ==========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 python，请先安装 Python 3.10 及以上版本并加入 PATH。
    pause
    exit /b 1
)

echo [1/4] 安装运行依赖...
python -m pip install -r requirements.txt
if errorlevel 1 goto :fail

echo [2/4] 检查 PyInstaller...
python -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo 未安装 PyInstaller，正在安装...
    python -m pip install pyinstaller
    if errorlevel 1 goto :fail
)

echo [3/4] 重新生成图标（失败不影响打包，沿用已有 assets\app.ico）...
python scripts\make_icon.py >nul 2>nul

echo [4/4] 开始打包，请稍候（约 1-3 分钟）...
python -m PyInstaller --noconfirm --clean 573Helper.spec
if errorlevel 1 goto :fail

echo.
echo [完成] 已生成：%cd%\dist\573Helper.exe
echo        双击即可运行；首次启动会在 %%APPDATA%%\573Helper 自动创建配置。
echo.
pause
exit /b 0

:fail
echo.
echo [失败] 打包未完成，请查看上方红色错误信息。
echo        常见原因：网络无法下载依赖、Python 版本过低、杀毒软件拦截。
echo.
pause
exit /b 1
