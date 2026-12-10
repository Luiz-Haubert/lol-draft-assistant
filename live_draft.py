"""Etapa 7: lê o draft ao vivo do cliente do LoL e mostra recomendações.

Como funciona:
  O cliente do LoL roda uma API local (LCU) só no seu PC. A biblioteca lcu-driver
  acha o cliente aberto sozinha (lê o "lockfile" com porta e senha temporárias) e
  abre um websocket. Toda vez que a seleção de campeões muda, o cliente manda o
  estado novo em /lol-champ-select/v1/session e nós recalculamos.

SOMENTE LEITURA: este script só ESCUTA o websocket e faz GET. Ele nunca usa
POST/PUT/PATCH/DELETE, então não escolhe, bane, trava nem clica em nada.

Rode (com o cliente aberto, antes ou durante a seleção):
  python live_draft.py                  (ranqueada: o cliente informa sua role)
  python live_draft.py --role mid       (personalizado/treino: não há role atribuída)
  python live_draft.py --mode off       (começa sem bônus do pool; também: only)
  python live_draft.py --dump           (salva a sessão em data/last_session.json, para depurar)
Durante a seleção: digite m + Enter para alternar o modo (com bônus -> sem bônus -> só pool).
Ctrl+C para sair.
"""
import argparse
import json
import os
import threading
import time

from lcu_driver import Connector

from config import SESSION_DUMP_FILE
from recommender import (MODE_CYCLE, MODE_LABEL, ROLE_LABEL, ROLES, Recommender, parse_role,
                         print_ban_suggestions, sigmoid)

SESSION_URI = "/lol-champ-select/v1/session"
# O cliente usa nomes em minúsculo; nossos dados usam os nomes do match-v5.
LCU_ROLES = {"top": "TOP", "jungle": "JUNGLE", "middle": "MIDDLE", "bottom": "BOTTOM", "utility": "UTILITY"}


# ---------------------------------------------------------------------------
# Sessão do cliente -> draft no formato do recomendador
# (função pura, sem rede: dá para testar com um JSON falso)
# ---------------------------------------------------------------------------
def draft_from_session(rec: Recommender, session: dict, fallback_role=None):
    """Retorna (bans, minha_role, aliados, inimigos) ou None se não der para saber sua role.

    Campos usados da sessão:
      localPlayerCellId  -> qual "cadeira" é a sua
      myTeam / theirTeam -> lista de jogadores com cellId, championId, assignedPosition
      bans               -> myTeamBans / theirTeamBans (às vezes vem vazio...)
      actions            -> ...por isso também olhamos as ações de ban já concluídas
    championId 0 = ainda não escolheu.
    """
    my_cell = session.get("localPlayerCellId")
    my_role = None
    allies_known, allies_unknown = [], []
    for player in session.get("myTeam", []):
        role = LCU_ROLES.get(player.get("assignedPosition") or "")
        if player.get("cellId") == my_cell:
            my_role = role
            continue
        champ = player.get("championId") or 0
        if champ > 0:
            if role:
                allies_known.append((champ, role))
            else:
                allies_unknown.append(champ)

    my_role = my_role or fallback_role
    if my_role is None:
        return None

    enemies_known, enemies_unknown = [], []
    for player in session.get("theirTeam", []):
        champ = player.get("championId") or 0
        role = LCU_ROLES.get(player.get("assignedPosition") or "")
        if champ > 0:
            if role:
                enemies_known.append((champ, role))
            else:
                enemies_unknown.append(champ)  # normalmente a role do inimigo é escondida

    bans_info = session.get("bans") or {}
    bans = set(bans_info.get("myTeamBans", [])) | set(bans_info.get("theirTeamBans", []))
    for group in session.get("actions", []):
        for action in group:
            if action.get("type") == "ban" and action.get("completed") and (action.get("championId") or 0) > 0:
                bans.add(action["championId"])
    bans.discard(0)

    # Roles desconhecidas: mesma lógica da etapa 4 (combinação mais provável).
    taken_allies = {my_role} | {r for _, r in allies_known}
    allies = allies_known + list(rec.assign_roles(allies_unknown, taken_allies).items())
    taken_enemies = {r for _, r in enemies_known}
    enemies = enemies_known + list(rec.assign_roles(enemies_unknown, taken_enemies).items())
    return sorted(bans), my_role, allies, enemies


def team_from_session(rec: Recommender, session: dict, fallback_role=None):
    """Etapa 9: o SEU time, lane por lane (você incluso).

    Retorna {role: jogador}, onde jogador é um dicionário com:
      champ  -> campeão escolhido (0 = ainda não escolheu)
      intent -> campeão que ele marcou antes da vez dele (0 = nenhum)
      name   -> "Nome#TAG" (vazio se o cliente esconder o nome)
      puuid  -> identificador da conta (vai servir para achar os amigos na etapa 11)
      me     -> True se é você
    Jogadores sem role informada (personalizado) entram na role mais provável do
    campeão; sem campeão e sem role, não dá para saber a lane, e eles ficam de fora."""
    my_cell = session.get("localPlayerCellId")
    team, unknown = {}, []
    for p in session.get("myTeam", []):
        me = p.get("cellId") == my_cell
        player = {
            "champ": p.get("championId") or 0,
            "intent": p.get("championPickIntent") or 0,
            "name": f"{p['gameName']}#{p.get('tagLine', '')}" if p.get("gameName") else "",
            "puuid": p.get("puuid") or "",
            "me": me,
        }
        role = LCU_ROLES.get(p.get("assignedPosition") or "") or (fallback_role if me else None)
        if role and role not in team:
            team[role] = player
        elif player["champ"]:
            unknown.append(player)
    guessed = rec.assign_roles([p["champ"] for p in unknown], set(team))
    for p in unknown:
        if p["champ"] in guessed:
            team[guessed[p["champ"]]] = p
    return team


def team_pools(rec: Recommender, team: dict, my_role):
    """{role: Pool} de quem tem pool conhecido: você e os amigos (etapa 11).
    Quem não é amigo (ou esconde o nome) fica sem pool = visão geral."""
    pools = {my_role: rec.pool}
    for role, player in team.items():
        friend = None if player["me"] else rec.friend_pool(player["name"])
        if friend:
            pools[role] = friend
    return pools


def team_recommendations(rec: Recommender, team: dict, my_role, enemies, bans, mode, top_n=3):
    """Melhor pick de cada lane que ainda falta, com bônus de conforto na sua
    lane e na lane de cada amigo; as outras usam a visão geral."""
    picks = {role: p["champ"] for role, p in team.items() if p["champ"]}
    return rec.recommend_team(picks, enemies, bans, top_n=top_n,
                              pools=team_pools(rec, team, my_role), mode=mode)


def is_comfort(recommendation):
    """True se o campeão está no pool de quem vai jogar (ganhou bônus de conforto)."""
    return any(t.kind == "pool" for t in recommendation.terms)


def player_label(player, rec: Recommender = None):
    if player is None:
        return "?"
    if player["me"]:
        return "você"
    if not player["name"]:
        return "aliado"
    short = player["name"].split("#")[0]
    return f"{short} (amigo)" if rec and rec.friend_pool(player["name"]) else short


def print_team(rec: Recommender, team: dict, by_role: dict):
    print("\nSeu time — melhor pick por lane (* = do pool de quem joga ali):")
    for role in ROLES:
        player = team.get(role)
        who = f"{ROLE_LABEL[role]:<6} {player_label(player, rec)[:22]:<22}"
        if role not in by_role:
            print(f"  {who} já escolheu {rec.name(player['champ'])}")
            continue
        picks = " | ".join(f"{rec.name(r.champ)}{'*' if is_comfort(r) else ''} {sigmoid(r.score):.1%}"
                           for r in by_role[role]) or "-"
        marked = f"  (marcou {rec.name(player['intent'])})" if player and player["intent"] else ""
        print(f"  {who} {picks}{marked}")


def print_draft(rec: Recommender, draft, mode, phase, team=None):
    bans, my_role, allies, enemies = draft
    names = lambda team: ", ".join(f"{rec.name(c)} ({ROLE_LABEL[r]})" for c, r in team) or "-"
    print("\n" + "=" * 70)
    print(f"[{time.strftime('%H:%M:%S')}] fase: {phase or '?'} | sua role: {ROLE_LABEL[my_role]} | {MODE_LABEL[mode]}")
    print(f"Bans:     {', '.join(rec.name(c) for c in bans) or '-'}")
    print(f"Aliados:  {names(allies)}")
    print(f"Inimigos: {names(enemies)}")
    # Antes de qualquer campeão aparecer (fase de bans), mostra as sugestões de ban.
    if not allies and not enemies:
        print_ban_suggestions(rec, my_role, bans)
    results = rec.recommend(my_role, allies, enemies, bans, mode=mode)
    print(f"\nTop {len(results)}:")
    for i, r in enumerate(results, 1):
        print(f"{i}. {rec.name(r.champ):15} nota {sigmoid(r.score):.1%}  (base {r.base_wr:.1%}, {r.base_games} jogos)")
        print(f"     {rec.explain(r)}")
    if team:
        print_team(rec, team, team_recommendations(rec, team, my_role, enemies, bans, mode))


# ---------------------------------------------------------------------------
# Conexão com o cliente
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="Recomendações ao vivo durante a seleção de campeões.")
    parser.add_argument("--role", help="sua role, se o cliente não informar (personalizado/treino)")
    parser.add_argument("--mode", choices=list(MODE_LABEL), default="bonus", help="bonus, off ou only")
    parser.add_argument("--dump", action="store_true", help="salva a última sessão em data/last_session.json")
    args = parser.parse_args()

    fallback_role = parse_role(args.role) if args.role else None
    if args.role and not fallback_role:
        print("Role inválida. Use top, jg, mid, adc ou sup.")
        return

    rec = Recommender()
    state = {
        "mode": args.mode if rec.has_pool else "off",
        "last_key": None,       # para não reimprimir o mesmo draft
        "last_draft": None,     # para reimprimir quando você troca o modo
        "last_phase": None,
        "last_team": None,
        "warned_role": False,
    }

    def keyboard_loop():
        """Roda numa thread separada: o loop do lcu-driver fica livre para ouvir o cliente
        enquanto esta thread espera você digitar."""
        while True:
            try:
                command = input().strip().lower()
            except (EOFError, KeyboardInterrupt):
                return
            if command not in ("m", "modo"):
                continue
            if not rec.has_pool:
                print("Sem pool pessoal: rode o pool.py primeiro para ter os outros modos.")
                continue
            state["mode"] = MODE_CYCLE[state["mode"]]
            print(f"Modo agora: {MODE_LABEL[state['mode']]}")
            if state["last_draft"]:
                print_draft(rec, state["last_draft"], state["mode"], state["last_phase"], state["last_team"])

    def handle(session: dict):
        if args.dump:
            SESSION_DUMP_FILE.write_text(json.dumps(session, indent=2), encoding="utf-8")
        draft = draft_from_session(rec, session, fallback_role)
        if draft is None:
            if not state["warned_role"]:
                print("O cliente não informou sua role (personalizado/treino?). Rode com --role mid, por exemplo.")
                state["warned_role"] = True
            return
        # O cliente manda atualização várias vezes por segundo (timer etc.).
        # Só reimprime quando algo que importa mudou.
        bans, my_role, allies, enemies = draft
        team = team_from_session(rec, session, fallback_role)
        team_key = tuple(sorted((r, p["champ"], p["intent"]) for r, p in team.items()))
        key = (tuple(bans), my_role, tuple(allies), tuple(enemies), team_key)
        if key == state["last_key"]:
            return
        state["last_key"] = key
        state["last_draft"] = draft
        state["last_team"] = team
        state["last_phase"] = (session.get("timer") or {}).get("phase")
        print_draft(rec, draft, state["mode"], state["last_phase"], team)

    connector = Connector()

    @connector.ready
    async def on_ready(connection):
        print("Conectado ao cliente. Esperando a seleção de campeões... (Ctrl+C para sair)")
        # Se você abriu o script com a seleção já em andamento, lê o estado atual (GET = leitura).
        response = await connection.request("get", SESSION_URI)
        if response.status == 200:
            handle(await response.json())

    @connector.ws.register(SESSION_URI, event_types=("CREATE", "UPDATE", "DELETE"))
    async def on_session(connection, event):
        if event.type.upper() == "DELETE":
            print("\nSeleção de campeões encerrada. Esperando a próxima...")
            state["last_key"] = None
            state["last_draft"] = None
            state["warned_role"] = False
            return
        handle(event.data)

    @connector.close
    async def on_close(connection):
        print("Cliente do LoL fechado.")

    print("Procurando o cliente do LoL... (abra o cliente se ainda não estiver aberto)")
    print(f"Modo: {MODE_LABEL[state['mode']]}. Digite m + Enter para alternar.")
    # daemon=True: a thread morre junto quando você aperta Ctrl+C.
    threading.Thread(target=keyboard_loop, daemon=True).start()
    try:
        connector.start()
    except KeyboardInterrupt:
        pass
    # O lcu-driver despeja vários erros ao ser interrompido com Ctrl+C (bug conhecido
    # do encerramento dele). Como só lemos dados, é seguro sair direto sem essa limpeza.
    print("\nAté mais!")
    os._exit(0)


if __name__ == "__main__":
    main()
