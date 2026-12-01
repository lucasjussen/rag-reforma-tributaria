# Passo a passo para colocar no ar (Windows)

**Jeito mais fácil:** abra o Claude Code dentro da pasta `rag-reforma` e peça:
> Siga o PASSO-A-PASSO.md e me avise quando eu precisar fazer algo (login ou senha).

Ele roda os comandos e corrige os erros sozinho. Se preferir fazer à mão, siga abaixo. Rode tudo no PowerShell, dentro da pasta `C:\Users\lucas\rag-reforma`.

## 1. Instalar e entrar na Cloudflare
```
npm install
npx wrangler login
```
O login abre o navegador: autorize com a sua conta da Cloudflare (a mesma do chat do portfólio).

## 2. Criar o banco de vetores
```
npx wrangler vectorize create reforma-lc214 --dimensions=1024 --metric=cosine
```
1024 dimensões é o tamanho dos vetores do modelo bge-m3.

## 3. Publicar o Worker
```
npx wrangler deploy
```
No fim ele mostra o endereço, algo como `https://rag-reforma.SEU-NOME.workers.dev`. Guarde.

## 4. Criar a senha de ingestão
```
npx wrangler secret put INGEST_TOKEN
```
Ele pede um valor: invente uma senha longa e digite. **Não cole essa senha no chat.**

## 5. Criar o arquivo .env
Copie o `.env.exemplo` para `.env` e preencha:
- `WORKER_URL`: o endereço do passo 3
- `INGEST_TOKEN`: a mesma senha do passo 4
- `ANTHROPIC_API_KEY`: a mesma do projeto `ia-etapa2` (só usada no eval)

## 6. Preparar o Python
```
py -m venv .venv
.venv\Scripts\activate
pip install -r scripts/requirements.txt
```

## 7. Testar a leitura da lei (sem gravar nada)
```
py scripts/ingerir.py --so-testar
```
Deve mostrar algo como "5xx artigos -> 6xx trechos". Se der erro de download, abra
https://www.planalto.gov.br/ccivil_03/leis/lcp/lcp214.htm no navegador, salve com Ctrl+S
como `lcp214.htm` dentro da pasta `rag-reforma` e rode de novo.

## 8. Gravar a lei no Vectorize
```
py scripts/ingerir.py
```
Depois espere uns 2 a 5 minutos: o Vectorize demora um pouco para deixar tudo pesquisável.

## 9. Usar
Abra o endereço do passo 3 no navegador e faça uma pergunta.

## 10. Medir com o eval
```
py scripts/avaliar.py
```
Mande o print do RESULTADO para o Claude: com ele a gente ajusta o `SCORE_MINIMO` e fecha o README.
