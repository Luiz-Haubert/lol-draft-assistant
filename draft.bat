@echo off
rem Abre o assistente de draft no navegador com dois cliques.
rem Usa o Python da .venv direto, entao nao precisa ativar nada.

rem Vai para a pasta onde este arquivo esta (funciona mesmo por atalho).
cd /d "%~dp0"
title Assistente de draft

if not exist ".venv\Scripts\python.exe" (
    echo Nao achei a .venv nesta pasta. Rode antes:
    echo   python -m venv .venv
    echo   .venv\Scripts\python.exe -m pip install -r requirements.txt
    pause
    exit /b 1
)

echo Abrindo o assistente de draft em http://localhost:8501 ...
echo Para fechar, feche esta janela.
echo.

rem Abre o navegador depois de 3 segundos, quando o servidor ja subiu.
start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://localhost:8501"

rem headless: nao pergunta e-mail na primeira vez; gatherUsageStats: nao envia estatisticas de uso.
".venv\Scripts\python.exe" -m streamlit run app.py --server.headless true --browser.gatherUsageStats false

rem Se o Streamlit fechar com erro, a janela fica aberta para voce ler a mensagem.
pause
