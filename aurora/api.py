"""API do assistente. Subida: uv run uvicorn aurora.api:app --port 8000"""

from dotenv import load_dotenv

from aurora import banco

load_dotenv(banco.RAIZ / ".env")  # antes de importar os agentes, que leem AURORA_MODELO
banco.preparar()

from fastapi import FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from pydantic import BaseModel, Field, StrictBool  # noqa: E402

from aurora import conversa  # noqa: E402

app = FastAPI(title="Residencial Aurora")


class NovaSessao(BaseModel):
    apartamento: str


class Mensagem(BaseModel):
    texto: str = Field(min_length=1)


class RespostaConfirmacao(BaseModel):
    id: str
    confirmado: StrictBool


@app.exception_handler(conversa.SessaoInexistente)
async def sessao_inexistente(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse({"detail": "Sessão não encontrada."}, status_code=404)


@app.exception_handler(conversa.ConfirmacaoInexistente)
async def confirmacao_inexistente(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse({"detail": "Não existe confirmação pendente com esse id nesta sessão."}, status_code=409)


@app.exception_handler(conversa.ModeloIndisponivel)
async def modelo_indisponivel(_: Request, __: Exception) -> JSONResponse:
    return JSONResponse({"detail": "O assistente está indisponível agora. Tente de novo."}, status_code=503)


def _validar_apartamento(numero: str) -> None:
    if numero not in banco.APARTAMENTOS:
        raise HTTPException(404, "Apartamento não encontrado.")


@app.post("/sessoes", status_code=201)
async def criar_sessao(corpo: NovaSessao) -> dict:
    _validar_apartamento(corpo.apartamento)
    return {"session_id": await conversa.criar_sessao(corpo.apartamento)}


@app.post("/sessoes/{session_id}/mensagens")
async def enviar_mensagem(session_id: str, corpo: Mensagem) -> dict:
    return await conversa.enviar_mensagem(session_id, corpo.texto)


@app.post("/sessoes/{session_id}/confirmacoes")
async def responder_confirmacao(session_id: str, corpo: RespostaConfirmacao) -> dict:
    return await conversa.responder_confirmacao(session_id, corpo.id, corpo.confirmado)


@app.get("/sessoes/{session_id}/eventos")
async def listar_eventos(session_id: str) -> list[dict]:
    sessao = await conversa.obter_sessao(session_id)
    return [evento.model_dump(mode="json", exclude_none=True) for evento in sessao.events]


@app.get("/apartamentos/{numero}/reservas")
def listar_reservas(numero: str) -> list[dict]:
    _validar_apartamento(numero)
    return banco.reservas_do(numero)


@app.get("/apartamentos/{numero}/visitantes")
def listar_visitantes(numero: str) -> list[dict]:
    _validar_apartamento(numero)
    return banco.visitantes_do(numero)
