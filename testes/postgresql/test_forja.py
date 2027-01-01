"""Quem conhece o guarda por dentro não pode fingir que tem autorização."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException

MOTIVO = "expurgo de teste, chamado 4821"


def test_liberacao_legitima_passa(clientes: Connection) -> None:
    with clientes.transaction():
        clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        clientes.execute("delete from app.cliente")


@pytest.mark.parametrize("valor", ["sim", "true", "1", "0" * 64])
def test_set_direto_nao_libera(clientes: Connection, valor: str) -> None:
    clientes.execute(f"set guarda.liberado = '{valor}'")
    clientes.execute("set guarda.motivo = 'inventei este motivo agora'")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_liberacao_copiada_nao_vale_em_outra_transacao(clientes: Connection) -> None:
    with clientes.transaction():
        clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        linha = clientes.execute("select current_setting('guarda.liberado')").fetchone()
        assert linha is not None
    clientes.execute(f"set guarda.liberado = '{linha[0]}'")
    clientes.execute(f"set guarda.motivo = '{MOTIVO}'")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_trocar_o_motivo_invalida_a_liberacao(clientes: Connection) -> None:
    with pytest.raises(RaiseException), clientes.transaction():
        clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        clientes.execute("set local guarda.motivo = 'outro motivo, mais bonito'")
        clientes.execute("delete from app.cliente")


def test_usuario_comum_nao_forja_modo_manutencao(clientes: Connection) -> None:
    clientes.execute("set guarda.manutencao = 'sim'")
    with pytest.raises(RaiseException, match="própria proteção"):
        clientes.execute("drop trigger guarda_conta_delete on app.cliente")


def test_usuario_comum_nao_entra_em_manutencao(clientes: Connection) -> None:
    with pytest.raises(Exception, match="permission denied|superusuário"):
        clientes.execute("select guarda.manutencao()")


def test_usuario_comum_nao_le_o_segredo(clientes: Connection) -> None:
    with pytest.raises(Exception, match="permission denied"):
        clientes.execute("select * from guarda.segredo")
    with pytest.raises(Exception, match="permission denied"):
        clientes.execute("select guarda.assinar('liberacao', 'x')")


def test_superusuario_entra_em_manutencao_e_mexe_no_guarda(dba: Connection) -> None:
    dba.execute("create table public.avulsa (id int)")
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute("drop trigger guarda_conta_delete on public.avulsa")
    with pytest.raises(RaiseException):
        dba.execute("drop trigger guarda_conta_update on public.avulsa")
