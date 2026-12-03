"""Leitura do cliente do LoL (LCU) por HTTP simples, para o app.py.

O live_draft.py usa o lcu-driver (websocket + asyncio), que não combina bem com
o Streamlit. Aqui fazemos o mais simples possível: achar o cliente e fazer um GET.

Como achamos o cliente: o processo LeagueClientUx.exe é iniciado com dois
argumentos que nos interessam:
  --app-port=XXXXX               -> porta da API local (muda a cada vez que abre)
  --remoting-auth-token=YYYYY    -> senha temporária dessa API
Com isso fazemos GET em https://127.0.0.1:PORTA/... com usuário 'riot'.

SOMENTE LEITURA: este módulo só tem GET. Nada é enviado ao cliente.
"""
import psutil
import requests
import urllib3

# O cliente usa um certificado próprio da Riot (autoassinado). Como a conexão é
# só com o seu próprio PC (127.0.0.1), desligamos a verificação e o aviso dela.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

CLIENT_PROCESS = "LeagueClientUx.exe"
SESSION_URI = "/lol-champ-select/v1/session"


def find_client():
    """Retorna (porta, token) do cliente aberto, ou None se ele não estiver rodando."""
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            if proc.info["name"] != CLIENT_PROCESS:
                continue
            args = {}
            for arg in proc.info["cmdline"] or []:
                if arg.startswith("--") and "=" in arg:
                    key, value = arg[2:].split("=", 1)
                    args[key] = value
            if "app-port" in args and "remoting-auth-token" in args:
                return args["app-port"], args["remoting-auth-token"]
        except psutil.Error:
            continue  # processo fechou no meio, ou sem permissão: ignora
    return None


def read_session(client):
    """GET na sessão da seleção de campeões.

    Retorna (status, sessão):
      ('ok', dict)            -> está na seleção de campeões
      ('sem_selecao', None)   -> cliente aberto, mas fora da seleção (o cliente responde 404)
      ('erro', None)          -> não deu para ler agora (cliente fechando, reiniciando...)
    """
    port, token = client
    try:
        response = requests.get(
            f"https://127.0.0.1:{port}{SESSION_URI}",
            auth=("riot", token), verify=False, timeout=2,
        )
    except requests.RequestException:
        return "erro", None
    if response.status_code == 200:
        return "ok", response.json()
    if response.status_code == 404:
        return "sem_selecao", None
    return "erro", None
