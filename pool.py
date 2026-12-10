"""Etapa 6: monta o seu pool pessoal de campeões.

Junta duas fontes:
  - champion-mastery-v4: pontos de maestria em cada campeão (mostra o que você
    já jogou muito, mas NÃO diz em qual role)
  - seu histórico de ranqueadas (flex e solo/duo): em qual role você jogou
    cada campeão recentemente e quantas vitórias teve

Salva em data/pool.json (fica fora do git, como todo o data/).

Etapa 10: nas mesmas partidas, conta quem jogou no seu time e atualiza os seus
amigos em data/friends.json (ver friends.py). Não custa nenhuma requisição a mais.

Rode (na primeira vez):  python pool.py --riot-id "SeuNome#BR1"
Para atualizar depois:   python pool.py          (lembra o Riot ID salvo)

Mais partidas:           python pool.py --matches 500 --queues flex

Custa 1 requisição por partida (padrão: até 300 por fila) na rota 'americas'.
Com o limite de 100 a cada 2 minutos, 400 partidas levam uns 8 minutos. Se o
crawler estiver rodando, os dois dividem o limite e ficam mais lentos.
"""
import argparse
import json
import time

from riotwatcher import LolWatcher, RiotWatcher

from config import FRIENDS_FILE, PLATFORM, POOL_FILE, REGION, get_api_key
from crawler import KeyExpired, MIN_DURATION, call_api
from ddragon import load_champions
from friends import print_friends, update_from_history
from recommender import ROLE_LABEL

# Filas ranqueadas no match-v5. O crawler usa só a solo/duo (dados gerais),
# mas o SEU histórico pode vir de qualquer uma das duas.
QUEUES = {"flex": 440, "solo": 420}


def load_saved():
    if POOL_FILE.exists():
        return json.loads(POOL_FILE.read_text(encoding="utf-8"))
    return {}


def fetch_history(lol, puuid, n_matches, queues):
    """Lê as suas últimas ranqueadas nas filas pedidas. Retorna:
      history:   {championId: {role: [jogos, vitórias]}}
      teammates: {puuid: {"name", "games", "wins"}} de quem jogou NO SEU TIME (etapa 10)"""
    ids = []
    for queue_name in queues:
        # A API devolve no máximo 100 ids por chamada: pedimos em "páginas" de 100
        # (start=0, 100, 200...) até ter n_matches ou acabar o histórico.
        found = []
        while len(found) < n_matches:
            count = min(100, n_matches - len(found))
            page = call_api(lol.match.matchlist_by_puuid, REGION, puuid,
                            queue=QUEUES[queue_name], start=len(found), count=count) or []
            found += page
            if len(page) < count:
                break  # não há mais partidas nessa fila
        print(f"{queue_name}: {len(found)} partidas encontradas")
        ids += found
    print(f"Lendo {len(ids)} partidas do seu histórico...")
    history, teammates = {}, {}
    for i, match_id in enumerate(ids, 1):
        if i % 20 == 0:
            print(f"  {i}/{len(ids)}")
        data = call_api(lol.match.by_id, REGION, match_id)
        if not data or data["info"]["gameDuration"] < MIN_DURATION:
            continue
        me = next((p for p in data["info"]["participants"] if p["puuid"] == puuid), None)
        if me is None:
            continue
        # Etapa 10: quem estava no seu time. Os ids vêm do mais novo para o mais antigo
        # (em cada fila), então o 1º nome visto de cada pessoa é o mais recente.
        for p in data["info"]["participants"]:
            if p["teamId"] != me["teamId"] or p["puuid"] == puuid:
                continue
            name = f"{p.get('riotIdGameName', '')}#{p.get('riotIdTagline', '')}"
            mate = teammates.setdefault(p["puuid"], {"name": name, "games": 0, "wins": 0})
            mate["games"] += 1
            mate["wins"] += int(p["win"])
        if not me.get("teamPosition"):
            continue
        # JSON só aceita chave string, por isso str(championId).
        stats = history.setdefault(str(me["championId"]), {}).setdefault(me["teamPosition"], [0, 0])
        stats[0] += 1
        stats[1] += int(me["win"])
    return history, teammates


def print_summary(pool):
    champs = load_champions()
    name = lambda cid: champs.get(int(cid), cid)

    print("\n=== Maiores maestrias ===")
    top = sorted(pool["mastery"].items(), key=lambda kv: kv[1], reverse=True)[:10]
    for cid, pts in top:
        print(f"  {name(cid):15} {pts:>9,} pontos".replace(",", "."))

    print("\n=== O que você jogou recentemente, por role ===")
    by_role = {}
    for cid, roles in pool["history"].items():
        for role, (games, wins) in roles.items():
            by_role.setdefault(role, []).append((games, wins, cid))
    for role in ROLE_LABEL:
        rows = sorted(by_role.get(role, []), reverse=True)
        if rows:
            text = ", ".join(f"{name(c)} {g}j/{w}v" for g, w, c in rows[:6])
            print(f"  {ROLE_LABEL[role]:6} {text}")


def main():
    parser = argparse.ArgumentParser(description="Monta o seu pool pessoal.")
    parser.add_argument("--riot-id", help='ex.: "Nome#BR1" (só na primeira vez)')
    parser.add_argument("--matches", type=int, default=300,
                        help="quantas partidas recentes ler POR FILA (padrão 300)")
    parser.add_argument("--queues", nargs="+", choices=list(QUEUES), default=["flex", "solo"],
                        help="filas do seu histórico (padrão: flex solo)")
    args = parser.parse_args()

    saved = load_saved()
    riot_id = args.riot_id or saved.get("riot_id")
    if not riot_id or "#" not in riot_id:
        print('Informe seu Riot ID:  python pool.py --riot-id "Nome#TAG"')
        return
    game_name, tag_line = riot_id.rsplit("#", 1)

    key = get_api_key()
    try:
        # account-v1 fica na classe RiotWatcher (é da Riot em geral, não só do LoL).
        account = call_api(RiotWatcher(key).account.by_riot_id, REGION, game_name, tag_line)
        if not account:
            print(f"Riot ID '{riot_id}' não encontrado. Confira nome e tag.")
            return
        puuid = account["puuid"]

        lol = LolWatcher(key)
        masteries = call_api(lol.champion_mastery.by_puuid, PLATFORM, puuid) or []
        history, teammates = fetch_history(lol, puuid, args.matches, args.queues)
    except KeyExpired as err:
        print(f"A Riot recusou o pedido: {err}")
        print("Se resetar a key não resolver: rode python test_key.py para ver qual endpoint falha.")
        return

    pool = {
        "riot_id": riot_id,
        "puuid": puuid,
        "updated_at": int(time.time()),
        "mastery": {str(m["championId"]): m["championPoints"] for m in masteries},
        "history": history,
    }
    POOL_FILE.write_text(json.dumps(pool, indent=2), encoding="utf-8")
    print_summary(pool)
    print(f"\nSalvo em {POOL_FILE.name}. O recommender.py vai usar automaticamente.")

    # Etapa 10: amigos (de graça: veio das mesmas partidas).
    print_friends(update_from_history(teammates))
    print(f'\nSalvo em {FRIENDS_FILE.name}. Ajuste com: python friends.py --add "Nome#TAG" / --remove "Nome"')


if __name__ == "__main__":
    main()
