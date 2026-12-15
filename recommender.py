"""Etapa 4: recomendador de campeões no terminal.

Lê data/stats.db (gerado pelo aggregate.py) e, dado o draft atual,
dá uma nota para cada campeão que você poderia pegar:

  nota = W_BASE    * força base do campeão na sua role
       + W_LANE    * counter contra o oponente da sua lane
       + W_COUNTER * counters contra os outros inimigos
       + W_SYNERGY * sinergias com os seus aliados

       + bônus de conforto, se o campeão é do seu pool (etapa 6)

Tudo em log-odds, por isso dá para somar. Pares sem dados contam 0 (neutro).

Modos (digite 'modo' no lugar dos bans para alternar):
  bonus -> todos os campeões, com bônus para os do seu pool
  off   -> todos os campeões, sem bônus (visão geral)
  only  -> só os campeões do seu pool

Etapa 9: recommend_team() faz a mesma conta para cada lane do seu time, e o
Pool virou um objeto, para cada jogador poder ter o seu.

Rode:  python recommender.py
A classe Recommender também será usada pelo LCU (etapa 7) e pelo Streamlit (etapa 8).
"""
import difflib
import itertools
import json
import math
import sqlite3
import unicodedata
from dataclasses import dataclass, field

from config import FRIEND_POOLS_FILE, FRIENDS_FILE, POOL_FILE, STATS_DB_FILE, load_params
from ddragon import load_champions

# Os pesos (W_BASE, W_LANE, W_COUNTER, W_SYNERGY) vêm de data/params.json, gravado
# pelo validate.py (etapa 5); sem o arquivo, valem os chutes iniciais do config.py.
# São lidos a cada Recommender() novo (self.w), assim o app pega pesos novos ao recarregar.
# Só recomenda campeões que são jogados de verdade na sua role: pelo menos
# 1% das escolhas daquela role (e no mínimo 30 jogos). Isso corta escolhas
# fora de função feitas por poucos jogadores (ex.: um one-trick de Hwei adc).
MIN_PICK_RATE = 0.01
MIN_CANDIDATE_GAMES = 30

# Bônus de conforto (etapas 6 e 5), em log-odds. Quem joga um campeão pela 1ª vez
# costuma ganhar bem menos; o winrate sobe rápido nos primeiros jogos e depois
# estabiliza. Por isso o bônus é uma curva que cresce e satura:
#     bônus = POOL_MAX_BONUS * jogos / (jogos + POOL_HALF_GAMES)
#   1 jogo -> 0.04 (~+1 p.p.)   5 jogos -> 0.125 (~+3 p.p.)   20 jogos -> 0.20 (~+5 p.p.)
# Ainda é uma estimativa (a validação usa partidas de outros jogadores, não as suas).
POOL_MAX_BONUS = 0.25      # teto, para quem joga muito o campeão
POOL_HALF_GAMES = 5        # com 5 jogos você tem metade do teto
# Maestria vira "jogos equivalentes" (100k pontos ~ 10 jogos), mas só conta numa
# role comum do campeão: maestria de Lux não diz nada sobre Lux jungle.
MASTERY_PER_GAME = 10_000
MAIN_ROLE_SHARE = 0.25     # "role comum" = pelo menos 25% dos jogos do campeão são nela

MODE_LABEL = {"bonus": "com bônus do seu pool", "off": "sem bônus (visão geral)", "only": "só o seu pool"}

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


# No bot, a fase de rotas é 2 contra 2: o adc enfrenta o adc E o suporte inimigos,
# e o suporte também. Por isso os dois contam como "oponentes de lane" um do outro.
BOT_LANE = ("BOTTOM", "UTILITY")


def same_lane(role_a: str, role_b: str) -> bool:
    """True se as duas roles se enfrentam na fase de rotas (mesma role, ou as duas do bot)."""
    return role_a == role_b or (role_a in BOT_LANE and role_b in BOT_LANE)


def name_key(riot_id: str) -> str:
    """'Fulano #BR1' e 'fulano#br1' viram a mesma chave (sem espaço, minúsculo)."""
    return "".join(riot_id.split()).casefold()


def sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


@dataclass
class Term:
    """Um pedaço da nota, para explicar a recomendação."""
    kind: str          # 'vs', 'com' ou 'pool'
    other: int         # championId do outro campeão (None para 'pool')
    other_role: str
    value: float       # contribuição em log-odds (já multiplicada pelo peso)
    games: int
    note: str = ""     # texto extra (usado pelo termo de pool)


@dataclass
class Recommendation:
    champ: int
    score: float               # log-odds total
    base_wr: float             # winrate base suavizado na role
    base_games: int
    terms: list = field(default_factory=list)


@dataclass
class Pool:
    """Os campeões que UM jogador joga (etapa 9: virou objeto para cada jogador do
    time poder ter o seu; hoje só o seu existe, os dos amigos vêm na etapa 11).
      mastery: championId -> pontos de maestria
      history: (championId, role) -> (jogos, vitórias) recentes no flex
    Um Pool() vazio = jogador desconhecido = sem bônus de conforto."""
    mastery: dict = field(default_factory=dict)
    history: dict = field(default_factory=dict)

    @classmethod
    def from_file(cls, path):
        """Lê um arquivo no formato do pool.py (data/pool.json). Sem arquivo -> Pool vazio."""
        if not path.exists():
            return cls()
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))

    @classmethod
    def from_dict(cls, raw):
        """{"mastery": {...}, "history": {...}} como o pool.py grava (chaves em texto)."""
        return cls(
            mastery={int(c): pts for c, pts in raw["mastery"].items()},
            history={
                (int(c), role): (games, wins)
                for c, roles in raw["history"].items()
                for role, (games, wins) in roles.items()
            },
        )

    def __bool__(self):
        # Permite escrever "if pool:" -> verdadeiro se tem algum dado.
        return bool(self.mastery or self.history)


@dataclass
class BanSuggestion:
    champ: int
    score: float     # "dano esperado" do campeão (log-odds x chance de aparecer); maior = banir antes
    short: str       # texto curto (terminal)
    detail: str      # texto longo (interface)


class Recommender:
    def __init__(self):
        self.champs = load_champions()                          # id -> nome
        self.by_norm = {normalize(n): cid for cid, n in self.champs.items()}
        self.w = load_params()  # pesos: self.w["w_base"], self.w["w_lane"]...
        self._load_stats()
        self._load_pool()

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
        self.champ_games = {}  # total de jogos de cada campeão somando todas as roles
        for (champ, role), (_, _, games) in self.base.items():
            if role in self.role_games:
                self.role_games[role] += games
            self.champ_games[champ] = self.champ_games.get(champ, 0) + games

    def _load_pool(self):
        """Lê o SEU pool: data/pool.json (gerado pelo pool.py), se existir."""
        self.pool = Pool.from_file(POOL_FILE)
        self.has_pool = bool(self.pool)
        # Etapa 11: pools dos amigos (pool.py --friends), indexados pelo nome#tag.
        # O cliente e a Riot API usam puuids DIFERENTES para a mesma conta, então
        # ao vivo o amigo é reconhecido pelo nome (que aparece para o seu time).
        # O nome vem do friends.json, que o pool.py atualiza se alguém trocar de nome.
        self.friend_pools = {}
        if FRIEND_POOLS_FILE.exists() and FRIENDS_FILE.exists():
            pools = json.loads(FRIEND_POOLS_FILE.read_text(encoding="utf-8"))
            friends = json.loads(FRIENDS_FILE.read_text(encoding="utf-8")).get("friends", [])
            for f in friends:
                if f["puuid"] in pools:
                    self.friend_pools[name_key(f["name"])] = Pool.from_dict(pools[f["puuid"]])

    def friend_pool(self, riot_id: str):
        """Pool do amigo com esse "Nome#TAG", ou None se não for amigo (ou nome escondido)."""
        return self.friend_pools.get(name_key(riot_id)) if riot_id else None

    def comfort(self, champ: int, role: str, pool: Pool = None):
        """Quanto o jogador domina esse campeão nessa role. Retorna (bônus em log-odds, explicação).
        pool: de quem é o pool; sem informar, é o seu."""
        pool = self.pool if pool is None else pool
        games, _ = pool.history.get((champ, role), (0, 0))
        points = pool.mastery.get(champ, 0)
        share = self.base.get((champ, role), (0, 0, 0))[2] / max(self.champ_games.get(champ, 0), 1)
        mastery_games = points / MASTERY_PER_GAME if share >= MAIN_ROLE_SHARE else 0.0
        # Vale a maior das duas evidências (somar contaria os mesmos jogos duas vezes).
        experience = max(games, mastery_games)
        if experience < 1:
            return 0.0, ""
        bonus = POOL_MAX_BONUS * experience / (experience + POOL_HALF_GAMES)
        parts = []
        if games:
            parts.append(f"{games} jogo(s) recente(s) nessa role")
        if points >= 1000:
            parts.append(f"{points // 1000}k de maestria")
        return bonus, ", ".join(parts)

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
    def recommend(self, my_role, allies, enemies, bans=(), top_n=5, mode="bonus", pool: Pool = None):
        """allies/enemies: lista de (championId, role). bans: lista de championId.
        mode: 'bonus', 'off' ou 'only' (ver o topo do arquivo).
        pool: o pool de quem vai jogar essa role; sem informar, é o seu.
        Retorna as top_n Recommendation, da melhor para a pior."""
        pool = self.pool if pool is None else pool
        if not pool:
            mode = "off"
        unavailable = {c for c, _ in allies} | {c for c, _ in enemies} | set(bans)
        min_games = max(MIN_CANDIDATE_GAMES, MIN_PICK_RATE * self.role_games[my_role])
        results = []
        for (champ, role), (base_lo, base_wr, games) in self.base.items():
            if role != my_role or champ in unavailable:
                continue
            bonus, note = self.comfort(champ, my_role, pool) if mode != "off" else (0.0, "")
            if mode == "only" and bonus == 0:
                continue
            # Campeões do seu pool só precisam do mínimo absoluto de jogos: se você joga
            # um pick pouco comum, ele ainda pode aparecer.
            if games < (MIN_CANDIDATE_GAMES if bonus > 0 else min_games):
                continue
            rec = Recommendation(champ, self.w["w_base"] * base_lo, base_wr, games)
            if bonus:
                rec.terms.append(Term("pool", None, my_role, bonus, 0, note))

            for enemy, enemy_role in enemies:
                d, g = self.counter.get((champ, my_role, enemy, enemy_role), (0.0, 0))
                weight = self.w["w_lane"] if same_lane(enemy_role, my_role) else self.w["w_counter"]
                rec.terms.append(Term("vs", enemy, enemy_role, weight * d, g))

            for ally, ally_role in allies:
                d, g = self.synergy.get((champ, my_role, ally, ally_role), (0.0, 0))
                rec.terms.append(Term("com", ally, ally_role, self.w["w_synergy"] * d, g))

            rec.score += sum(t.value for t in rec.terms)
            results.append(rec)

        results.sort(key=lambda r: r.score, reverse=True)
        return results[:top_n]

    def recommend_team(self, team: dict, enemies, bans=(), top_n=3, pools=None, mode="bonus"):
        """Etapa 9: melhor pick para cada lane do seu time.

        team:  {role: championId} dos campeões que o SEU time já escolheu (você incluso).
        pools: {role: Pool} de quem joga cada role; role sem pool = sem bônus de conforto.
        Para cada role ainda sem campeão, roda o mesmo recommend() de sempre, com os
        outros campeões do time como aliados (sinergia) e os inimigos como counters.
        Retorna {role: lista de Recommendation} só das roles que ainda faltam."""
        pools = pools or {}
        out = {}
        for role in ROLES:
            if team.get(role):
                continue  # essa lane já escolheu
            allies = [(c, r) for r, c in team.items() if c and r != role]
            out[role] = self.recommend(role, allies, enemies, bans, top_n=top_n,
                                       mode=mode, pool=pools.get(role, Pool()))
        return out

    def explain(self, rec: Recommendation, max_terms=3) -> str:
        """Converte os maiores termos em pontos percentuais: '+3.1% vs Yasuo (mid, 87 jogos)'."""
        base_lo = math.log(rec.base_wr / (1 - rec.base_wr))
        parts = []
        for t in sorted(rec.terms, key=lambda t: abs(t.value), reverse=True)[:max_terms]:
            if t.games == 0 and t.kind != "pool":
                continue
            # Efeito desse termo sozinho: winrate base + termo, menos winrate base.
            pp = (sigmoid(base_lo + t.value) - rec.base_wr) * 100
            if abs(pp) < 0.1:
                continue
            if t.kind == "pool":
                parts.append(f"{pp:+.1f}% conforto ({t.note})")
            else:
                parts.append(f"{pp:+.1f}% {t.kind} {self.name(t.other)} ({ROLE_LABEL[t.other_role]}, {t.games} jogos)")
        return " | ".join(parts) if parts else "sem dados de confronto/sinergia relevantes"

    # ------------------------------------------------------------- bans
    def _is_viable(self, champ, role, games):
        """Mesmo filtro dos candidatos: só conta quem é jogado de verdade naquela role."""
        return games >= max(MIN_CANDIDATE_GAMES, MIN_PICK_RATE * self.role_games[role])

    def my_pool_in_role(self, role):
        """{championId: peso} dos campeões do seu pool nessa role.
        Peso = o bônus de conforto (quanto mais você joga, mais o campeão pesa)."""
        pool = {}
        for (champ, r) in self.base:
            if r == role:
                bonus = self.comfort(champ, role)[0]
                if bonus > 0:
                    pool[champ] = bonus
        return pool

    def suggest_bans(self, my_role, unavailable=(), top_n=5):
        """Retorna (bans contra o seu pool, bans gerais), cada um uma lista de BanSuggestion.

        A ideia de "valor de ban": um campeão só vale ser banido se ele é ruim para você
        E aparece com frequência. Então:
            valor = chance de o inimigo pegar (pick rate na role) x quanto ele te prejudica

        Geral:    prejuízo = força base dele (log-odds), somando as roles em que é jogado.
        Seu pool: prejuízo = força base dele na SUA lane (no bot, adc e sup inimigos) - counter dos
                  seus campeões contra ele,
                  em média ponderada pelos seus jogos (o campeão que você mais joga pesa mais).
        Campeões que você joga de verdade nunca são sugeridos (você não vai querer banir seu main).
        """
        pool = self.my_pool_in_role(my_role) if self.has_pool else {}
        # Não sugere banir o que você joga de verdade (5+ jogos equivalentes = metade do teto).
        mains = {c for c, bonus in pool.items() if bonus >= POOL_MAX_BONUS / 2}
        skip = set(unavailable) | mains

        # --- Geral
        general = {}
        for (champ, role), (lo, wr, games) in self.base.items():
            if champ in skip or role not in self.role_games or not self._is_viable(champ, role, games):
                continue
            presence = games / self.role_games[role]  # chance de o time inimigo ter ele nessa role
            total, best = general.get(champ, (0.0, None))
            if best is None or presence > best[0]:
                best = (presence, role, wr)
            general[champ] = (total + presence * lo, best)
        general_list = []
        for champ, (score, (presence, role, wr)) in general.items():
            if score <= 0:
                continue  # campeão abaixo de 50%: não vale o ban
            general_list.append(BanSuggestion(
                champ, score,
                short=f"{wr:.1%} vit., {presence:.0%} pick",
                detail=f"{wr:.1%} de vitória como {ROLE_LABEL[role]}, escolhido em {presence:.0%} das partidas",
            ))
        general_list.sort(key=lambda b: b.score, reverse=True)

        # --- Contra o seu pool (oponentes da sua lane; no bot, o adc E o sup inimigos)
        personal = {}  # champ -> BanSuggestion (um campeão jogado nas duas roles do bot fica com a pior)
        if pool:
            total_weight = sum(pool.values())
            for (champ, role), (lo_b, wr, games) in self.base.items():
                if not same_lane(role, my_role) or champ in skip or not self._is_viable(champ, role, games):
                    continue
                per_champ = []
                for mine, weight in pool.items():
                    delta, _ = self.counter.get((mine, my_role, champ, role), (0.0, 0))
                    # log-odds que o seu campeão perde (mesmos pesos da nota)
                    per_champ.append((self.w["w_base"] * lo_b - self.w["w_lane"] * delta, mine, weight))
                harm = sum(h * w for h, _, w in per_champ) / total_weight
                if harm <= 0:
                    continue  # na média ele é bom para você: não banir
                presence = games / self.role_games[role]
                pp = (sigmoid(-harm) - 0.5) * 100
                worst = sorted(per_champ, reverse=True)[:2]
                worst_txt = ", ".join(f"{(sigmoid(-h) - 0.5) * 100:+.1f}% p/ {self.name(m)}" for h, m, _ in worst)
                as_role = f" como {ROLE_LABEL[role]}" if role != my_role else ""
                suggestion = BanSuggestion(
                    champ, presence * harm,
                    short=f"{pp:+.1f}% p/ você{as_role}, {presence:.0%} pick",
                    detail=f"{worst_txt} · escolhido{as_role} em {presence:.0%} das partidas",
                )
                if champ not in personal or suggestion.score > personal[champ].score:
                    personal[champ] = suggestion
        personal_list = sorted(personal.values(), key=lambda b: b.score, reverse=True)

        return personal_list[:top_n], general_list[:top_n]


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


MODE_CYCLE = {"bonus": "off", "off": "only", "only": "bonus"}


def print_ban_suggestions(rec: Recommender, my_role, unavailable=()):
    """Duas colunas lado a lado: contra o seu pool | geral (só estatística)."""
    personal, general = rec.suggest_bans(my_role, unavailable)
    left_title = "Contra o seu pool" if rec.has_pool else "Contra o seu pool (rode o pool.py)"
    width = 44
    print(f"\nSugestão de bans (você joga {ROLE_LABEL[my_role]}):")
    print(f"  {left_title:<{width}} | Geral (estatística)")
    print(f"  {'-' * width}-+-{'-' * width}")
    for i in range(max(len(personal), len(general))):
        left = f"{i + 1}. {rec.name(personal[i].champ)} ({personal[i].short})" if i < len(personal) else ""
        right = f"{i + 1}. {rec.name(general[i].champ)} ({general[i].short})" if i < len(general) else ""
        print(f"  {left:<{width}} | {right}")
    print()


def show(rec: Recommender, draft, mode):
    bans, my_role, allies, enemies = draft
    results = rec.recommend(my_role, allies, enemies, bans, mode=mode)
    print(f"\nTop {len(results)} para {ROLE_LABEL[my_role]} — {MODE_LABEL[mode]}:")
    if not results:
        print("  nenhum candidato (no modo 'só o seu pool', talvez você não jogue essa role)")
    for i, r in enumerate(results, 1):
        print(f"{i}. {rec.name(r.champ):15} nota {sigmoid(r.score):.1%}  "
              f"(base {r.base_wr:.1%}, {r.base_games} jogos)")
        print(f"     {rec.explain(r)}")
    print()


def main():
    rec = Recommender()
    patches, region, matches = rec.meta
    print(f"Estatísticas: patches {patches}, {region}, {matches} partidas.")
    if rec.has_pool:
        print("Pool pessoal carregado. Digite 'modo' na role para alternar: com bônus -> sem bônus -> só pool.")
    else:
        print("Sem pool pessoal (rode 'python pool.py --riot-id \"Nome#TAG\"' para criar).")
    print("Formato: nomes separados por vírgula, role opcional depois do nome (ex.: 'leona sup, jinx adc').")
    print("Roles: top, jg, mid, adc, sup. Digite 'sair' na role (ou Ctrl+C) para sair.\n")

    mode = "bonus" if rec.has_pool else "off"
    last_draft = None
    while True:
        # Mesma ordem do draft: a role você já sabe no lobby, então ela vem primeiro;
        # aí aparecem as sugestões de ban, depois os bans e as escolhas.
        role_text = input("Sua role: ").strip().lower()
        if role_text == "sair":
            break
        if role_text == "modo":
            if not rec.has_pool:
                print("  Sem pool pessoal: rode o pool.py primeiro.\n")
                continue
            mode = MODE_CYCLE[mode]
            print(f"  Modo agora: {MODE_LABEL[mode]}")
            if last_draft:
                show(rec, last_draft, mode)  # mostra o último draft de novo, no modo novo
            continue
        my_role = parse_role(role_text)
        if not my_role:
            print("  Role inválida. Use top, jg, mid, adc ou sup (ou 'modo' / 'sair').")
            continue

        print_ban_suggestions(rec, my_role)
        bans = parse_bans(rec, input("Bans: "))
        allies = parse_team(rec, input("Aliados já escolhidos: "), taken_roles={my_role})
        enemies = parse_team(rec, input("Inimigos já escolhidos: "), taken_roles=set())
        last_draft = (bans, my_role, allies, enemies)
        show(rec, last_draft, mode)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nAté mais!")
