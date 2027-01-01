"""Quem já usa a versão 1 atualiza rodando as etapas de novo por cima."""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from conftest import ETAPAS, RAIZ, _conectar, _derrubar
from psycopg import Connection

VERSAO_1 = "67e09cf"


def etapa_da_versao_1(nome: str) -> str:
    saida = subprocess.run(
        ["git", "show", f"{VERSAO_1}:postgresql/{nome}.sql"],
        cwd=RAIZ,
        capture_output=True,
        check=False,
    )
    if saida.returncode:
        pytest.skip("precisa do histórico completo do git")
    return saida.stdout.decode("utf-8")


@pytest.fixture
def banco(admin: Connection) -> Iterator[Connection]:
    """Banco na versão 1, com a tabela protegida e a configuração mexida."""
    nome = f"guarda_v1_{uuid.uuid4().hex[:8]}"
    etapas = [etapa_da_versao_1(etapa) for etapa in ETAPAS]
    admin.execute(f"create database {nome}")
    with _conectar(nome) as conexao:
        for etapa in etapas:
            conexao.execute(etapa)
        conexao.execute("create table cliente (id int)")
        conexao.execute("insert into cliente select g from generate_series(1, 1000) g")
        conexao.execute(
            "insert into guarda.politica (esquema, tabela, limite_delete) "
            "values ('public', 'cliente', 300)"
        )
        conexao.execute(
            "update guarda.config set valor = '700' where chave = 'limite_update_padrao'"
        )
        with conexao.transaction():
            conexao.execute("select guarda.liberar('expurgo combinado, OS-1')")
            conexao.execute("delete from cliente where id > 600")
        yield conexao
    _derrubar(admin, nome)


def atualizar(conexao: Connection) -> None:
    for etapa in ETAPAS:
        conexao.execute((RAIZ / "postgresql" / f"{etapa}.sql").read_text(encoding="utf-8"))


def test_nada_do_que_a_pessoa_configurou_se_perde(banco):
    atualizar(banco)
    assert banco.execute("select tabela, limite_delete from guarda.politica").fetchall() == [
        ("cliente", 300)
    ]
    assert banco.execute("select guarda.num_config('limite_update_padrao', 0)").fetchone() == (700,)
    assert banco.execute("select linhas, justificativa from guarda.evento").fetchall() == [
        (400, "expurgo combinado, OS-1")
    ]


def test_tabela_ja_protegida_continua_sem_reinstalar(banco):
    atualizar(banco)
    with pytest.raises(psycopg.errors.RaiseException, match="passou de 300 linhas"):
        banco.execute("delete from cliente")


def test_liberacao_forjada_para_de_funcionar(banco):
    """A falha da versão 1, provada nela e fechada na atualização."""

    def forjar() -> int:
        with banco.transaction(force_rollback=True):
            banco.execute("set local guarda.liberado = 'sim'")
            banco.execute("set local guarda.motivo = 'não pedi a ninguém'")
            return banco.execute("delete from cliente").rowcount

    assert forjar() == 600
    atualizar(banco)
    with pytest.raises(psycopg.errors.RaiseException, match="GUARDA"):
        forjar()


def test_tabela_que_a_versao_1_nao_via_entra_na_conferencia(banco):
    banco.execute("create table copia as select * from cliente")
    atualizar(banco)
    assert banco.execute("select tabela from guarda.sem_protecao").fetchall() == [("copia",)]
    banco.execute("select guarda.instalar_esquema('public')")
    assert banco.execute("select count(*) from guarda.sem_protecao").fetchone() == (0,)
