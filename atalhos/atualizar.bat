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
    echo Sem key: o pool não será atualizado.
    set "EXTRA="
)

:rodar
echo.
".venv\Scripts\python.exe" update_patch.py %EXTRA%

echo.
echo Se saiu patch novo, rode o coletar.bat para juntar partidas do patch.
echo Se o assistente estiver aberto no navegador, ele recarrega sozinho.
pause
