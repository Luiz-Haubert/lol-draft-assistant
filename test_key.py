"""Testa se a sua key da Riot funciona, chamando os dois endpoints que o crawler vai usar.

Rode:  python test_key.py
"""
from riotwatcher import ApiError, LolWatcher

from config import PLATFORM, QUEUE_ID, QUEUE_NAME, REGION, get_api_key


def main():
    watcher = LolWatcher(get_api_key())  # o riotwatcher espera sozinho quando bate no rate limit

    # 1) league-v4: primeira página de jogadores Esmeralda I na BR1
    try:
        entries = watcher.league.entries(PLATFORM, QUEUE_NAME, "EMERALD", "I", page=1)
    except ApiError as err:
        status = err.response.status_code
        if status == 401:
            print("401: key ausente ou mal formatada.")
        elif status == 403:
            print("403: key inválida ou EXPIRADA (keys de desenvolvimento expiram a cada 24h).")
        else:
            print(f"Erro {status}: {err}")
        return

    print(f"league-v4 OK: {len(entries)} jogadores na página 1 de EMERALD I")
    first = entries[0]
    print(f"  exemplo: {first['leaguePoints']} PdL, {first['wins']}V/{first['losses']}D, puuid={first['puuid'][:12]}...")

    # 2) match-v5: últimas 5 partidas ranqueadas desse jogador (note: REGION = 'americas')
    match_ids = watcher.match.matchlist_by_puuid(REGION, first["puuid"], queue=QUEUE_ID, count=5)
    print(f"match-v5 OK: {match_ids}")

    print("\nTudo certo! Sua key funciona.")


if __name__ == "__main__":
    main()
