"""Testa a sua key da Riot em CADA endpoint que o projeto usa.

Por que um por um? 403 nem sempre é key vencida: se só um endpoint falha e os
outros funcionam, o problema é aquele endpoint (bloqueado ou mudou), e resetar
a key não resolve.

Rode:  python test_key.py
"""
from riotwatcher import ApiError, LolWatcher, RiotWatcher

from config import PLATFORM, QUEUE_ID, QUEUE_NAME, REGION, get_api_key


def check_format(key):
    """Confere o formato sem mostrar a key: RGAPI- + 36 caracteres (42 no total)."""
    problems = []
    if not key.startswith("RGAPI-"):
        problems.append("não começa com RGAPI-")
    if len(key) != 42:
        problems.append(f"tem {len(key)} caracteres (o normal é 42)")
    if any(ch.isspace() for ch in key):
        problems.append("tem espaço ou quebra de linha no meio")
    if problems:
        print("Formato da key estranho: " + "; ".join(problems))
        print("  Copie de novo no site, pelo botão de copiar, e cole sem aspas.\n")
    else:
        print(f"Formato da key OK (RGAPI-...{key[-4:]})\n")


def try_call(label, func, *args, **kwargs):
    """Chama um endpoint e imprime OK ou o erro. Retorna o resultado ou None."""
    try:
        result = func(*args, **kwargs)
        print(f"  OK    {label}")
        return result
    except ApiError as err:
        response = err.response
        body = (response.text or "").strip()[:150]
        print(f"  ERRO  {label}: {response.status_code} | {body or '(resposta vazia)'}")
        return None


def main():
    key = get_api_key()
    check_format(key)
    lol, riot = LolWatcher(key), RiotWatcher(key)

    print("Testando os endpoints:")
    status = try_call("status do servidor (lol-status-v4)", lol.lol_status_v4.platform_data, PLATFORM)
    entries = try_call("jogadores Esmeralda I (league-v4)",
                       lol.league.entries, PLATFORM, QUEUE_NAME, "EMERALD", "I", page=1)
    try_call("liga Mestre (league-v4 apex)", lol.league.masters_by_queue, PLATFORM, QUEUE_NAME)
    try_call("conta por Riot ID (account-v1)", riot.account.by_riot_id, REGION, "Faker", "KR1")

    match_ids = None
    if entries:
        puuid = entries[0]["puuid"]
        match_ids = try_call("lista de partidas (match-v5)",
                             lol.match.matchlist_by_puuid, REGION, puuid, queue=QUEUE_ID, count=5)
        try_call("maestria (champion-mastery-v4)", lol.champion_mastery.by_puuid, PLATFORM, puuid)
    if match_ids:
        try_call("detalhes de uma partida (match-v5)", lol.match.by_id, REGION, match_ids[0])

    print()
    if status is None and entries is None:
        print("Nada funcionou: a key está errada ou vencida. Gere outra no site (Regenerate API Key),")
        print("abra uma janela NOVA do PowerShell e defina $env:RIOT_API_KEY de novo.")
    elif status is not None and entries is None:
        print("A key funciona, mas o league-v4 falhou: o problema é o endpoint, não a key.")
    else:
        print("Se algo acima deu ERRO e o resto OK, o problema é aquele endpoint, não a key.")


if __name__ == "__main__":
    main()
