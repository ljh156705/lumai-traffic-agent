@echo off
chcp 65001 >nul
rem 一键打包：构建前端 -> PyInstaller onedir -> dist\traffic-agent\traffic-agent.exe
rem 首次运行会自动安装 PyInstaller。精简版（不含 SUMO，约 100MB）：先注释 build_exe.spec 里的 SUMO 段。
setlocal
cd /d "%~dp0.."
call scripts\build_frontend.bat || exit /b 1
cd /d "%~dp0.."
.venv\Scripts\python -m PyInstaller --version >nul 2>&1 || .venv\Scripts\python -m pip install pyinstaller || exit /b 1
.venv\Scripts\python -m PyInstaller scripts\build_exe.spec --noconfirm --distpath dist --workpath build\pyi
if errorlevel 1 ( echo 打包失败 & exit /b 1 )
echo.
echo 打包完成：dist\traffic-agent\traffic-agent.exe
