"""O rastro precisa dizer a verdade sobre quem fez o quê."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from psycopg import Connection

USUARIO_COMUM = "guarda_teste_comum"  # criado em conftest.py
MOTIVO = "expurgo de teste, chamado 4821"


def ultimo(dba: Connection) -> dict:
    cursor = dba.execute("select * from guarda.evento order by id desc limit 1")
    linha = cursor.fetchone()
    assert linha is not None, "nenhum evento registrado"
    assert cursor.description is not None
    return dict(zip([c.name for c in cursor.description], linha, strict=True))


def liberar_e_apagar(conexao: Connection) -> None:
    with conexao.transaction():
        conexao.execute("select guarda.liberar(%s)", (MOTIVO,))
        conexao.execute("delete from app.cliente")


def test_operacao_liberada_guarda_linhas_motivo_e_autor(
    clientes: Connection, dba: Connection
) -> None:
    liberar_e_apagar(clientes)
    evento = ultimo(dba)
    assert evento["resultado"] == "liberado"
    assert evento["comando"] == "DELETE"
    assert (evento["esquema"], evento["tabela"]) == ("app", "cliente")
    assert evento["linhas"] == 1000
    assert evento["justificativa"] == MOTIVO
    assert evento["usuario"] == USUARIO_COMUM


def test_usuario_efetivo_e_quem_rodou_e_nao_o_dono_do_guarda(
    clientes: Connection, dba: Connection
) -> None:
    liberar_e_apagar(clientes)
    assert ultimo(dba)["usuario_efetivo"] == USUARIO_COMUM


def test_usuario_efetivo_acompanha_o_set_role(
    conectar: Callable[..., Connection], clientes: Connection, dba: Connection
) -> None:
    conexao = conectar()
    conexao.execute(f"set role {USUARIO_COMUM}")
    liberar_e_apagar(conexao)
    evento = ultimo(dba)
    assert evento["usuario"] != USUARIO_COMUM
    assert evento["usuario_efetivo"] == USUARIO_COMUM


def test_operacao_grande_dentro_do_limite_tambem_deixa_rastro(
    clientes: Connection, dba: Connection
) -> None:
    clientes.execute("delete from app.cliente where id <= 150")
    evento = ultimo(dba)
    assert (evento["resultado"], evento["linhas"]) == ("permitido", 150)


def test_operacao_pequena_nao_vira_ruido(clientes: Connection, dba: Connection) -> None:
    clientes.execute("delete from app.cliente where id = 1")
    total = dba.execute("select count(*) from guarda.evento where comando = 'DELETE'").fetchone()
    assert total == (0,)


def test_rollback_leva_o_evento_junto(clientes: Connection, dba: Connection) -> None:
    with pytest.raises(ZeroDivisionError), clientes.transaction():
        clientes.execute("select guarda.liberar(%s)", (MOTIVO,))
        clientes.execute("delete from app.cliente")
        raise ZeroDivisionError
    total = dba.execute("select count(*) from guarda.evento where comando = 'DELETE'").fetchone()
    assert total == (0,)


@pytest.mark.parametrize(
    "comando",
    [
        "delete from guarda.evento",
        "update guarda.evento set usuario = 'outra pessoa'",
        "insert into guarda.evento (resultado, comando, usuario, usuario_efetivo) "
        "values ('permitido', 'DELETE', 'outra', 'outra')",
        "insert into guarda.politica (esquema, tabela, ativo) values ('app', 'cliente', false)",
        "update guarda.config set valor = '999999'",
    ],
)
def test_usuario_comum_nao_mexe_na_auditoria_nem_na_politica(
    clientes: Connection, comando: str
) -> None:
    with pytest.raises(Exception, match="permission denied"):
        clientes.execute(comando)


def test_usuario_comum_nao_le_a_auditoria_dos_outros(clientes: Connection) -> None:
    for alvo in ("guarda.evento", "guarda.painel_30d"):
        with pytest.raises(Exception, match="permission denied"):
            clientes.execute(f"select * from {alvo}")


def test_usuario_comum_ve_os_proprios_eventos(clientes: Connection, dba: Connection) -> None:
    dba.execute("create table public.alheia as select generate_series(1, 200) as id")
    dba.execute("delete from public.alheia")
    liberar_e_apagar(clientes)
    linhas = clientes.execute("select tabela, justificativa from guarda.meus_eventos").fetchall()
    assert linhas == [("cliente", MOTIVO)]
