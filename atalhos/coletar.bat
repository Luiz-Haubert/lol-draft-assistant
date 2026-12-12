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
rem Sempre pergunta: uma janela aberta a partir de um PowerShell herda a key de lá,
rem que pode já ter vencido. Enter mantém a key atual; colar uma nova troca.
echo Pegue sua key em https://developer.riotgames.com ^(ela vence a cada 24 h^).
if defined RIOT_API_KEY echo Esta janela já tem uma key ^(termina em ...%RIOT_API_KEY:~-4%^). Enter = usar ela.
set "NOVA="
set /p NOVA=Cole sua key da Riot e aperte Enter: 
rem Tira aspas e espaços que vierem junto ao colar.
if defined NOVA set "NOVA=%NOVA:"=%"
if defined NOVA set "NOVA=%NOVA: =%"
if defined NOVA set "RIOT_API_KEY=%NOVA%"
if not defined RIOT_API_KEY (
    echo Sem key não dá para coletar.
    pause
    exit /b 1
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
