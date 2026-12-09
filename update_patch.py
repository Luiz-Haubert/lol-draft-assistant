"""Etapa 8: rotina para rodar quando sair um patch novo (ou quando quiser atualizar tudo).

O que ela faz, em ordem:
  1. Baixa a versão atual do Data Dragon e o mapa de campeões
     (campeão novo passa a ter nome; o patch salvo é atualizado).
  2. Se o patch mudou: marca todos os jogadores como "não visitados", para o
     crawler buscar as partidas NOVAS deles. Nada é apagado do banco.
  3. Recalcula as estatísticas (aggregate.py). Por padrão ele usa os 2 patches
     mais recentes do banco: logo após o patch, o anterior ainda pesa bastante,
     e o novo vai tomando conta conforme as partidas chegam.
  4. Opcional (--pool): atualiza o seu pool pessoal (precisa da key).

Rode:  python update_patch.py            (no dia do patch e depois de coletar mais)
       python update_patch.py --force    (libera os jogadores mesmo sem patch novo)
       python update_patch.py --reseed   (também busca as ligas de novo: jogadores novos)
       python update_patch.py --pool     (também atualiza o seu pool)

Depois, deixe o crawler rodando:  python crawler.py --target 200000
(a meta conta TODAS as partidas do banco, então suba o número a cada patch)
"""
import argparse
import json
import subprocess
import sys

import ddragon
from config import BASE_DIR, PATCH_FILE
from db import connect


def saved_patch():
    if PATCH_FILE.exists():
        return json.loads(PATCH_FILE.read_text(encoding="utf-8"))["patch"]
    return None


def release_players(reseed: bool) -> int:
    """Marca todos os jogadores como não visitados. Retorna quantos foram liberados."""
    conn = connect()
    released = conn.execute("UPDATE players SET crawled = 0 WHERE crawled = 1").rowcount
    if reseed:
        # Apaga só os "marcadores" de página/divisão das ligas: o crawler recomeça
        # as ligas da página 1 e acha quem subiu de elo. Jogadores e partidas ficam.
        conn.execute("DELETE FROM crawl_state WHERE key LIKE 'seed_%'")
    conn.commit()
    conn.close()
    return released


def check_patch(force=False, reseed=False) -> bool:
    """Passos 1 e 2: Data Dragon e, se o patch mudou (ou force), libera os jogadores.
    Retorna True se saiu patch novo. Também usado pelo manutencao.py."""
    print("1) Data Dragon")
    old = saved_patch()
    ddragon.main()
    new = ddragon.load_patch()
    changed = old != new
    print(f"   Patch novo: {old} -> {new}" if changed else f"   Continua no patch {new}.")

    print("\n2) Jogadores")
    if changed or force:
        released = release_players(reseed)
        print(f"   {released} jogadores liberados para o crawler visitar de novo.")
        if reseed:
            print("   Ligas serão buscadas de novo a partir da página 1.")
    else:
        print("   Nada a fazer (use --force para liberar mesmo assim).")
    return changed


def run_script(name: str, *script_args):
    """Roda outro script do projeto com o mesmo Python (o da .venv)."""
    subprocess.run([sys.executable, name, *script_args], cwd=BASE_DIR, check=True)


def main():
    parser = argparse.ArgumentParser(description="Atualiza tudo para o patch atual.")
    parser.add_argument("--force", action="store_true", help="libera os jogadores mesmo sem patch novo")
    parser.add_argument("--reseed", action="store_true", help="recomeça a busca nas ligas (jogadores novos)")
    parser.add_argument("--pool", action="store_true", help="também atualiza o seu pool (precisa da key)")
    args = parser.parse_args()
    # Sem isto, quando a saída é redirecionada, as mensagens deste script podem
    # aparecer depois das do aggregate.py (o Python segura o texto num buffer).
    sys.stdout.reconfigure(line_buffering=True)

    check_patch(force=args.force, reseed=args.reseed)

    print("\n3) Estatísticas")
    run_script("aggregate.py")

    if args.pool:
        print("\n4) Pool pessoal")
        run_script("pool.py")

    print("\nPronto. Próximo passo: deixe o crawler rodando para juntar partidas do patch novo.")


if __name__ == "__main__":
    main()
