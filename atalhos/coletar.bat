@echo off
chcp 65001 >nul
rem Coleta partidas (crawler) e, no fim, recalcula as estatísticas.
rem Pode deixar rodando à noite. Para parar: Ctrl+C e depois responda N
rem para "Deseja finalizar o arquivo em lotes?", assim as estatísticas são recalculadas.

cd /d "%~dp0.."
title Coletando partidas

if not exist ".venv\Scripts\python.exe" (
    echo Não achei a .venv do projeto. Veja a seção "Instalação" do README.
    pause
    exit /b 1
)

rem A key fica só nesta janela (não é salva em lugar nenhum).
if "%RIOT_API_KEY%"=="" (
    echo Pegue sua key em https://developer.riotgames.com ^(ela vence a cada 24 h^).
    set /p RIOT_API_KEY=Cole sua key da Riot e aperte Enter:
)

echo.
echo Coletando... a coleta continua de onde parou da última vez.
echo Para parar: Ctrl+C, depois responda N para recalcular as estatísticas.
echo.
rem Meta bem alta: roda até você parar (ou até a key vencer).
".venv\Scripts\python.exe" crawler.py --target 10000000

echo.
echo Recalculando as estatísticas...
".venv\Scripts\python.exe" aggregate.py

echo.
echo Pronto. Se o assistente estiver aberto no navegador, clique em "Recarregar dados".
pause
