"""Confirmações pendentes de uma sessão, lidas dos eventos gravados."""

from google.adk.sessions import Session

PEDIDO_DE_CONFIRMACAO = "adk_request_confirmation"


def confirmacoes_pendentes(sessao: Session) -> dict[str, dict]:
    """Pedidos feitos por tools que ainda não receberam resposta pela rota de confirmações.

    requested_tool_confirmations só é preenchido pelo código da tool, então uma chamada
    forjada pelo modelo com o nome do pedido não conta como pendência.
    """
    solicitadas = {fc_id for e in sessao.events for fc_id in e.actions.requested_tool_confirmations}
    respondidas = {r.id for e in sessao.events if e.author == "user" for r in e.get_function_responses()}
    pendentes = {}
    for evento in sessao.events:
        for chamada in evento.get_function_calls():
            if chamada.name != PEDIDO_DE_CONFIRMACAO or chamada.id in respondidas:
                continue
            original = (chamada.args or {}).get("originalFunctionCall") or {}
            if original.get("id") in solicitadas:
                pendentes[chamada.id] = {
                    "agente": evento.author,
                    "acao": original["name"],
                    "detalhes": chamada.args["toolConfirmation"]["payload"],
                }
    return pendentes
