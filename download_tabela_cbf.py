"""
download_tabela_cbf.py
Baixa automaticamente a Tabela Detalhada do Brasileirão Série A 2026 do site da CBF.
Compara a data de publicação com o último download registrado em ultimo_download.json
e faz o download apenas se houver uma versão mais recente.
"""

import json
import re
import sys
from datetime import datetime
from pathlib import Path

import requests
from selenium import webdriver
from selenium.common.exceptions import NoSuchElementException, TimeoutException  # noqa: F401 (NoSuchElementException usado internamente)
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

# ---------------------------------------------------------------------------
# Configurações
# ---------------------------------------------------------------------------
URL = "https://www.cbf.com.br/futebol-brasileiro/tabelas/campeonato-brasileiro/serie-a/2026"
PDF_DIR = Path("data/pdfs")
ULTIMO_DOWNLOAD_FILE = Path("ultimo_download.json")
TIMEOUT = 30  # segundos para aguardar elementos na página


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def log(nivel: str, mensagem: str) -> None:
    """Imprime uma mensagem de log formatada."""
    print(f"[{nivel}] {mensagem}")


def carregar_ultimo_download() -> dict:
    """Lê ultimo_download.json; retorna dict vazio se não existir."""
    if ULTIMO_DOWNLOAD_FILE.exists():
        try:
            with open(ULTIMO_DOWNLOAD_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError) as e:
            log("AVISO", f"Não foi possível ler {ULTIMO_DOWNLOAD_FILE}: {e}")
    return {}


def salvar_ultimo_download(data_str: str, nome_arquivo: str, url: str) -> None:
    """Persiste as informações do download mais recente."""
    dados = {
        "ultima_data": data_str,
        "ultimo_arquivo": nome_arquivo,
        "url": url,
    }
    with open(ULTIMO_DOWNLOAD_FILE, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=2)
    log("OK", f"Registro atualizado em {ULTIMO_DOWNLOAD_FILE}")


def criar_driver() -> webdriver.Chrome:
    """Cria e retorna um ChromeDriver headless."""
    opcoes = Options()
    opcoes.add_argument("--headless=new")
    opcoes.add_argument("--no-sandbox")
    opcoes.add_argument("--disable-dev-shm-usage")
    opcoes.add_argument("--disable-gpu")
    opcoes.add_argument("--window-size=1920,1080")
    opcoes.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    )
    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=opcoes)
    driver.implicitly_wait(5)
    return driver


def encontrar_tabela_detalhada(driver: webdriver.Chrome) -> tuple[str, str] | tuple[None, None]:
    """
    Localiza o link direto (Azure Blob) da 'Tabela Detalhada' na seção Complemento
    e retorna (url_pdf, data_str).

    Estratégias em ordem de prioridade:
      1. Linha de tabela cujo título contém "Tabela Detalhada" → extrai href do <a> da mesma linha
      2. Qualquer <a> cujo href aponta para blob.core.windows.net
      3. Fallback: qualquer <a> cujo href termina em .pdf (último recurso)
    """
    wait = WebDriverWait(driver, TIMEOUT)
    padrao_data = re.compile(r"\b(\d{2}/\d{2}/\d{4})\b")

    # Rola até o fim da página para garantir carregamento de seções lazy
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")

    # --- Estratégia 1: linha de tabela com título "Tabela Detalhada" ---
    # Estrutura esperada: <tr><td>DD/MM/YYYY</td><td>Tabela Detalhada</td><td><a href="...blob..."></td></tr>
    xpath_linha = (
        "//tr[./td[contains("
        "translate(normalize-space(.), "
        "'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
        "'abcdefghijklmnopqrstuvwxyz'), "
        "'tabela detalhada')]]"
    )
    candidatos: list[tuple[datetime, str, str]] = []

    try:
        log("INFO", "Buscando linhas da tabela com título 'Tabela Detalhada'...")
        wait.until(EC.presence_of_element_located((By.XPATH, xpath_linha)))
        linhas = driver.find_elements(By.XPATH, xpath_linha)
        log("INFO", f"Encontrada(s) {len(linhas)} linha(s) com 'Tabela Detalhada'.")

        for linha in linhas:
            # Extrai o href do primeiro <a> da linha
            try:
                link_el = linha.find_element(By.XPATH, ".//a[@href]")
                href = link_el.get_attribute("href") or ""
            except NoSuchElementException:
                continue

            if not href:
                continue

            # Extrai a data do texto da linha
            texto_linha = linha.text
            match = padrao_data.search(texto_linha)
            data_str = match.group(1) if match else ""

            if data_str:
                try:
                    data_dt = datetime.strptime(data_str, "%d/%m/%Y")
                    candidatos.append((data_dt, data_str, href))
                except ValueError:
                    candidatos.append((datetime.min, "", href))
            else:
                candidatos.append((datetime.min, "", href))

    except TimeoutException:
        log("AVISO", "Estratégia 1 não encontrou linhas. Tentando por blob.core.windows.net...")

    # --- Estratégia 2: href contendo blob.core.windows.net ---
    if not candidatos:
        xpath_blob = "//a[contains(@href, 'blob.core.windows.net')]"
        try:
            wait.until(EC.presence_of_element_located((By.XPATH, xpath_blob)))
            links = driver.find_elements(By.XPATH, xpath_blob)
            log("INFO", f"Estratégia 2: encontrado(s) {len(links)} link(s) para blob storage.")
            for link_el in links:
                href = link_el.get_attribute("href") or ""
                if href:
                    candidatos.append((datetime.min, "", href))
        except TimeoutException:
            log("AVISO", "Estratégia 2 não encontrou links. Tentando fallback por .pdf...")

    # --- Estratégia 3: qualquer <a> com .pdf no href ---
    if not candidatos:
        xpath_pdf = "//a[contains(@href, '.pdf')]"
        try:
            wait.until(EC.presence_of_element_located((By.XPATH, xpath_pdf)))
            links = driver.find_elements(By.XPATH, xpath_pdf)
            log("INFO", f"Estratégia 3 (fallback): encontrado(s) {len(links)} link(s) com .pdf.")
            for link_el in links:
                href = link_el.get_attribute("href") or ""
                if href:
                    candidatos.append((datetime.min, "", href))
        except TimeoutException:
            log("ERRO", "Nenhum link de PDF encontrado após todas as estratégias.")
            return None, None

    if not candidatos:
        log("ERRO", "Nenhum candidato encontrado.")
        return None, None

    # Ordena pelo mais recente e retorna o primeiro
    candidatos.sort(key=lambda x: x[0], reverse=True)
    _, data_str, url_pdf = candidatos[0]

    if data_str:
        log("INFO", f"PDF selecionado: {url_pdf} | Data: {data_str}")
    else:
        log("AVISO", f"Data não identificada. PDF selecionado: {url_pdf}")

    return url_pdf, data_str or None


def baixar_pdf(url_pdf: str, nome_arquivo: str) -> bool:
    """
    Faz o download direto do PDF (URL Azure Blob Storage) usando requests.
    Valida que o arquivo baixado é de fato um PDF antes de salvá-lo.
    Retorna True em caso de sucesso.
    """
    PDF_DIR.mkdir(parents=True, exist_ok=True)
    destino = PDF_DIR / nome_arquivo

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
    }

    log("INFO", f"Iniciando download direto: {url_pdf}")
    try:
        resposta = requests.get(url_pdf, headers=headers, stream=True, timeout=60)
        resposta.raise_for_status()
    except requests.HTTPError as e:
        log("ERRO", f"Falha no download — HTTP {e.response.status_code}: {e}")
        return False
    except requests.RequestException as e:
        log("ERRO", f"Falha na requisição: {e}")
        return False

    content_type = resposta.headers.get("Content-Type", "")
    if "html" in content_type:
        log("ERRO", f"URL retornou HTML em vez de PDF (Content-Type: {content_type}). URL incorreta.")
        return False

    tamanho_total = int(resposta.headers.get("content-length", 0))
    conteudo = b""

    for chunk in resposta.iter_content(chunk_size=8192):
        if chunk:
            conteudo += chunk

    if tamanho_total and len(conteudo) < tamanho_total:
        log("ERRO", f"Download incompleto: {len(conteudo)}/{tamanho_total} bytes.")
        return False

    # Valida assinatura de PDF (%PDF no início do arquivo)
    if not conteudo.startswith(b"%PDF"):
        log("ERRO", "Arquivo baixado não é um PDF válido (assinatura %PDF ausente).")
        log("ERRO", f"Primeiros bytes: {conteudo[:50]!r}")
        return False

    with open(destino, "wb") as f:
        f.write(conteudo)

    log("OK", f"PDF salvo em: {destino} ({len(conteudo):,} bytes)")
    return True


# ---------------------------------------------------------------------------
# Fluxo principal
# ---------------------------------------------------------------------------

def main() -> None:
    log("INFO", "=== Iniciando verificação da Tabela Detalhada CBF ===")

    # Cria diretório de PDFs se necessário
    PDF_DIR.mkdir(parents=True, exist_ok=True)

    ultimo = carregar_ultimo_download()
    ultima_data_registrada: datetime | None = None
    if ultimo.get("ultima_data"):
        try:
            ultima_data_registrada = datetime.strptime(ultimo["ultima_data"], "%d/%m/%Y")
            log("INFO", f"Último download registrado: {ultimo['ultima_data']} → {ultimo.get('ultimo_arquivo')}")
        except ValueError:
            log("AVISO", "Data registrada em ultimo_download.json está em formato inválido. Ignorando.")

    driver = None
    try:
        log("INFO", "Iniciando ChromeDriver...")
        driver = criar_driver()

        log("INFO", f"Acessando: {URL}")
        driver.get(URL)

        # Aguarda carregamento inicial da SPA
        WebDriverWait(driver, TIMEOUT).until(
            lambda d: d.execute_script("return document.readyState") == "complete"
        )
        log("INFO", "Página carregada. Procurando tabela de downloads...")

        url_pdf, data_str = encontrar_tabela_detalhada(driver)

        if url_pdf is None:
            log("ERRO", "Não foi possível localizar o link do PDF. Encerrando.")
            sys.exit(1)

        # Verifica se é mais recente que o último download
        if data_str:
            data_pagina = datetime.strptime(data_str, "%d/%m/%Y")
            if ultima_data_registrada and data_pagina <= ultima_data_registrada:
                log("OK", f"A tabela já está atualizada (publicada em {data_str}). Nenhum download necessário.")
                return
            log("INFO", f"Nova versão detectada (publicada em {data_str}). Prosseguindo com download...")
        else:
            log("AVISO", "Data de publicação não identificada. Forçando download...")

        # Nome do arquivo
        if data_str:
            dt = datetime.strptime(data_str, "%d/%m/%Y")
            nome_arquivo = f"tabela_detalhada_2026_{dt.day:02d}_{dt.month:02d}.pdf"
        else:
            agora = datetime.now()
            nome_arquivo = f"tabela_detalhada_2026_{agora.day:02d}_{agora.month:02d}.pdf"

        sucesso = baixar_pdf(url_pdf, nome_arquivo)

        if sucesso:
            salvar_ultimo_download(
                data_str or datetime.now().strftime("%d/%m/%Y"),
                nome_arquivo,
                url_pdf,
            )
            log("OK", "Processo concluído com sucesso.")
        else:
            log("ERRO", "Download falhou. Registro não atualizado.")
            sys.exit(1)

    except TimeoutException:
        log("ERRO", f"Timeout após {TIMEOUT}s aguardando elementos da página.")
        sys.exit(1)
    except Exception as e:
        log("ERRO", f"Erro inesperado: {e}")
        raise
    finally:
        if driver:
            driver.quit()
            log("INFO", "ChromeDriver encerrado.")


if __name__ == "__main__":
    main()
