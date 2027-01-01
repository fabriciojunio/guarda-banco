"""Banco descartável para cada teste.

O guarda é instalado uma vez em um banco modelo, e cada teste recebe uma
cópia dele. Assim um teste pode derrubar tabela, trocar configuração ou
atacar a proteção sem contaminar o seguinte.

Precisa de GUARDA_DSN apontando para um servidor de TESTE, com superusuário.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

try:
    import psycopg
    from psycopg import Connection, sql
    from psycopg.conninfo import make_conninfo
except ImportError:  # sem o driver, a pasta inteira fica de fora
    collect_ignore_glob = ["test_*.py"]

RAIZ = Path(__file__).resolve().parents[2]
ETAPAS = ("01-base", "02-guardas-dml", "03-guardas-ddl", "04-instalador")
USUARIO_COMUM = "guarda_teste_comum"


def _dsn() -> str:
    dsn = os.environ.get("GUARDA_DSN")
    if not dsn:
        pytest.skip("defina GUARDA_DSN com um PostgreSQL de teste")
    return dsn


def _conectar(banco: str, usuario: str | None = None) -> Connection:
    dsn = make_conninfo(_dsn(), dbname=banco)
    conexao = psycopg.connect(dsn, autocommit=True)
    if usuario:
        conexao.execute(
            sql.SQL("set session authorization {}").format(sql.Identifier(usuario))
        )
    return conexao


def _derrubar(admin: Connection, banco: str) -> None:
    admin.execute(
        "select pg_terminate_backend(pid) from pg_stat_activity where datname = %s",
        (banco,),
    )
    admin.execute(sql.SQL("drop database if exists {}").format(sql.Identifier(banco)))


@pytest.fixture(scope="session")
def admin() -> Iterator[Connection]:
    with psycopg.connect(_dsn(), autocommit=True) as conexao:
        conexao.execute(
            f"""do $$ begin
                if not exists (select 1 from pg_roles where rolname = '{USUARIO_COMUM}') then
                    create role {USUARIO_COMUM} login;
                end if;
            end $$"""
        )
        yield conexao


@pytest.fixture(scope="session")
def modelo(admin: Connection) -> Iterator[str]:
    nome = f"guarda_modelo_{uuid.uuid4().hex[:8]}"
    admin.execute(sql.SQL("create database {}").format(sql.Identifier(nome)))
    with _conectar(nome) as conexao:
        for etapa in ETAPAS:
            conexao.execute((RAIZ / "postgresql" / f"{etapa}.sql").read_text(encoding="utf-8"))
        conexao.execute(f"create schema app authorization {USUARIO_COMUM}")
    yield nome
    _derrubar(admin, nome)


@pytest.fixture
def conectar(admin: Connection, modelo: str) -> Iterator[Callable[..., Connection]]:
    """Abre conexões em um banco novo. Sem argumento, entra como superusuário."""
    nome = f"guarda_teste_{uuid.uuid4().hex[:8]}"
    admin.execute(
        sql.SQL("create database {} template {}").format(
            sql.Identifier(nome), sql.Identifier(modelo)
        )
    )
    abertas: list[Connection] = []

    def abrir(usuario: str | None = None) -> Connection:
        conexao = _conectar(nome, usuario)
        abertas.append(conexao)
        return conexao

    yield abrir

    for conexao in abertas:
        conexao.close()
    _derrubar(admin, nome)


@pytest.fixture
def dba(conectar: Callable[..., Connection]) -> Connection:
    return conectar()


@pytest.fixture
def comum(conectar: Callable[..., Connection]) -> Connection:
    """Usuário sem privilégio especial, dono do esquema app."""
    return conectar(USUARIO_COMUM)


@pytest.fixture
def clientes(comum: Connection) -> Connection:
    """Tabela app.cliente com mil linhas, criada pelo usuário comum."""
    comum.execute("create table app.cliente (id int primary key, valor int not null default 0)")
    comum.execute("insert into app.cliente select g from generate_series(1, 1000) g")
    return comum
