"""Executa os agentes com sessão persistida e resolve as confirmações pendentes."""

import asyncio
import logging

from google.adk.agents.run_config import RunConfig
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import Session
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from aurora import banco
from aurora.agentes import agente_principal
from aurora.confirmacoes import PEDIDO_DE_CONFIRMACAO, confirmacoes_pendentes

APP = "residencial_aurora"
USUARIO = "morador"

log = logging.getLogger("aurora")

sessoes = SqliteSessionService(str(banco.BANCO_SESSOES))


def _runner(agente) -> Runner:
    return Runner(app_name=APP, agent=agente, session_service=sessoes)


runner_principal = _runner(agente_principal)
# A resposta de uma confirmação só executa a tool se chegar ao agente que a pediu. O Runner escolhe o agente
# pelo último evento da sessão, que pode ser outro se o morador mandou mensagens nesse meio-tempo. Um Runner
# por especialista elimina a escolha.
runners_especialistas = {agente.name: _runner(agente) for agente in agente_principal.sub_agents}

# Uma execução por vez em cada sessão; sessões diferentes continuam em paralelo.
_travas: dict[str, asyncio.Lock] = {}


class SessaoInexistente(Exception):
    pass


class ConfirmacaoInexistente(Exception):
    pass


class ModeloIndisponivel(Exception):
    pass


async def criar_sessao(apartamento: str) -> str:
    sessao = await sessoes.create_session(app_name=APP, user_id=USUARIO, state={"apartamento": apartamento})
    return sessao.id


async def obter_sessao(session_id: str) -> Session:
    sessao = await sessoes.get_session(app_name=APP, user_id=USUARIO, session_id=session_id)
    if sessao is None:
        raise SessaoInexistente
    return sessao


async def enviar_mensagem(session_id: str, texto: str) -> dict:
    await obter_sessao(session_id)
    async with _travas.setdefault(session_id, asyncio.Lock()):
        return await _executar(runner_principal, session_id, types.Part(text=texto))


async def responder_confirmacao(session_id: str, id_confirmacao: str, confirmado: bool) -> dict:
    await obter_sessao(session_id)
    async with _travas.setdefault(session_id, asyncio.Lock()):
        # Lida dentro da trava: a segunda resposta para o mesmo id já não o encontra pendente.
        pendente = confirmacoes_pendentes(await obter_sessao(session_id)).get(id_confirmacao)
        if pendente is None:
            raise ConfirmacaoInexistente
        resposta = types.FunctionResponse(
            id=id_confirmacao, name=PEDIDO_DE_CONFIRMACAO, response={"confirmed": confirmado}
        )
        runner = runners_especialistas[pendente["agente"]]
        return await _executar(runner, session_id, types.Part(function_response=resposta))


async def _executar(runner: Runner, session_id: str, parte: types.Part) -> dict:
    textos: list[str] = []
    mensagens_das_tools: list[str] = []
    falhou = False
    try:
        async for evento in runner.run_async(
            user_id=USUARIO,
            session_id=session_id,
            new_message=types.Content(role="user", parts=[parte]),
            run_config=RunConfig(max_llm_calls=12),
        ):
            for resposta in evento.get_function_responses():
                mensagens_das_tools.append((resposta.response or {}).get("mensagem", ""))
            if evento.error_code:
                falhou = True
            elif evento.is_final_response():
                textos.append(_texto(evento))
    except Exception:
        log.exception("Falha na execução da sessão %s", session_id)
        falhou = True

    resposta = _juntar(textos) or _juntar(mensagens_das_tools)
    # Se uma tool já terminou, o efeito dela vale: o morador recebe o resultado mesmo sem o texto do modelo.
    if falhou and not resposta:
        raise ModeloIndisponivel

    pendentes = confirmacoes_pendentes(await obter_sessao(session_id))
    return {
        "resposta": resposta or "Não consegui responder. Pode repetir o pedido?",
        "confirmacoes_pendentes": [
            {"id": id_, "acao": p["acao"], "detalhes": p["detalhes"]} for id_, p in pendentes.items()
        ],
    }


def _juntar(textos: list[str]) -> str:
    return "\n".join(t for t in textos if t)


def _texto(evento: Event) -> str:
    partes = evento.content.parts if evento.content and evento.content.parts else []
    return "".join(p.text for p in partes if p.text and not p.thought).strip()
