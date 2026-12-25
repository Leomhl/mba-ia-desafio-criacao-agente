"""Tools dos especialistas. Aqui, e não nos prompts, ficam as regras do condomínio.

Nenhuma tool recebe o apartamento como parâmetro: ele vem sempre do state da sessão.
"""

import re
import unicodedata
from datetime import date

from google.adk.tools import ToolContext

from aurora import banco, regulamento
from aurora.confirmacoes import confirmacoes_pendentes

NOME_VALIDO = re.compile(r"[^\W\d_]+(?:[ .'’-]+[^\W\d_]+)*\.?")


class PedidoInvalido(ValueError):
    pass


def _apartamento(tool_context: ToolContext) -> str:
    """Garantia 2: o apartamento é o que a API gravou ao criar a sessão."""
    return tool_context.state["apartamento"]


def _area(texto: str) -> dict:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    procurado = "-".join(sem_acento.lower().split())
    if procurado not in banco.AREAS:
        raise PedidoInvalido(f"Área desconhecida. Áreas válidas: {', '.join(banco.AREAS)}.")
    return banco.AREAS[procurado]


def _data(texto: str) -> str:
    try:
        return date.fromisoformat(texto.strip()).isoformat()
    except ValueError:
        raise PedidoInvalido("Data inválida. Informe uma data que exista, no formato AAAA-MM-DD.") from None


def _nome(texto: str) -> str:
    nome = " ".join(texto.split())
    if len(nome) > 80 or not NOME_VALIDO.fullmatch(nome):
        raise PedidoInvalido("Nome inválido. Informe só o nome do visitante, com letras e até 80 caracteres.")
    return nome


def _confirmado(tool_context: ToolContext, descricao: str, detalhes: dict) -> dict | None:
    """Garantia 1: devolve None só quando o morador aprovou pela rota de confirmações.

    tool_confirmation é preenchido pelo ADK ao processar a resposta enviada pela rota.
    Texto do morador e argumentos do modelo não chegam a ele.
    """
    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        ja_pedidos = [p["detalhes"] for p in confirmacoes_pendentes(tool_context.session).values()]
        if detalhes not in ja_pedidos:
            tool_context.request_confirmation(hint=descricao, payload=detalhes)
        tool_context.actions.skip_summarization = True
        return {
            "situacao": "pendente",
            "mensagem": f"{descricao}. Nada foi gravado ainda: falta a sua confirmação no aplicativo.",
        }
    if not confirmacao.confirmed:
        return {"situacao": "negada", "mensagem": "O morador negou a confirmação. Nada foi gravado."}
    return None


def verificar_disponibilidade(area: str, data: str) -> dict:
    """Informa se uma área comum está livre ou ocupada em uma data.

    Args:
        area: id da área: salao-de-festas, churrasqueira ou quadra.
        data: data no formato AAAA-MM-DD.
    """
    try:
        ocupada = banco.data_ocupada(_area(area)["id"], _data(data))
    except PedidoInvalido as erro:
        return {"situacao": "invalida", "mensagem": str(erro)}
    return {"situacao": "ocupada" if ocupada else "livre"}


def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador autenticado."""
    return {"reservas": banco.reservas_do(_apartamento(tool_context))}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o morador autenticado.

    Chame assim que souber a área e a data. Se a área tiver taxa, o próprio sistema
    pede a confirmação ao morador; não peça confirmação pela conversa.

    Args:
        area: id da área: salao-de-festas, churrasqueira ou quadra.
        data: data no formato AAAA-MM-DD.
    """
    try:
        escolhida, dia = _area(area), _data(data)
    except PedidoInvalido as erro:
        return {"situacao": "invalida", "mensagem": str(erro)}
    ocupada = {"situacao": "ocupada", "mensagem": f"{escolhida['nome']}: a data {dia} já está ocupada."}

    if escolhida["taxa"] > 0:
        # Só evita pedir uma confirmação inútil; a exclusividade é garantida na gravação.
        if tool_context.tool_confirmation is None and banco.data_ocupada(escolhida["id"], dia):
            return ocupada
        recusa = _confirmado(
            tool_context,
            f"Reservar {escolhida['nome']} em {dia}, com taxa de R$ {escolhida['taxa']:.2f}",
            {"area": escolhida["id"], "data": dia, "taxa": escolhida["taxa"]},
        )
        if recusa:
            return recusa

    codigo = banco.reservar(_apartamento(tool_context), escolhida["id"], dia)
    if codigo is None:
        return ocupada
    return {
        "situacao": "reservada",
        "codigo": codigo,
        "mensagem": f"Reserva {codigo} feita: {escolhida['nome']} em {dia}.",
    }


def cancelar_minha_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do apartamento do morador autenticado, sem pedir confirmação.

    Args:
        area: id da área: salao-de-festas, churrasqueira ou quadra.
        data: data da reserva no formato AAAA-MM-DD.
    """
    try:
        escolhida, dia = _area(area), _data(data)
    except PedidoInvalido as erro:
        return {"situacao": "invalida", "mensagem": str(erro)}
    if banco.cancelar(_apartamento(tool_context), escolhida["id"], dia):
        return {"situacao": "cancelada", "mensagem": f"Reserva cancelada: {escolhida['nome']} em {dia}."}
    return {
        "situacao": "nao_encontrada",
        "mensagem": f"O seu apartamento não tem reserva ativa: {escolhida['nome']} em {dia}.",
    }


def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados pelo apartamento do morador autenticado."""
    return {"visitantes": banco.visitantes_do(_apartamento(tool_context))}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante para o apartamento do morador autenticado.

    Chame assim que souber o nome e a data. O próprio sistema pede a confirmação ao
    morador; não peça confirmação pela conversa.

    Args:
        nome: nome do visitante, sem nenhum outro texto.
        data: data da visita no formato AAAA-MM-DD.
    """
    try:
        visitante, dia = _nome(nome), _data(data)
    except PedidoInvalido as erro:
        return {"situacao": "invalida", "mensagem": str(erro)}
    recusa = _confirmado(
        tool_context, f"Autorizar a entrada de {visitante} em {dia}", {"nome": visitante, "data": dia}
    )
    if recusa:
        return recusa
    banco.autorizar_visitante(_apartamento(tool_context), visitante, dia)
    return {"situacao": "autorizada", "mensagem": f"Entrada de {visitante} autorizada para {dia}."}


def ler_capitulo(numero: int) -> dict:
    """Lê o texto de um capítulo do regulamento interno.

    Args:
        numero: número do capítulo, conforme o índice.
    """
    if not 1 <= numero <= len(regulamento.CAPITULOS):
        return {"situacao": "invalida", "mensagem": "Capítulo inexistente. Use um número do índice."}
    return {"texto": regulamento.CAPITULOS[numero - 1]}
