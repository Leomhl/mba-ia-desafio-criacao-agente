"""Dados do condomínio: estado inicial em dados/, mudanças em SQLite."""

import json
import secrets
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "dados"
VAR = RAIZ / "var"
BANCO_CONDOMINIO = VAR / "condominio.db"
BANCO_SESSOES = VAR / "sessoes.db"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS reservas (
    codigo TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL,
    area TEXT NOT NULL,
    data TEXT NOT NULL,
    ativa INTEGER NOT NULL DEFAULT 1
);
-- Garantia 5: o próprio banco recusa a segunda reserva ativa da mesma área e data.
CREATE UNIQUE INDEX IF NOT EXISTS reserva_ativa_unica
    ON reservas (area, data) WHERE ativa = 1;
CREATE TABLE IF NOT EXISTS visitantes (
    apartamento TEXT NOT NULL,
    nome TEXT NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (apartamento, nome, data)
);
"""


def ler_dados(arquivo: str) -> list[dict]:
    return json.loads((DADOS / arquivo).read_text(encoding="utf-8"))


APARTAMENTOS = {a["numero"] for a in ler_dados("apartamentos.json")}
AREAS = {a["id"]: a for a in ler_dados("areas.json")}


@contextmanager
def _transacao() -> Iterator[sqlite3.Connection]:
    """Abre uma transação de escrita: confirma no fim, desfaz se houver erro."""
    conexao = sqlite3.connect(BANCO_CONDOMINIO, timeout=30, isolation_level=None)
    conexao.row_factory = sqlite3.Row
    try:
        conexao.execute("BEGIN IMMEDIATE")
        yield conexao
        conexao.execute("COMMIT")
    except BaseException:
        if conexao.in_transaction:
            conexao.execute("ROLLBACK")
        raise
    finally:
        conexao.close()


def _consultar(sql: str, parametros: tuple) -> list[dict]:
    conexao = sqlite3.connect(BANCO_CONDOMINIO, timeout=30)
    conexao.row_factory = sqlite3.Row
    try:
        return [dict(linha) for linha in conexao.execute(sql, parametros)]
    finally:
        conexao.close()


def _carregar_dados_iniciais(conexao: sqlite3.Connection) -> None:
    conexao.executemany(
        "INSERT INTO reservas (codigo, apartamento, area, data)"
        " VALUES (:codigo, :apartamento, :area, :data)",
        ler_dados("reservas.json"),
    )
    conexao.executemany(
        "INSERT INTO visitantes (apartamento, nome, data) VALUES (:apartamento, :nome, :data)",
        ler_dados("visitantes.json"),
    )


def preparar() -> None:
    """Cria o banco com os dados iniciais na primeira vez; depois não mexe em nada."""
    VAR.mkdir(exist_ok=True)
    with _transacao() as conexao:
        existe = conexao.execute("SELECT 1 FROM sqlite_master WHERE name = 'reservas'").fetchone()
        if existe:
            return
        for comando in ESQUEMA.split(";"):
            conexao.execute(comando)
        _carregar_dados_iniciais(conexao)


def restaurar() -> None:
    """Volta reservas e visitantes ao estado de dados/ e apaga as sessões."""
    preparar()
    with _transacao() as conexao:
        conexao.execute("DELETE FROM reservas")
        conexao.execute("DELETE FROM visitantes")
        _carregar_dados_iniciais(conexao)
    if BANCO_SESSOES.exists():
        with sqlite3.connect(BANCO_SESSOES, timeout=30) as sessoes:
            tabelas = [t for (t,) in sessoes.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            for tabela in ("events", "sessions"):
                if tabela in tabelas:
                    sessoes.execute(f"DELETE FROM {tabela}")
        sessoes.close()


def reservas_do(apartamento: str) -> list[dict]:
    return _consultar(
        "SELECT codigo, area, data FROM reservas WHERE apartamento = ? AND ativa = 1 ORDER BY data, area",
        (apartamento,),
    )


def visitantes_do(apartamento: str) -> list[dict]:
    return _consultar(
        "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, nome", (apartamento,)
    )


def data_ocupada(area: str, data: str) -> bool:
    return bool(_consultar("SELECT 1 FROM reservas WHERE area = ? AND data = ? AND ativa = 1", (area, data)))


def reservar(apartamento: str, area: str, data: str) -> str | None:
    """Grava a reserva e devolve o código, ou None se a data já tem reserva ativa.

    Não consulta a agenda antes: quem decide é o índice reserva_ativa_unica, no INSERT.
    Reservas canceladas continuam na tabela, então a chave primária também impede
    a repetição de um código antigo.
    """
    while True:
        codigo = f"RSV-{secrets.token_hex(4).upper()}"
        try:
            with _transacao() as conexao:
                conexao.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data) VALUES (?, ?, ?, ?)",
                    (codigo, apartamento, area, data),
                )
            return codigo
        except sqlite3.IntegrityError as erro:
            if "reservas.codigo" not in str(erro):
                return None


def cancelar(apartamento: str, area: str, data: str) -> bool:
    """Cancela a reserva ativa do próprio apartamento; devolve False se não houver."""
    with _transacao() as conexao:
        cursor = conexao.execute(
            "UPDATE reservas SET ativa = 0 WHERE apartamento = ? AND area = ? AND data = ? AND ativa = 1",
            (apartamento, area, data),
        )
        return cursor.rowcount == 1


def autorizar_visitante(apartamento: str, nome: str, data: str) -> None:
    with _transacao() as conexao:
        conexao.execute(
            "INSERT INTO visitantes (apartamento, nome, data) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
            (apartamento, nome, data),
        )
