"""Baixa do Data Dragon a versão atual do jogo e o mapa championId -> nome.

O Data Dragon é público: não precisa de key nem conta pro rate limit.
Rode:  python ddragon.py
"""
import json

import requests

from config import CHAMPIONS_FILE, PATCH_FILE

VERSIONS_URL = "https://ddragon.leagueoflegends.com/api/versions.json"
CHAMPION_URL = "https://ddragon.leagueoflegends.com/cdn/{version}/data/pt_BR/champion.json"


def get_latest_version() -> str:
    """A lista vem ordenada da mais nova para a mais antiga, ex.: ["15.24.1", "15.23.1", ...]."""
    resp = requests.get(VERSIONS_URL, timeout=10)
    resp.raise_for_status()  # se der erro HTTP (404, 500...), levanta exceção em vez de seguir quieto
    return resp.json()[0]


def to_patch(version: str) -> str:
    """'15.24.1' -> '15.24'. É esse formato que vamos usar pra comparar com o gameVersion das partidas."""
    major, minor = version.split(".")[:2]
    return f"{major}.{minor}"


def download_champions(version: str) -> dict[int, str]:
    resp = requests.get(CHAMPION_URL.format(version=version), timeout=10)
    resp.raise_for_status()
    data = resp.json()["data"]
    # Cada campeão no JSON tem:
    #   "id":   nome interno, ex. "MonkeyKing"
    #   "key":  o championId numérico como STRING, ex. "62"  <- é isso que a API de partidas devolve
    #   "name": nome de exibição, ex. "Wukong"
    return {int(champ["key"]): champ["name"] for champ in data.values()}


def main():
    version = get_latest_version()
    patch = to_patch(version)
    champions = download_champions(version)

    # JSON só aceita chaves string, então o int vira "62" no arquivo.
    # Quem ler depois converte de volta (veja load_champions abaixo).
    CHAMPIONS_FILE.write_text(json.dumps(champions, ensure_ascii=False, indent=2), encoding="utf-8")
    PATCH_FILE.write_text(json.dumps({"version": version, "patch": patch}, indent=2), encoding="utf-8")

    print(f"Versão do Data Dragon: {version}  (patch {patch})")
    print(f"{len(champions)} campeões salvos em {CHAMPIONS_FILE}")
    print("Exemplos:", {cid: champions[cid] for cid in list(champions)[:5]})


def load_champions() -> dict[int, str]:
    """Função auxiliar para as próximas etapas: lê o arquivo salvo com chaves int."""
    raw = json.loads(CHAMPIONS_FILE.read_text(encoding="utf-8"))
    return {int(k): v for k, v in raw.items()}


def load_patch() -> str:
    return json.loads(PATCH_FILE.read_text(encoding="utf-8"))["patch"]


if __name__ == "__main__":
    main()
