"""
extrair_dados_pdf.py
Lê o PDF mais recente em data/pdfs/ e extrai os dados de todos os jogos do Brasileirão.
Salva o resultado em data/jogos.json.
"""

import json
import os
import re
import sys
from pathlib import Path

import pdfplumber

# ---------------------------------------------------------------------------
# Configurações
# ---------------------------------------------------------------------------
PDF_DIR = Path("data/pdfs")
OUTPUT_FILE = Path("data/jogos.json")

CANAIS = ["Globo", "Record", "SporTV", "Amazon", "Cazé TV", "GE TV", "Premiere"]

DIA_MAP = {
    "seg": "seg", "ter": "ter", "qua": "qua", "qui": "qui",
    "sex": "sex", "sáb": "sab", "sab": "sab", "dom": "dom",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(nivel: str, mensagem: str) -> None:
    print(f"[{nivel}] {mensagem}")


def celula(val) -> str:
    """Normaliza uma célula do pdfplumber para string limpa."""
    return (val or "").strip()


def eh_linha_dados(row: list) -> bool:
    """Retorna True se a linha contém um REF numérico válido (dado real)."""
    return bool(celula(row[0]).isdigit())


def parse_rodada(val: str) -> int | None:
    """
    Extrai o número inteiro da rodada de valores como '1ª\\n1ª\\n1\\n1' ou '24ª'.
    Pega apenas a primeira linha e descarta caracteres não-numéricos.
    """
    if not val:
        return None
    primeira = val.split("\n")[0].strip()
    digitos = re.sub(r"\D", "", primeira)
    return int(digitos) if digitos else None


def parse_data_dia(val: str) -> tuple[str | None, str | None]:
    """
    Interpreta a célula DATA-DIA. Retorna (data_str, dia_semana).

    Casos suportados:
      - vazio / None          → (None, None)  [sinal de forward-fill]
      - "A definir"           → (None, None)
      - "28/01 qua"           → ("28/01", "qua")
      - "02/12 (qua)"         → ("02/12", "qua")
      - "22/08 (sáb),\\n23/08 (dom)\\nou 24/08\\n(seg)"
                              → ("22/08 (sáb), 23/08 (dom) ou 24/08 (seg)", None)
    """
    if not val:
        return None, None

    linhas = [l.strip() for l in val.split("\n") if l.strip()]
    if not linhas:
        return None, None

    # Remove linhas duplicadas consecutivas (célula mesclada repetida pelo pdfplumber)
    linhas_unicas = [linhas[0]]
    for l in linhas[1:]:
        if l != linhas_unicas[-1]:
            linhas_unicas.append(l)

    # Detecta bloco inteiro repetido (ex: 4 linhas de data alt. + as mesmas 4 linhas)
    n = len(linhas_unicas)
    if n >= 2 and n % 2 == 0:
        if linhas_unicas[: n // 2] == linhas_unicas[n // 2 :]:
            linhas_unicas = linhas_unicas[: n // 2]

    normalizado = " ".join(linhas_unicas)

    if "a definir" in normalizado.lower():
        return None, None

    # Datas alternativas: contêm " ou "
    if " ou " in normalizado.lower():
        data_alt = re.sub(r"\s+", " ", normalizado).strip().rstrip(",")
        return data_alt, None

    # Data simples com dia: "28/01 qua", "28/01 (qua)", "02/12 (qui)"
    m = re.match(r"(\d{2}/\d{2})\s*\(?(\w+)\)?", normalizado)
    if m:
        data_part = m.group(1)
        dia_raw = m.group(2).lower()
        dia = DIA_MAP.get(dia_raw, dia_raw)
        return data_part, dia

    # Só data sem dia
    m = re.match(r"(\d{2}/\d{2})", normalizado)
    if m:
        return m.group(1), None

    return normalizado, None


def parse_jogo(val: str) -> tuple:
    """
    Parseia a célula JOGO no formato 'Mandante UF placar x placar Visitante UF'.
    Retorna (mandante, uf_m, placar_m, placar_v, visitante, uf_v).
    Todos None se a célula estiver vazia ou não puder ser parseada.
    """
    # Colapsa espaços/quebras de linha dentro da célula
    texto = " ".join(val.split()) if val else ""
    if not texto:
        return None, None, None, None, None, None

    # Com placar: "Atlético MG 2 x 2 Palmeiras SP"
    m = re.match(
        r"^(.+?)\s+([A-Z]{2})\s+(\d+)\s*[xX]\s*(\d+)\s+(.+?)\s+([A-Z]{2})\s*$",
        texto,
    )
    if m:
        return (
            m.group(1).strip(), m.group(2),
            int(m.group(3)), int(m.group(4)),
            m.group(5).strip(), m.group(6),
        )

    # Sem placar: "Flamengo RJ x Palmeiras SP"
    m = re.match(
        r"^(.+?)\s+([A-Z]{2})\s+[xX]\s+(.+?)\s+([A-Z]{2})\s*$",
        texto,
    )
    if m:
        return (
            m.group(1).strip(), m.group(2),
            None, None,
            m.group(3).strip(), m.group(4),
        )

    return None, None, None, None, None, None


def parse_transmissao(row: list) -> list[str]:
    """Extrai lista de canais de transmissão das colunas 9 a 15."""
    canais = []
    for i, nome in enumerate(CANAIS):
        idx = 8 + i
        val = celula(row[idx]) if idx < len(row) else ""
        if val:
            canais.append(nome)
    return canais


# ---------------------------------------------------------------------------
# Extração principal
# ---------------------------------------------------------------------------

def extrair_jogos(pdf_path: Path) -> list[dict]:
    jogos: list[dict] = []
    rodada_atual: int | None = None
    data_atual: str | None = None
    dia_atual: str | None = None

    with pdfplumber.open(pdf_path) as pdf:
        log("INFO", f"Total de páginas: {len(pdf.pages)}")

        for num_pg, page in enumerate(pdf.pages, start=1):
            tabela = page.extract_table()
            if not tabela:
                log("AVISO", f"Página {num_pg}: nenhuma tabela encontrada. Pulando.")
                continue

            n_dados = 0
            for row in tabela:
                if len(row) < 9:
                    continue
                if not eh_linha_dados(row):
                    continue

                n_dados += 1

                # -- ROD: forward-fill -------------------------------------------
                rod_val = parse_rodada(celula(row[1]))
                if rod_val is not None:
                    rodada_atual = rod_val

                # -- DATA-DIA: atualiza sempre que a célula não for vazia ---------
                raw_data = celula(row[2])
                if raw_data:
                    data_nova, dia_nova = parse_data_dia(raw_data)
                    data_atual = data_nova
                    dia_atual = dia_nova
                # Se raw_data vazio: mantém data_atual e dia_atual do contexto

                # -- HORA --------------------------------------------------------
                hora_raw = celula(row[3])
                hora = None if hora_raw.lower() in ("a def.", "a definir", "") else hora_raw

                # -- JOGO --------------------------------------------------------
                jogo_raw = celula(row[4])
                mandante, uf_m, placar_m, placar_v, visitante, uf_v = parse_jogo(jogo_raw)

                if jogo_raw and mandante is None:
                    log("AVISO", f"  REF {celula(row[0])}: não foi possível parsear JOGO: {repr(jogo_raw)}")

                jogos.append({
                    "ref": celula(row[0]),
                    "rodada": rodada_atual,
                    "data": data_atual,
                    "dia_semana": dia_atual,
                    "hora": hora,
                    "mandante": mandante,
                    "uf_mandante": uf_m,
                    "visitante": visitante,
                    "uf_visitante": uf_v,
                    "placar_mandante": placar_m,
                    "placar_visitante": placar_v,
                    "estadio": celula(row[5]) or None,
                    "cidade": celula(row[6]) or None,
                    "uf": celula(row[7]) or None,
                    "transmissao": parse_transmissao(row),
                })

            log("INFO", f"  Página {num_pg}: {n_dados} jogos lidos.")

    return jogos


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    log("INFO", "=== Extração de dados do PDF do Brasileirão ===")

    # Encontra o PDF mais recente
    pdfs = list(PDF_DIR.glob("*.pdf"))
    if not pdfs:
        log("ERRO", f"Nenhum PDF encontrado em {PDF_DIR}. Execute download_tabela_cbf.py primeiro.")
        sys.exit(1)

    pdf_path = max(pdfs, key=os.path.getmtime)
    log("INFO", f"PDF selecionado: {pdf_path.name}")

    log("INFO", "Extraindo dados...")
    jogos = extrair_jogos(pdf_path)

    if not jogos:
        log("ERRO", "Nenhum jogo extraído. Verifique o PDF.")
        sys.exit(1)

    # Salva JSON
    Path("data").mkdir(exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(jogos, f, ensure_ascii=False, indent=2)

    # Resumo
    realizados = sum(
        1 for j in jogos
        if j["placar_mandante"] is not None and j["placar_visitante"] is not None
    )
    a_realizar = len(jogos) - realizados

    log("OK", f"{len(jogos)} jogos extraídos em {OUTPUT_FILE}")
    log("INFO", f"Jogos realizados : {realizados}")
    log("INFO", f"Jogos a realizar : {a_realizar}")


if __name__ == "__main__":
    main()
