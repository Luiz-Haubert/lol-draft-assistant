"""Configurações centrais do projeto.

Tudo que outros arquivos precisam saber (região, caminhos, a key) fica aqui,
assim você muda num lugar só.
"""
import json
import os
from pathlib import Path

# --- Regiões da Riot API ---
# league-v4, summoner-v4, champion-mastery-v4 usam a "plataforma" (br1).
# match-v5 usa o "roteamento regional" (americas). Misturar os dois dá erro 404/400.
PLATFORM = "br1"
REGION = "americas"

# Fila ranqueada solo/duo: 420 no match-v5, "RANKED_SOLO_5x5" no league-v4.
QUEUE_ID = 420
QUEUE_NAME = "RANKED_SOLO_5x5"

# --- Caminhos ---
# BASE_DIR = pasta onde está este arquivo. Assim o projeto funciona
# independentemente de onde você roda o comando.
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

CHAMPIONS_FILE = DATA_DIR / "champions.json"  # {championId: nome}
PATCH_FILE = DATA_DIR / "patch.json"          # versão atual do Data Dragon
DB_FILE = DATA_DIR / "draft.db"               # partidas brutas (o crawler escreve aqui)
STATS_DB_FILE = DATA_DIR / "stats.db"         # estatísticas calculadas (a agregação escreve aqui)
POOL_FILE = DATA_DIR / "pool.json"            # seu pool pessoal (etapa 6)
SESSION_DUMP_FILE = DATA_DIR / "last_session.json"  # última sessão do cliente (etapa 7, --dump)
PARAMS_FILE = DATA_DIR / "params.json"        # pesos ajustados pela validação (etapa 5)
FRIENDS_FILE = DATA_DIR / "friends.json"      # seus amigos (etapa 10)
FRIEND_POOLS_FILE = DATA_DIR / "friend_pools.json"  # pool de cada amigo (etapa 11)
MATCH_CACHE_FILE = DATA_DIR / "match_cache.db"      # partidas já baixadas pelo pool.py (etapa 11)

# --- Parâmetros do modelo ---
# Valores iniciais (chutes). O validate.py procura valores melhores e, com --save,
# grava em data/params.json; aí o aggregate.py e o recomendador passam a usá-los.
DEFAULT_PARAMS = {
    "k_base": 100,     # jogos fictícios na suavização do winrate base
    "k_pair": 50,      # jogos fictícios na suavização de counter/sinergia
    "w_base": 1.0,     # peso da força base (abaixo de 1 = os winrates base exageram)
    "w_lane": 1.0,     # peso do counter contra o oponente de lane
    "w_counter": 0.5,  # peso dos counters contra os outros inimigos
    "w_synergy": 0.5,  # peso das sinergias com os aliados
}


def load_params() -> dict:
    """DEFAULT_PARAMS, com o que estiver em data/params.json por cima."""
    params = dict(DEFAULT_PARAMS)
    if PARAMS_FILE.exists():
        saved = json.loads(PARAMS_FILE.read_text(encoding="utf-8"))
        params.update({k: v for k, v in saved.items() if k in DEFAULT_PARAMS})
    return params


def get_api_key() -> str:
    """Lê a key da variável de ambiente. Nunca coloque a key no código!"""
    key = os.environ.get("RIOT_API_KEY")
    if not key:
        raise RuntimeError(
            "Variável de ambiente RIOT_API_KEY não encontrada.\n"
            "No PowerShell rode:  $env:RIOT_API_KEY = \"RGAPI-...\"\n"
            "(vale só para aquela janela do terminal)"
        )
    # Tira espaços e aspas: no .bat é fácil colar "RGAPI-..." com as aspas junto.
    return key.strip().strip('"\'').strip()
