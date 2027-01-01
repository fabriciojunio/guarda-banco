"""Precisa de GUARDA_MYSQL_DSN: um MySQL de TESTE com as etapas 1 a 3
instaladas e uma conta de administrador."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator

import pytest
import repositorio as repo

try:
    import pymysql
except ImportError:  # sem o driver, a pasta inteira fica de fora
    collect_ignore_glob = ["test_*.py"]

USUARIO = "operador_teste"
SENHA = "so-para-o-teste"  # conta criada e apagada aqui dentro


@pytest.fixture
def dsn() -> str:
    valor = os.environ.get("GUARDA_MYSQL_DSN")
    if not valor:
        pytest.skip("defina GUARDA_MYSQL_DSN com um MySQL de teste")
    return valor


@pytest.fixture
def abrir(dsn: str) -> Iterator[Callable[[], pymysql.Connection]]:
    abertas = []

    def nova() -> pymysql.Connection:
        abertas.append(repo.RepositorioMySQL.conectar(dsn).conexao)
        return abertas[-1]

    yield nova
    for conexao in abertas:
        conexao.close()


@pytest.fixture
def dba(abrir) -> Iterator[pymysql.cursors.Cursor]:
    conexao = abrir()
    conexao.autocommit(True)
    cur = conexao.cursor()
    limpar(cur)
    cur.execute("set session cte_max_recursion_depth = 2000, sql_safe_updates = 0")
    cur.execute("create database loja")
    cur.execute("create table loja.cliente (id int primary key, valor int not null)")
    cur.execute(
        "insert into loja.cliente with recursive n (i) as "
        "(select 1 union all select i + 1 from n where i < 1000) select i, 0 from n"
    )
    cur.execute(f"create user {USUARIO} identified by '{SENHA}'")
    cur.execute("create role if not exists app_escrita")
    yield cur
    limpar(cur)


def limpar(cur) -> None:
    cur.execute("drop database if exists loja")
    cur.execute(f"drop user if exists {USUARIO}")
    cur.execute("delete from guarda.evento where id > 0")
    cur.execute("delete from guarda.politica where esquema <> ''")


@pytest.fixture
def operador(dba, dsn: str) -> Iterator[pymysql.cursors.Cursor]:
    """Conta com os mesmos privilégios que 04-privilegios.sql dá a app_escrita."""
    porta = dict(p.split("=", 1) for p in dsn.split())["port"]
    with open("mysql/04-privilegios.sql", encoding="utf-8") as arquivo:
        linhas = [linha for linha in arquivo if not linha.startswith("--")]
    for comando in "".join(linhas).split(";"):
        if comando.strip().startswith(("CREATE ROLE", "GRANT", "REVOKE")):
            dba.execute(comando)
    dba.execute(f"grant app_escrita to {USUARIO}")
    dba.execute(f"set default role all to {USUARIO}")
    conexao = pymysql.connect(
        host="127.0.0.1", port=int(porta), user=USUARIO, password=SENHA, autocommit=True
    )
    yield conexao.cursor()
    conexao.close()
