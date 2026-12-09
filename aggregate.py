"""Etapa 3: transforma as partidas brutas em estatísticas prontas para o recomendador.

Lê data/draft.db (só leitura) e grava data/stats.db com 4 tabelas:
  base_stats     -> (campeão, role): jogos, vitórias, winrate suavizado, log-odds
  counter_stats  -> (A, role A) CONTRA (B, role B), times opostos
  synergy_stats  -> (A, role A) COM (B, role B), mesmo time
  meta           -> quais patches/região/quantas partidas geraram essas tabelas

Por que um arquivo separado (stats.db)? Assim a agregação nunca briga com o
crawler pelo banco: você pode rodar isto com a coleta ligada.

Rode:  python aggregate.py                      (2 patches mais recentes, BR1)
       python aggregate.py --patches 16.23      (só um patch)
"""
import argparse
import os
import sqlite3
import time

import numpy as np
import pandas as pd

from config import STATS_DB_FILE, load_params
from db import connect
from ddragon import load_champions

# "Jogos fictícios" da suavização bayesiana. Quanto maior, mais jogos reais
# são necessários para um número se afastar do prior. Vêm de data/params.json
# (ajustados pelo validate.py na etapa 5) ou dos valores iniciais do config.py.
_PARAMS = load_params()
K_BASE = _PARAMS["k_base"]   # prior do winrate base = 50%
K_PAIR = _PARAMS["k_pair"]   # prior de counter/sinergia = "o que se espera só pelos winrates base"


def logit(p):
    """Probabilidade -> log-odds.  50% -> 0,  60% -> +0.41,  40% -> -0.41."""
    return np.log(p / (1 - p))


def sigmoid(x):
    """Log-odds -> probabilidade (o inverso do logit)."""
    return 1 / (1 + np.exp(-x))


# ---------------------------------------------------------------------------
# 1) Contagens com SQL (o SQLite faz o trabalho pesado, rápido)
# ---------------------------------------------------------------------------
def default_patches(conn, n=2):
    """Os n patches mais recentes do banco, ordenados como versão (16.9 < 16.10)."""
    rows = conn.execute("SELECT DISTINCT patch FROM matches").fetchall()
    return sorted((r[0] for r in rows), key=lambda v: tuple(map(int, v.split("."))), reverse=True)[:n]


def build_participants(conn, patches, region):
    """Cria a tabela temporária p e retorna quantas partidas ela tem."""
    placeholders = ",".join("?" * len(patches))
    # Tabela temporária só com os participantes que interessam.
    # GLOB 'BR1_*' usa o prefixo do match_id para filtrar a região.
    conn.execute("DROP TABLE IF EXISTS temp.p")
    conn.execute(f"""
        CREATE TEMP TABLE p AS
        SELECT pa.match_id, pa.team_id, pa.champion_id AS champ, pa.team_position AS role, pa.win
        FROM participants pa JOIN matches m ON m.match_id = pa.match_id
        WHERE m.patch IN ({placeholders})
          AND pa.match_id GLOB ?
          AND pa.team_position != ''
    """, (*patches, f"{region}_*"))
    conn.execute("CREATE INDEX temp.idx_p ON p(match_id)")

    return conn.execute("SELECT COUNT(DISTINCT match_id) FROM p").fetchone()[0]


def count_tables(conn):
    """Conta base, counter e sinergia a partir da tabela p (o validate.py tira as
    partidas de teste de p antes de chamar isto)."""
    base = pd.read_sql("""
        SELECT champ, role, COUNT(*) AS games, SUM(win) AS wins
        FROM p GROUP BY champ, role
    """, conn)

    # Self-join: cada jogador da partida com cada outro jogador da mesma partida.
    # Times opostos = counter (25 pares por partida, nas duas direções = 50 linhas).
    counter = pd.read_sql("""
        SELECT a.champ AS champ_a, a.role AS role_a, b.champ AS champ_b, b.role AS role_b,
               COUNT(*) AS games, SUM(a.win) AS wins
        FROM p a JOIN p b ON a.match_id = b.match_id AND a.team_id != b.team_id
        GROUP BY 1, 2, 3, 4
    """, conn)

    # Mesmo time, campeões diferentes = sinergia (10 pares por time, nas duas direções).
    synergy = pd.read_sql("""
        SELECT a.champ AS champ_a, a.role AS role_a, b.champ AS champ_b, b.role AS role_b,
               COUNT(*) AS games, SUM(a.win) AS wins
        FROM p a JOIN p b ON a.match_id = b.match_id AND a.team_id = b.team_id AND a.champ != b.champ
        GROUP BY 1, 2, 3, 4
    """, conn)
    return base, counter, synergy


# ---------------------------------------------------------------------------
# 2) Matemática com pandas
# ---------------------------------------------------------------------------
def compute_base(base, k_base=None):
    # Suavização: somamos K_BASE jogos fictícios com 50% de vitória.
    # 3 jogos, 3 vitórias -> (3 + 50) / (3 + 100) = 51%, e não 100%.
    k_base = K_BASE if k_base is None else k_base
    base["wr_raw"] = base["wins"] / base["games"]
    base["wr"] = (base["wins"] + k_base * 0.5) / (base["games"] + k_base)
    base["log_odds"] = logit(base["wr"])
    return base


def compute_pairs(pairs, base, mode, k_pair=None):
    """mode='counter': esperado = força de A - força de B  (um contra o outro)
       mode='synergy': esperado = força de A + força de B  (somam no mesmo time)

    delta = quanto o par rende ACIMA (ou abaixo) do esperado, em log-odds.
    Ex.: Malphite tem winrate base normal, Yasuo também, mas Malphite vs Yasuo
    ganha bem mais que o esperado -> delta positivo.
    """
    strength = base.set_index(["champ", "role"])["log_odds"]
    # Busca o log-odds base de A e de B para cada linha de par.
    lo_a = strength.reindex(pd.MultiIndex.from_arrays([pairs["champ_a"], pairs["role_a"]])).to_numpy()
    lo_b = strength.reindex(pd.MultiIndex.from_arrays([pairs["champ_b"], pairs["role_b"]])).to_numpy()
    expected = lo_a - lo_b if mode == "counter" else lo_a + lo_b

    # Suavização com prior = esperado (e não 50%): com poucos jogos, delta ~ 0.
    k_pair = K_PAIR if k_pair is None else k_pair
    p_expected = sigmoid(expected)
    pairs["wr_raw"] = pairs["wins"] / pairs["games"]
    pairs["wr"] = (pairs["wins"] + k_pair * p_expected) / (pairs["games"] + k_pair)
    pairs["expected_wr"] = p_expected
    pairs["delta"] = logit(pairs["wr"]) - expected
    return pairs


# ---------------------------------------------------------------------------
# 3) Gravar e resumir
# ---------------------------------------------------------------------------
def save(n_matches, patches, region, base, counter, synergy):
    # Grava num arquivo temporário e só no fim troca pelo stats.db de verdade.
    # Assim o app (que recarrega sozinho quando o arquivo muda) nunca lê um
    # banco pela metade.
    tmp = STATS_DB_FILE.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    base.to_sql("base_stats", out, if_exists="replace", index=False)
    counter.to_sql("counter_stats", out, if_exists="replace", index=False)
    synergy.to_sql("synergy_stats", out, if_exists="replace", index=False)
    pd.DataFrame([{
        "patches": ",".join(patches), "region": region, "matches": n_matches,
        "k_base": K_BASE, "k_pair": K_PAIR, "created_at": int(time.time()),
    }]).to_sql("meta", out, if_exists="replace", index=False)
    # Índices: o recomendador vai procurar "todos os candidatos contra o inimigo B".
    out.execute("CREATE INDEX idx_counter ON counter_stats(champ_b, role_b)")
    out.execute("CREATE INDEX idx_synergy ON synergy_stats(champ_b, role_b)")
    out.commit()
    out.close()
    # No Windows a troca falha se outro programa está lendo o arquivo naquele
    # instante (o app lê por menos de 1 s): tenta de novo algumas vezes.
    for attempt in range(10):
        try:
            os.replace(tmp, STATS_DB_FILE)
            return
        except PermissionError:
            time.sleep(1)
    raise RuntimeError(f"Não consegui substituir {STATS_DB_FILE.name}: feche o que estiver usando o arquivo.")


def summary(n_matches, base, counter, synergy):
    champs = load_champions()
    name = lambda cid: champs.get(cid, str(cid))

    print(f"\nPartidas usadas: {n_matches}")
    print(f"base_stats: {len(base)} linhas | counter_stats: {len(counter)} | synergy_stats: {len(synergy)}")

    # Checagens de sanidade: a média ponderada do winrate base tem que dar 50%
    # (todo jogo tem 5 vencedores e 5 perdedores).
    print(f"Winrate médio (ponderado): {(base['wins'].sum() / base['games'].sum()):.1%}  <- deve ser 50.0%")

    min_games = max(20, n_matches // 200)
    print(f"\n=== Maiores winrates base (mín. {min_games} jogos) ===")
    top = base[base["games"] >= min_games].nlargest(8, "wr")
    for r in top.itertuples():
        print(f"  {name(r.champ):15} {r.role:8} {r.games:6} jogos  bruto {r.wr_raw:.1%}  suavizado {r.wr:.1%}")

    pair_min = max(10, n_matches // 2000)
    lane = counter[(counter["role_a"] == counter["role_b"]) & (counter["games"] >= pair_min)]
    print(f"\n=== Maiores counters na mesma lane (mín. {pair_min} jogos) ===")
    for r in lane.nlargest(8, "delta").itertuples():
        print(f"  {name(r.champ_a):15} vs {name(r.champ_b):15} {r.role_a:8} {r.games:5} jogos  "
              f"bruto {r.wr_raw:.1%}  esperado {r.expected_wr:.1%}  delta {r.delta:+.2f}")


def main():
    parser = argparse.ArgumentParser(description="Calcula base/counter/sinergia.")
    parser.add_argument("--patches", nargs="+", help="ex.: 16.23 16.22 (padrão: os 2 mais recentes)")
    parser.add_argument("--region", default="BR1", help="prefixo do match_id (padrão BR1)")
    args = parser.parse_args()

    t0 = time.time()
    conn = connect()
    patches = args.patches or default_patches(conn)
    print(f"Patches: {patches} | Região: {args.region} | K_BASE={K_BASE} K_PAIR={K_PAIR}")

    n_matches = build_participants(conn, patches, args.region)
    base, counter, synergy = count_tables(conn)
    conn.close()
    if n_matches == 0:
        print("Nenhuma partida com esses filtros.")
        return

    base = compute_base(base)
    counter = compute_pairs(counter, base, "counter")
    synergy = compute_pairs(synergy, base, "synergy")
    save(n_matches, patches, args.region, base, counter, synergy)
    summary(n_matches, base, counter, synergy)
    print(f"\nSalvo em {STATS_DB_FILE.name} em {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
