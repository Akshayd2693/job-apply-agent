@echo off
cd /d C:\Users\Akshay\job-apply-agent
start "" "C:\Program Files\Google\Chrome\Application\chrome.exe" --remote-debugging-port=9222 --user-data-dir="C:\Users\Akshay\chrome-agent-profile"
timeout /t 6 /nobreak > nul
.\venv\Scripts\python.exe main.py