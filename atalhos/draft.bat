@echo off
chcp 65001 >nul
rem Abre o assistente de draft no navegador (lê o cliente ao vivo). Não precisa de key.

rem Vai para a pasta do projeto (a pasta acima de "atalhos"), mesmo se aberto por atalho.
cd /d "%~dp0.."
title Assistente de draft

if not exist ".venv\Scripts\python.exe" (
    echo Não achei a .venv do projeto. Veja a seção "Instalação" do README.
    pause
    exit /b 1
)

echo Abrindo o assistente de draft em http://localhost:8501 ...
echo Para fechar, feche esta janela.
echo.

rem Abre o navegador depois de 3 segundos, quando o servidor já subiu.
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8501"

rem headless: não pergunta e-mail na primeira vez; gatherUsageStats: não envia estatísticas de uso.
".venv\Scripts\python.exe" -m streamlit run app.py --server.headless true --browser.gatherUsageStats false

rem Se o Streamlit fechar com erro, a janela fica aberta para você ler a mensagem.
pause
