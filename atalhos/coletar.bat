@echo off
chcp 65001 >nul
rem Coleta partidas (crawler) e, no fim, faz a manutenção automática:
rem confere o patch, revalida os pesos se valer a pena e recalcula as estatísticas.
rem Pode deixar rodando à noite. Para parar: Ctrl+C e depois responda N
rem para "Deseja finalizar o arquivo em lotes?", assim a manutenção roda.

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
echo Conferindo se saiu patch novo...
".venv\Scripts\python.exe" manutencao.py --antes

echo.
echo De quantos dias para trás buscar partidas?
echo   Enter = 14 dias (normal)
echo   3     = patch saiu há poucos dias: foca no patch novo
set "DIAS="
set /p DIAS=Dias: 
if "%DIAS%"=="" set "DIAS=14"

echo.
echo Coletando partidas dos últimos %DIAS% dias... a coleta continua de onde parou da última vez.
echo Para parar: Ctrl+C, depois responda N para rodar a manutenção.
echo.
rem Meta bem alta: roda até você parar (ou até a key vencer).
".venv\Scripts\python.exe" crawler.py --target 10000000 --days %DIAS%

echo.
echo Manutenção: patch, pesos (se precisar) e estatísticas...
".venv\Scripts\python.exe" manutencao.py
pause
