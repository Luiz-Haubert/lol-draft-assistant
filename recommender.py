"""Etapa 4: recomendador de campeões no terminal.

Lê data/stats.db (gerado pelo aggregate.py) e, dado o draft atual,
dá uma nota para cada campeão que você poderia pegar:

  nota = força base do campeão na sua role
       + W_LANE    * counter contra o oponente da sua lane
       + W_COUNTER * counters contra os outros inimigos
       + W_SYNERGY * sinergias com os seus aliados

Tudo em log-odds, por isso dá para somar. Pares sem dados contam 0 (neutro).

Rode:  python recommender.py
A classe Recommender também será usada pelo LCU (etapa 7) e pelo Streamlit (etapa 8).
"""
import difflib
import itertools
import math
import sqlite3
import unicodedata
from dataclasses import dataclass, field

from config import STATS_DB_FILE
from ddragon import load_champions

# Pesos de cada tipo de termo. Chute inicial: vamos ajustar na etapa 5.
W_LANE = 1.0       # o oponente direto importa mais
W_COUNTER = 0.5    # os outros 4 inimigos
W_SYNERGY = 0.5    # os 4 aliados
# Só recomenda campeões que são jogados de verdade na sua role: pelo menos
# 1% das escolhas daquela role (e no mínimo 30 jogos). Isso corta escolhas
# fora de função feitas por poucos jogadores (ex.: um one-trick de Hwei adc).
MIN_PICK_RATE = 0.01
MIN_CANDIDATE_GAMES = 30

ROLES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
ROLE_LABEL = {"TOP": "top", "JUNGLE": "jungle", "MIDDLE": "mid", "BOTTOM": "adc", "UTILITY": "sup"}
ROLE_ALIASES = {
    "top": "TOP", "jg": "JUNGLE", "jungle": "JUNGLE", "jungler": "JUNGLE", "selva": "JUNGLE",
    "mid": "MIDDLE", "middle": "MIDDLE", "meio": "MIDDLE",
    "adc": "BOTTOM", "ad": "BOTTOM", "bot": "BOTTOM", "bottom": "BOTTOM", "atirador": "BOTTOM",
    "sup": "UTILITY", "supp": "UTILITY", "support": "UTILITY", "suporte": "UTILITY", "utility": "UTILITY",
}
# Apelidos comuns -> nome normalizado (ver normalize()).
NAME_ALIASES = {
    "mf": "missfortune", "tf": "twistedfate", "ww": "warwick", "j4": "jarvaniv", "asol": "aurelionsol",
    "lb": "leblanc", "mundo": "drmundo", "kog": "kogmaw", "yi": "masteryi", "xin": "xinzhao",
    "tk": "tahmkench", "gp": "gangplank", "nunu": "nunuewillump", "lee": "leesin", "rek": "reksai",
    "kha": "khazix", "cho": "chogath", "vel": "velkoz", "ez": "ezreal", "cait": "caitlyn",
}


def normalize(text: str) -> str:
    """'Kai'Sa' -> 'kaisa', 'Nunu e Willump' -> 'nunuewillump'. Sem acento, só letras e números."""
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return "".join(ch for ch in text.lower() if ch.isalnum())


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


@dataclass
class Term:
    """Um pedaço da nota, para explicar a recomendação."""
    kind: str          # 'vs' ou 'com'
    other: int         # championId do outro campeão
    other_role: str
    value: float       # contribuição em log-odds (já multiplicada pelo peso)
    games: int


@dataclass
class Recommendation:
    champ: int
    score: float               # log-odds total
    base_wr: float             # winrate base suavizado na role
    base_games: int
    terms: list = field(default_factory=list)


class Recommender:
    def __init__(self):
        self.champs = load_champions()                          # id -> nome
        self.by_norm = {normalize(n): cid for cid, n in self.champs.items()}
        self._load_stats()

    # ------------------------------------------------------------------ dados
    def _load_stats(self):
        conn = sqlite3.connect(STATS_DB_FILE)
        # Dicionários para busca rápida: (champ, role) -> valores
        self.base = {
            (c, r): (lo, wr, g)
            for c, r, lo, wr, g in conn.execute("SELECT champ, role, log_odds, wr, games FROM base_stats")
        }
        self.counter = {
            (a, ra, b, rb): (d, g)
            for a, ra, b, rb, d, g in conn.execute(
                "SELECT champ_a, role_a, champ_b, role_b, delta, games FROM counter_stats")
        }
        self.synergy = {
            (a, ra, b, rb): (d, g)
            for a, ra, b, rb, d, g in conn.execute(
                "SELECT champ_a, role_a, champ_b, role_b, delta, games FROM synergy_stats")
        }
        self.meta = conn.execute("SELECT patches, region, matches FROM meta").fetchone()
        conn.close()
        # Total de escolhas por role (para calcular pick rate).
        self.role_games = {r: 0 for r in ROLES}
        for (_, role), (_, _, games) in self.base.items():
            if role in self.role_games:
                self.role_games[role] += games

    # ------------------------------------------------------------- entrada
    def find_champion(self, text: str):
        """Nome digitado -> championId. Tenta: exato, apelido, começo do nome, parecido."""
        key = normalize(text)
        if not key:
            return None
        key = NAME_ALIASES.get(key, key)
        if key in self.by_norm:
            return self.by_norm[key]
        starts = [n for n in self.by_norm if n.startswith(key)]
        if len(starts) == 1:
            return self.by_norm[starts[0]]
        close = difflib.get_close_matches(key, self.by_norm.keys(), n=1, cutoff=0.75)
        return self.by_norm[close[0]] if close else None

    def assign_roles(self, champs: list, taken: set) -> dict:
        """Para campeões sem role informada: testa todas as combinações de roles livres
        e fica com a mais provável (a que soma mais log(jogos) naquelas roles).

        Ex.: Ezreal já é adc; sobram Kai'Sa e Lux. Sem isso, Kai'Sa iria para mid
        por ser a 2ª role dela; testando as combinações, Lux fica mid e Kai'Sa no
        que for mais comum entre o que sobrou."""
        free = [r for r in ROLES if r not in taken]
        champs = champs[:len(free)]  # mais campeões que roles livres = erro de digitação
        best, best_score = {}, -math.inf
        for perm in itertools.permutations(free, len(champs)):
            score = sum(math.log(self.base.get((c, r), (0, 0, 0))[2] + 1) for c, r in zip(champs, perm))
            if score > best_score:
                best, best_score = dict(zip(champs, perm)), score
        return best

    def name(self, champ: int) -> str:
        return self.champs.get(champ, str(champ))

    # ------------------------------------------------------------- cálculo
    def recommend(self, my_role, allies, enemies, bans=(), top_n=5):
        """allies/enemies: lista de (championId, role). bans: lista de championId.
        Retorna as top_n Recommendation, da melhor para a pior."""
        unavailable = {c for c, _ in allies} | {c for c, _ in enemies} | set(bans)
        min_games = max(MIN_CANDIDATE_GAMES, MIN_PICK_RATE * self.role_games[my_role])
        results = []
        for (champ, role), (base_lo, base_wr, games) in self.base.items():
            if role != my_role or champ in unavailable or games < min_games:
                continue
            rec = Recommendation(champ, base_lo, base_wr, games)

            for enemy, enemy_role in enemies:
                d, g = self.counter.get((champ, my_role, enemy, enemy_role), (0.0, 0))
                weight = W_LANE if enemy_role == my_role else W_COUNTER
                rec.terms.append(Term("vs", enemy, enemy_role, weight * d, g))

            for ally, ally_role in allies:
                d, g = self.synergy.get((champ, my_role, ally, ally_role), (0.0, 0))
                rec.terms.append(Term("com", ally, ally_role, W_SYNERGY * d, g))

            rec.score += sum(t.value for t in rec.terms)
            results.append(rec)

        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_n]

    def explain(self, rec: Recommendation, max_terms=3) -> str:
        """Converte os maiores termos em pontos percentuais: '+3.1% vs Yasuo (mid, 87 jogos)'."""
        base_lo = math.log(rec.base_wr / (1 - rec.base_wr))
        parts = []
        for t in sorted(rec.terms, key=lambda t: abs(t.value), reverse=True)[:max_terms]:
            if t.games == 0:
                continue
            # Efeito desse termo sozinho: winrate base + termo, menos winrate base.
            pp = (sigmoid(base_lo + t.value) - rec.base_wr) * 100
            if abs(pp) < 0.1:
                continue
            parts.append(f"{pp:+.1f}% {t.kind} {self.name(t.other)} ({ROLE_LABEL[t.other_role]}, {t.games} jogos)")
        return " | ".join(parts) if parts else "sem dados de confronto/sinergia relevantes"


# ---------------------------------------------------------------------------
# Interface de terminal
# ---------------------------------------------------------------------------
def parse_role(text):
    return ROLE_ALIASES.get(normalize(text))


def parse_team(rec: Recommender, text: str, taken_roles: set):
    """'leona sup, jinx adc, yasuo' -> [(id, role), ...]. Role é opcional."""
    team, pending = [], []
    for item in filter(None, (s.strip() for s in text.split(","))):
        words = item.split()
        role = parse_role(words[-1]) if len(words) > 1 else None
        champ_text = " ".join(words[:-1]) if role else item
        champ = rec.find_champion(champ_text)
        if champ is None:
            print(f"  ! não reconheci '{champ_text}', ignorando")
            continue
        if role:
            team.append((champ, role))
            taken_roles.add(role)
        else:
            pending.append(champ)
    # Sem role informada: escolhe a combinação de roles mais provável.
    for champ, role in rec.assign_roles(pending, taken_roles).items():
        team.append((champ, role))
        taken_roles.add(role)
        print(f"  (assumi {rec.name(champ)} como {ROLE_LABEL[role]})")
    return team


def parse_bans(rec: Recommender, text: str):
    bans = []
    for item in filter(None, (s.strip() for s in text.split(","))):
        champ = rec.find_champion(item)
        if champ is None:
            print(f"  ! não reconheci '{item}', ignorando")
        else:
            bans.append(champ)
    return bans


def ask_role():
    """Pergunta a role até receber uma válida."""
    while True:
        role = parse_role(input("Sua role: "))
        if role:
            return role
        print("  Role inválida. Use top, jg, mid, adc ou sup.")


def main():
    rec = Recommender()
    patches, region, matches = rec.meta
    print(f"Estatísticas: patches {patches}, {region}, {matches} partidas.")
    print("Formato: nomes separados por vírgula, role opcional depois do nome (ex.: 'leona sup, jinx adc').")
    print("Roles: top, jg, mid, adc, sup. Digite 'sair' nos bans (ou Ctrl+C) para sair.\n")

    while True:
        # Mesma ordem do draft: bans primeiro, depois as escolhas.
        bans_text = input("Bans: ").strip()
        if bans_text.lower() == "sair":
            break
        bans = parse_bans(rec, bans_text)
        my_role = ask_role()
        allies = parse_team(rec, input("Aliados já escolhidos: "), taken_roles={my_role})
        enemies = parse_team(rec, input("Inimigos já escolhidos: "), taken_roles=set())

        results = rec.recommend(my_role, allies, enemies, bans)
        print(f"\nTop {len(results)} para {ROLE_LABEL[my_role]}:")
        for i, r in enumerate(results, 1):
            print(f"{i}. {rec.name(r.champ):15} nota {sigmoid(r.score):.1%}  "
                  f"(base {r.base_wr:.1%}, {r.base_games} jogos)")
            print(f"     {rec.explain(r)}")
        print()


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nAté mais!")
