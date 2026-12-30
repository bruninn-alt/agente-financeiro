# Histórico de versões

## 0.5.4 — Integração WhatsApp Cloud API

- Webhook GET/POST com desafio de verificação, HMAC SHA-256 e comparação em tempo constante.
- Identificação pelo remetente Meta e cadastro opt-in único por número com `CADASTRAR`.
- Envio pela Cloud API via `urllib`, com timeout e erros sem registrar tokens ou corpos sensíveis.
- Persistência de respostas para retry, deduplicação de IDs Meta e confirmação financeira idempotente.
- Limite configurável por remetente e tratamento de mensagens não textuais.
- Fixada a versão compatível de OpenTelemetry para evitar falha no middleware de telemetria do FastAPI.
- Migration aditiva `0005_whatsapp_replies`; banco e dados financeiros preservados.
- Ativação Meta/HTTPS e teste real ainda pendentes.

## 0.5.3 — Integridade financeira e validação do Gemini

- Lançamento ou investimento, histórico e confirmação passam a ser gravados na mesma transação.
- Mensagens com ID de origem recebem um vínculo persistente para impedir repetições em ações posteriores.
- Categorias têm nomes validados na API e no serviço.
- O cliente Gemini envia JSON Schema, valida os dados e trata separadamente erros de configuração, limite e indisponibilidade.
- Configuração de timeout e novas tentativas, avisos de precedência do ambiente e dependências de testes separadas.
- Os testes da auditoria foram preservados e receberam cobertura de concorrência, rollback e reinicialização.

## 0.5.2 — Revisão de instalação e validação

- Instalador Windows interrompe em caso de falha, verifica imports e preserva `.env` existente.
- Dependências diretas fixadas nas versões verificadas em Linux.
- Modelo padrão ajustado para `gemini-3.1-flash-lite`, já testado por REST simples.
- Teste Gemini executado como módulo, compara Decimal e apresenta erros sem revelar a chave.
- Cliente REST rejeita redirecionamentos e saídas truncadas, ignora partes de raciocínio e amplia o limite de saída para 2048 tokens.
- 67 testes aprovados em Linux, inclusive com extensões opcionais do SQLAlchemy desativadas em runtime.
- Migração 0002 → 0003 validada com lançamento fictício existente; nenhuma migration ou regra financeira alterada.
- Instalação limpa Windows/Python 3.12 e chamada real do cliente revisado ainda pendentes.

## 0.5.1 — Gemini REST e dependências mais leves

- Substituído o SDK `google-genai` por chamadas REST com `urllib.request` da biblioteca padrão.
- Removido `uvicorn[standard]`, que instalava extras opcionais nativos sem necessidade para iniciar a API.
- Atualizado o instalador Windows para usar SQLAlchemy sem extensões compiladas opcionais quando o Controle de Aplicativos bloquear as DLLs.
- Mantido HTTPX porque o `TestClient` do FastAPI/Starlette usado nos testes depende dele.
- Adicionados timeout, limite por processo de chamadas, limites de tamanho, tratamento de erros HTTP/rede e validação estrita da resposta.
- Atualizados o passo de teste real e corrigido o comando Alembic no README.
- Banco de dados, migrations e fluxo de confirmação explícita preservados.

## 0.5.0 — Etapa 5.1: migração da IA para Gemini

- Removida a dependência direta do SDK OpenAI.
- Adicionada a dependência oficial `google-genai`.
- Substituídas as configurações `OPENAI_API_KEY` e `OPENAI_MODEL` por `GEMINI_API_KEY` e `GEMINI_MODEL`.
- Definido `gemini-3.5-flash-lite` como modelo padrão configurável.
- Criado `app/integrations/gemini_client.py` com saída JSON estruturada, validação Pydantic e tratamento de falhas do provedor.
- Mantidos os fluxos financeiros, pendências persistidas, confirmação explícita, cancelamento, edição e consultas já existentes.
- Atualizados testes, script de preparação do Windows, documentação e versão da API.
- Nenhuma migration nova foi necessária; o esquema SQLite da Etapa 5 foi preservado.

**Validação desta entrega:** testes locais e compilação executados no ambiente de desenvolvimento. A chamada real ao Google Gemini requer instalação do novo SDK e uma chave `GEMINI_API_KEY` válida.

## 0.4.0 — Etapa 5: assistente com IA e confirmação

- Adicionada extração de intenções de despesas, receitas, investimentos e consultas financeiras.
- Adicionada tabela `pending_actions` por migration aditiva `0003_pending_actions`.
- Adicionado fluxo de esclarecimento, prévia, confirmação explícita, cancelamento e edição de ações pendentes.
- Ações pendentes persistem no SQLite por até 30 minutos.
- Adicionada idempotência para reentrega de mensagens e confirmação repetida.
- Adicionadas consultas de resumo, gastos por categoria/forma de pagamento, maior despesa e total investido no ano.
- Adicionadas rotas `/users/{user_id}/assistant/...`.
- A integração oficial do WhatsApp ainda não está habilitada nesta versão.
