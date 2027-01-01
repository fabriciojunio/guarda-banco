"""O vigia roda como superusuário sobre tabelas que qualquer um cria."""

from __future__ import annotations

import pytest
from psycopg import Connection
from rearmar import VigiaPostgres

pytestmark = pytest.mark.usefixtures("clientes")


@pytest.fixture
def vigia(conectar) -> VigiaPostgres:
    conexao = conectar()
    conexao.autocommit = False
    return VigiaPostgres(conexao)


def desligar(dba: Connection, comando: str) -> None:
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute(comando)


def achados(vigia: VigiaPostgres) -> set[tuple[str, str]]:
    encontrados = {(a.tipo, a.alvo) for a in vigia.conferir()}
    vigia.conexao.rollback()
    return encontrados


def test_nome_de_tabela_nao_vira_comando_do_superusuario(dba, comum, vigia):
    """Quem cria tabela escolhe o nome. Se o nome entra no SQL do vigia sem
    escape, ele vira comando de superusuário."""
    dba.execute("create table public.x (id int)")
    ataque = 'x" add y int;alter role guarda_teste_comum superuser--'
    nome = ataque.replace('"', '""')
    comum.execute(f'create table app."{nome}" (id int)')
    desligar(dba, f'alter table app."{nome}" disable trigger guarda_conta_delete')

    vigia.corrigir(vigia.conferir())

    (virou_superusuario,) = dba.execute(
        "select rolsuper from pg_roles where rolname = 'guarda_teste_comum'"
    ).fetchone()
    dba.execute("alter role guarda_teste_comum nosuperuser")
    assert not virou_superusuario


@pytest.mark.parametrize("nome", ["com.ponto", "Com Maiúscula", "aspas'simples", "chave{0}%s"])
def test_religa_tabela_de_nome_estranho(dba, comum, vigia, nome):
    comum.execute(f'create table app."{nome.replace("%", "%%")}" (id int)', ())
    desligar(dba, f'alter table app."{nome}" disable trigger all')
    assert ("proteção incompleta", f"app.{nome}") in achados(vigia)
    vigia.corrigir(vigia.conferir())
    assert achados(vigia) == set()


def test_religa_so_a_protecao_e_nao_a_trigger_dos_outros(dba, comum, vigia):
    comum.execute(
        "create function app.nada() returns trigger language plpgsql as 'begin return null; end'"
    )
    comum.execute(
        "create trigger da_aplicacao after insert on app.cliente "
        "for each row execute function app.nada()"
    )
    desligar(dba, "alter table app.cliente disable trigger all")
    vigia.corrigir(vigia.conferir())
    estados = dict(
        dba.execute(
            "select tgname, tgenabled from pg_trigger "
            "where tgrelid = 'app.cliente'::regclass and not tgisinternal"
        ).fetchall()
    )
    assert estados.pop("da_aplicacao") == "D"
    assert set(estados.values()) == {"O"}


@pytest.mark.parametrize("acao", ["disable", "enable replica"])
@pytest.mark.parametrize(
    "trigger", ["guarda_conta_delete", "guarda_conta_update", "guarda_ini_delete"]
)
def test_uma_trigger_a_menos_ja_aparece_sem_protecao(dba, vigia, acao, trigger):
    desligar(dba, f"alter table app.cliente {acao} trigger {trigger}")
    assert dba.execute("select tabela from guarda.sem_protecao").fetchall() == [("cliente",)]
    assert achados(vigia) == {("proteção incompleta", "app.cliente")}


def test_trigger_renomeada_continua_valendo(dba, vigia):
    desligar(dba, "alter trigger guarda_conta_delete on app.cliente rename to outro_nome")
    assert achados(vigia) == set()


def test_reinstalar_nao_deixa_duas_contagens(dba, clientes):
    """Com a trigger renomeada sobrando, cada linha contaria em dobro."""
    desligar(dba, "alter trigger guarda_conta_delete on app.cliente rename to outro_nome")
    dba.execute("select guarda.instalar('app', 'cliente')")
    assert clientes.execute("delete from app.cliente where id <= 400").rowcount == 400
