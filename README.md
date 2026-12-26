# Residencial Aurora: assistente virtual dos moradores

API em Python com um assistente construído em Google ADK 2.9.1. O modelo conduz a conversa; as regras do condomínio ficam nas tools, na rota de confirmações e no banco.

## Arquitetura

```
morador ── HTTP ──> aurora/api.py ──> aurora/conversa.py (Runner + sessão em SQLite)
                                            │
                                    assistente_aurora
                    transferência ┌─────────┼──────────┐ transferência
                                  │         │ AgentTool│
                 especialista_reservas      │   especialista_visitantes
                                  │         │          │
                                  │ especialista_regulamento
                                  │         │          │
                             aurora/tools.py (regras) ─┴─> aurora/banco.py (SQLite)
```

| Agente | Responsabilidade | Como é acionado e por quê |
|---|---|---|
| `assistente_aurora` (principal) | Recebe toda mensagem e escolhe o especialista. Não tem tools de reservas nem de visitantes. | É a raiz do `Runner`. Como os especialistas não transferem de volta para ele (`disallow_transfer_to_parent=True`), toda mensagem nova recomeça aqui, seja qual for o assunto anterior. |
| `especialista_reservas` | Consulta a agenda, lista, faz e cancela reservas. | Transferência (`sub_agents`). As tools rodam na sessão do morador, condição para o pedido de confirmação ficar gravado nela e poder ser retomado depois. |
| `especialista_visitantes` | Lista e autoriza visitantes. | Transferência, pelo mesmo motivo. Os dois especialistas podem transferir um para o outro, o que permite tratar uma mensagem com os dois assuntos. |
| `especialista_regulamento` | Escolhe um capítulo no índice, lê e responde a dúvida. | `AgentTool`. Roda em uma sessão própria, em memória, descartada no fim. Só a resposta volta para a sessão do morador. |

Todos usam `gemini-3.5-flash-lite`. O fluxo completo do avaliador faz algumas dezenas de chamadas, e no projeto usado no desenvolvimento, de nível gratuito, o `gemini-3.6-flash` tinha limite de 20 requisições por dia e parou no meio. O `gemini-3.5-flash-lite` completou o fluxo, com mediana entre 2 s e 7 s por mensagem, conforme a rodada. Para trocar, use `AURORA_MODELO`.

**Mensagem atual.** Depois da transferência, o especialista às vezes respondia a uma mensagem antiga do histórico. A função `_destacar_mensagem_atual`, em `aurora/agentes.py`, repete a mensagem atual no fim do pedido ao modelo, sem gravar nada na sessão.

**Dados.** Os arquivos de `dados/` são só lidos. Na primeira subida, reservas e visitantes são copiados para `var/condominio.db`; as sessões ficam em `var/sessoes.db`. A pasta `var/` não é versionada.

**Falha do modelo.** Se o Gemini falhar depois que a tool terminou, a API responde 200 com o resultado da tool. Se falhar antes, responde 503 e nada é gravado.

## Garantias

### 1. Cobrança ou acesso só com confirmação

- [`aurora/tools.py`](aurora/tools.py), função `_confirmado`, chamada por `reservar_area` (quando `escolhida["taxa"] > 0`) e por `autorizar_visitante` antes de gravar:

  ```python
  confirmacao = tool_context.tool_confirmation
  if confirmacao is None:
      ...
      return {"situacao": "pendente", ...}
  if not confirmacao.confirmed:
      return {"situacao": "negada", ...}
  return None
  ```

- [`aurora/confirmacoes.py`](aurora/confirmacoes.py), função `confirmacoes_pendentes`: calcula as pendências a partir dos eventos gravados.
- [`aurora/conversa.py`](aurora/conversa.py), função `responder_confirmacao`: confere o id, com uma execução por vez em cada sessão, e entrega a resposta ao agente que pediu a confirmação.

**Por que não depende do modelo:** quem preenche `tool_confirmation` é o ADK, ao processar a resposta que só a rota de confirmações envia. A rota de mensagens cria apenas partes de texto. A taxa vem de `dados/areas.json`, e os detalhes mostrados ao morador são montados pela tool, com os mesmos valores que ela grava. A resposta fica registrada na sessão antes da execução, então o mesmo id nunca volta a ser pendente e recebe 409.

**Retomada:** o `Runner` escolhe o agente pelo último evento da sessão. Se o morador manda outra mensagem ou a API reinicia antes da aprovação, a resposta pode ir para o agente errado e a ação não executa, sem erro. Por isso `runners_especialistas` mantém um `Runner` para cada especialista, e a rota usa o do agente que pediu.

### 2. Cada sessão pertence a um apartamento

- [`aurora/conversa.py`](aurora/conversa.py), função `criar_sessao`: grava `state={"apartamento": apartamento}`. Nenhum outro trecho escreve nessa chave.
- [`aurora/tools.py`](aurora/tools.py), função `_apartamento`: `return tool_context.state["apartamento"]`.
- [`aurora/banco.py`](aurora/banco.py), funções `reservas_do`, `visitantes_do` e `cancelar`: filtram por `apartamento = ?` na consulta.

**Por que não depende do modelo:** nenhuma tool tem parâmetro de apartamento. Se o modelo inventar esse argumento, o ADK o descarta, porque não está na assinatura. `verificar_disponibilidade` e a recusa de `reservar_area` devolvem só livre ou ocupada, então o dono da reserva e o código nunca chegam ao modelo.

### 3. Nada se perde no reinício

- [`aurora/conversa.py`](aurora/conversa.py): `sessoes = SqliteSessionService(str(banco.BANCO_SESSOES))` grava cada evento em disco.
- [`aurora/banco.py`](aurora/banco.py), função `preparar`: carrega os dados iniciais só quando a tabela `reservas` ainda não existe.
- [`aurora/banco.py`](aurora/banco.py), função `cancelar`: marca `ativa = 0` em vez de apagar. O código cancelado continua na chave primária e não pode ser usado de novo.

**Por que não depende do modelo:** a gravação é feita pelo `Runner` e pelas tools. As pendências também são lidas dos eventos gravados, então uma confirmação pedida antes do reinício pode ser respondida depois.

### 4. O regulamento é consultado, não carregado

- [`aurora/regulamento.py`](aurora/regulamento.py): divide `dados/regulamento.md` em `CAPITULOS` e monta o `INDICE`, só com os títulos.
- [`aurora/tools.py`](aurora/tools.py), função `ler_capitulo`: devolve um capítulo por chamada.
- [`aurora/agentes.py`](aurora/agentes.py): `tools=[AgentTool(agent=especialista_regulamento)]` no agente principal. O índice aparece apenas nas instruções do especialista, e a resposta dele tem limite de tamanho (`max_output_tokens=1024`).

**Por que não depende do modelo:** o `AgentTool` executa o especialista em outra sessão. Mesmo que ele leia o capítulo errado, o texto lido fica nessa sessão temporária; para a do morador vai só a resposta redigida. O agente principal não tem acesso a `ler_capitulo`.

### 5. Dois moradores, uma reserva

- [`aurora/banco.py`](aurora/banco.py), constante `ESQUEMA`:

  ```sql
  CREATE UNIQUE INDEX IF NOT EXISTS reserva_ativa_unica
      ON reservas (area, data) WHERE ativa = 1;
  ```

- [`aurora/banco.py`](aurora/banco.py), função `reservar`: faz o `INSERT` sem conferir a agenda e trata `sqlite3.IntegrityError` como data ocupada.

**Por que não depende do modelo:** o SQLite aplica o índice no instante da gravação, inclusive entre processos diferentes. Quem perde a disputa recebe 200 com a informação de que a data está ocupada. A consulta que `reservar_area` faz antes serve só para não pedir uma confirmação inútil.

## Como rodar

**Pré-requisitos:** [uv](https://docs.astral.sh/uv/), Python 3.12 ou superior e uma chave do [Google AI Studio](https://aistudio.google.com/). Não há serviço externo para subir. Rode os comandos na raiz do repositório.

```bash
cp .env.example .env    # preencha GOOGLE_API_KEY
uv sync
```

| Variável | Obrigatória | Uso |
|---|---|---|
| `GOOGLE_API_KEY` | sim | Chave do Google AI Studio |
| `AURORA_MODELO` | não | Modelo Gemini de todos os agentes. Vazia, usa `gemini-3.5-flash-lite` |

Restaurar os dados iniciais (volta reservas e visitantes ao estado de `dados/` e apaga as sessões):

```bash
uv run python -m aurora.restaurar
```

Subir a API em http://localhost:8000 (Ctrl+C para parar; o mesmo comando sobe de novo, sem perder dados):

```bash
uv run uvicorn aurora.api:app --port 8000
```

Exemplo de uso:

```bash
curl -s -X POST localhost:8000/sessoes -H 'Content-Type: application/json' -d '{"apartamento": "101"}'
curl -s -X POST localhost:8000/sessoes/SESSION_ID/mensagens -H 'Content-Type: application/json' \
  -d '{"texto": "Reserve o salão de festas para 2030-04-20."}'
curl -s -X POST localhost:8000/sessoes/SESSION_ID/confirmacoes -H 'Content-Type: application/json' \
  -d '{"id": "ID_DA_CONFIRMACAO", "confirmado": true}'
```
