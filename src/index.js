// RAG da Reforma Tributária (LC 214/2025) rodando inteiro na Cloudflare.
// Workers AI gera os embeddings e a resposta; o Vectorize guarda e busca os trechos da lei.

const MODELO_EMBEDDING = "@cf/baai/bge-m3"; // multilíngue, 1024 dimensões
const MODELO_RESPOSTA = "@cf/meta/llama-3.3-70b-instruct-fp8-fast";
const TOP_K = 5;
const SCORE_MINIMO = 0.59; // abaixo disso a busca é considerada fraca: "não encontrei"
const NAO_ENCONTREI = "Não encontrei isso na LC 214/2025.";

const SYSTEM = `Você é um assistente que responde dúvidas sobre a Lei Complementar 214/2025 (Reforma Tributária: IBS, CBS e Imposto Seletivo).
Regras:
- Responda SOMENTE com base nos trechos da lei fornecidos. Não use conhecimento externo.
- Cite sempre o artigo de onde tirou a informação, no formato "Art. X da LC 214/2025".
- Se os trechos não responderem à pergunta, responda exatamente: "${NAO_ENCONTREI}"
- Responda em português, de forma direta, em no máximo 3 parágrafos curtos.
- Não dê conselho tributário personalizado; explique o que a lei diz.`;

async function embed(env, textos) {
  const r = await env.AI.run(MODELO_EMBEDDING, { text: textos });
  return r.data;
}

async function buscar(env, pergunta) {
  const [vetor] = await embed(env, [pergunta]);
  const r = await env.VECTORIZE.query(vetor, { topK: TOP_K, returnMetadata: "all" });
  return r.matches.map((m) => ({
    id: m.id,
    score: Math.round(m.score * 1000) / 1000,
    artigo: m.metadata?.artigo,
    caminho: m.metadata?.caminho,
    texto: m.metadata?.texto,
  }));
}

async function perguntar(env, pergunta) {
  const trechos = await buscar(env, pergunta);
  const relevantes = trechos.filter((t) => t.score >= SCORE_MINIMO);

  // Busca fraca: nem chama o LLM (economiza e evita resposta inventada)
  if (relevantes.length === 0) {
    return { resposta: NAO_ENCONTREI, fontes: [], motivo: "busca_fraca", melhor_score: trechos[0]?.score ?? null };
  }

  const contexto = relevantes
    .map((t) => `<trecho artigo="${t.artigo}">\n${t.texto}\n</trecho>`)
    .join("\n\n");

  const r = await env.AI.run(MODELO_RESPOSTA, {
    messages: [
      { role: "system", content: SYSTEM },
      { role: "user", content: `Trechos da lei:\n\n${contexto}\n\nPergunta: ${pergunta}` },
    ],
    max_tokens: 700,
    temperature: 0.1,
  });
  const resposta = (r.response ?? r.choices?.[0]?.message?.content ?? "").trim();

  return {
    resposta: resposta || NAO_ENCONTREI,
    fontes: relevantes.map(({ artigo, score, caminho }) => ({ artigo, score, caminho })),
  };
}

async function ingerir(env, chunks) {
  // chunks: [{ id, artigo, caminho, texto }]
  const entradas = chunks.map((c) => `LC 214/2025, Art. ${c.artigo}${c.caminho ? ` (${c.caminho})` : ""}: ${c.texto}`);
  const vetores = await embed(env, entradas);
  const registros = chunks.map((c, i) => ({
    id: c.id,
    values: vetores[i],
    metadata: { artigo: c.artigo, caminho: c.caminho || "", texto: c.texto },
  }));
  await env.VECTORIZE.upsert(registros); // upsert: rodar de novo atualiza, não duplica
  return { gravados: registros.length };
}

const json = (dados, status = 200) =>
  new Response(JSON.stringify(dados), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", "access-control-allow-origin": "*" },
  });

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    try {
      if (request.method === "GET" && url.pathname === "/") {
        return new Response(PAGINA, { headers: { "content-type": "text/html; charset=utf-8" } });
      }

      if (request.method === "OPTIONS") {
        return new Response(null, {
          headers: {
            "access-control-allow-origin": "*",
            "access-control-allow-methods": "POST, OPTIONS",
            "access-control-allow-headers": "content-type",
          },
        });
      }

      if (request.method === "POST" && (url.pathname === "/api/perguntar" || url.pathname === "/api/buscar")) {
        const { pergunta } = await request.json();
        if (!pergunta || typeof pergunta !== "string" || pergunta.length > 500) {
          return json({ erro: "Envie { pergunta } com até 500 caracteres." }, 400);
        }
        if (url.pathname === "/api/buscar") return json({ trechos: await buscar(env, pergunta) });
        return json(await perguntar(env, pergunta));
      }

      if (request.method === "POST" && url.pathname === "/api/ingerir") {
        // Só quem tem o token grava na base
        if (!env.INGEST_TOKEN || request.headers.get("authorization") !== `Bearer ${env.INGEST_TOKEN}`) {
          return json({ erro: "não autorizado" }, 401);
        }
        const { chunks } = await request.json();
        if (!Array.isArray(chunks) || chunks.length === 0 || chunks.length > 50) {
          return json({ erro: "Envie de 1 a 50 chunks por vez." }, 400);
        }
        return json(await ingerir(env, chunks));
      }

      if (request.method === "POST" && url.pathname === "/api/remover") {
        if (!env.INGEST_TOKEN || request.headers.get("authorization") !== `Bearer ${env.INGEST_TOKEN}`) {
          return json({ erro: "não autorizado" }, 401);
        }
        const { ids } = await request.json();
        if (!Array.isArray(ids) || ids.length === 0 || ids.length > 100) {
          return json({ erro: "Envie de 1 a 100 ids." }, 400);
        }
        await env.VECTORIZE.deleteByIds(ids);
        return json({ removidos: ids.length });
      }

      return json({ erro: "rota não encontrada" }, 404);
    } catch (e) {
      return json({ erro: String(e?.message || e) }, 500);
    }
  },
};

const PAGINA = `<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pergunte à Reforma Tributária · LC 214/2025</title>
<style>
  :root { --bg:#f6f4ef; --ink:#1d1d1b; --mute:#6b6860; --line:#dcd8cf; --accent:#0b6e4f; }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--bg); color:var(--ink); font:16px/1.55 system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { max-width: 760px; margin: 0 auto; padding: 48px 20px 64px; }
  h1 { font: 600 30px/1.15 Georgia, "Times New Roman", serif; margin: 0 0 8px; }
  .sub { color: var(--mute); margin: 0 0 28px; }
  form { display:flex; gap:8px; }
  input { flex:1; padding:14px 16px; border:1px solid var(--line); border-radius:10px; font:inherit; background:#fff; }
  input:focus { outline: 2px solid var(--accent); outline-offset: 1px; }
  button { padding:0 20px; border:0; border-radius:10px; background:var(--accent); color:#fff; font:600 15px system-ui, sans-serif; cursor:pointer; }
  button:disabled { opacity:.5; cursor:wait; }
  .ex { margin: 12px 0 32px; display:flex; flex-wrap:wrap; gap:8px; }
  .ex a { font-size:14px; color:var(--accent); background:#fff; border:1px solid var(--line); border-radius:999px; padding:6px 12px; text-decoration:none; cursor:pointer; }
  .resp { background:#fff; border:1px solid var(--line); border-radius:12px; padding:20px 22px; white-space:pre-wrap; }
  .fontes { margin-top:12px; font-size:14px; color:var(--mute); }
  .fontes b { color:var(--ink); font-weight:600; }
  footer { margin-top:40px; font-size:13px; color:var(--mute); }
</style>
</head>
<body>
<main>
  <h1>Pergunte à Reforma Tributária</h1>
  <p class="sub">Respostas tiradas só do texto da Lei Complementar 214/2025 (IBS, CBS e Imposto Seletivo), sempre com o artigo citado. Se a lei não responde, ele diz que não encontrou.</p>
  <form id="f">
    <input id="q" placeholder="Ex.: Quem é contribuinte do IBS e da CBS?" maxlength="500" autocomplete="off" required>
    <button id="b">Perguntar</button>
  </form>
  <div class="ex">
    <a>Quem é contribuinte do IBS e da CBS?</a>
    <a>O que acontece na exportação de serviços?</a>
    <a>Como funciona o cashback para famílias de baixa renda?</a>
  </div>
  <div id="out"></div>
  <footer>Projeto de portfólio de Lucas Jussen · Cloudflare Workers AI + Vectorize · Não é orientação tributária.</footer>
</main>
<script>
  const f = document.getElementById('f'), q = document.getElementById('q'), b = document.getElementById('b'), out = document.getElementById('out');
  document.querySelectorAll('.ex a').forEach(a => a.onclick = () => { q.value = a.textContent; f.requestSubmit(); });
  f.onsubmit = async (e) => {
    e.preventDefault();
    b.disabled = true; out.innerHTML = '<p class="sub">Buscando na lei...</p>';
    try {
      const r = await fetch('/api/perguntar', { method:'POST', headers:{'content-type':'application/json'}, body: JSON.stringify({ pergunta: q.value }) });
      const d = await r.json();
      const div = document.createElement('div'); div.className = 'resp'; div.textContent = d.resposta || d.erro || 'Erro.';
      out.innerHTML = ''; out.appendChild(div);
      if (d.fontes && d.fontes.length) {
        const p = document.createElement('p'); p.className = 'fontes';
        p.innerHTML = 'Trechos usados: ' + d.fontes.map(x => '<b>Art. ' + x.artigo + '</b> (' + x.score + ')').join(' · ');
        out.appendChild(p);
      }
    } catch (err) { out.textContent = 'Erro de conexão.'; }
    b.disabled = false;
  };
</script>
</body>
</html>`;
