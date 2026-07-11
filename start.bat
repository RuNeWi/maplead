@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul 2>&1
title MapLead Parser
cd /d "%~dp0"

set HTTP_PROXY=
set HTTPS_PROXY=
set ALL_PROXY=
set http_proxy=
set https_proxy=
set all_proxy=
set NO_PROXY=*

echo ========================================
echo   MapLead - Парсер Яндекс.Карт
echo ========================================
echo.

where py >nul 2>&1
if errorlevel 1 (
    echo [ОШИБКА] Python не найден!
    echo Установите Python с https://python.org
    goto error
)

for /f "tokens=*" %%v in ('py --version 2^>^&1') do echo Python: %%v
echo.

if not exist "venv\Scripts\python.exe" (
    echo [1/4] Создание виртуального окружения...
    py -m venv venv
    if errorlevel 1 (
        echo [ОШИБКА] Не удалось создать venv
        goto error
    )
)

set "PYTHON=venv\Scripts\python.exe"

echo [2/4] Проверка зависимостей...
"%PYTHON%" -c "import uvicorn, playwright, fastapi" >nul 2>&1
if errorlevel 1 goto install_deps
echo       Все зависимости на месте.
goto check_browser

:install_deps
echo [2/4] Установка зависимостей, подождите 1-3 мин...
"%PYTHON%" -m pip install --upgrade pip >nul 2>&1
"%PYTHON%" -m pip install PySocks >nul 2>&1
"%PYTHON%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось установить зависимости.
    echo.
    echo Попробуйте вручную:
    echo   cd /d "%~dp0"
    echo   py -m venv venv
    echo   venv\Scripts\activate
    echo   pip install -r requirements.txt
    goto error
)
echo       Зависимости установлены.

:check_browser
echo [3/4] Проверка браузера Chromium...
"%PYTHON%" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True); b.close(); p.stop()" >nul 2>&1
if errorlevel 1 goto install_browser
echo       Chromium готов.
goto start_server

:install_browser
echo [3/4] Скачивание Chromium, подождите 1-2 мин...
"%PYTHON%" -m playwright install chromium
if errorlevel 1 (
    echo [ПРЕДУПРЕЖДЕНИЕ] Chromium не установлен
) else (
    echo       Chromium установлен.
)

:start_server
echo [4/4] Запуск сервера...
echo.
echo   ========================================
echo   Откройте в браузере:
echo.
echo     http://localhost:8000
echo.
echo   Для остановки нажмите Ctrl+C
echo   ========================================
echo.

"%PYTHON%" run.py
if errorlevel 1 (
    echo.
    echo [ОШИБКА] Не удалось запустить сервер на порту 8000.
    echo Возможно порт уже занят. Закройте другие копии программы
    echo или перезагрузите компьютер.
    goto error
)
goto end

:error
echo.
echo ========================================
echo   Произошла ошибка. См. текст выше.
echo ========================================
pause
exit /b 1

:end
pause
exit /b 0
