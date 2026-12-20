@echo off
chcp 65001 >nul
rem 构建前端静态资源（需要 Node.js 18 及以上）。
cd /d "%~dp0..\frontend"
call npm install || exit /b 1
call npm run build
