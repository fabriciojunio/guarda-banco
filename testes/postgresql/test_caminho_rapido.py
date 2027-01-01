"""A função por linha foi otimizada. Estes testes seguram o que ela não pode perder."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException


@pytest.mark.parametrize("operador", ["<=", ">", "<>", "=", "-", "%"])
def test_operador_falso_no_search_path_nao_muda_a_conta(
    clientes: Connection, operador: str
) -> None:
    aritmetico = operador in "-%"
    retorno = "bigint" if aritmetico else "boolean"
    corpo = "select 0::bigint" if aritmetico else "select true"
    clientes.execute(
        f"create function app.falso(bigint, bigint) returns {retorno} language sql as '{corpo}'"
    )
    clientes.execute(
        f"create operator app.{operador} (leftarg = bigint, rightarg = bigint, "
        "function = app.falso)"
    )
    clientes.execute("set search_path = app, pg_catalog")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_funcao_falsa_no_search_path_nao_muda_a_conta(clientes: Connection) -> None:
    clientes.execute(
        "create function app.current_setting(text, boolean) returns text "
        "language sql as $$ select '0' $$"
    )
    clientes.execute("set search_path = app, pg_catalog")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_teto_forjado_na_sessao_e_descartado(clientes: Connection) -> None:
    oid = clientes.execute("select 'app.cliente'::regclass::oid").fetchone()
    assert oid is not None
    clientes.execute(f"set guarda.teto_delete = '{oid[0]}:999999'")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_politica_trocada_vale_ja_no_comando_seguinte(
    clientes: Connection, dba: Connection
) -> None:
    clientes.execute("delete from app.cliente where id = 1")
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete) "
        "values ('app', 'cliente', 3)"
    )
    with pytest.raises(RaiseException, match="passou de 3 linhas"):
        clientes.execute("delete from app.cliente where id <= 10")


def test_cascata_usa_o_limite_de_cada_tabela(comum: Connection, dba: Connection) -> None:
    comum.execute("create table app.pai (id int primary key)")
    comum.execute("create table app.filho (pai int references app.pai on delete cascade)")
    comum.execute("insert into app.pai select generate_series(1, 100)")
    comum.execute("insert into app.filho select generate_series(1, 100)")
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete) values ('app', 'filho', 50)"
    )
    with pytest.raises(RaiseException, match="app.filho passou de 50"):
        comum.execute("delete from app.pai")
