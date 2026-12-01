"""Eval do RAG: mede a BUSCA e a RESPOSTA separadamente.

1ª vez: gera 20 perguntas a partir de trechos sorteados da lei (com a API do Claude) e salva em perguntas_eval.json.
Das próximas vezes reusa o mesmo arquivo, então dá para comparar antes e depois de cada mudança.

Uso (na pasta rag-reforma, com o venv ativo):
    py scripts/avaliar.py
Precisa no .env: WORKER_URL e, só na primeira vez, ANTHROPIC_API_KEY.
"""
import json
import os
import random
import re
import sys
import time
from pathlib import Path

import requests
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")
URL = os.environ.get("WORKER_URL", "").rstrip("/")
ARQ_CHUNKS = RAIZ / "chunks.json"
ARQ_PERGUNTAS = RAIZ / "perguntas_eval.json"
N_PERGUNTAS = 20

FORA_DO_ESCOPO = [
    "Qual é a alíquota do IPTU em Curitiba?",
    "Como declaro meu imposto de renda de pessoa física?",
    "Quantas parcelas de seguro-desemprego eu tenho direito?",
    "Qual a receita de bolo de cenoura?",
    "Quem ganhou a Copa do Mundo de 2022?",
]


def gerar_perguntas():
    import anthropic

    chunks = json.loads(ARQ_CHUNKS.read_text(encoding="utf-8"))
    candidatos = [c for c in chunks if len(c["texto"]) > 250]
    random.seed(42)
    sorteados = random.sample(candidatos, N_PERGUNTAS)
    cliente = anthropic.Anthropic()
    perguntas = []
    for c in sorteados:
        r = cliente.messages.create(
            model="claude-haiku-5-5",
            max_tokens=1024,
            system=(
                "Você cria perguntas de teste para um sistema de busca na Lei Complementar 214/2025. "
                "Escreva UMA pergunta curta, como um contador ou empresário perguntaria, que seja respondida pelo trecho. "
                "Não cite o número do artigo e não copie frases do trecho. Devolva só a pergunta, sem aspas."
            ),
            messages=[{"role": "user", "content": c["texto"]}],
        )
        pergunta = "".join(b.text for b in r.content if b.type == "text").strip().strip('"')
        perguntas.append({"pergunta": pergunta, "artigo": c["artigo"], "id": c["id"]})
        print(f"  Art. {c['artigo']}: {pergunta}")
    ARQ_PERGUNTAS.write_text(json.dumps(perguntas, ensure_ascii=False, indent=1), encoding="utf-8")
    return perguntas


def post(rota, pergunta):
    t0 = time.time()
    r = requests.post(f"{URL}{rota}", json={"pergunta": pergunta}, timeout=120)
    r.raise_for_status()
    return r.json(), time.time() - t0


def cita(resposta, artigo):
    numero = re.escape(artigo)
    return re.search(rf"\bArt(?:igo|\.)?\s*{numero}(?!\d)", resposta, re.IGNORECASE) is not None


def main():
    if not URL:
        sys.exit("Falta WORKER_URL no .env")
    if ARQ_PERGUNTAS.exists():
        perguntas = json.loads(ARQ_PERGUNTAS.read_text(encoding="utf-8"))
        print(f"Usando as {len(perguntas)} perguntas de perguntas_eval.json")
    else:
        print("Gerando as perguntas de teste (só na primeira vez)...")
        perguntas = gerar_perguntas()

    top1 = top5 = citou = 0
    scores_certos, tempos = [], []
    print("\n--- Dentro do escopo ---")
    for p in perguntas:
        busca, _ = post("/api/buscar", p["pergunta"])
        artigos = [t["artigo"] for t in busca["trechos"]]
        acertou1 = artigos[:1] == [p["artigo"]]
        acertou5 = p["artigo"] in artigos
        top1 += acertou1
        top5 += acertou5
        if acertou5:
            scores_certos.append(busca["trechos"][artigos.index(p["artigo"])]["score"])

        resp, seg = post("/api/perguntar", p["pergunta"])
        tempos.append(seg)
        ok_cita = cita(resp["resposta"], p["artigo"])
        citou += ok_cita
        marca = lambda ok: "ok" if ok else "XX"
        print(f"busca@5 {marca(acertou5)}  cita {marca(ok_cita)}  | Art. {p['artigo']:>6} | {p['pergunta'][:70]}")
        if not acertou5:
            print(f"          veio: {', '.join(artigos)}")

    recusou = 0
    scores_fora = []
    print("\n--- Fora do escopo (deve responder que não encontrou) ---")
    for q in FORA_DO_ESCOPO:
        busca, _ = post("/api/buscar", q)
        scores_fora.append(busca["trechos"][0]["score"] if busca["trechos"] else 0)
        resp, seg = post("/api/perguntar", q)
        tempos.append(seg)
        ok = "não encontrei" in resp["resposta"].lower()
        recusou += ok
        print(f"{'ok' if ok else 'XX'}  | {q}")
        if not ok:
            print(f"     respondeu: {resp['resposta'][:120]}")

    n, f = len(perguntas), len(FORA_DO_ESCOPO)
    print("\n===== RESULTADO =====")
    print(f"Busca: artigo certo em 1º lugar   {top1}/{n} ({top1 / n:.0%})")
    print(f"Busca: artigo certo entre os 5    {top5}/{n} ({top5 / n:.0%})")
    print(f"Resposta cita o artigo certo      {citou}/{n} ({citou / n:.0%})")
    print(f"Fora do escopo recusado           {recusou}/{f} ({recusou / f:.0%})")
    print(f"Tempo médio por resposta          {sum(tempos) / len(tempos):.1f} s")
    if scores_certos:
        print(f"\nScore dos acertos: menor {min(scores_certos):.3f} | Score fora do escopo: maior {max(scores_fora):.3f}")
        print("(o SCORE_MINIMO do src/index.js deve ficar entre esses dois números)")


class Duplo:
    """Escreve na tela e em resultado_eval.txt ao mesmo tempo."""
    def __init__(self, arquivo):
        self.tela, self.arq = sys.stdout, open(arquivo, "w", encoding="utf-8")
    def write(self, s):
        self.tela.write(s); self.arq.write(s)
    def flush(self):
        self.tela.flush(); self.arq.flush()


if __name__ == "__main__":
    sys.stdout = Duplo(RAIZ / "resultado_eval.txt")
    main()
