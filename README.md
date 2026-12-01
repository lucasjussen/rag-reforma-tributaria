# Pergunte à Reforma Tributária (RAG na Cloudflare)

Assistente que responde dúvidas sobre a **Lei Complementar 214/2025**, a lei que regulamenta a Reforma Tributária (IBS, CBS e Imposto Seletivo). Ele responde **somente com base no texto da lei**, cita o artigo e diz "Não encontrei isso na LC 214/2025" quando a lei não cobre a pergunta.

Tudo roda na Cloudflare, no plano gratuito: Workers, Workers AI e Vectorize.

## Arquitetura

```
Ingestão (uma vez)
  planalto.gov.br ──> ingerir.py ──> quebra por artigo ──> Worker /api/ingerir
                                                             │  Workers AI (bge-m3) gera os embeddings
                                                             └─> Vectorize (1 vetor por trecho, com artigo e texto)

Pergunta
  navegador ──> Worker /api/perguntar
                 1. embedding da pergunta (bge-m3)
                 2. Vectorize devolve os 5 trechos mais parecidos
                 3. score abaixo do mínimo? ──> "Não encontrei" (o LLM nem é chamado)
                 4. Llama 3.3 70B responde só com os trechos, citando o artigo
```

## Decisões

| Decisão | Por quê |
| --- | --- |
| Quebrar a lei **por artigo** | O artigo é a unidade que o usuário cita e confere. Artigos longos viram partes de até 2.800 caracteres, cada uma marcada com o número do artigo. |
| Caminho no texto do embedding ("Livro I > Título II > Capítulo III") | Dá contexto ao trecho: um parágrafo solto fica mais fácil de achar quando o vetor sabe de que capítulo ele é. |
| Texto riscado e notas "(Redação dada pela…)" removidos | O texto compilado do Planalto mantém a redação revogada riscada; sem isso, o RAG responderia com lei que não vale mais. |
| **Score mínimo** antes de chamar o LLM | Pergunta fora do escopo não gasta o LLM e não abre espaço para resposta inventada. |
| bge-m3 para embeddings | Multilíngue, funciona bem em português; 1024 dimensões. |
| Ingestão protegida por token | Só quem tem o segredo grava na base; perguntar é público. |
| `upsert` com id do artigo (`art-12`, `art-12-p2`) | Rodar a ingestão de novo atualiza em vez de duplicar. |
| Montado sem o AI Search pronto da Cloudflare | Cada etapa (quebra, embedding, busca, corte por score, prompt) fica visível e ajustável. |

## Eval

O `scripts/avaliar.py` mede a busca e a resposta **separadamente**:
- **Busca:** 20 perguntas geradas a partir de trechos sorteados da lei (o gabarito é o artigo de origem). Mede se o artigo certo vem em 1º lugar e entre os 5 primeiros.
- **Resposta:** se a resposta cita o artigo certo.
- **Fora do escopo:** 5 perguntas que a lei não responde (IPTU, imposto de renda, receita de bolo...). O certo é recusar.

As perguntas ficam salvas em `perguntas_eval.json`, então toda mudança é comparada contra o mesmo gabarito.

Resultados: *(preencher depois da primeira rodada)*

## Limites

- Responde sobre o **texto da lei**, não sobre a regulamentação que ainda está saindo nem sobre jurisprudência.
- Os anexos (listas de produtos por NCM) ficaram de fora nesta versão.
- Não é orientação tributária.

## Como rodar

Veja o [PASSO-A-PASSO.md](PASSO-A-PASSO.md).

## Stack

Cloudflare Workers · Workers AI (`@cf/baai/bge-m3`, `@cf/meta/llama-3.3-70b-instruct-fp8-fast`) · Vectorize · Python (ingestão e eval) · Claude API (geração das perguntas do eval)
