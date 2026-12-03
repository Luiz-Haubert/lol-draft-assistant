"""Mostra um resumo do banco. Pode rodar com o crawler ligado (em outro terminal).

Rode:  python check_db.py
"""
import pandas as pd

from db import connect
from ddragon import load_champions


def main():
    conn = connect()
    champs = load_champions()

    print("=== Filas e tabelas ===")
    print("jogadores por tier:")
    print(pd.read_sql(
        "SELECT tier, COUNT(*) AS total, SUM(crawled) AS visitados FROM players GROUP BY tier ORDER BY total DESC", conn
    ).to_string(index=False))
    for status, n in conn.execute("SELECT status, COUNT(*) FROM match_queue GROUP BY status"):
        label = {0: "pendentes", 1: "salvas", 2: "ignoradas (remake/outra fila)"}[status]
        print(f"fila de partidas - {label}: {n}")

    print("\n=== Partidas por patch ===")
    print(pd.read_sql("SELECT patch, COUNT(*) AS partidas FROM matches GROUP BY patch ORDER BY patch DESC", conn).to_string(index=False))

    print("\n=== Posições (devem ser ~iguais; '' = posição desconhecida) ===")
    print(pd.read_sql("SELECT team_position, COUNT(*) AS n FROM participants GROUP BY team_position", conn).to_string(index=False))

    print("\n=== Top 10 campeão+role mais jogados ===")
    top = pd.read_sql("""
        SELECT champion_id, team_position, COUNT(*) AS jogos, ROUND(AVG(win) * 100, 1) AS winrate
        FROM participants GROUP BY champion_id, team_position
        ORDER BY jogos DESC LIMIT 10
    """, conn)
    top.insert(0, "campeao", top["champion_id"].map(champs))
    print(top.drop(columns="champion_id").to_string(index=False))

    print("\n=== Uma partida de exemplo ===")
    row = conn.execute("SELECT match_id, patch, game_duration FROM matches LIMIT 1").fetchone()
    if row:
        match_id, patch, duration = row
        print(f"{match_id}  patch {patch}  {duration // 60} min")
        for team, champ, pos, win in conn.execute(
            "SELECT team_id, champion_id, team_position, win FROM participants WHERE match_id = ? ORDER BY team_id",
            (match_id,),
        ):
            print(f"  time {team}  {pos:8} {champs.get(champ, champ):15} {'VITÓRIA' if win else 'derrota'}")
    conn.close()


if __name__ == "__main__":
    main()
