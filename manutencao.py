"""Manutenção automática: tudo que precisa acontecer depois (ou antes) de coletar.

O coletar.bat chama este script duas vezes:
  python manutencao.py --antes   antes da coleta: só confere se saiu patch novo
                                 (se saiu, libera os jogadores para o crawler)
  python manutencao.py           depois da coleta: confere o patch de novo,
                                 revalida os pesos SE valer a pena e recalcula
                                 as estatísticas

Quando vale revalidar? A validação leva alguns minutos, então só roda quando:
  - o patch mais recente já tem pelo menos MIN_PATCH_MATCHES partidas, E
  - os patches usados mudaram (saiu patch novo) OU o número de partidas cresceu
    pelo menos GROWTH vezes desde a última validação.
O validate.py --save anota em data/params.json com quantas partidas validou.

Nada aqui precisa da key da Riot (Data Dragon é público e o resto é local).

Rode à mão quando quiser:  python manutencao.py
                           python manutencao.py --validar     (valida mesmo sem precisar)
                           python manutencao.py --sem-validar
"""
import argparse
import json
import sys

from aggregate import default_patches
from config import PARAMS_FILE
from db import connect
from update_patch import check_patch, run_script

MIN_PATCH_MATCHES = 20_000   # partidas do patch mais recente para valer validar
GROWTH = 1.5                 # revalida quando as partidas crescem 50%
REGION = "BR1"


def validation_needed():
    """Retorna (precisa?, motivo em português)."""
    conn = connect()
    patches = default_patches(conn)
    if not patches:
        conn.close()
        return False, "o banco ainda não tem partidas"
    count = lambda ps: conn.execute(
        f"SELECT COUNT(*) FROM matches WHERE patch IN ({','.join('?' * len(ps))}) AND match_id GLOB ?",
        (*ps, f"{REGION}_*"),
    ).fetchone()[0]
    latest, total = count(patches[:1]), count(patches)
    conn.close()

    if latest < MIN_PATCH_MATCHES:
        return False, (f"o patch {patches[0]} tem {latest:,} partidas; "
                       f"valido a partir de {MIN_PATCH_MATCHES:,}").replace(",", ".")
    saved = json.loads(PARAMS_FILE.read_text(encoding="utf-8")) if PARAMS_FILE.exists() else {}
    last_patches = saved.get("validated_patches")
    last_matches = saved.get("validated_matches", 0)
    if last_patches != patches:
        return True, f"patches mudaram ({last_patches} -> {patches})"
    if total >= GROWTH * last_matches:
        return True, f"as partidas cresceram de {last_matches:,} para {total:,}".replace(",", ".")
    return False, (f"{total:,} partidas; a última validação foi com {last_matches:,} "
                   f"(revalido a partir de {int(GROWTH * last_matches):,})").replace(",", ".")


def main():
    parser = argparse.ArgumentParser(description="Patch, validação (se precisar) e estatísticas.")
    parser.add_argument("--antes", action="store_true", help="só confere o patch (antes da coleta)")
    parser.add_argument("--validar", action="store_true", help="valida mesmo que não precise")
    parser.add_argument("--sem-validar", action="store_true", help="nunca valida")
    args = parser.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # mensagens na ordem certa (ver update_patch.py)

    try:
        check_patch()
    except Exception as err:  # sem internet, por exemplo: não impede o resto
        print(f"   Não consegui conferir o patch ({type(err).__name__}). Sigo sem isso.")
    if args.antes:
        return

    print("\n3) Pesos")
    needed, reason = validation_needed()
    if args.sem_validar:
        print("   Pulando a validação (--sem-validar).")
    elif needed or args.validar:
        print(f"   Revalidando: {reason if needed else 'pedido com --validar'}. Leva alguns minutos...")
        run_script("validate.py", "--save")
    else:
        print(f"   Não precisa revalidar: {reason}.")

    print("\n4) Estatísticas")
    run_script("aggregate.py")
    print("\nPronto. Se o assistente estiver aberto no navegador, ele recarrega sozinho.")


if __name__ == "__main__":
    main()
