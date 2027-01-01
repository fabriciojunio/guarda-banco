"""O que dá para garantir no MySQL, que não tem trigger de DDL."""

from __future__ import annotations

import pymysql
import pytest
import repositorio as repo
from rearmar import VigiaMySQL

MOTIVO = "expurgo de teste, chamado 4821"


def adotar(abrir) -> None:
    vigia = VigiaMySQL(abrir())
    vigia.corrigir(vigia.conferir())
    assert vigia.conferir() == []


def um(cur, sql: str, *parametros):
    cur.execute(sql, parametros)
    return cur.fetchone()[0]


def barrado(cur, sql: str) -> None:
    with pytest.raises(pymysql.MySQLError, match="GUARDA"):
        cur.execute(sql)


@pytest.mark.parametrize(
    "nome",
    ["com.ponto", "com`crase", "aspas'simples", "x`; drop table loja.cliente; -- x", "100%s"],
)
def test_tabela_de_nome_hostil_e_adotada_sem_rodar_o_nome(dba, abrir, nome):
    alvo = "`" + nome.replace("`", "``") + "`"
    dba.execute(f"create table loja.{alvo} (id int primary key)")
    dba.execute(f"insert into loja.{alvo} select id from loja.cliente".replace("%", "%%"), ())
    adotar(abrir)
    assert um(dba, "select count(*) from loja.cliente") == 1000
    barrado(dba, f"delete from loja.{alvo} where id > 0")


def test_gerador_escapa_o_nome(dba):
    """A saída de guarda.gerar() é canalizada para uma conta de administrador."""
    dba.execute("create table loja.`x``; drop table loja.cliente; -- x` (id int primary key)")
    dba.execute("call guarda.gerar('loja')")
    instrucoes = [linha[0] for linha in dba.fetchall()]
    dba.nextset()
    assert len(instrucoes) == 8
    for instrucao in instrucoes:
        dba.execute(instrucao)
    assert um(dba, "select count(*) from guarda.sem_protecao where esquema = 'loja'") == 0
    assert um(dba, "select count(*) from loja.cliente") == 1000


def test_metade_das_triggers_conta_como_sem_protecao(dba, abrir):
    adotar(abrir)
    dba.execute("drop trigger loja.guarda_upd_cliente")
    assert um(dba, "select tabela from guarda.sem_protecao where esquema = 'loja'") == "cliente"
    adotar(abrir)
    barrado(dba, "update loja.cliente set valor = 1 where id > 0")


def test_operador_trabalha_e_e_barrado_acima_do_limite(dba, abrir, operador):
    adotar(abrir)
    operador.execute("delete from loja.cliente where id <= 300")
    barrado(operador, "update loja.cliente set valor = 1 where id > 0")
    assert um(dba, "select count(*) from loja.cliente") == 700
    assert um(dba, "select usuario from guarda.evento").startswith("operador_teste@")


def test_operador_libera_com_motivo(dba, abrir, operador):
    adotar(abrir)
    operador.execute("call guarda.liberar(%s)", (MOTIVO,))
    operador.nextset()
    operador.execute("delete from loja.cliente where id > 0")
    assert um(dba, "select count(*) from loja.cliente") == 0
    assert um(dba, "select justificativa from guarda.evento") == MOTIVO


@pytest.mark.parametrize(
    "comando",
    [
        "truncate table loja.cliente",
        "drop table loja.cliente",
        "drop trigger loja.guarda_del_cliente",
        "insert into guarda.evento (resultado, comando) values ('liberado', 'falso')",
        "delete from guarda.evento where id > 0",
        "select * from guarda.evento",
        "update guarda.config set valor = '999999' where chave = 'limite_delete_padrao'",
    ],
)
def test_operador_nao_alcanca_o_que_desliga_a_protecao(abrir, operador, comando):
    adotar(abrir)
    with pytest.raises(pymysql.MySQLError, match="denied"):
        operador.execute(comando)


def test_painel_desativa_e_reativa_de_verdade(dba, abrir):
    adotar(abrir)
    painel = repo.RepositorioMySQL(abrir())
    painel.salvar_tabela("loja", "cliente", False, None, None, MOTIVO, "maria")
    dba.execute("delete from loja.cliente where id <= 600")
    painel.salvar_tabela("loja", "cliente", True, 10, 10, MOTIVO, "maria")
    barrado(dba, "delete from loja.cliente where id > 0")
    painel.salvar_config("limite_delete_padrao", "500", MOTIVO, "maria")
    assert [t.protegida for t in painel.tabelas()] == [True]
    assert painel.eventos()[0].usuario == "maria"


def test_politica_de_tabela_que_nao_existe_aparece_como_orfa(dba):
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) "
        "values ('loja', 'cliente', 1), ('loja', 'carga', 0)"
    )
    dba.execute("select tabela, ativo from guarda.politica_orfa")
    assert dba.fetchall() == (("carga", 0),)
