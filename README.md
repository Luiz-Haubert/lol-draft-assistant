# lol-draft-assistant

Assistente de draft de League of Legends para uso pessoal. Durante a seleção de campeões,
ele lê o draft do cliente (bans, aliados, inimigos e a sua role) e recomenda os melhores
campeões para você, explicando o porquê:

```
1. Fizz — nota 60.3%
   base 51.1% em 370 jogos · +4.6% vs Yasuo (mid, 14 jogos) | +3.5% com Leona (sup, 14 jogos)
```

As recomendações vêm de partidas ranqueadas reais (Esmeralda+, servidor BR) coletadas pela
Riot API e podem dar um bônus para os campeões que **você** joga.

> Projeto pessoal e de estudo. A leitura do cliente é **somente leitura**: o assistente nunca
> escolhe, bane ou clica em nada por você.

---

## Como funciona

```
 Riot API                      SQLite                         Recomendação
┌──────────────┐  crawler.py  ┌─────────────┐  aggregate.py  ┌──────────────┐
│ league-v4    │ ───────────► │ draft.db    │ ─────────────► │ stats.db     │
│ match-v5     │              │ (partidas)  │                │ (estatísticas)│
└──────────────┘              └─────────────┘                └──────┬───────┘
                                                                     │
 champion-mastery-v4 ── pool.py ──► pool.json (seu pool) ────────────┤
                                                                     ▼
 Cliente do LoL (LCU) ── lcu.py / live_draft.py ──────────────► recommender.py
                                                                     │
                                                        app.py (navegador) / terminal
```

1. **Coleta** (`crawler.py`): busca jogadores Esmeralda, Diamante, Mestre, Grão-Mestre e
   Desafiante, baixa as partidas ranqueadas solo/duo deles e guarda só o essencial: patch,
   duração e, para cada jogador, time, campeão, role e vitória. Ignora remakes.
2. **Agregação** (`aggregate.py`): calcula três tabelas:
   - **base**: winrate de cada campeão em cada role;
   - **counter**: campeão A na role X contra campeão B na role Y;
   - **sinergia**: campeão A com campeão B no mesmo time.

   Os winrates passam por **suavização bayesiana**: com poucos jogos, o número fica perto do
   esperado, em vez de mostrar "100% em 3 jogos". Counters e sinergias são guardados como o
   que sobra **além** do esperado pelos winrates base, em log-odds.
3. **Recomendação** (`recommender.py`): para cada campeão possível na sua role,
   ```
   nota = w_base    × força base
        + w_lane    × counter contra o(s) oponente(s) de lane
        + w_counter × counters contra os outros inimigos
        + w_synergy × sinergias com os aliados
        + bônus de conforto (se o campeão é do seu pool)
   ```
   No bot, adc e sup enfrentam os **dois** oponentes da lane (o adc e o sup inimigos), então
   os dois contam como counter de lane. Em log-odds tudo pode ser somado. Pares sem dados
   contam como neutros. Os pesos e os K
   da suavização vêm de `data/params.json`, escolhidos pela validação (abaixo).
4. **Sugestão de bans** (fase de bans, antes de qualquer pick), em duas colunas:
   - **Contra o seu pool**: oponentes da sua lane (no bot, adc e sup) que mais prejudicam os campeões que você
     joga (força do oponente + counter, ponderado pelos seus jogos) × chance de aparecerem;
   - **Geral (estatística)**: campeões fortes **e** muito escolhidos, sem considerar você.
5. **Validação** (`validate.py`): esconde partidas, calcula as estatísticas sem elas e mede
   se o modelo prevê o vencedor. Testa milhares de combinações de pesos e K com validação
   cruzada em 5 partes e dá a nota final num grupo de teste fixo que não participou da escolha.
6. **Pool pessoal** (`pool.py`): usa os seus pontos de maestria e o seu histórico recente
   (até 300 partidas por fila, flex e solo/duo) para saber o que você joga e em qual role.
   O bônus de conforto cresce com a experiência e satura: 1 jogo ≈ +1 p.p., 5 jogos ≈ +3,
   20+ jogos ≈ +5. A maestria conta como jogos equivalentes (100 mil pontos ≈ 10 jogos), só
   nas roles comuns do campeão.
7. **Melhor pick por lane** (etapa 9): além da sua lista, mostra o top 3 de cada lane do seu
   time que ainda não escolheu, com o nome de quem joga ali e o campeão que a pessoa marcou.
   É a mesma nota, trocando a role e usando os outros picks do time (o seu incluso) como
   aliados. A sua lane e a de cada amigo têm bônus de pool (⭐ no app, `*` no terminal); as
   outras usam a visão geral.
8. **Amigos** (`friends.py`, etapa 10): o `pool.py` conta quem jogou no seu time nas mesmas
   partidas que ele já baixa (sem requisição a mais). Quem jogou com você 5+ vezes vira
   amigo, até 10. Dá para adicionar e remover à mão.
9. **Pool dos amigos** (`pool.py --friends`, etapa 11): maestria + 100 flex recentes de cada
   amigo. As partidas ficam num cache local (`data/match_cache.db`): partidas que vocês
   jogaram juntos são baixadas uma vez só, e nas atualizações só as novas. Ao vivo, o amigo
   é reconhecido pelo **nome#tag** (o cliente e a Riot API usam `puuid`s diferentes para a
   mesma conta).

---

## Requisitos

- Windows com **Python 3.10+**
- **Cliente do League of Legends** (para a leitura ao vivo)
- **Key de desenvolvedor da Riot**, gratuita, em <https://developer.riotgames.com>. Só é
  necessária para **coletar dados** e montar o pool, não para usar o assistente. Ela vence a
  cada 24 h.

---

## Instalação (uma vez)

No PowerShell, dentro da pasta do projeto:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Se o `Activate.ps1` der erro de "execução de scripts desabilitada", rode uma vez:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

### Primeira coleta de dados

```powershell
$env:RIOT_API_KEY = "RGAPI-..."        # vale só para esta janela; nunca coloque no código
python ddragon.py                      # patch atual + nomes dos campeões
python test_key.py                     # confere se a key funciona
python crawler.py --target 20000       # coleta (horas; pode parar com Ctrl+C e continuar depois)
python aggregate.py                    # calcula as estatísticas
python pool.py --riot-id "Nome#TAG"    # opcional: seu pool pessoal
```

---

## Uso no dia a dia

1. Abra o cliente do LoL.
2. Dê **dois cliques em `atalhos\draft.bat`**. O assistente abre no navegador em
   <http://localhost:8501>.
3. Deixe a aba aberta. Em cada seleção de campeões ela se atualiza sozinha (a cada 2 s).

### Atalhos (pasta `atalhos/`)

| Arquivo | O que faz | Pede a key? |
|---|---|---|
| `draft.bat` | Abre o assistente no navegador | não |
| `coletar.bat` | Confere o patch, pergunta de quantos dias buscar (Enter = 14; 3 = foca no patch novo), coleta até você parar e depois faz a manutenção automática | sim, se não estiver definida |
| `atualizar.bat` | Rotina de patch novo; pergunta se quer atualizar também o seu pool | só se atualizar o pool |

Dica: clique com o botão direito em um `.bat` → *Enviar para → Área de trabalho (criar atalho)*.
Para parar o `coletar.bat`: Ctrl+C e responda **N** em "Deseja finalizar o arquivo em lotes?",
assim a manutenção roda antes de fechar.

### Manutenção automática

O `coletar.bat` chama o `manutencao.py`, que cuida sozinho de:
- **antes de coletar**: conferir se saiu patch novo e, se saiu, liberar os jogadores para o
  crawler buscar as partidas do patch (o mesmo que o `atualizar.bat` faz);
- **depois de coletar**: revalidar os pesos **quando vale a pena** (o patch mais recente
  já tem 20 mil partidas e os patches mudaram ou as partidas cresceram 50% desde a última
  validação) e recalcular as estatísticas.

O app percebe quando os dados mudam e **recarrega sozinho** em até 5 segundos.

A única parte manual é colar a key, que vence a cada 24 h. Para tirar até isso, peça uma
**Personal API Key** em developer.riotgames.com (*Register Product*): ela não vence.

Na barra lateral:
- **Ler do cliente ao vivo**: ligado lê o cliente, desligado mostra os campos para digitar
  o draft;
- **Sua role (só se o cliente não informar)**: para personalizado e modo treino;
- **Modo**: com bônus do seu pool / sem bônus / só o seu pool;
- **Comparar com e sem bônus lado a lado**;
- **Recarregar dados**: reserva; o app já recarrega sozinho quando os dados mudam.

Preferir o terminal:

```powershell
python live_draft.py              # ao vivo; digite m + Enter para trocar o modo
python live_draft.py --role mid   # personalizado/treino
python recommender.py             # entrada manual
```

---

## Manutenção

| Quando | Comando | Precisa de key? |
|---|---|---|
| Para ter mais dados (deixe rodando à noite) | `atalhos\coletar.bat` (faz a manutenção sozinho) | sim |
| Rodar a manutenção à mão | `python manutencao.py` (`--validar` força a validação) | não |
| Saiu patch novo (a cada ~2 semanas) | automático no `coletar.bat`; à mão: `python update_patch.py` | não |
| Seu pool mudou | `python pool.py` (atualiza os amigos junto) | sim |
| Ver/ajustar os amigos | `python friends.py` / `--add "Nome#TAG"` / `--remove "Nome"` | só no `--add` |
| Pool dos amigos mudou | `python pool.py --friends` (só baixa partidas novas) | sim |
| Reajustar os pesos à mão | `python validate.py --save` e depois `python aggregate.py` | não |
| Ver como está o banco | `python check_db.py` | não |

`update_patch.py` atualiza o Data Dragon, libera os jogadores para o crawler buscar as
partidas do patch novo (sem apagar nada) e recalcula as estatísticas. Opções: `--force`,
`--reseed` (busca as ligas de novo) e `--pool`.

---

## Arquivos

| Arquivo | Papel |
|---|---|
| `config.py` | Região, filas, caminhos e leitura da key (variável de ambiente `RIOT_API_KEY`) |
| `ddragon.py` | Patch atual e mapa championId → nome (Data Dragon) |
| `test_key.py` | Testa a key nos endpoints usados |
| `db.py` | Esquema do SQLite (`data/draft.db`) |
| `crawler.py` | Coleta retomável, com tratamento de rate limit e revezamento entre tiers |
| `check_db.py` | Resumo do banco de partidas |
| `aggregate.py` | Base, counters e sinergias com suavização bayesiana → `data/stats.db` |
| `validate.py` | Validação cruzada, métricas e ajuste dos pesos → `data/params.json` |
| `recommender.py` | Cálculo da nota, explicações e CLI manual |
| `pool.py` | Pool pessoal (maestria + histórico) → `data/pool.json`; conta os amigos; `--friends` monta o pool de cada amigo → `data/friend_pools.json` |
| `friends.py` | Lista, adiciona e remove amigos → `data/friends.json` |
| `lcu.py` | Leitura do cliente por HTTP (somente GET), usada pelo app |
| `live_draft.py` | Leitura do cliente por websocket (lcu-driver), no terminal |
| `app.py` | Interface Streamlit (ao vivo e manual) |
| `atalhos/*.bat` | Atalhos de dois cliques: abrir o app, coletar, atualizar |
| `update_patch.py` | Rotina de patch novo |
| `manutencao.py` | Patch, revalidação quando vale a pena e estatísticas (chamado pelo `coletar.bat`) |

A pasta `data/` (banco, estatísticas, pool, amigos, cache de partidas) fica fora do git.

---

## Limitações conhecidas

- **Amostras pequenas**: counters e sinergias específicos costumam ter poucos jogos. A
  suavização ajuda, mas sempre olhe o número de jogos ao lado de cada termo.
- **Viés de seleção**: um jogador que só joga um campeão (one-trick) pode inflar o winrate
  desse campeão. Isso dilui com mais jogadores na coleta.
- **A "nota" compara candidatos entre si**: ela não é a chance real de vencer a partida.
- **O draft explica pouco do resultado**: na validação (22 mil partidas, patch 16.23), o
  modelo ajustado acertou ~53,6% dos vencedores no teste, contra ~52% de só apostar no lado
  que mais vence. É o esperado: habilidade, execução e sorte pesam muito mais que o draft.
  Os chutes iniciais de peso eram piores que uma moeda (log loss 0,715 contra 0,693).
- **Counters fora da lane e sinergias quase não ajudam** com este volume de dados: a
  validação deu peso 0 aos outros counters e 0,25 às sinergias. O counter de lane é o que
  mais acrescenta, com suavização forte (K = 1600).
- **Bônus do pool é uma estimativa**: a curva segue o padrão conhecido de "winrate sobe nos
  primeiros jogos com um campeão", mas não é validada com os seus dados (a validação usa
  partidas de outros jogadores).
- **Rate limit**: a key de desenvolvimento permite 100 requisições a cada 2 minutos, o que
  dá cerca de 2 a 3 mil partidas por hora.

---

## Roteiro

1. ~~Setup e Data Dragon~~
2. ~~Crawler~~
3. ~~Agregação com suavização bayesiana~~
4. ~~Recomendador CLI~~
5. ~~Validação: separar partidas de teste, medir a acurácia e ajustar os pesos~~ e curva do bônus do pool
6. ~~Pool pessoal (maestria + histórico)~~
7. ~~Leitura do draft ao vivo pelo cliente (LCU, somente leitura)~~
8. ~~Interface Streamlit e atualização por patch~~
9. ~~Melhor pick para cada lane do time, ao vivo~~
10. ~~Descobrir os amigos com quem você mais joga~~
11. ~~Pool de cada amigo, usado ao vivo na lane dele~~

---

*lol-draft-assistant isn't endorsed by Riot Games and doesn't reflect the views or opinions of
Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot
Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.*
