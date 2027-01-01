"""Os mesmos ataques do PostgreSQL, com os comandos do SQL Server."""

from __future__ import annotations

import pyodbc
import pytest
import repositorio as repo
from rearmar import VigiaSQLServer

MOTIVO = "expurgo de teste, chamado 4821"


def linhas(conexao) -> int:
    return conexao.execute("select count(*) from app.cliente").fetchval()


def barrado(conexao, comando: str, *parametros) -> None:
    with pytest.raises(pyodbc.Error, match="GUARDA"):
        # erro de trigger pode vir depois do primeiro resultado, e o pyodbc
        # só o levanta quando se pede o próximo
        cursor = conexao.execute(comando, *parametros)
        while cursor.nextset():
            pass


def eventos(dba) -> list[tuple]:
    return [
        tuple(linha)
        for linha in dba.execute(
            "select resultado, comando, usuario_efetivo from guarda.evento order by id"
        )
    ]


def test_bloqueia_acima_do_limite_e_deixa_rastro(dba, comum):
    barrado(comum, "delete from app.cliente")
    assert linhas(dba) == 1000
    assert eventos(dba) == [("bloqueado", "DELETE", "operador_teste")]


def test_exatamente_no_limite_passa(dba, comum):
    assert comum.execute("delete from app.cliente where id <= 500").rowcount == 500
    dba.execute("insert into app.cliente (id, valor) values (1, 0)")
    barrado(comum, "update app.cliente set valor = 1")


def test_liberacao_destrava_com_motivo(dba, comum):
    comum.execute("exec guarda.liberar ?", MOTIVO)
    comum.execute("delete from app.cliente")
    assert linhas(dba) == 0
    motivo = dba.execute("select justificativa from guarda.evento where comando = 'DELETE'")
    assert motivo.fetchval() == MOTIVO


@pytest.mark.parametrize("valor", ["cast('2099-01-01' as datetime2(3))", "N'2099-01-01'"])
def test_liberacao_forjada_na_sessao_nao_vale(comum, valor):
    """SESSION_CONTEXT aceita escrita de qualquer usuário."""
    comum.execute(
        f"declare @v sql_variant = {valor}; "
        "exec sp_set_session_context N'guarda_liberado_ate', @v; "
        "exec sp_set_session_context N'guarda_motivo', N'motivo inventado aqui'"
    )
    barrado(comum, "delete from app.cliente")


def test_prazo_esticado_invalida_a_assinatura(comum):
    comum.execute("exec guarda.liberar ?", MOTIVO)
    comum.execute(
        "declare @v datetime2(3) = '2099-01-01'; "
        "exec sp_set_session_context N'guarda_liberado_ate', @v"
    )
    barrado(comum, "delete from app.cliente")


def test_motivo_trocado_depois_invalida_a_assinatura(comum):
    comum.execute("exec guarda.liberar ?", MOTIVO)
    comum.execute("exec sp_set_session_context N'guarda_motivo', N'outro motivo qualquer'")
    barrado(comum, "delete from app.cliente")


@pytest.mark.parametrize(
    "comando",
    [
        "select valor from guarda.segredo",
        "select guarda.assinar('manutencao', N'')",
        "exec guarda.manutencao 1",
        "exec guarda.desinstalar 'app', 'cliente'",
        "update guarda.config set valor = '999999'",
        "delete from guarda.evento",
    ],
)
def test_operador_nao_alcanca_o_que_desliga_a_protecao(comum, comando):
    with pytest.raises(pyodbc.Error, match="denied"):
        comum.execute(comando).fetchall()


def test_manutencao_forjada_nao_abre_o_ddl(dba):
    dba.execute("declare @v int = 1; exec sp_set_session_context N'guarda_manutencao', @v")
    barrado(dba, "drop table app.cliente")


@pytest.mark.parametrize(
    "comando",
    [
        "drop table app.cliente",
        "alter table app.cliente drop column nota",
        "ALTER TABLE app.cliente DROP/**/COLUMN nota",
        "drop trigger app.guarda_dml_cliente",
        "alter table app.cliente disable trigger all",
        "drop trigger guarda_ddl on database",
        "drop trigger guarda_ddl_reserva on database",
        "alter trigger guarda_ddl on database for drop_table as return",
        "exec sp_rename 'app.guarda_dml_cliente', 'outro_nome'",
        "alter trigger app.guarda_dml_cliente on app.cliente after delete as return",
        "alter function guarda.esta_liberado() returns bit as begin return 1 end",
        "alter procedure guarda.registrar as return",
    ],
)
def test_dba_distraido_nao_desmonta_a_protecao(dba, comando):
    barrado(dba, comando)
    barrado(dba, "delete from app.cliente")


def test_funcao_do_guarda_nao_sai(dba):
    """Aqui quem falha é a própria trigger, por não achar a função. O efeito
    é o mesmo: a transação volta e a função continua lá."""
    with pytest.raises(pyodbc.Error):
        cursor = dba.execute("drop function guarda.esta_liberado")
        while cursor.nextset():
            pass
    barrado(dba, "delete from app.cliente")


def test_coluna_com_drop_no_nome_nao_e_confundida(dba):
    dba.execute("alter table app.cliente add dropbox_column int null")


def test_select_into_funciona_e_o_vigia_adota_depois(dba, abrir):
    """Criar a trigger no meio do SELECT INTO derruba o comando (erro 539)."""
    dba.execute("select * into app.copia from app.cliente")
    assert dba.execute("select tabela from guarda.sem_protecao").fetchval() == "copia"
    conexao = abrir()
    conexao.autocommit = False
    vigia = VigiaSQLServer(conexao)
    vigia.corrigir(vigia.conferir())
    barrado(dba, "delete from app.copia")


def test_tabela_de_nome_hostil_e_adotada_sem_rodar_o_nome(dba):
    nome = "x]'; drop table app.cliente; --"
    dba.execute(f"create table app.[{nome.replace(']', ']]')}] (id int)")
    assert dba.execute("select count(*) from guarda.sem_protecao").fetchval() == 0
    assert linhas(dba) == 1000


def test_trigger_desligada_conta_como_sem_protecao(dba):
    desligar(dba)
    assert dba.execute("select tabela from guarda.sem_protecao").fetchval() == "cliente"


def desligar(dba) -> None:
    dba.execute("exec guarda.manutencao 1")
    dba.execute("disable trigger app.guarda_dml_cliente on app.cliente")
    dba.execute("exec guarda.manutencao 0")


def test_vigia_religa_o_que_foi_desligado(dba, abrir):
    desligar(dba)
    conexao = abrir()
    conexao.autocommit = False
    vigia = VigiaSQLServer(conexao)
    achados = vigia.conferir()
    assert [a.partes for a in achados] == [("app", "cliente")]
    vigia.corrigir(achados)
    vigia.registrar(achados, corrigiu=True)
    assert vigia.conferir() == []
    conexao.commit()
    barrado(dba, "delete from app.cliente")


def test_painel_desativa_e_reativa_de_verdade(dba, abrir):
    conexao = abrir()
    conexao.autocommit = False
    painel = repo.RepositorioSQLServer(conexao)
    painel.salvar_tabela("app", "cliente", False, None, None, MOTIVO, "maria")
    assert dba.execute("delete from app.cliente where id <= 600").rowcount == 600
    painel.salvar_tabela("app", "cliente", True, 10, 10, MOTIVO, "maria")
    barrado(dba, "delete from app.cliente")
    painel.salvar_config("limite_delete_padrao", "500", MOTIVO, "maria")
    assert [t.protegida for t in painel.tabelas()] == [True]
    assert painel.eventos()[0].usuario == "maria"


def test_politica_de_tabela_que_nao_existe_aparece_como_orfa(dba):
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) "
        "values ('app', 'cliente', 1), ('app', 'carga', 0), ('app', 'nome com ] colchete', 1)"
    )
    orfas = dba.execute("select tabela, ativo from guarda.politica_orfa order by tabela").fetchall()
    assert [tuple(linha) for linha in orfas] == [("carga", False), ("nome com ] colchete", True)]
