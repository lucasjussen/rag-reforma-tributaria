"""Baixa a LC 214/2025 do Planalto, quebra por artigo e envia os trechos para o Worker gravar no Vectorize.

Uso (na pasta rag-reforma, com o venv ativo):
    py scripts/ingerir.py

Precisa do arquivo .env com WORKER_URL e INGEST_TOKEN.
Se o download falhar, salve a página da lei no navegador (Ctrl+S) como lcp214.htm na pasta rag-reforma.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

URL_LEI = "https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp214.htm"
ARQUIVO_LOCAL = RAIZ / "lcp214.htm"
SAIDA_CHUNKS = RAIZ / "chunks.json"
MAX_CHARS = 2800  # o Vectorize aceita até ~10 KB de metadados por vetor
LOTE = 20

RE_ARTIGO = re.compile(r"^Art\s*\.\s*(\d+)(?:\s*-\s*([A-Z]))?\s*(?:º|°|o\b|\.)?")  # aceita "Art. 2º" e "Art . 2º"
RE_CABECALHO = re.compile(r"^(LIVRO|TÍTULO|CAPÍTULO|Seção|Subseção)\s+[IVXLCDM]+\b", re.IGNORECASE)
RE_ANEXO = re.compile(r"^ANEXO\s+[IVXLCDM]+\b")
RE_NOTAS = re.compile(
    r"\((?:Redação dada|Incluíd[oa]|Revogad[oa]|Vide|Produção de efeitos?|Promulgação|Regulamento|Renumerad[oa])[^)]*\)",
    re.IGNORECASE,
)
NIVEIS = ["LIVRO", "TÍTULO", "CAPÍTULO", "SEÇÃO", "SUBSEÇÃO"]


def baixar_html():
    if ARQUIVO_LOCAL.exists():
        print(f"Usando o arquivo local {ARQUIVO_LOCAL.name}")
        return ARQUIVO_LOCAL.read_bytes()
    print("Baixando a LC 214/2025 do Planalto...")
    r = requests.get(URL_LEI, timeout=60, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/130 Safari/537.36"})
    r.raise_for_status()
    return r.content


def decodificar(html):
    """O Planalto serve windows-1252; deixar o BeautifulSoup adivinhar troca 'ã' por 'ă' (windows-1250)."""
    if isinstance(html, str):
        return html
    try:
        return html.decode("utf-8")
    except UnicodeDecodeError:
        return html.decode("cp1252", errors="replace")


def html_para_linhas(html):
    sopa = BeautifulSoup(decodificar(html), "html.parser")
    for tag in sopa(["strike", "s", "del", "script", "style"]):  # texto riscado = redação revogada
        tag.decompose()
    # Cada parágrafo <p> vira uma linha (os links no meio do texto não quebram a frase)
    blocos = [p.get_text(" ") for p in sopa.find_all("p")]
    if len(blocos) < 200:
        blocos = sopa.get_text("\n").split("\n")
    linhas = []
    for linha in blocos:
        linha = RE_NOTAS.sub("", linha)
        linha = re.sub(r"\s+", " ", linha).strip()
        if linha:
            linhas.append(linha)
    return linhas


def nivel_de(linha):
    palavra = linha.split()[0].upper().replace("SECAO", "SEÇÃO")
    return NIVEIS.index(palavra) if palavra in NIVEIS else None


def extrair_artigos(linhas):
    artigos = []  # [{artigo, caminho, linhas}]
    caminho = [None] * len(NIVEIS)
    nome_pendente = None
    atual = None

    for linha in linhas:
        if RE_ANEXO.match(linha) and artigos:
            break  # anexos (listas de produtos) ficam de fora nesta versão

        if RE_CABECALHO.match(linha):
            n = nivel_de(linha)
            if n is not None:
                caminho[n] = linha
                for i in range(n + 1, len(NIVEIS)):
                    caminho[i] = None
                nome_pendente = n
                continue

        m = RE_ARTIGO.match(linha)
        if m:
            numero = m.group(1) + (f"-{m.group(2)}" if m.group(2) else "")
            atual = {"artigo": numero, "caminho": " > ".join(c for c in caminho if c), "linhas": [linha]}
            artigos.append(atual)
            nome_pendente = None
            continue

        if nome_pendente is not None:
            # a linha logo depois de "CAPÍTULO II" é o nome do capítulo
            caminho[nome_pendente] = f"{caminho[nome_pendente]} - {linha}"
            nome_pendente = None
            continue

        if atual is not None:
            atual["linhas"].append(linha)

    return artigos


def quebrar(artigos):
    chunks = []
    vistos = set()
    for a in artigos:
        texto = "\n".join(a["linhas"]).strip()
        corpo = RE_ARTIGO.sub("", texto, count=1).strip(" .-–")
        if not corpo or corpo.upper() in ("(VETADO)", "(VETADO).", "(REVOGADO)", "(REVOGADO)."):
            continue
        base_id = f"art-{a['artigo']}"
        if base_id in vistos:  # número repetido no HTML (ex.: texto antigo e novo); fica o último
            chunks = [c for c in chunks if not c["id"].startswith(base_id + "-p") and c["id"] != base_id]
        vistos.add(base_id)

        partes, atual = [], ""
        for linha in a["linhas"]:
            if len(atual) + len(linha) + 1 > MAX_CHARS and atual:
                partes.append(atual)
                atual = f"(continuação do Art. {a['artigo']})\n"
            atual += linha + "\n"
        partes.append(atual)

        for i, parte in enumerate(partes, start=1):
            chunks.append({
                "id": base_id if len(partes) == 1 else f"{base_id}-p{i}",
                "artigo": a["artigo"],
                "caminho": a["caminho"][:300],
                "texto": parte.strip()[:MAX_CHARS + 200],
            })
    return chunks


def enviar(chunks):
    url = os.environ.get("WORKER_URL", "").rstrip("/")
    token = os.environ.get("INGEST_TOKEN", "")
    if not url or not token:
        sys.exit("Falta WORKER_URL ou INGEST_TOKEN no arquivo .env")
    total = 0
    for i in range(0, len(chunks), LOTE):
        lote = chunks[i:i + LOTE]
        for tentativa in range(3):
            r = requests.post(f"{url}/api/ingerir", json={"chunks": lote},
                              headers={"Authorization": f"Bearer {token}"}, timeout=120)
            if r.ok:
                break
            print(f"  lote {i // LOTE + 1}: erro {r.status_code} {r.text[:200]} (tentativa {tentativa + 1})")
            time.sleep(3)
        else:
            sys.exit("Parei: o Worker recusou o mesmo lote 3 vezes.")
        total += r.json()["gravados"]
        print(f"  {total}/{len(chunks)} trechos gravados")


def remover(ids):
    url = os.environ["WORKER_URL"].rstrip("/")
    token = os.environ["INGEST_TOKEN"]
    r = requests.post(f"{url}/api/remover", json={"ids": ids},
                      headers={"Authorization": f"Bearer {token}"}, timeout=60)
    r.raise_for_status()
    print(f"  {len(ids)} trechos antigos removidos: {', '.join(ids)}")


def main():
    linhas = html_para_linhas(baixar_html())
    artigos = extrair_artigos(linhas)
    chunks = quebrar(artigos)
    if len(artigos) < 100:
        sys.exit(f"Só achei {len(artigos)} artigos: o HTML veio diferente do esperado. Mande este erro para o Claude.")

    # ids que existiam na ingestão anterior e sumiram agora (ex.: artigo que deixou de ser dividido)
    antigos = set()
    if SAIDA_CHUNKS.exists():
        antigos = {c["id"] for c in json.loads(SAIDA_CHUNKS.read_text(encoding="utf-8"))}
    obsoletos = sorted(antigos - {c["id"] for c in chunks})
    SAIDA_CHUNKS.write_text(json.dumps(chunks, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(artigos)} artigos -> {len(chunks)} trechos (salvos em chunks.json)")
    print(f"Primeiro: Art. {chunks[0]['artigo']} | Último: Art. {chunks[-1]['artigo']}")
    print(f"Exemplo de caminho: {chunks[len(chunks) // 2]['caminho']}")

    if "--so-testar" in sys.argv:
        return
    enviar(chunks)
    if obsoletos:
        remover(obsoletos)
    print("Pronto. O Vectorize pode levar alguns minutos para deixar tudo pesquisável.")


if __name__ == "__main__":
    main()
