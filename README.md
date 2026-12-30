# Agente Financeiro

API em Python que transforma uma mensagem do dia a dia em registro financeiro. A IA interpreta o texto, a pessoa confirma e só então o backend grava.

```text
> Gastei R$ 18,50 no café, no débito
Entendi! Confira os dados que vou registrar:
Tipo: Despesa
Descrição: Café
Valor: R$ 18,50
Data: 2026-12-30
Pagamento: Débito
Categoria: Alimentação

Posso confirmar? Responda SIM para registrar ou NÃO para cancelar.
[banco] lançamentos antes da confirmação: 0

> Sim
Lançamento registrado com sucesso! (1 lançamento).
[banco] lançamentos: 1 | amount_cents=1850

> Quanto gastei este mês?
Resumo financeiro de 2026-12:
Despesas: R$ 18,50
```

Trecho da saída de [`scripts/demo_local.py`](scripts/demo_local.py), com dados fictícios. A demonstração usa a API e o banco de verdade, e simula apenas a resposta do Gemini.

## Como funciona

```mermaid
flowchart LR
  A[Mensagem] --> B[Webhook ou rota da API]
  B --> C[Gemini extrai os campos]
  C --> D[Pydantic valida]
  D --> E[(Ação pendente)]
  E --> F{Confirmação}
  F -->|SIM| G[(Lançamento e auditoria)]
  F -->|NÃO| H[Ação cancelada]
```

1. A mensagem chega por [`routes/assistant.py`](app/api/routes/assistant.py) ou pelo webhook do WhatsApp, em [`routes/whatsapp.py`](app/api/routes/whatsapp.py).
2. [`gemini_client.py`](app/integrations/gemini_client.py) envia um JSON Schema ao Gemini e valida a resposta.
3. [`services/assistant.py`](app/services/assistant.py) guarda uma ação pendente e devolve a prévia. Se faltar um dado, pergunta. A pendência vence em 30 minutos.
4. Depois do "sim", lançamento, histórico e confirmação são gravados na mesma transação.
5. Consultas como "quanto gastei este mês?" são calculadas pelo Python a partir do SQLite. A IA só identifica a pergunta.

## Decisões técnicas

**A IA não grava nada.** Um modelo de linguagem pode errar o valor ou a categoria. Por isso ele só extrai campos, e toda gravação depende de validação e de confirmação explícita. O custo é uma mensagem a mais por lançamento.

**Dinheiro em centavos inteiros.** [`money.py`](app/utils/money.py) converte `Decimal` em centavos, sem ponto flutuante. Em compras parceladas, os centavos restantes vão para as primeiras parcelas, e a soma é sempre igual ao total.

**A mesma mensagem não gera dois registros.** O WhatsApp pode entregar um evento mais de uma vez. O ID de origem fica gravado e a repetição devolve o resultado anterior, mesmo depois de reiniciar.

## Experimentar sem chaves

Testado com Python 3.12.6 no Windows 11.

```powershell
git clone https://github.com/bruninn-alt/agente-financeiro.git
cd agente-financeiro
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m scripts.demo_local
```

O último comando cria um banco temporário, executa a conversa acima e termina sozinho.

## Rodar a API

```powershell
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

As migrations rodam na inicialização. A documentação interativa fica em <http://127.0.0.1:8000/docs>. Encerre com Ctrl+C. Receitas, despesas, investimentos e resumos funcionam sem chave. As mensagens do assistente precisam de `GEMINI_API_KEY`.

| Variável | Para que serve | Obrigatória | Exemplo |
|---|---|---|---|
| `DATABASE_URL` | Arquivo SQLite | Não | `sqlite:///./data/exemplo.db` |
| `GEMINI_API_KEY` | Interpretar mensagens | Só no assistente | `chave-ficticia` |
| `GEMINI_MODEL` | Modelo usado | Não | `gemini-3.5-flash-lite` |
| `API_KEY` | Protege as rotas pelo cabeçalho `X-API-Key` | Fora de `development` | `valor-aleatorio` |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET` | Webhook e envio pela Cloud API da Meta | Só no WhatsApp | `valor-ficticio` |

A lista completa está em [`.env.example`](.env.example). O arquivo `.env` não é versionado.

> O texto das mensagens é enviado ao Google Gemini. Confira os [termos da API](https://ai.google.dev/gemini-api/terms) antes de usar dados financeiros reais.

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pytest -q audit_tests
```

Em 30/12/2026, no Windows 11: **104 testes** na suíte principal e **22** na complementar, todos aprovados. Cada suíte usa um banco temporário e simula as chamadas ao Gemini e à Meta.

| Caso | Onde |
|---|---|
| Nada é gravado antes da confirmação | [`test_assistant_api.py`](tests/test_assistant_api.py) |
| Mensagem repetida não duplica o lançamento | [`test_assistant_api.py`](tests/test_assistant_api.py) |
| Webhook assinado da Meta | [`test_whatsapp_webhook.py`](tests/test_whatsapp_webhook.py) |
| Concorrência, falha no meio da gravação e reinício | [`test_pos_auditoria.py`](tests/test_pos_auditoria.py) |
| Valor com três casas decimais ou negativo responde 422 | [`demo_local.py`](scripts/demo_local.py) |

**Não coberto por esses testes:** chamada real ao Gemini, conta ativa na Meta e envio por um número real.

## Estado e autoria

Versão 0.5.4. Receitas, despesas, parcelas, investimentos, resumos, confirmação e webhook estão implementados. Ainda faltam recorrências, alertas e exportação para planilhas. O SQLite atende a um processo; várias instâncias exigiriam outro banco.

Projeto pessoal de [Bruno Scarpante Miranda](https://github.com/bruninn-alt), desenvolvido com auxílio de ferramentas de IA. O Gemini tem outro papel: é a integração que interpreta as mensagens quando a aplicação está rodando.
