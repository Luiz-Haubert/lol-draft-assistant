"""Crawler: coleta partidas ranqueadas e salva no SQLite.

Fluxo (repetido até atingir a meta):
  1. Tem partida na fila (match_queue com status 0)?  -> baixa os detalhes e salva.
  2. Fila vazia?  -> pega um jogador não visitado e busca as últimas partidas dele.
  3. O tier da vez (o com menos jogadores visitados) não tem ninguém pendente?
     -> busca mais jogadores desse tier na liga.

Tudo é salvo no banco a cada partida, então você pode parar com Ctrl+C
(ou a key pode expirar) e rodar de novo: ele continua de onde parou.

Exemplos:
  python crawler.py --target 50                      (teste rápido, ~2 min)
  python crawler.py --target 100000                  (Esmeralda+, coleta grande)
  python crawler.py --tiers DIAMOND MASTER           (só alguns tiers)
"""
import argparse
import time

import requests
from riotwatcher import ApiError, LolWatcher

from config import PLATFORM, QUEUE_ID, QUEUE_NAME, REGION, get_api_key
from db import connect

DIVISIONS = ["I", "II", "III", "IV"]
DEFAULT_TIERS = ["EMERALD", "DIAMOND", "MASTER", "GRANDMASTER", "CHALLENGER"]
# Mestre+ não tem divisões nem páginas: cada um tem um endpoint próprio
# que devolve a liga inteira de uma vez.
APEX_ENDPOINTS = {
    "MASTER": "masters_by_queue",
    "GRANDMASTER": "grandmaster_by_queue",
    "CHALLENGER": "challenger_by_queue",
}
MIN_DURATION = 5 * 60  # partidas com menos de 5 min são remakes


class KeyExpired(Exception):
    """Erro 401/403: a Riot recusou o pedido. Não adianta tentar de novo.

    Normalmente é key vencida, mas 403 também aparece quando UM endpoint está
    bloqueado ou mudou. Por isso a mensagem mostra qual endpoint falhou e o que
    a Riot respondeu. (A key vai num cabeçalho, não na URL: dá para mostrar a URL.)
    """

    def __init__(self, err):
        response = err.response
        endpoint = response.url.split("?")[0]
        body = (response.text or "").strip()[:200]
        super().__init__(f"{response.status_code} em {endpoint}\n  resposta da Riot: {body or '(vazia)'}")


# ---------------------------------------------------------------------------
# Chamadas à API com tratamento de erro
# ---------------------------------------------------------------------------
def call_api(func, *args, **kwargs):
    """Chama func(*args, **kwargs) e tenta de novo quando o erro é temporário.

    O riotwatcher já espera antes de estourar o rate limit, mas ainda podem
    aparecer 429 (limite estourado), 5xx (servidor da Riot com problema)
    ou queda de internet. Nesses casos esperamos e tentamos de novo.
    """
    for attempt in range(1, 6):
        try:
            return func(*args, **kwargs)
        except ApiError as err:
            status = err.response.status_code
            if status in (401, 403):
                raise KeyExpired(err) from err
            if status == 404:
                return None  # não existe (ex.: partida apagada) -> só pula
            if status == 429 or status >= 500:
                wait = int(err.response.headers.get("Retry-After", 10 * attempt))
                print(f"  [API {status}] esperando {wait}s (tentativa {attempt}/5)")
                time.sleep(wait)
                continue
            raise  # outro erro (400 etc.) = bug no nosso código: melhor parar e ver
        except requests.exceptions.RequestException as err:
            wait = 10 * attempt
            print(f"  [rede] {type(err).__name__}, esperando {wait}s (tentativa {attempt}/5)")
            time.sleep(wait)
    raise RuntimeError("A API falhou 5 vezes seguidas. Verifique sua internet e rode de novo.")


# ---------------------------------------------------------------------------
# Estado salvo no banco (pra saber onde paramos)
# ---------------------------------------------------------------------------
def get_state(conn, key, default):
    row = conn.execute("SELECT value FROM crawl_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO crawl_state (key, value) VALUES (?, ?)", (key, str(value)))


# ---------------------------------------------------------------------------
# Passo 3: buscar mais jogadores na liga
# ---------------------------------------------------------------------------
def insert_players(conn, entries, tier, division) -> int:
    rows = [(e["puuid"], tier, division) for e in entries if e.get("puuid")]
    conn.executemany("INSERT OR IGNORE INTO players (puuid, tier, division) VALUES (?, ?, ?)", rows)
    return len(rows)


def seed_tier(conn, watcher, tier):
    """Busca mais jogadores de UM tier. Retorna quantos achou, ou None se o tier já acabou."""
    if get_state(conn, f"seed_done_{tier}", "0") == "1":
        return None

    if tier in APEX_ENDPOINTS:
        # Mestre/Grão-Mestre/Desafiante: uma chamada traz todo mundo, e o tier "acaba".
        endpoint = getattr(watcher.league, APEX_ENDPOINTS[tier])
        league = call_api(endpoint, PLATFORM, QUEUE_NAME)
        n = insert_players(conn, (league or {}).get("entries", []), tier, "I")
        set_state(conn, f"seed_done_{tier}", 1)
        conn.commit()
        print(f"+{n} jogadores ({tier}, liga inteira)")
        return n

    # Ferro a Diamante: divisões I a IV, cada uma com várias páginas.
    div_idx = int(get_state(conn, f"seed_div_{tier}", 0))
    page = int(get_state(conn, f"seed_page_{tier}", 1))
    while div_idx < len(DIVISIONS):
        division = DIVISIONS[div_idx]
        entries = call_api(watcher.league.entries, PLATFORM, QUEUE_NAME, tier, division, page=page)
        if entries:
            n = insert_players(conn, entries, tier, division)
            set_state(conn, f"seed_page_{tier}", page + 1)
            conn.commit()
            print(f"+{n} jogadores ({tier} {division}, página {page})")
            return n
        # Página vazia = acabou essa divisão; vai para a próxima.
        div_idx, page = div_idx + 1, 1
        set_state(conn, f"seed_div_{tier}", div_idx)
        set_state(conn, f"seed_page_{tier}", page)
        conn.commit()

    set_state(conn, f"seed_done_{tier}", 1)
    conn.commit()
    return None


def pick_player(conn, tier):
    row = conn.execute(
        "SELECT puuid FROM players WHERE crawled = 0 AND tier = ? ORDER BY RANDOM() LIMIT 1", (tier,)
    ).fetchone()
    return row[0] if row else None


def next_player(conn, watcher, tiers):
    """Escolhe o próximo jogador a visitar, equilibrando os tiers.

    Regra: vai no tier com MENOS jogadores visitados até agora. Assim, mesmo que
    a liga de Mestre traga 10 mil jogadores de uma vez, ela não "toma" a fila:
    cada tier recebe mais ou menos o mesmo número de visitas.
    Se o tier escolhido não tem ninguém pendente, busca mais jogadores dele.
    Retorna None quando todos os tiers acabaram."""
    visited = dict(conn.execute("SELECT tier, SUM(crawled) FROM players GROUP BY tier").fetchall())
    for tier in sorted(tiers, key=lambda t: visited.get(t) or 0):
        puuid = pick_player(conn, tier)
        if puuid is None and seed_tier(conn, watcher, tier) is not None:
            puuid = pick_player(conn, tier)
        if puuid is not None:
            return puuid
        # Tier sem ninguém e sem mais páginas: tenta o próximo da lista.
    return None


# ---------------------------------------------------------------------------
# Passo 2: pegar os ids de partidas de um jogador
# ---------------------------------------------------------------------------
def collect_match_ids(conn, watcher, start_time, tiers) -> bool:
    """Pega um jogador ainda não visitado e põe as partidas dele na fila.
    Retorna False se todos os tiers acabaram."""
    puuid = next_player(conn, watcher, tiers)
    if puuid is None:
        return False
    ids = call_api(
        watcher.match.matchlist_by_puuid,
        REGION, puuid, queue=QUEUE_ID, start_time=start_time, count=100,
    ) or []
    # INSERT OR IGNORE = deduplicação: se o id já está na fila (veio de outro jogador), nada acontece.
    conn.executemany("INSERT OR IGNORE INTO match_queue (match_id) VALUES (?)", [(m,) for m in ids])
    conn.execute("UPDATE players SET crawled = 1 WHERE puuid = ?", (puuid,))
    conn.commit()
    return True


# ---------------------------------------------------------------------------
# Passo 1: baixar e salvar partidas
# ---------------------------------------------------------------------------
def parse_match(data):
    """Transforma o JSON enorme da partida nas poucas colunas que guardamos.
    Retorna None se a partida deve ser ignorada."""
    info = data["info"]
    participants = info["participants"]

    if info.get("queueId") != QUEUE_ID:
        return None
    if len(participants) != 10:
        return None
    if info["gameDuration"] < MIN_DURATION:
        return None
    # Remake também pode ser detectado por essa flag (às vezes passa dos 5 min).
    if any(p.get("gameEndedInEarlySurrender") for p in participants):
        return None

    match_id = data["metadata"]["matchId"]
    patch = ".".join(info["gameVersion"].split(".")[:2])  # '16.23.735.1234' -> '16.23'
    match_row = (match_id, patch, info["gameCreation"], info["gameDuration"])
    participant_rows = [
        (match_id, p["teamId"], p["championId"], p.get("teamPosition", ""), int(p["win"]))
        for p in participants
    ]
    return match_row, participant_rows


def download_pending(conn, watcher, limit) -> int:
    """Baixa até `limit` partidas da fila. Retorna quantas processou."""
    pending = [r[0] for r in conn.execute(
        "SELECT match_id FROM match_queue WHERE status = 0 LIMIT ?", (limit,)
    )]
    for match_id in pending:
        data = call_api(watcher.match.by_id, REGION, match_id)
        parsed = parse_match(data) if data else None
        if parsed:
            match_row, participant_rows = parsed
            conn.execute("INSERT OR IGNORE INTO matches VALUES (?, ?, ?, ?)", match_row)
            conn.executemany("INSERT OR IGNORE INTO participants VALUES (?, ?, ?, ?, ?)", participant_rows)
            status = 1
        else:
            status = 2
        conn.execute("UPDATE match_queue SET status = ? WHERE match_id = ?", (status, match_id))
        # Um commit por partida: a partida, seus 10 jogadores e o status entram juntos ou nada entra.
        conn.commit()
    return len(pending)


# ---------------------------------------------------------------------------
# Loop principal
# ---------------------------------------------------------------------------
def count_matches(conn) -> int:
    return conn.execute("SELECT COUNT(*) FROM matches").fetchone()[0]


def main():
    parser = argparse.ArgumentParser(description="Coleta partidas ranqueadas da BR1.")
    parser.add_argument("--tiers", nargs="+", default=DEFAULT_TIERS,
                        help="padrão: EMERALD DIAMOND MASTER GRANDMASTER CHALLENGER")
    parser.add_argument("--target", type=int, default=100_000, help="parar ao atingir N partidas salvas")
    parser.add_argument("--days", type=int, default=14, help="só partidas dos últimos N dias")
    args = parser.parse_args()

    conn = connect()
    watcher = LolWatcher(get_api_key())
    start_time = int(time.time()) - args.days * 24 * 3600  # match-v5 usa segundos

    total = count_matches(conn)
    start_total, t0 = total, time.time()
    print(f"Começando com {total} partidas no banco. Meta: {args.target}. Ctrl+C para parar.\n")

    tiers = [t.upper() for t in args.tiers]
    try:
        while total < args.target:
            processed = download_pending(conn, watcher, limit=20)
            if processed == 0:
                if not collect_match_ids(conn, watcher, start_time, tiers):
                    print("Acabaram os jogadores de todos os tiers escolhidos.")
                    break
                continue

            total = count_matches(conn)
            new = total - start_total
            hours = (time.time() - t0) / 3600
            rate = new / hours if hours > 0 else 0
            eta = (args.target - total) / rate if rate > 0 else float("inf")
            print(f"{total} partidas | {rate:.0f}/hora | faltam ~{eta:.1f} h")

    except KeyboardInterrupt:
        print("\nParado pelo usuário. Rode de novo para continuar de onde parou.")
    except KeyExpired as err:
        print(f"\nA Riot recusou o pedido: {err}")
        print("Se for key vencida: gere outra no site e defina $env:RIOT_API_KEY.")
        print("Se resetar a key não resolver: rode python test_key.py para ver qual endpoint falha.")
    finally:
        print(f"Total no banco: {count_matches(conn)} partidas.")
        conn.close()


if __name__ == "__main__":
    main()
