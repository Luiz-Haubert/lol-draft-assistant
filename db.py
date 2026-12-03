"""Conexão e esquema do banco SQLite.

Tabelas:
  players      -> fila de jogadores a visitar (crawled=1 quando já pegamos a lista de partidas dele)
  match_queue  -> ids de partidas encontrados; status 0 = falta baixar, 1 = salva, 2 = ignorada
  matches      -> uma linha por partida válida
  participants -> 10 linhas por partida (um por jogador)
  crawl_state  -> "marcadores" do crawler (em que divisão/página da liga ele parou)

As filas (players e match_queue) ficam no banco, e não na memória, para o crawler
poder ser interrompido a qualquer momento e continuar de onde parou.
"""
import sqlite3

from config import DB_FILE

SCHEMA = """
CREATE TABLE IF NOT EXISTS players (
    puuid    TEXT PRIMARY KEY,
    tier     TEXT,
    division TEXT,
    crawled  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS match_queue (
    match_id TEXT PRIMARY KEY,
    status   INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_queue_status ON match_queue(status);

CREATE TABLE IF NOT EXISTS matches (
    match_id      TEXT PRIMARY KEY,
    patch         TEXT NOT NULL,       -- ex.: '16.23'
    game_creation INTEGER NOT NULL,    -- quando a partida começou (ms desde 1970)
    game_duration INTEGER NOT NULL     -- em segundos
);
CREATE INDEX IF NOT EXISTS idx_matches_patch ON matches(patch);

CREATE TABLE IF NOT EXISTS participants (
    match_id      TEXT NOT NULL REFERENCES matches(match_id),
    team_id       INTEGER NOT NULL,    -- 100 = azul, 200 = vermelho
    champion_id   INTEGER NOT NULL,
    team_position TEXT NOT NULL,       -- TOP, JUNGLE, MIDDLE, BOTTOM, UTILITY (ou '' em casos raros)
    win           INTEGER NOT NULL,    -- 1 venceu, 0 perdeu
    PRIMARY KEY (match_id, champion_id)  -- o mesmo campeão não aparece 2x na mesma partida
);

CREATE TABLE IF NOT EXISTS crawl_state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    # WAL deixa você LER o banco (check_db.py) enquanto o crawler está ESCREVENDO.
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)  # "IF NOT EXISTS": pode rodar quantas vezes quiser
    return conn
