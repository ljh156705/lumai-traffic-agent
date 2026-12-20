@echo off
chcp 65001 >nul
rem 源码方式启动：首次运行自动创建虚拟环境并装依赖，然后启动服务并打开浏览器。
rem 用法：双击本文件；或在命令行里  scripts\start.bat [--port 8300] [--no-browser]
setlocal
cd /d "%~dp0.."

if not exist .venv\Scripts\python.exe (
  echo [首次运行] 创建虚拟环境并安装后端依赖，请稍候...
  python -m venv .venv || goto :fail
  .venv\Scripts\python -m pip install -r backend\requirements.txt || goto :fail
)

if not exist frontend\dist\index.html (
  echo [提示] 还没有构建前端：需要 Node.js，执行  npm --prefix frontend install ^&^& npm --prefix frontend run build
  echo        或者直接使用打包好的 dist\traffic-agent\traffic-agent.exe
  pause
)

.venv\Scripts\python backend\run.py %*
goto :eof

:fail
echo 依赖安装失败：请确认已安装 Python 3.11 及以上，并能访问 pip 源。
pause
