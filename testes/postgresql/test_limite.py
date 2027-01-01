"""O núcleo: contar linhas e abortar quando passa do limite."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException


def contar(conexao: Connection, tabela: str = "app.cliente") -> int:
    linha = conexao.execute(f"select count(*) from {tabela}").fetchone()
    assert linha is not None
    return linha[0]


@pytest.mark.parametrize(
    "comando",
    [
        "delete from app.cliente",
        "delete from app.cliente where id > 0",
        "update app.cliente set valor = 1",
        "update app.cliente set valor = 1 where id = 7 or valor = 0",
    ],
)
def test_comando_acima_do_limite_e_bloqueado(clientes: Connection, comando: str) -> None:
    with pytest.raises(RaiseException, match="passou de 500 linhas"):
        clientes.execute(comando)
    assert contar(clientes) == 1000


def test_exatamente_no_limite_passa(clientes: Connection) -> None:
    clientes.execute("delete from app.cliente where id <= 500")
    assert contar(clientes) == 500


def test_uma_linha_acima_do_limite_bloqueia(clientes: Connection) -> None:
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente where id <= 501")


def test_merge_que_apaga_entra_na_conta(clientes: Connection) -> None:
    if clientes.info.server_version < 150000:
        pytest.skip("MERGE existe a partir do PostgreSQL 15")
    with pytest.raises(RaiseException, match="DELETE"):
        clientes.execute(
            "merge into app.cliente c using (select 1) s on true when matched then delete"
        )


def test_on_conflict_do_update_entra_na_conta(clientes: Connection) -> None:
    with pytest.raises(RaiseException, match="UPDATE"):
        clientes.execute(
            "insert into app.cliente select g, 1 from generate_series(1, 1000) g "
            "on conflict (id) do update set valor = excluded.valor"
        )


def test_cte_que_apaga_entra_na_conta(clientes: Connection) -> None:
    with pytest.raises(RaiseException, match="DELETE"):
        clientes.execute(
            "with apagadas as (delete from app.cliente returning id) select count(*) from apagadas"
        )


def test_contador_recomeca_depois_de_erro_em_savepoint(clientes: Connection) -> None:
    with clientes.transaction():
        with pytest.raises(RaiseException), clientes.transaction():
            clientes.execute("delete from app.cliente")
        clientes.execute("delete from app.cliente where id <= 400")
    assert contar(clientes) == 600
