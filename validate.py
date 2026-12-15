"""Etapa 5: mede se o modelo acerta e procura pesos melhores.

Ideia: esconder algumas partidas, calcular as estatísticas SEM elas e ver se o
modelo consegue prever quem ganhou. Se acertar mais do que um chute, os números
têm valor; e dá para comparar pesos diferentes de forma justa.

Como as partidas são divididas:
  teste  ~10% -> escolhidas pelo id da partida (sempre as mesmas, mesmo com dados
                 novos chegando). Só são olhadas no FIM, para a nota honesta.
  resto  ~90% -> validação cruzada em 5 partes: para cada parte, calcula as
                 estatísticas com as outras 4 e mede o erro nela. A escolha dos
                 K e dos pesos usa a MÉDIA das 5 partes.

Por que tanto cuidado? Testando milhares de combinações, alguma vai se dar bem
num grupo pequeno por pura sorte (vimos o "melhor" mudar inteiro só porque
entraram algumas partidas novas). Média de 5 partes = escolha mais estável.
E o teste nunca participou da escolha, então o número dele não está inflado.

Como o modelo prevê uma partida (em log-odds, do ponto de vista do time azul):
  logit P(azul vence) = vantagem do lado azul
                      + w_base    * (força base do azul  - força base do vermelho)
                      + w_lane    * counters de lane (azul vs vermelho na mesma role; no bot, adc/sup vs adc/sup)
                      + w_counter * os outros counters entre os dois times
                      + w_synergy * (sinergias do azul - sinergias do vermelho)
É a mesma conta da nota do recomendador, só que somada para o time inteiro.

Métricas:
  acurácia  -> % de partidas em que o favorito do modelo venceu
  log loss  -> pune previsões confiantes e erradas (menor = melhor). É a principal.
               Chute puro (sempre 50%) dá 0.69315.
  Brier     -> erro quadrático médio da probabilidade (menor = melhor; chute = 0.25)

Rode:  python validate.py            (só mostra os resultados; ~1-2 min)
       python validate.py --save     (grava os escolhidos em data/params.json)
Depois do --save: python aggregate.py e "Recarregar dados" no app.
"""
import argparse
import itertools
import json
import time
import zlib

import numpy as np
import pandas as pd

from aggregate import build_participants, count_tables, default_patches, logit, sigmoid
from config import DEFAULT_PARAMS, PARAMS_FILE
from db import connect
from recommender import BOT_LANE

N_FOLDS = 5

# Valores testados: 5 x 6 combinações de K e 4 x 6 x 4 x 4 = 384 de pesos.
K_BASE_GRID = [25, 50, 100, 200, 400]
K_PAIR_GRID = [50, 100, 200, 400, 800, 1600]
W_BASE_GRID = [0.25, 0.5, 0.75, 1.0]
W_LANE_GRID = [0.0, 0.5, 1.0, 1.5, 2.0, 3.0]
W_COUNTER_GRID = [0.0, 0.25, 0.5, 1.0]
W_SYNERGY_GRID = [0.0, 0.25, 0.5, 1.0]
FEATURES = ["base", "lane", "counter", "synergy"]


# ---------------------------------------------------------------------------
# 1) Separar as partidas
# ---------------------------------------------------------------------------
def group_of(match_id):
    """'teste' ou o número da parte (0-4), a partir do id da partida.
    crc32 é um "hash": transforma o texto num número que parece aleatório, mas é
    sempre o mesmo para o mesmo id. Assim a divisão não muda quando chegam dados."""
    h = zlib.crc32(match_id.encode())
    return "teste" if h % 10 == 0 else str((h // 10) % N_FOLDS)


def setup_groups(conn):
    """Guarda uma cópia de p (p_all) e uma tabela groups com o grupo de cada
    partida completa (10 jogadores com role, 5 por time). Partidas incompletas
    não são avaliadas, mas sempre entram nas contagens."""
    conn.execute("DROP TABLE IF EXISTS temp.p_all")
    conn.execute("CREATE TEMP TABLE p_all AS SELECT * FROM p")
    ids = [r[0] for r in conn.execute("""
        SELECT match_id FROM p_all GROUP BY match_id
        HAVING COUNT(*) = 10 AND SUM(team_id = 100) = 5
    """)]
    conn.execute("DROP TABLE IF EXISTS temp.groups")
    conn.execute("CREATE TEMP TABLE groups (match_id TEXT PRIMARY KEY, grp TEXT)")
    conn.executemany("INSERT INTO groups VALUES (?, ?)", [(m, group_of(m)) for m in ids])


def train_without(conn, hidden):
    """Recria p sem as partidas dos grupos escondidos e conta base/counter/sinergia.
    Retorna (contagens, participantes das partidas do último grupo, vitória do azul)."""
    marks = ",".join("?" * len(hidden))
    conn.execute("DROP TABLE IF EXISTS temp.p")
    conn.execute(f"""
        CREATE TEMP TABLE p AS SELECT * FROM p_all
        WHERE match_id NOT IN (SELECT match_id FROM groups WHERE grp IN ({marks}))
    """, hidden)
    conn.execute("CREATE INDEX temp.idx_p ON p(match_id)")
    counts = count_tables(conn)
    # Vantagem do lado azul, medida só no treino.
    blue_wr = conn.execute("SELECT AVG(win) FROM p WHERE team_id = 100").fetchone()[0]
    evaluated = pd.read_sql("""
        SELECT a.* FROM p_all a JOIN groups g USING (match_id) WHERE g.grp = ?
    """, conn, params=(hidden[-1],))
    return counts, evaluated, blue_wr


# ---------------------------------------------------------------------------
# 2) Preparar as partidas avaliadas
# ---------------------------------------------------------------------------
def prepare(h, counter, synergy):
    """Monta, para as partidas avaliadas, todos os pares de jogadores já com as
    contagens de TREINO daquele par (0 jogos se o par nunca apareceu no treino)."""
    match_ids = sorted(h["match_id"].unique())
    h = h.copy()
    h["m"] = h["match_id"].map({m: i for i, m in enumerate(match_ids)})
    h["sign"] = np.where(h["team_id"] == 100, 1.0, -1.0)  # +1 azul, -1 vermelho
    y = h[h["team_id"] == 100].groupby("m")["win"].max().reindex(range(len(match_ids))).to_numpy(float)

    cols = ["m", "team_id", "champ", "role", "sign"]
    pairs = h[cols].merge(h[cols], on="m", suffixes=("_a", "_b"))
    pairs = pairs[pairs["champ_a"] != pairs["champ_b"]]
    cross = pairs["team_id_a"] != pairs["team_id_b"]
    keys = ["champ_a", "role_a", "champ_b", "role_b"]

    def with_counts(sub, table):
        return sub.merge(table[keys + ["games", "wins"]], on=keys, how="left").fillna({"games": 0, "wins": 0})

    vs = with_counts(pairs[cross], counter)
    # Mesma regra do recommender.same_lane: mesma role, ou adc/sup contra adc/sup.
    bot = vs["role_a"].isin(BOT_LANE) & vs["role_b"].isin(BOT_LANE)
    vs["kind"] = np.where((vs["role_a"] == vs["role_b"]) | bot, "lane", "counter")
    same = with_counts(pairs[~cross], synergy)
    same["kind"] = "synergy"
    return {"h": h, "y": y, "n": len(match_ids), "pairs": {"vs": vs, "same": same}}


def features(data, base_counts, k_base, k_pair):
    """Matriz (partidas x 4) com a soma de cada tipo de termo, do ponto de vista do azul.

    Cada par aparece nas duas direções (A vs B e B vs A). Somando sign_a * delta / 2
    em todas as linhas, cada par entra uma vez, com a média das duas direções:
      counter  -> (delta de A contra B  - delta de B contra A) / 2
      sinergia -> (delta de A com B     + delta de B com A) / 2, azul menos vermelho
    """
    n = data["n"]
    # Força base com o K testado (mesma fórmula do aggregate.compute_base).
    base = base_counts.copy()
    base["lo"] = logit((base["wins"] + k_base * 0.5) / (base["games"] + k_base))
    strength = base.set_index(["champ", "role"])["lo"]

    def lookup(champs, roles):
        # Campeão/role que nunca apareceu no treino: força 0 (= 50%), como o prior.
        return strength.reindex(pd.MultiIndex.from_arrays([champs, roles])).fillna(0.0).to_numpy()

    h = data["h"]
    X = np.zeros((n, 4))
    X[:, 0] = np.bincount(h["m"], weights=h["sign"] * lookup(h["champ"], h["role"]), minlength=n)

    for name, df in data["pairs"].items():
        lo_a = lookup(df["champ_a"], df["role_a"])
        lo_b = lookup(df["champ_b"], df["role_b"])
        expected = lo_a - lo_b if name == "vs" else lo_a + lo_b
        # Mesma fórmula do aggregate.compute_pairs. Com 0 jogos, delta = 0.
        wr = (df["wins"].to_numpy() + k_pair * sigmoid(expected)) / (df["games"].to_numpy() + k_pair)
        contribution = df["sign_a"].to_numpy() * (logit(wr) - expected) / 2
        m = df["m"].to_numpy()
        for kind in df["kind"].unique():
            mask = (df["kind"] == kind).to_numpy()
            X[:, FEATURES.index(kind)] += np.bincount(m[mask], weights=contribution[mask], minlength=n)
    return X


# ---------------------------------------------------------------------------
# 3) Métricas
# ---------------------------------------------------------------------------
def match_losses(y, logits):
    """Log loss de cada partida. logits pode ser (n,) ou (n, combinações).
    log(1 + e^z) - y*z  é o log loss escrito de um jeito que não estoura."""
    if logits.ndim == 2:
        y = y[:, None]
    return np.logaddexp(0, logits) - y * logits


def metrics(y, logits):
    p = sigmoid(logits)
    return {
        "acurácia": float(np.mean((logits > 0) == (y == 1))),
        "log loss": float(np.mean(match_losses(y, logits))),
        "Brier": float(np.mean((p - y) ** 2)),
    }


# ---------------------------------------------------------------------------
# 4) Programa
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Valida o modelo e ajusta K e pesos.")
    parser.add_argument("--patches", nargs="+", help="padrão: os 2 mais recentes (igual ao aggregate.py)")
    parser.add_argument("--region", default="BR1")
    parser.add_argument("--save", action="store_true", help="grava os escolhidos em data/params.json")
    args = parser.parse_args()

    t0 = time.time()
    conn = connect()
    patches = args.patches or default_patches(conn)
    n_total = build_participants(conn, patches, args.region)
    setup_groups(conn)
    sizes = dict(conn.execute("SELECT grp, COUNT(*) FROM groups GROUP BY grp").fetchall())
    print(f"Patches {patches} | {n_total} partidas | teste {sizes.get('teste', 0)} | "
          f"partes da validação cruzada: {[sizes.get(str(f), 0) for f in range(N_FOLDS)]}")

    # Todas as combinações de pesos de uma vez: matriz (384 x 4).
    W = np.array(list(itertools.product(W_BASE_GRID, W_LANE_GRID, W_COUNTER_GRID, W_SYNERGY_GRID)))
    k_combos = list(itertools.product(K_BASE_GRID, K_PAIR_GRID))
    loss_sum = np.zeros((len(k_combos), len(W)))  # soma do log loss de todas as partes
    n_eval = 0

    # ---- validação cruzada: cada parte é avaliada com estatísticas das outras 4
    for fold in range(N_FOLDS):
        (base_counts, counter, synergy), h, blue_wr = train_without(conn, ["teste", str(fold)])
        data = prepare(h, counter, synergy)
        intercept = logit(blue_wr)
        for i, (k_base, k_pair) in enumerate(k_combos):
            X = features(data, base_counts, k_base, k_pair)
            loss_sum[i] += match_losses(data["y"], intercept + X @ W.T).sum(axis=0)
        n_eval += data["n"]
        print(f"  parte {fold + 1}/{N_FOLDS} pronta ({time.time() - t0:.0f}s)")

    mean_loss = loss_sum / n_eval
    order = np.argsort(mean_loss, axis=None)  # do menor log loss para o maior
    print(f"\n=== Top 5 na validação cruzada ({n_eval} partidas, {mean_loss.size} combinações) ===")
    print("  log loss  K_BASE K_PAIR  w_base w_lane w_counter w_synergy")
    for flat in order[:5]:
        i, j = np.unravel_index(flat, mean_loss.shape)
        (kb, kp), (wb, wl, wc, ws) = k_combos[i], W[j]
        print(f"  {mean_loss[i, j]:.5f}  {kb:6} {kp:6}  {wb:6} {wl:6} {wc:9} {ws:9}")

    i, j = np.unravel_index(order[0], mean_loss.shape)
    best_kb, best_kp = k_combos[i]
    best_w = tuple(float(w) for w in W[j])

    # ---- nota honesta: estatísticas com TODO o resto, avaliadas no grupo de teste
    (base_counts, counter, synergy), h, blue_wr = train_without(conn, ["teste"])
    conn.close()
    data = prepare(h, counter, synergy)
    y, intercept = data["y"], logit(blue_wr)
    d = DEFAULT_PARAMS
    feats = {}

    def logits_for(kb, kp, w):
        if (kb, kp) not in feats:
            feats[(kb, kp)] = features(data, base_counts, kb, kp)
        return intercept + feats[(kb, kp)] @ np.array(w)

    wb, wl, wc, ws = best_w
    models = [
        ("sempre o lado vencedor do treino", np.full(data["n"], intercept)),
        ("só força base (K atual, peso 1)", logits_for(d["k_base"], d["k_pair"], (1, 0, 0, 0))),
        ("atual (chutes iniciais)", logits_for(d["k_base"], d["k_pair"],
                                               (d["w_base"], d["w_lane"], d["w_counter"], d["w_synergy"]))),
        ("ajustado", logits_for(best_kb, best_kp, best_w)),
        ("ajustado só com a base", logits_for(best_kb, best_kp, (wb, 0, 0, 0))),
        ("ajustado sem counter de lane", logits_for(best_kb, best_kp, (wb, 0, wc, ws))),
        ("ajustado sem outros counters", logits_for(best_kb, best_kp, (wb, wl, 0, ws))),
        ("ajustado sem sinergia", logits_for(best_kb, best_kp, (wb, wl, wc, 0))),
    ]
    print(f"\n=== Grupo de TESTE ({data['n']} partidas; lado azul venceu {blue_wr:.1%} no treino) ===")
    print(f"  {'modelo':34} acurácia  log loss  Brier")
    for name, z in models:
        m = metrics(y, z)
        print(f"  {name:34} {m['acurácia']:7.1%}  {m['log loss']:.5f}  {m['Brier']:.4f}")
    noise = 1.96 * np.sqrt(0.25 / data["n"])
    print(f"\nCom {data['n']} partidas, a acurácia varia uns ±{noise:.1%} só por sorte.")
    print("Referência: chute puro = 50% e log loss 0.69315. Só com o draft, 52-56% já é bom.")

    params = {"k_base": int(best_kb), "k_pair": int(best_kp)}
    params.update({f"w_{name}": w for name, w in zip(FEATURES, best_w)})
    print(f"\nParâmetros escolhidos: {params}   ({time.time() - t0:.0f}s no total)")
    if args.save:
        # Anota com que dados a validação foi feita: o manutencao.py usa isso para
        # decidir quando vale validar de novo.
        saved = dict(params, validated_patches=patches, validated_matches=n_total,
                     validated_at=int(time.time()))
        PARAMS_FILE.write_text(json.dumps(saved, indent=2), encoding="utf-8")
        print(f"Gravado em {PARAMS_FILE}. Agora rode: python aggregate.py  (e 'Recarregar dados' no app)")
    else:
        print("Nada foi gravado. Para usar estes valores: python validate.py --save")


if __name__ == "__main__":
    main()
