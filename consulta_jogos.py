"""
consulta_jogos.py
Módulo de consulta dos dados extraídos do Brasileirão Série A 2026.
"""

import json
import re
import unicodedata
from datetime import date, datetime
from difflib import get_close_matches
from pathlib import Path

JOGOS_FILE = Path("data/jogos.json")
ANO = 2026

# Nome de exibição para cada time (o JSON usa o nome curto do PDF)
NOMES_EXIBICAO: dict[str, str] = {
    "Atlético":          "Atlético Mineiro",
    "Athletico":         "Athletico Paranaense",
    "Red Bull Bragantino": "Red Bull Bragantino",
    "Vasco da Gama":     "Vasco da Gama",
}

# Aliases de busca: termos alternativos → nome exato no JSON
ALIASES: dict[str, str] = {
    "atletico mineiro":      "Atlético",
    "atletico mg":           "Atlético",
    "galo":                  "Atlético",
    "athletico paranaense":  "Athletico",
    "athletico pr":          "Athletico",
    "furacao":               "Athletico",
    "vasco":                 "Vasco da Gama",
    "bragantino":            "Red Bull Bragantino",
    "red bull":              "Red Bull Bragantino",
    "inter":                 "Internacional",
    "gremio":                "Grêmio",
}


# ---------------------------------------------------------------------------
# Carregamento
# ---------------------------------------------------------------------------

def _carregar() -> list[dict]:
    if not JOGOS_FILE.exists():
        raise FileNotFoundError(
            f"{JOGOS_FILE} não encontrado. Execute extrair_dados_pdf.py primeiro."
        )
    with open(JOGOS_FILE, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------------------
# Normalização de nomes
# ---------------------------------------------------------------------------

def _normalizar(texto: str) -> str:
    """Remove acentos, converte para minúsculas e substitui hífens por espaço."""
    sem_acento = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    return sem_acento.lower().replace("-", " ").strip()


def _corresponde(busca: str, time: str) -> bool:
    """
    Verifica se 'busca' corresponde ao 'time' de forma flexível:
      - Igualdade após normalização
      - 'busca' contida no nome do time (ex: "atletico" → "atletico")
      - Nome do time contido em 'busca' (ex: "atletico mg" → "atletico")
    """
    b = _normalizar(busca)
    t = _normalizar(time)
    return b == t or b in t or t in b


def _nome_exibicao(nome_json: str) -> str:
    """Retorna o nome de exibição do time (mais completo que o nome curto do PDF)."""
    return NOMES_EXIBICAO.get(nome_json, nome_json)


def _resolver_time(busca: str, todos_times: list[str]) -> str | None:
    """
    Retorna o nome exato do time (como está no JSON) que corresponde à busca.
    Verifica primeiro os aliases, depois correspondência flexível por normalização.
    Retorna None se não encontrar.
    """
    # 1. Alias explícito
    chave = _normalizar(busca)
    for alias, nome in ALIASES.items():
        if chave == _normalizar(alias):
            return nome

    # 2. Correspondência flexível por normalização
    for time in todos_times:
        if _corresponde(busca, time):
            return time

    return None


# ---------------------------------------------------------------------------
# Parsing de datas
# ---------------------------------------------------------------------------

def _extrair_data_referencia(data_str: str | None) -> date | None:
    """
    Converte a string de data em um objeto date para comparação.
    Para datas alternativas ("10/10 (sáb), 11/10 (dom) ou 12/10 (seg)"),
    usa a primeira data mencionada.
    Retorna None se não for possível converter.
    """
    if not data_str:
        return None
    m = re.search(r"(\d{2})/(\d{2})", data_str)
    if not m:
        return None
    dia, mes = int(m.group(1)), int(m.group(2))
    try:
        return date(ANO, mes, dia)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------

def _times_json() -> list[str]:
    """Nomes dos times como estão no JSON (curtos, vindos do PDF)."""
    jogos = _carregar()
    times = set()
    for j in jogos:
        if j.get("mandante"):
            times.add(j["mandante"])
        if j.get("visitante"):
            times.add(j["visitante"])
    return sorted(times)


def listar_times() -> list[str]:
    """Retorna a lista dos 20 times da Série A com nomes completos, em ordem alfabética."""
    return sorted(_nome_exibicao(t) for t in _times_json())


def proximos_jogos(time: str, limite: int = 5) -> list[dict]:
    """
    Retorna os próximos 'limite' jogos do time informado que ainda não foram realizados.

    Parâmetros
    ----------
    time   : nome do time (aceita variações de acentuação e hífen)
    limite : quantidade máxima de jogos retornados (padrão: 5)

    Retorna
    -------
    Lista de dicionários com: rodada, data, hora, mandante, uf_mandante,
    visitante, uf_visitante, estadio, cidade, transmissao.
    Levanta ValueError se o time não for encontrado (com sugestões).
    """
    jogos = _carregar()
    todos_times = _times_json()

    nome_exato = _resolver_time(time, todos_times)
    if nome_exato is None:
        sugestoes = get_close_matches(_normalizar(time),
                                      [_normalizar(t) for t in todos_times],
                                      n=3, cutoff=0.5)
        # Converte sugestões de volta para nomes reais
        sugestoes_reais = [_nome_exibicao(t) for t in todos_times if _normalizar(t) in sugestoes]
        msg = f"Time '{time}' não encontrado."
        if sugestoes_reais:
            msg += f" Você quis dizer: {', '.join(sugestoes_reais)}?"
        raise ValueError(msg)

    hoje = date.today()

    candidatos = []
    for j in jogos:
        # Apenas jogos ainda não realizados
        if j.get("placar_mandante") is not None or j.get("placar_visitante") is not None:
            continue

        # Verifica se o time participa
        eh_mandante = j.get("mandante") == nome_exato
        eh_visitante = j.get("visitante") == nome_exato
        if not eh_mandante and not eh_visitante:
            continue

        # Converte data para comparação
        data_ref = _extrair_data_referencia(j.get("data"))

        # Jogos sem data ficam no final
        if data_ref is None or data_ref >= hoje:
            candidatos.append((data_ref, j))

    # Ordena: jogos com data primeiro (por data), sem data por último
    candidatos.sort(key=lambda x: (x[0] is None, x[0] or date.max))

    resultado = []
    for _, j in candidatos[:limite]:
        resultado.append({
            "rodada":      j["rodada"],
            "data":        j["data"],
            "hora":        j["hora"],
            "mandante":    _nome_exibicao(j["mandante"]),
            "uf_mandante": j["uf_mandante"],
            "visitante":   _nome_exibicao(j["visitante"]),
            "uf_visitante":j["uf_visitante"],
            "estadio":     j["estadio"],
            "cidade":      j["cidade"],
            "transmissao": j["transmissao"],
        })
    return resultado


# ---------------------------------------------------------------------------
# Execução direta — demonstração
# ---------------------------------------------------------------------------

def _formatar_jogo(j: dict) -> str:
    data_hora = f"{j['data'] or 'A definir'}"
    if j["hora"]:
        data_hora += f" às {j['hora']}"
    mandante = f"{j['mandante']} ({j['uf_mandante']})" if j["uf_mandante"] else j["mandante"]
    visitante = f"{j['visitante']} ({j['uf_visitante']})" if j["uf_visitante"] else j["visitante"]
    local = j["cidade"] or j["estadio"] or "—"
    canais = ", ".join(j["transmissao"]) if j["transmissao"] else "—"
    return (
        f"  Rod {j['rodada']:2d} | {data_hora:<38} | "
        f"{mandante:<25} x {visitante:<25} | "
        f"{local:<20} | {canais}"
    )


if __name__ == "__main__":
    print("=" * 60)
    print("BRASILEIRÃO SÉRIE A 2026 — Times participantes")
    print("=" * 60)
    times = listar_times()
    for i, t in enumerate(times, 1):
        print(f"  {i:2d}. {t}")

    for time_busca in ["Flamengo", "Palmeiras"]:
        print()
        print("=" * 60)
        print(f"Próximos 5 jogos — {time_busca}")
        print("=" * 60)
        try:
            jogos = proximos_jogos(time_busca, limite=5)
            if not jogos:
                print("  Nenhum jogo futuro encontrado.")
            for j in jogos:
                print(_formatar_jogo(j))
        except ValueError as e:
            print(f"  ERRO: {e}")
