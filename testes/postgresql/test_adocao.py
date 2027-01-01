"""Tabela nova tem que nascer protegida, não importa como foi criada."""

from __future__ import annotations

import pytest
from psycopg import Connection


def sem_protecao(conexao: Connection) -> list[str]:
    return [t for (t,) in conexao.execute("select tabela from guarda.sem_protecao order by 1")]


@pytest.mark.parametrize(
    "comando",
    [
        "create table app.nova (id int)",
        "create table if not exists app.nova (id int)",
        "create table app.nova as select 1 as id",
        "select 1 as id into app.nova",
        "create table app.nova (like app.base including all)",
        "create unlogged table app.nova (id int)",
        'create table app."Nova Tabela" (id int)',
    ],
)
def test_toda_forma_de_criar_tabela_ja_nasce_protegida(comum: Connection, comando: str) -> None:
    comum.execute("create table app.base (id int primary key)")
    comum.execute(comando)
    assert sem_protecao(comum) == []


def test_tabela_criada_dentro_de_create_schema(dba: Connection) -> None:
    dba.execute("create schema vendas create table nota (id int) create table item (id int)")
    assert sem_protecao(dba) == []


def test_particao_nova_nasce_protegida(comum: Connection) -> None:
    comum.execute("create table app.ev (d date) partition by range (d)")
    comum.execute(
        "create table app.ev_2026 partition of app.ev "
        "for values from ('2026-01-01') to ('2027-01-01')"
    )
    assert sem_protecao(comum) == []


def test_tabela_temporaria_fica_de_fora(comum: Connection) -> None:
    comum.execute("create temp table rascunho as select g from generate_series(1, 1000) g")
    comum.execute("delete from rascunho")


def orfas(conexao: Connection) -> list[tuple[str, bool]]:
    return conexao.execute("select tabela, ativo from guarda.politica_orfa").fetchall()


def test_politica_de_tabela_removida_aparece_como_orfa(dba: Connection) -> None:
    dba.execute("create table app.carga (id int)")
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) values ('app', 'carga', false)"
    )
    assert orfas(dba) == []
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute("drop table app.carga")
    assert orfas(dba) == [("carga", False)]


def test_tabela_nova_herda_a_politica_orfa(dba: Connection) -> None:
    """É o motivo de a view existir: o nome volta e a regra antiga vale."""
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) values ('app', 'carga', false)"
    )
    assert orfas(dba) == [("carga", False)]
    dba.execute("create table app.carga as select g as id from generate_series(1, 1000) g")
    assert orfas(dba) == []
    assert dba.execute("delete from app.carga").rowcount == 1000


def test_renomear_deixa_a_politica_para_tras(dba: Connection) -> None:
    dba.execute("create table app.antiga (id int)")
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete) values ('app', 'antiga', 9)"
    )
    dba.execute("alter table app.antiga rename to atual")
    assert orfas(dba) == [("antiga", True)]
