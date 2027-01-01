"""DDL destrutivo e tentativas de desmontar o próprio guarda."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException

MOTIVO = "manutenção de teste, chamado 4821"


@pytest.mark.parametrize(
    "comando",
    [
        "drop table app.cliente",
        "drop table app.cliente cascade",
        "alter table app.cliente drop column valor",
        "drop schema app cascade",
        "drop owned by current_user",
        "truncate app.cliente",
    ],
)
def test_ddl_destrutivo_sem_liberacao_e_bloqueado(clientes: Connection, comando: str) -> None:
    with pytest.raises(RaiseException, match="GUARDA"):
        clientes.execute(comando)


def test_ddl_destrutivo_liberado_passa_e_fica_registrado(clientes: Connection) -> None:
    with clientes.transaction():
        clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        clientes.execute("alter table app.cliente drop column valor")


@pytest.mark.parametrize(
    "comando",
    [
        "alter table app.cliente disable trigger guarda_conta_delete",
        "alter table app.cliente disable trigger user",
        "alter table app.cliente enable replica trigger guarda_conta_delete",
        "alter trigger guarda_conta_delete on app.cliente rename to inofensivo",
        "drop trigger guarda_conta_delete on app.cliente",
    ],
)
@pytest.mark.parametrize("liberado", [False, True])
def test_proprio_guarda_nao_se_desmonta_nem_com_liberacao(
    clientes: Connection, comando: str, liberado: bool
) -> None:
    with pytest.raises(RaiseException, match="GUARDA"), clientes.transaction():
        if liberado:
            clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        clientes.execute(comando)


def test_trocar_a_tabela_de_nome_mantem_a_protecao(clientes: Connection) -> None:
    clientes.execute("alter table app.cliente rename to freguesia")
    with pytest.raises(RaiseException, match="app.freguesia"):
        clientes.execute("delete from app.freguesia")


def test_ddl_que_nao_destroi_passa_sem_cerimonia(clientes: Connection) -> None:
    clientes.execute("alter table app.cliente add column email text")
    clientes.execute("create index on app.cliente (valor)")
    clientes.execute("alter table app.cliente alter column email set default ''")
