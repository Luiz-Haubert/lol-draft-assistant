@echo off
chcp 65001 >nul
rem Rotina de atualização: patch novo do Data Dragon, libera os jogadores para o
rem crawler (se o patch mudou) e recalcula as estatísticas. Opcional: atualiza seu pool.

cd /d "%~dp0.."
title Atualizando o assistente de draft

if not exist ".venv\Scripts\python.exe" (
    echo Não achei a .venv do projeto. Veja a seção "Instalação" do README.
    pause
    exit /b 1
)

set "EXTRA="
choice /c SN /m "Atualizar também o seu pool pessoal (precisa da key)"
rem choice devolve 1 para a primeira letra (S) e 2 para a segunda (N).
if errorlevel 2 goto rodar

set "EXTRA=--pool"
if "%RIOT_API_KEY%"=="" (
    echo Pegue sua key em https://developer.riotgames.com ^(ela vence a cada 24 h^).
    set /p RIOT_API_KEY=Cole sua key da Riot e aperte Enter:
)

:rodar
echo.
".venv\Scripts\python.exe" update_patch.py %EXTRA%

echo.
echo Se saiu patch novo, rode o coletar.bat para juntar partidas do patch.
echo Se o assistente estiver aberto no navegador, clique em "Recarregar dados".
pause
