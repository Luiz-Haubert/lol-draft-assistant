# lol-draft-assistant

Assistente de draft de League of Legends para uso pessoal. Coleta partidas ranqueadas
(Esmeralda+, BR1) pela Riot API, calcula winrates, counters e sinergias, e recomenda
o melhor campeão para a sua role a partir do draft atual.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:RIOT_API_KEY = "RGAPI-..."   # nunca coloque a key no código
```

## Uso

| Comando | O que faz |
|---|---|
| `python ddragon.py` | Baixa o patch atual e o mapa championId → nome |
| `python test_key.py` | Testa a key da Riot |
| `python crawler.py --target 100000` | Coleta partidas (retomável: pode parar com Ctrl+C) |
| `python check_db.py` | Resumo do banco de partidas |
| `python aggregate.py` | Calcula base, counters e sinergias (`data/stats.db`) |
| `python pool.py --riot-id "Nome#TAG"` | Monta seu pool pessoal (maestria + histórico) |
| `python recommender.py` | Recomendador no terminal (digite `modo` para alternar com/sem bônus do pool) |
| `python update_patch.py` | Rotina de patch novo: Data Dragon, libera jogadores para o crawler, recalcula estatísticas |
| `streamlit run app.py` | Interface web local (http://localhost:8501), com comparação com/sem bônus |
| `python live_draft.py` | Recomendações ao vivo lendo a seleção de campeões do cliente (somente leitura; `--role mid` em personalizado) |

## Roteiro

1. ~~Setup e Data Dragon~~
2. ~~Crawler~~
3. ~~Agregação com suavização bayesiana~~
4. ~~Recomendador CLI~~
5. Validação e ajuste de pesos
6. ~~Pool pessoal (maestria + histórico)~~
7. ~~Leitura do draft ao vivo pelo cliente (LCU, somente leitura)~~
8. ~~Interface Streamlit e atualização por patch~~
