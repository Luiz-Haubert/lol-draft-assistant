"""Etapa 10: os amigos com quem você mais joga.

Como os amigos são descobertos:
  O pool.py já baixa as suas partidas recentes, e cada partida traz os 10 jogadores.
  Ele conta quantas vezes cada pessoa jogou NO SEU TIME (sem nenhuma requisição a mais)
  e chama update_from_history() aqui. Entram os que jogaram com você pelo menos
  MIN_GAMES vezes (filtra os aleatórios), até MAX_FRIENDS no total.

Ajuste manual (se ele errar ou não achar alguém):
  python friends.py                          lista amigos e candidatos
  python friends.py --add "Nome#TAG"         adiciona (precisa da key: busca o puuid)
  python friends.py --remove "Nome"          remove (e não volta sozinho no próximo pool.py)

Arquivo: data/friends.json (fora do git: os nomes dos seus amigos não ficam públicos).
  friends    -> a lista usada pelo assistente
  candidates -> todo mundo que jogou com você 2+ vezes (para você ver quem ficou de fora)
  ignored    -> puuids que você removeu
O puuid é o identificador fixo da conta: o nome#tag pode mudar, o puuid não.
É ele que o cliente manda na seleção de campeões, e é assim que a etapa 11 reconhece os amigos.
"""
import argparse
import json
import time

from config import FRIENDS_FILE, REGION, get_api_key

MAX_FRIENDS = 10
MIN_GAMES = 5        # jogos juntos para alguém virar amigo automaticamente
MIN_CANDIDATE = 2    # para aparecer na lista de candidatos


def load_friends() -> dict:
    if FRIENDS_FILE.exists():
        return json.loads(FRIENDS_FILE.read_text(encoding="utf-8"))
    return {"friends": [], "candidates": [], "ignored": []}


def save_friends(data: dict):
    data["updated_at"] = int(time.time())
    FRIENDS_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def update_from_history(teammates: dict) -> dict:
    """teammates: {puuid: {"name", "games", "wins"}} contados pelo pool.py.
    Mantém os amigos adicionados à mão, preenche o resto com os que mais jogaram
    com você e grava. Retorna os dados gravados."""
    data = load_friends()
    ignored = set(data.get("ignored", []))
    ranked = sorted(teammates.items(), key=lambda kv: kv[1]["games"], reverse=True)
    data["candidates"] = [
        {"puuid": p, **info} for p, info in ranked if info["games"] >= MIN_CANDIDATE
    ]

    # Os manuais ficam sempre; atualiza o nome e os jogos deles se apareceram nas partidas.
    friends = []
    for f in data.get("friends", []):
        if f.get("source") == "manual":
            friends.append({**f, **teammates.get(f["puuid"], {})})
    chosen = {f["puuid"] for f in friends}
    for puuid, info in ranked:
        if len(friends) >= MAX_FRIENDS or info["games"] < MIN_GAMES:
            break
        if puuid in chosen or puuid in ignored:
            continue
        friends.append({"puuid": puuid, **info, "source": "auto"})
        chosen.add(puuid)
    data["friends"] = friends
    save_friends(data)
    return data


def print_friends(data: dict):
    friends = data.get("friends", [])
    print(f"\n=== Amigos ({len(friends)}) ===")
    if not friends:
        print(f"  nenhum. Rode o pool.py (precisa de {MIN_GAMES}+ jogos juntos) ou use --add.")
    for i, f in enumerate(friends, 1):
        games = f.get("games", 0)
        wr = f" ({f['wins'] / games:.0%} de vitória)" if games else ""
        tag = " [adicionado à mão]" if f.get("source") == "manual" else ""
        print(f"  {i}. {f['name']:28} {games:>3} jogos juntos{wr}{tag}")
    chosen = {f["puuid"] for f in friends}
    rest = [c for c in data.get("candidates", []) if c["puuid"] not in chosen][:10]
    if rest:
        print("\nTambém jogaram com você (não entraram):")
        for c in rest:
            why = " (removido)" if c["puuid"] in data.get("ignored", []) else ""
            print(f"  - {c['name']:28} {c['games']:>3} jogos{why}")


def find(data: dict, text: str):
    """Acha um amigo pelo nome (com ou sem #TAG, sem diferenciar maiúsculas)."""
    text = text.lower()
    for f in data.get("friends", []):
        name = f["name"].lower()
        if name == text or name.split("#")[0] == text:
            return f
    return None


def add_friend(riot_id: str):
    from riotwatcher import RiotWatcher  # só aqui: listar e remover não precisam da key
    from crawler import KeyExpired, call_api

    if "#" not in riot_id:
        print('Use o Riot ID completo, com a tag:  python friends.py --add "Nome#TAG"')
        return
    game_name, tag_line = riot_id.rsplit("#", 1)
    try:
        account = call_api(RiotWatcher(get_api_key()).account.by_riot_id, REGION, game_name, tag_line)
    except KeyExpired as err:
        print(f"A Riot recusou o pedido: {err}")
        return
    if not account:
        print(f"Riot ID '{riot_id}' não encontrado. Confira nome e tag.")
        return
    data = load_friends()
    puuid = account["puuid"]
    data["ignored"] = [p for p in data.get("ignored", []) if p != puuid]
    data["friends"] = [f for f in data.get("friends", []) if f["puuid"] != puuid]
    known = next((c for c in data.get("candidates", []) if c["puuid"] == puuid), {})
    data["friends"].append({
        "puuid": puuid,
        "name": f"{account['gameName']}#{account['tagLine']}",
        "games": known.get("games", 0),
        "wins": known.get("wins", 0),
        "source": "manual",
    })
    save_friends(data)
    print(f"Adicionado: {account['gameName']}#{account['tagLine']}")
    print_friends(data)


def remove_friend(text: str):
    data = load_friends()
    friend = find(data, text)
    if friend is None:
        print(f"Não achei '{text}' na lista de amigos.")
        print_friends(data)
        return
    data["friends"] = [f for f in data["friends"] if f["puuid"] != friend["puuid"]]
    # Guarda o puuid para o pool.py não colocar a pessoa de volta.
    if friend["puuid"] not in data.setdefault("ignored", []):
        data["ignored"].append(friend["puuid"])
    save_friends(data)
    print(f"Removido: {friend['name']}")
    print_friends(data)


def main():
    parser = argparse.ArgumentParser(description="Lista e ajusta os seus amigos.")
    parser.add_argument("--add", metavar='"Nome#TAG"', help="adiciona um amigo")
    parser.add_argument("--remove", metavar='"Nome"', help="remove um amigo")
    args = parser.parse_args()
    if args.add:
        add_friend(args.add)
    elif args.remove:
        remove_friend(args.remove)
    else:
        print_friends(load_friends())


if __name__ == "__main__":
    main()
