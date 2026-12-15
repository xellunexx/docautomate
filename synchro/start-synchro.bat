@echo off
rem Synchro for Staff Consulting: http://127.0.0.1:4810 (Docautomate shows it at /portal)
cd /d "%~dp0"
if not exist node_modules call npm install --no-audit --no-fund
if not exist web\dist\index.html call npm run build
set ERP_PORT=4810
node server\index.js
