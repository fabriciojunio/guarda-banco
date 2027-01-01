"""Tabela particionada: o comando vai na mãe, as linhas saem das partições."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException


@pytest.fixture
def eventos(comum: Connection, dba: Connection) -> Connection:
    comum.execute("create table app.ev (id int, dia date) partition by range (dia)")
    for semestre, inicio, fim in (
        ("s1", "2026-01-01", "2026-07-01"),
        ("s2", "2026-07-01", "2027-01-01"),
    ):
        comum.execute(
            f"create table app.ev_{semestre} partition of app.ev "
            f"for values from ('{inicio}') to ('{fim}')"
        )
    comum.execute("insert into app.ev select g, '2026-02-01' from generate_series(1, 1000) g")
    return comum


def politica(dba: Connection, tabela: str, limite: int | None, ativo: bool = True) -> None:
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete, limite_update, ativo) "
        "values ('app', %s, %s, %s, %s)",
        (tabela, limite, limite, ativo),
    )


def test_limite_da_mae_vale_para_as_particoes(eventos: Connection, dba: Connection) -> None:
    politica(dba, "ev", 10)
    with pytest.raises(RaiseException):
        eventos.execute("delete from app.ev where id <= 11")
    eventos.execute("delete from app.ev where id <= 10")


def test_limite_da_mae_vale_quando_o_comando_vai_direto_na_particao(
    eventos: Connection, dba: Connection
) -> None:
    politica(dba, "ev", 10)
    with pytest.raises(RaiseException):
        eventos.execute("delete from app.ev_s1 where id <= 11")


def test_politica_da_particao_ganha_da_politica_da_mae(
    eventos: Connection, dba: Connection
) -> None:
    politica(dba, "ev", 10)
    politica(dba, "ev_s1", 700)
    eventos.execute("delete from app.ev where id <= 700")


def test_desligar_a_mae_desliga_as_particoes(eventos: Connection, dba: Connection) -> None:
    politica(dba, "ev", None, ativo=False)
    eventos.execute("delete from app.ev")


def test_mover_linha_entre_particoes_nao_suja_o_proximo_comando(eventos: Connection) -> None:
    with eventos.transaction():
        eventos.execute("update app.ev set dia = '2026-08-01' where id <= 300")
        eventos.execute("delete from app.ev_s2 where id <= 300")


def test_mover_linhas_demais_entre_particoes_e_bloqueado(eventos: Connection) -> None:
    with pytest.raises(RaiseException):
        eventos.execute("update app.ev set dia = '2026-08-01'")
