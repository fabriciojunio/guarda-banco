"""Papel de administrador e a receita de papéis do 05-papeis.sql."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from psycopg import Connection
from psycopg.errors import RaiseException

RAIZ = Path(__file__).resolve().parents[2]


@pytest.fixture
def papel(admin: Connection) -> Iterator[Callable[[str], str]]:
    """Papel vale para o servidor inteiro, então cada teste cria e apaga os seus."""
    criados: list[str] = []

    def criar(opcoes: str = "") -> str:
        nome = f"guarda_papel_{uuid.uuid4().hex[:8]}"
        admin.execute(f"create role {nome} {opcoes}")
        criados.append(nome)
        return nome

    yield criar
    for nome in reversed(criados):
        admin.execute(f"drop role if exists {nome}")


def usar_como_admin(dba: Connection, nome: str) -> None:
    dba.execute("update guarda.config set valor = %s where chave = 'papel_admin'", (nome,))


def test_superusuario_fora_do_papel_tambem_e_barrado(
    dba: Connection, papel: Callable[[str], str]
) -> None:
    usar_como_admin(dba, papel(""))
    dba.execute("create table public.folha (id int)")
    with pytest.raises(RaiseException, match="DROP TABLE"):
        dba.execute("drop table public.folha")


def test_membro_do_papel_faz_ddl_e_deixa_rastro(
    conectar: Callable[..., Connection], dba: Connection, papel: Callable[[str], str]
) -> None:
    administradores = papel("")
    usar_como_admin(dba, administradores)
    pessoa = papel(f"login superuser in role {administradores}")
    conexao = conectar(pessoa)
    conexao.execute("create table public.folha (id int)")
    conexao.execute("drop table public.folha")
    evento = dba.execute(
        "select comando, usuario from guarda.evento order by id desc limit 1"
    ).fetchone()
    assert evento == ("DROP TABLE", pessoa)


def test_participacao_indireta_no_papel_tambem_vale(
    conectar: Callable[..., Connection], dba: Connection, papel: Callable[[str], str]
) -> None:
    administradores = papel("")
    time = papel(f"in role {administradores}")
    pessoa = papel(f"login superuser in role {time}")
    usar_como_admin(dba, administradores)
    conexao = conectar(pessoa)
    conexao.execute("create table public.folha (id int)")
    conexao.execute("drop table public.folha")


def test_receita_de_papeis_executa_inteira(dba: Connection) -> None:
    """Roda o arquivo de verdade, desfazendo no fim porque papel é do servidor."""
    texto = (RAIZ / "postgresql" / "05-papeis.sql").read_text(encoding="utf-8")
    if dba.info.server_version < 150000:
        texto = re.sub(r"\\if .*?\\endif", "", texto, flags=re.DOTALL)
    texto = re.sub(r"^.*\\gset$|^\\.*$", "", texto, flags=re.MULTILINE)
    texto = texto.replace(':"esquema"', "public")
    dba.execute("begin")
    dba.execute(texto)
    dba.execute("rollback")
