"""Erro de digitação na configuração não pode derrubar o banco nem abrir a porta."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import CheckViolation, RaiseException


@pytest.mark.parametrize(
    ("chave", "valor"),
    [
        ("limite_delete_padrao", "abc"),
        ("limite_delete_padrao", "-1"),
        ("limite_delete_padrao", ""),
        ("limite_update_padrao", "5 mil"),
        ("limite_update_padrao", "99999999999999"),
        ("registrar_acima_de", "1.5"),
        ("proteger_ddl", "talvez"),
        ("exigir_justificativa", "SIM"),
    ],
)
def test_valor_invalido_e_recusado(dba: Connection, chave: str, valor: str) -> None:
    with pytest.raises(CheckViolation):
        dba.execute("update guarda.config set valor = %s where chave = %s", (valor, chave))


def test_limite_novo_vale_no_comando_seguinte(clientes: Connection, dba: Connection) -> None:
    dba.execute("update guarda.config set valor = '5' where chave = 'limite_delete_padrao'")
    with pytest.raises(RaiseException, match="passou de 5 linhas"):
        clientes.execute("delete from app.cliente where id <= 6")


def test_limite_zero_bloqueia_qualquer_linha(clientes: Connection, dba: Connection) -> None:
    dba.execute("update guarda.config set valor = '0' where chave = 'limite_delete_padrao'")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente where id = 1")


def test_configuracao_apagada_volta_ao_padrao_embutido(
    clientes: Connection, dba: Connection
) -> None:
    dba.execute("delete from guarda.config")
    with pytest.raises(RaiseException, match="passou de 500 linhas"):
        clientes.execute("delete from app.cliente")


def test_configuracao_apagada_continua_exigindo_motivo(
    clientes: Connection, dba: Connection
) -> None:
    dba.execute("delete from guarda.config")
    with pytest.raises(RaiseException, match="15 caracteres"):
        clientes.execute("select guarda.liberar('curto')")
