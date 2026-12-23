@echo off
chcp 65001 >nul
cd /d "%~dp0"
title FileSense 启动器

echo ========================================
echo   FileSense 本地智能管家
echo ========================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未检测到 Python。
    echo 请先安装 Python 3.10 或更高版本，安装时勾选 Add Python to PATH。
    echo 下载地址：https://www.python.org/downloads/
    echo.
    pause
    exit /b 1
)

python -c "import webview" >nul 2>nul
if errorlevel 1 (
    echo [提示] 首次运行，正在安装依赖，请稍候...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [错误] 依赖安装失败，请检查网络后重试。
        pause
        exit /b 1
    )
)

echo 正在启动 FileSense...
echo.
python app.py
if errorlevel 1 (
    echo.
    echo [提示] 程序异常退出，错误信息见上方。
    pause
)
