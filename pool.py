"""Etapas 6, 10 e 11: monta o seu pool de campeões, acha os amigos e o pool deles.

Junta duas fontes:
  - champion-mastery-v4: pontos de maestria em cada campeão (mostra o que a pessoa
    já jogou muito, mas NÃO diz em qual role)
  - histórico de ranqueadas (flex e solo/duo): em qual role a pessoa jogou
    cada campeão recentemente e quantas vitórias teve

Salva em data/pool.json (fica fora do git, como todo o data/).

Etapa 10: nas mesmas partidas, conta quem jogou no seu time e atualiza os seus
amigos em data/friends.json (ver friends.py). Não custa nenhuma requisição a mais.

Etapa 11: com --friends, monta o pool de cada amigo e salva em data/friend_pools.json.
Toda partida baixada fica guardada em data/match_cache.db. Como vocês jogam juntos,
a mesma partida aparece no histórico de vários amigos e só é baixada uma vez; nas
próximas atualizações, só as partidas novas são baixadas.

Rode (na primeira vez):  python pool.py --riot-id "SeuNome#BR1"
Para atualizar depois:   python pool.py          (lembra o Riot ID salvo)
Mais partidas:           python pool.py --matches 500 --queues flex
Pool dos amigos:         python pool.py --friends            (padrão: 100 flex por amigo)
                         python pool.py --friends --matches 200 --queues flex solo

Custa 1 requisição por partida que ainda não está no cache, na rota 'americas'.
Com o limite de 100 a cada 2 minutos, 400 partidas novas levam uns 8 minutos. Se o
crawler estiver rodando, os dois dividem o limite e ficam mais lentos.
"""
import argparse
import json
import sqlite3
import time

from riotwatcher import LolWatcher, RiotWatcher

from config import (FRIEND_POOLS_FILE, FRIENDS_FILE, MATCH_CACHE_FILE, PLATFORM, POOL_FILE,
                    REGION, get_api_key)
from crawler import KeyExpired, MIN_DURATION, call_api
from ddragon import load_champions
from friends import load_friends, print_friends, update_from_history
from recommender import ROLE_LABEL

# Filas ranqueadas no match-v5. O crawler usa só a solo/duo (dados gerais),
# mas o SEU histórico pode vir de qualquer uma das duas.
QUEUES = {"flex": 440, "solo": 420}
# O que guardamos de cada jogador no cache (o JSON completo da partida é enorme).
KEEP = ("puuid", "teamId", "championId", "teamPosition", "win", "riotIdGameName", "riotIdTagline")


class MatchCache:
    """Partidas já baixadas, num SQLite: match_id -> resumo da partida (JSON).
    get() devolve do cache se tiver; senão baixa, guarda e devolve."""

    def __init__(self, path=MATCH_CACHE_FILE):
        self.conn = sqlite3.connect(path)
        self.conn.execute("CREATE TABLE IF NOT EXISTS matches (match_id TEXT PRIMARY KEY, data TEXT)")
        self.hits = self.downloads = 0

    def get(self, lol, match_id):
        row = self.conn.execute("SELECT data FROM matches WHERE match_id = ?", (match_id,)).fetchone()
        if row:
            self.hits += 1
            return json.loads(row[0])
        data = call_api(lol.match.by_id, REGION, match_id)
        if not data:
            return None  # não guarda: pode ter sido um erro passageiro
        info = data["info"]
        slim = {
            "gameDuration": info["gameDuration"],
            "participants": [{k: p.get(k) for k in KEEP} for p in info["participants"]],
        }
        self.conn.execute("INSERT OR REPLACE INTO matches VALUES (?, ?)", (match_id, json.dumps(slim)))
        self.conn.commit()  # grava na hora: se você parar com Ctrl+C, nada se perde
        self.downloads += 1
        return slim


def load_saved():
    if POOL_FILE.exists():
        return json.loads(POOL_FILE.read_text(encoding="utf-8"))
    return {}


def fetch_history(lol, puuid, n_matches, queues, cache: MatchCache, indent=""):
    """Lê as últimas ranqueadas de alguém nas filas pedidas. Retorna:
      history:   {championId: {role: [jogos, vitórias]}}
      teammates: {puuid: {"name", "games", "wins"}} de quem jogou NO MESMO TIME (etapa 10)"""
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
        print(f"{indent}{queue_name}: {len(found)} partidas encontradas")
        ids += found
    before = cache.downloads
    history, teammates = {}, {}
    for i, match_id in enumerate(ids, 1):
        if i % 20 == 0:
            print(f"{indent}  {i}/{len(ids)} ({cache.downloads - before} baixadas, o resto já estava no cache)")
        data = cache.get(lol, match_id)
        if not data or data["gameDuration"] < MIN_DURATION:
            continue
        me = next((p for p in data["participants"] if p["puuid"] == puuid), None)
        if me is None:
            continue
        # Etapa 10: quem estava no mesmo time. Os ids vêm do mais novo para o mais antigo
        # (em cada fila), então o 1º nome visto de cada pessoa é o mais recente.
        for p in data["participants"]:
            if p["teamId"] != me["teamId"] or p["puuid"] == puuid:
                continue
            name = f"{p.get('riotIdGameName') or ''}#{p.get('riotIdTagline') or ''}"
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


def build_pool(lol, puuid, n_matches, queues, cache, indent=""):
    """Maestria + histórico de uma pessoa. Retorna (pool, teammates)."""
    masteries = call_api(lol.champion_mastery.by_puuid, PLATFORM, puuid) or []
    history, teammates = fetch_history(lol, puuid, n_matches, queues, cache, indent)
    pool = {
        "updated_at": int(time.time()),
        "mastery": {str(m["championId"]): m["championPoints"] for m in masteries},
        "history": history,
    }
    return pool, teammates


def print_summary(pool, title="Maiores maestrias", n_mastery=10, n_role=6, indent=""):
    champs = load_champions()
    name = lambda cid: champs.get(int(cid), cid)

    if n_mastery:
        print(f"\n{indent}=== {title} ===")
        top = sorted(pool["mastery"].items(), key=lambda kv: kv[1], reverse=True)[:n_mastery]
        for cid, pts in top:
            print(f"{indent}  {name(cid):15} {pts:>9,} pontos".replace(",", "."))
        print(f"\n{indent}=== Jogou recentemente, por role ===")

    by_role = {}
    for cid, roles in pool["history"].items():
        for role, (games, wins) in roles.items():
            by_role.setdefault(role, []).append((games, wins, cid))
    for role in ROLE_LABEL:
        rows = sorted(by_role.get(role, []), reverse=True)
        if rows:
            text = ", ".join(f"{name(c)} {g}j/{w}v" for g, w, c in rows[:n_role])
            print(f"{indent}  {ROLE_LABEL[role]:6} {text}")


def update_friends(lol, n_matches, queues, cache):
    """Etapa 11: pool de cada amigo da lista (data/friends.json) -> data/friend_pools.json.
    Grava depois de cada amigo: se você parar no meio, os que já foram ficam salvos."""
    friends = load_friends().get("friends", [])
    if not friends:
        print("Nenhum amigo na lista. Rode 'python pool.py' primeiro ou use friends.py --add.")
        return
    saved = json.loads(FRIEND_POOLS_FILE.read_text(encoding="utf-8")) if FRIEND_POOLS_FILE.exists() else {}
    keep = {f["puuid"] for f in friends}
    saved = {p: v for p, v in saved.items() if p in keep}  # tira quem saiu da lista
    for i, friend in enumerate(friends, 1):
        print(f"\n[{i}/{len(friends)}] {friend['name']}")
        pool, _ = build_pool(lol, friend["puuid"], n_matches, queues, cache, indent="  ")
        saved[friend["puuid"]] = {"name": friend["name"], **pool}
        FRIEND_POOLS_FILE.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
        print_summary(pool, n_mastery=0, n_role=4, indent="  ")
    print(f"\nPartidas: {cache.downloads} baixadas, {cache.hits} já estavam no cache.")
    print(f"Salvo em {FRIEND_POOLS_FILE.name}. O assistente usa na lane de cada amigo, ao vivo.")


def main():
    parser = argparse.ArgumentParser(description="Monta o seu pool pessoal (ou o dos seus amigos).")
    parser.add_argument("--riot-id", help='ex.: "Nome#BR1" (só na primeira vez)')
    parser.add_argument("--friends", action="store_true",
                        help="monta o pool de cada amigo da lista em vez do seu")
    parser.add_argument("--matches", type=int,
                        help="quantas partidas recentes ler POR FILA (padrão: 300 seu, 100 por amigo)")
    parser.add_argument("--queues", nargs="+", choices=list(QUEUES),
                        help="filas do histórico (padrão: flex solo seu, flex dos amigos)")
    args = parser.parse_args()

    key = get_api_key()
    lol = LolWatcher(key)
    cache = MatchCache()

    if args.friends:
        try:
            update_friends(lol, args.matches or 100, args.queues or ["flex"], cache)
        except KeyExpired as err:
            print(f"A Riot recusou o pedido: {err}")
            print("Os amigos que já terminaram ficaram salvos. Gere uma key nova e rode de novo.")
        return

    saved = load_saved()
    riot_id = args.riot_id or saved.get("riot_id")
    if not riot_id or "#" not in riot_id:
        print('Informe seu Riot ID:  python pool.py --riot-id "Nome#TAG"')
        return
    game_name, tag_line = riot_id.rsplit("#", 1)

    try:
        # account-v1 fica na classe RiotWatcher (é da Riot em geral, não só do LoL).
        account = call_api(RiotWatcher(key).account.by_riot_id, REGION, game_name, tag_line)
        if not account:
            print(f"Riot ID '{riot_id}' não encontrado. Confira nome e tag.")
            return
        puuid = account["puuid"]
        pool, teammates = build_pool(lol, puuid, args.matches or 300, args.queues or ["flex", "solo"], cache)
    except KeyExpired as err:
        print(f"A Riot recusou o pedido: {err}")
        print("Se resetar a key não resolver: rode python test_key.py para ver qual endpoint falha.")
        return

    pool = {"riot_id": riot_id, "puuid": puuid, **pool}
    POOL_FILE.write_text(json.dumps(pool, indent=2), encoding="utf-8")
    print_summary(pool)
    print(f"\nPartidas: {cache.downloads} baixadas, {cache.hits} já estavam no cache.")
    print(f"Salvo em {POOL_FILE.name}. O recommender.py vai usar automaticamente.")

    # Etapa 10: amigos (de graça: veio das mesmas partidas).
    print_friends(update_from_history(teammates))
    print(f'\nSalvo em {FRIENDS_FILE.name}. Ajuste com: python friends.py --add "Nome#TAG" / --remove "Nome"')
    print("Para o pool de cada amigo: python pool.py --friends")


if __name__ == "__main__":
    main()
