"""Muitos comandos pequenos na mesma transação somam um estrago grande."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException

LACO = """do $$ begin
    for i in {inicio}..{fim} loop
        delete from app.cliente where id = i;
    end loop;
end $$"""


def limite(dba: Connection, valor: int) -> None:
    dba.execute(
        "update guarda.config set valor = %s where chave = 'limite_transacao_padrao'",
        (str(valor),),
    )


def test_laco_linha_a_linha_para_no_limite_da_transacao(
    clientes: Connection, dba: Connection
) -> None:
    limite(dba, 600)
    with pytest.raises(RaiseException, match="soma 601 linhas"):
        clientes.execute(LACO.format(inicio=1, fim=1000))
    assert clientes.execute("select count(*) from app.cliente").fetchone() == (1000,)


def test_lotes_confirmados_um_a_um_passam(clientes: Connection, dba: Connection) -> None:
    limite(dba, 600)
    for inicio in range(1, 1000, 250):
        clientes.execute(LACO.format(inicio=inicio, fim=inicio + 249))
    assert clientes.execute("select count(*) from app.cliente").fetchone() == (0,)


def test_laco_liberado_passa(clientes: Connection, dba: Connection) -> None:
    limite(dba, 600)
    with clientes.transaction():
        clientes.execute("select guarda.liberar('carga de correção, chamado 4821')")
        clientes.execute(LACO.format(inicio=1, fim=1000))


def test_zero_desliga_o_limite_da_transacao(clientes: Connection, dba: Connection) -> None:
    limite(dba, 0)
    clientes.execute(LACO.format(inicio=1, fim=1000))


def test_soma_e_por_tabela(clientes: Connection, dba: Connection) -> None:
    limite(dba, 600)
    clientes.execute("create table app.outra as select g as id from generate_series(1, 500) g")
    with clientes.transaction():
        clientes.execute("delete from app.cliente where id <= 500")
        clientes.execute("delete from app.outra")


def test_limite_maior_da_tabela_ganha_do_limite_da_transacao(
    clientes: Connection, dba: Connection
) -> None:
    limite(dba, 600)
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete) "
        "values ('app', 'cliente', 900)"
    )
    clientes.execute("delete from app.cliente where id <= 900")


def test_delete_e_update_somam_separado(clientes: Connection, dba: Connection) -> None:
    limite(dba, 600)
    with clientes.transaction():
        clientes.execute("update app.cliente set valor = 1 where id <= 500")
        clientes.execute("delete from app.cliente where id <= 500")


def test_comando_desfeito_em_savepoint_nao_conta(clientes: Connection, dba: Connection) -> None:
    limite(dba, 600)
    with clientes.transaction():
        with pytest.raises(ZeroDivisionError), clientes.transaction():
            clientes.execute("delete from app.cliente where id <= 500")
            raise ZeroDivisionError
        clientes.execute("delete from app.cliente where id <= 500")


@pytest.mark.parametrize("lixo", ["abc", "-99999", "1.5", ""])
def test_soma_forjada_nao_quebra_nem_fura(
    clientes: Connection, dba: Connection, lixo: str
) -> None:
    limite(dba, 600)
    oid = clientes.execute("select 'app.cliente'::regclass::oid").fetchone()
    assert oid is not None
    clientes.execute("select set_config(%s, %s, false)", (f"guarda.soma_delete_{oid[0]}", lixo))
    with pytest.raises(RaiseException, match="soma"):
        clientes.execute(LACO.format(inicio=1, fim=1000))
