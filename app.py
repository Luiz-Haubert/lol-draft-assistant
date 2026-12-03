"""Etapa 8: interface web local com Streamlit.

Rode:  streamlit run app.py
Abre no navegador em http://localhost:8501 (só no seu PC).

Como o Streamlit funciona: a cada clique ou escolha, ele roda este arquivo
INTEIRO de novo, de cima para baixo, e redesenha a página. Por isso o
Recommender fica em @st.cache_resource: ele é carregado uma vez só e
reaproveitado, em vez de ler o stats.db a cada clique.
"""
import streamlit as st

from recommender import MODE_LABEL, ROLES, Recommender, sigmoid

ROLE_NAME = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "ADC", "UTILITY": "Suporte"}

st.set_page_config(page_title="Assistente de draft", layout="wide")


@st.cache_resource
def get_recommender():
    return Recommender()


rec = get_recommender()
names = sorted(rec.champs.values())
id_of = {name: cid for cid, name in rec.champs.items()}

# ---------------------------------------------------------------- barra lateral
with st.sidebar:
    patches, region, matches = rec.meta
    st.caption(f"Dados: patches {patches} · {region} · {matches:,} partidas".replace(",", "."))

    if rec.has_pool:
        label = st.radio("Modo", list(MODE_LABEL.values()))
        mode = next(k for k, v in MODE_LABEL.items() if v == label)
        compare = st.toggle("Comparar com e sem bônus lado a lado")
    else:
        st.info("Sem pool pessoal. Rode `python pool.py` para ativar os modos.")
        mode, compare = "off", False

    top_n = st.slider("Quantos campeões mostrar", 3, 10, 5)

    # Depois de rodar o aggregate.py ou o pool.py, isto recarrega os dados novos.
    if st.button("Recarregar dados"):
        st.cache_resource.clear()
        st.rerun()

# ---------------------------------------------------------------- entrada do draft
st.title("Assistente de draft")

ban_names = st.multiselect("Bans", names, placeholder="Escolha os campeões banidos")
my_role = st.selectbox("Sua role", ROLES, format_func=ROLE_NAME.get)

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
        st.caption("Assumido: " + ", ".join(f"{rec.name(c)} ({ROLE_NAME[r]})" for c, r in guessed.items()))

# Aviso se o mesmo campeão foi escolhido duas vezes.
chosen = ban_names + [rec.name(c) for c, _ in allies + enemies]
repeated = sorted({n for n in chosen if chosen.count(n) > 1})
if repeated:
    st.warning("Escolhido mais de uma vez: " + ", ".join(repeated))

# ---------------------------------------------------------------- resultado
def show_results(container, mode):
    results = rec.recommend(my_role, allies, enemies, [id_of[n] for n in ban_names], top_n=top_n, mode=mode)
    container.subheader(MODE_LABEL[mode])
    if not results:
        container.info("Nenhum candidato. No modo 'só o seu pool', talvez você não jogue essa role.")
    for i, r in enumerate(results, 1):
        box = container.container(border=True)
        box.markdown(f"**{i}. {rec.name(r.champ)}** — nota **{sigmoid(r.score):.1%}**")
        box.caption(f"base {r.base_wr:.1%} em {r.base_games} jogos · {rec.explain(r)}")


st.divider()
if compare:
    left, right = st.columns(2)
    show_results(left, "bonus")
    show_results(right, "off")
else:
    show_results(st, mode)
