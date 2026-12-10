r"""Etapa 8: interface web local com Streamlit.

Rode:  streamlit run app.py        (ou dois cliques em atalhos\draft.bat)
Abre no navegador em http://localhost:8501 (só no seu PC).

Dois jeitos de usar (chave na barra lateral):
  - Ao vivo: lê a seleção de campeões do cliente a cada 2 segundos (somente leitura)
  - Manual:  você escolhe bans, aliados e inimigos nos campos

Como o Streamlit funciona: a cada clique ou escolha, ele roda este arquivo
INTEIRO de novo, de cima para baixo, e redesenha a página. Por isso o
Recommender fica em @st.cache_resource: ele é carregado uma vez só.
O modo ao vivo usa um @st.fragment com run_every: só aquele pedaço da página
roda de novo a cada 2 segundos, sem recarregar o resto. Outro fragment (watch_data)
confere a cada 5 segundos se os arquivos de dados mudaram e, se sim, recarrega.
"""
import streamlit as st

import lcu
from config import FRIEND_POOLS_FILE, FRIENDS_FILE, PARAMS_FILE, POOL_FILE, STATS_DB_FILE
from live_draft import (draft_from_session, is_comfort, player_label, team_from_session,
                        team_recommendations)
from recommender import MODE_LABEL, ROLES, Recommender, sigmoid

ROLE_NAME = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "ADC", "UTILITY": "Suporte"}
PHASE_NAME = {"PLANNING": "planejamento", "BAN_PICK": "bans e escolhas", "FINALIZATION": "finalização"}

st.set_page_config(page_title="Assistente de draft", layout="wide")


def data_stamp():
    """Data de modificação dos arquivos de dados. Muda quando o aggregate.py,
    o pool.py ou o validate.py gravam algo novo."""
    return tuple(f.stat().st_mtime if f.exists() else 0 for f in (STATS_DB_FILE, POOL_FILE, PARAMS_FILE,
                                                                    FRIENDS_FILE, FRIEND_POOLS_FILE))


# O cache guarda um Recommender por "carimbo": com arquivos novos, o carimbo muda
# e um Recommender novo é carregado. max_entries=1 descarta o antigo da memória.
@st.cache_resource(max_entries=1)
def get_recommender(stamp):
    return Recommender()


stamp = data_stamp()
rec = get_recommender(stamp)
names = sorted(rec.champs.values())
id_of = {name: cid for cid, name in rec.champs.items()}

# ---------------------------------------------------------------- barra lateral
with st.sidebar:
    live = st.toggle("Ler do cliente ao vivo", value=True,
                     help="Lê a seleção de campeões do cliente do LoL a cada 2 segundos. Só leitura.")
    fallback_role = None
    if live:
        fallback_role = st.selectbox(
            "Sua role (só se o cliente não informar)", ROLES, index=None,
            format_func=ROLE_NAME.get, placeholder="automática",
            help="Em personalizado/treino o cliente não atribui role.",
        )

    st.divider()
    if rec.has_pool:
        label = st.radio("Modo", list(MODE_LABEL.values()))
        mode = next(k for k, v in MODE_LABEL.items() if v == label)
        compare = st.toggle("Comparar com e sem bônus lado a lado")
    else:
        st.info("Sem pool pessoal. Rode `python pool.py` para ativar os modos.")
        mode, compare = "off", False

    top_n = st.slider("Quantos campeões mostrar", 3, 10, 5)
    show_team_view = st.toggle("Melhor pick de cada lane", value=True,
                               help="Mostra o top 3 de cada lane do seu time, para você passar para eles.")

    st.divider()
    patches, region, matches = rec.meta
    st.caption(f"Dados: patches {patches} · {region} · {matches:,} partidas".replace(",", "."))
    # Os dados recarregam sozinhos quando os arquivos mudam (ver watch_data);
    # o botão fica como reserva.
    if st.button("Recarregar dados"):
        st.cache_resource.clear()
        st.rerun()


# ---------------------------------------------------------------- resultado (usado pelos dois modos)
def show_list(container, my_role, allies, enemies, bans, list_mode):
    results = rec.recommend(my_role, allies, enemies, bans, top_n=top_n, mode=list_mode)
    container.subheader(MODE_LABEL[list_mode])
    if not results:
        container.info("Nenhum candidato. No modo 'só o seu pool', talvez você não jogue essa role.")
    for i, r in enumerate(results, 1):
        box = container.container(border=True)
        box.markdown(f"**{i}. {rec.name(r.champ)}** — nota **{sigmoid(r.score):.1%}**")
        box.caption(f"base {r.base_wr:.1%} em {r.base_games} jogos · {rec.explain(r)}")


def show_results(my_role, allies, enemies, bans):
    if compare:
        left, right = st.columns(2)
        show_list(left, my_role, allies, enemies, bans, "bonus")
        show_list(right, my_role, allies, enemies, bans, "off")
    else:
        show_list(st, my_role, allies, enemies, bans, mode)


def show_team(team, my_role, enemies, bans):
    """Etapa 9: uma coluna por lane, com o top 3 de quem ainda não escolheu.
    team: {role: jogador} (ver team_from_session no live_draft.py)."""
    st.subheader("Seu time — melhor pick por lane")
    by_role = team_recommendations(rec, team, my_role, enemies, bans, mode)
    for column, role in zip(st.columns(5), ROLES):
        player = team.get(role)
        column.markdown(f"**{ROLE_NAME[role]}**  \n{player_label(player, rec)}")
        if role not in by_role:
            column.success(f"Escolheu **{rec.name(player['champ'])}**")
            continue
        if player and player["intent"]:
            column.caption(f"Marcou {rec.name(player['intent'])}")
        for i, r in enumerate(by_role[role], 1):
            box = column.container(border=True)
            star = " ⭐" if is_comfort(r) else ""
            box.markdown(f"**{i}. {rec.name(r.champ)}**{star}  \n{sigmoid(r.score):.1%}")
    st.caption("⭐ = do pool de quem joga ali. A sua lane e a dos amigos (pool.py --friends) "
               "têm bônus de conforto; as outras usam a visão geral. "
               "O mesmo campeão pode aparecer em duas lanes: combinem quem pega.")


def team_text(team):
    return ", ".join(f"{rec.name(c)} ({ROLE_NAME[r]})" for c, r in team) or "—"


def show_ban_suggestions(container, my_role, unavailable, title=True):
    """Duas colunas: contra o seu pool | geral (só estatística)."""
    personal, general = rec.suggest_bans(my_role, unavailable)
    if title:
        container.subheader("Sugestão de bans")
    left, right = container.columns(2)
    left.markdown("**Contra o seu pool**")
    if not rec.has_pool:
        left.info("Rode `python pool.py` para ver os counters do seu pool.")
    elif not personal:
        left.info("Nenhum counter relevante para o seu pool nessa role.")
    right.markdown("**Geral (estatística)**")
    for column, items in ((left, personal), (right, general)):
        for i, b in enumerate(items, 1):
            box = column.container(border=True)
            box.markdown(f"**{i}. {rec.name(b.champ)}**")
            box.caption(b.detail)


# ---------------------------------------------------------------- modo ao vivo
@st.fragment(run_every="2s")
def live_view():
    client = lcu.find_client()
    if client is None:
        st.info("Cliente do LoL não encontrado. Abra o cliente; esta tela atualiza sozinha.")
        return
    status, session = lcu.read_session(client)
    if status == "sem_selecao":
        st.info("Conectado ao cliente. Esperando a seleção de campeões...")
        return
    if status == "erro":
        st.warning("Não consegui ler o cliente agora. Tentando de novo...")
        return

    draft = draft_from_session(rec, session, fallback_role)
    if draft is None:
        st.warning("O cliente não informou sua role (personalizado/treino?). Escolha a role na barra lateral.")
        return
    bans, my_role, allies, enemies = draft
    phase = (session.get("timer") or {}).get("phase")
    st.caption(f"🔴 Ao vivo · {PHASE_NAME.get(phase, phase or '?')} · atualiza a cada 2 segundos")
    st.markdown(
        f"**Sua role:** {ROLE_NAME[my_role]}  \n"
        f"**Bans:** {', '.join(rec.name(c) for c in bans) or '—'}  \n"
        f"**Aliados:** {team_text(allies)}  \n"
        f"**Inimigos:** {team_text(enemies)}"
    )
    st.divider()
    # Fase de bans (nenhum campeão escolhido ainda): sugestões de ban primeiro.
    if not allies and not enemies:
        show_ban_suggestions(st, my_role, bans)
        st.divider()
    show_results(my_role, allies, enemies, bans)
    if show_team_view:
        st.divider()
        show_team(team_from_session(rec, session, fallback_role), my_role, enemies, bans)


# ---------------------------------------------------------------- modo manual
def manual_view():
    # Ordem do draft: a role você já sabe no lobby; depois vêm as sugestões e os bans.
    my_role = st.selectbox("Sua role", ROLES, format_func=ROLE_NAME.get)
    ban_box = st.container()  # as sugestões aparecem aqui, mas são calculadas no fim (já sabendo os picks)
    ban_names = st.multiselect("Bans", names, placeholder="Escolha os campeões banidos")

    col_allies, col_enemies = st.columns(2)
    allies = []
    with col_allies:
        st.subheader("Aliados")
        for role in ROLES:
            if role == my_role:
                continue
            pick = st.selectbox(ROLE_NAME[role], names, index=None, placeholder="—", key=f"ally_{role}")
            if pick:
                allies.append((id_of[pick], role))

    enemies = []
    with col_enemies:
        st.subheader("Inimigos")
        for role in ROLES:
            pick = st.selectbox(ROLE_NAME[role], names, index=None, placeholder="—", key=f"enemy_{role}")
            if pick:
                enemies.append((id_of[pick], role))
        unknown = st.multiselect("Role desconhecida", names, key="enemy_unknown", placeholder="—",
                                 help="O assistente chuta a role mais provável entre as que sobraram.")
        if unknown:
            guessed = rec.assign_roles([id_of[n] for n in unknown], {r for _, r in enemies})
            enemies += list(guessed.items())
            st.caption("Assumido: " + team_text(guessed.items()))

    # Aviso se o mesmo campeão foi escolhido duas vezes.
    chosen = ban_names + [rec.name(c) for c, _ in allies + enemies]
    repeated = sorted({n for n in chosen if chosen.count(n) > 1})
    if repeated:
        st.warning("Escolhido mais de uma vez: " + ", ".join(repeated))

    ban_ids = [id_of[n] for n in ban_names]
    # Fica aberto enquanto ninguém escolheu campeão; depois dá para abrir clicando.
    with ban_box.expander("Sugestão de bans", expanded=not allies and not enemies):
        show_ban_suggestions(st, my_role, ban_ids + [c for c, _ in allies + enemies], title=False)

    st.divider()
    show_results(my_role, allies, enemies, ban_ids)
    if show_team_view:
        # No manual não há nomes: cada lane é só "você" ou "aliado".
        team = {role: {"champ": 0, "intent": 0, "name": "", "puuid": "", "me": role == my_role} for role in ROLES}
        for champ, role in allies:
            team[role]["champ"] = champ
        st.divider()
        show_team(team, my_role, enemies, ban_ids)


# ---------------------------------------------------------------- recarregar sozinho
@st.fragment(run_every="5s")
def watch_data():
    """Invisível: a cada 5 s confere se os arquivos de dados mudaram. Se mudaram
    (o coletar.bat terminou, por exemplo), roda a página inteira de novo, e aí o
    get_recommender recebe um carimbo novo e carrega os dados novos."""
    if data_stamp() != stamp:
        st.rerun()


# ---------------------------------------------------------------- página
st.title("Assistente de draft")
if live:
    live_view()
else:
    manual_view()
watch_data()
