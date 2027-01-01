"""Precisa de GUARDA_SQLSERVER_DSN: um SQL Server de TESTE, com as quatro
etapas instaladas no banco da DSN e um login que seja sysadmin."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator

import pytest

try:
    import pyodbc
except ImportError:  # sem o driver, a pasta inteira fica de fora
    collect_ignore_glob = ["test_*.py"]
else:
    # uma sessão com EXECUTE AS devolvida ao pool contaminaria a seguinte
    pyodbc.pooling = False

USUARIO = "operador_teste"


@pytest.fixture
def abrir() -> Iterator[Callable[[], pyodbc.Connection]]:
    dsn = os.environ.get("GUARDA_SQLSERVER_DSN")
    if not dsn:
        pytest.skip("defina GUARDA_SQLSERVER_DSN com um SQL Server de teste")
    abertas = []

    def nova() -> pyodbc.Connection:
        abertas.append(pyodbc.connect(dsn, autocommit=True))
        return abertas[-1]

    yield nova
    for conexao in abertas:
        conexao.close()


@pytest.fixture
def dba(abrir) -> Iterator[pyodbc.Connection]:
    conexao = abrir()
    limpar(conexao)
    conexao.execute("create schema app")
    conexao.execute("create table app.cliente (id int primary key, valor int not null, nota int)")
    conexao.execute(
        "insert into app.cliente (id, valor) select top (1000) "
        "row_number() over (order by (select null)), 0 from sys.all_objects"
    )
    conexao.execute(f"create user {USUARIO} without login")
    conexao.execute(f"alter role app_escrita add member {USUARIO}")
    conexao.execute(f"grant select, insert, update, delete on schema::app to {USUARIO}")
    yield conexao
    limpar(conexao)


def limpar(conexao: pyodbc.Connection) -> None:
    conexao.execute("exec guarda.manutencao 1")
    tabelas = conexao.execute(
        "select quotename(t.name) from sys.tables t where schema_name(t.schema_id) = 'app'"
    ).fetchall()
    for (tabela,) in tabelas:
        conexao.execute(f"drop table app.{tabela}")
    conexao.execute("drop schema if exists app")
    conexao.execute(f"drop user if exists {USUARIO}")
    conexao.execute("delete from guarda.evento")
    conexao.execute("delete from guarda.politica")
    conexao.execute("exec guarda.manutencao 0")


@pytest.fixture
def comum(dba, abrir) -> pyodbc.Connection:
    """Sessão de quem só tem app_escrita."""
    conexao = abrir()
    conexao.execute(f"execute as user = '{USUARIO}'")
    return conexao


