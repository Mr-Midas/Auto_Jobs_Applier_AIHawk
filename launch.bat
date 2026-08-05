@echo off
title AIHawk Job Bot Suite
color 0A

:menu
cls
echo.
echo  ============================================
echo     AIHawk Job Bot Suite
echo  ============================================
echo.
echo    1^) LinkedIn Easy Apply  ^(AIHawk^)
echo    2^) Upwork Proposals     ^(UpworkScribe AI^)
echo    3^) Exit
echo.
echo  ============================================
echo.
set /p choice="  Select an option: "

if "%choice%"=="1" goto linkedin
if "%choice%"=="2" goto upwork
if "%choice%"=="3" goto exit
echo.
echo  Invalid option. Press any key to try again...
pause >nul
goto menu

:linkedin
cls
echo.
echo  Starting LinkedIn Easy Apply Bot...
echo.
cd /d "C:\Users\thome\Auto_Jobs_Applier_AIHawk"
if exist "venv\Scripts\activate.bat" (
    call venv\Scripts\activate.bat
) else if exist "virtual\Scripts\activate.bat" (
    call virtual\Scripts\activate.bat
)
python main.py
echo.
echo  LinkedIn bot finished. Press any key to return to menu...
pause >nul
goto menu

:upwork
cls
echo.
echo  Starting Upwork Proposals Bot...
echo.
cd /d "C:\Users\thome\Upwork-AI-jobs-applier"
if not exist ".env" (
    echo  ============================================
    echo   First run: You need to set up API keys
    echo  ============================================
    echo.
    echo  Copy .env.example to .env and fill in your
    echo  API key ^(OpenAI, Google, or Groq^).
    echo.
    echo  Opening .env.example for you now...
    echo.
    notepad .env.example
    echo.
    echo  After filling in .env, press any key to continue...
    pause >nul
)
call venv\Scripts\activate.bat
python main.py
echo.
echo  Upwork bot finished. Press any key to return to menu...
pause >nul
goto menu

:exit
exit
