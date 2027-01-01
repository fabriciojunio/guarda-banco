"""O contador vive em variável de sessão, então não pode confiar nela."""

from __future__ import annotations

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException


@pytest.mark.parametrize("nivel", ["0", "1", "5"])
@pytest.mark.parametrize("linhas", ["-100000", "0"])
def test_contador_preparado_antes_do_comando_nao_fura(
    clientes: Connection, nivel: str, linhas: str
) -> None:
    clientes.execute(f"set guarda.nivel_delete = '{nivel}'")
    clientes.execute(f"set guarda.linhas_delete = '{linhas}'")
    with pytest.raises(RaiseException):
        clientes.execute("delete from app.cliente")


def test_contador_alto_nao_trava_comando_pequeno(clientes: Connection) -> None:
    clientes.execute("set guarda.nivel_delete = '3'")
    clientes.execute("set guarda.linhas_delete = '900'")
    clientes.execute("delete from app.cliente where id = 1")


def test_lixo_no_contador_nao_derruba_o_comando(clientes: Connection) -> None:
    clientes.execute("set guarda.linhas_delete = 'abc'")
    clientes.execute("delete from app.cliente where id = 1")


def test_contador_negativo_dentro_de_gatilho_tambem_nao_fura(comum: Connection) -> None:
    comum.execute("create table app.gatilho (id int)")
    comum.execute("create table app.alvo (id int)")
    comum.execute("insert into app.alvo select generate_series(1, 1000)")
    comum.execute(
        """create function app.limpar() returns trigger language plpgsql as $$
           begin
               perform set_config('guarda.linhas_delete', '-100000', true);
               delete from app.alvo;
               return null;
           end $$"""
    )
    comum.execute(
        "create trigger t after insert on app.gatilho "
        "for each row execute function app.limpar()"
    )
    with pytest.raises(RaiseException):
        comum.execute("insert into app.gatilho values (1)")


def test_cascata_soma_pai_e_filhos(comum: Connection) -> None:
    comum.execute("create table app.pai (id int primary key)")
    comum.execute("create table app.filho (pai int references app.pai on delete cascade)")
    comum.execute("insert into app.pai select generate_series(1, 200)")
    comum.execute("insert into app.filho select 1 + g % 200 from generate_series(1, 800) g")
    with pytest.raises(RaiseException, match="app.filho"):
        comum.execute("delete from app.pai")


def test_comandos_seguidos_na_mesma_transacao_contam_separado(clientes: Connection) -> None:
    with clientes.transaction():
        clientes.execute("delete from app.cliente where id <= 400")
        clientes.execute("delete from app.cliente where id <= 800")
