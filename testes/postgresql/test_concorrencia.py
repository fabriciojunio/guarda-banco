"""Várias sessões na mesma tabela, que é como banco de empresa funciona."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest

pytestmark = pytest.mark.usefixtures("clientes")


@pytest.fixture
def sessoes(conectar, comum):
    """Abre quantas sessões do usuário comum o teste pedir."""
    return lambda quantas: [conectar(comum.info.user) for _ in range(quantas)]


def esperar_bloqueio(dba, conexao) -> None:
    """Volta quando a sessão estiver mesmo parada numa trava."""
    for _ in range(200):
        (parada,) = dba.execute(
            "select cardinality(pg_blocking_pids(%s)) > 0", (conexao.info.backend_pid,)
        ).fetchone()
        if parada:
            return
        time.sleep(0.02)
    pytest.fail("a segunda sessão não chegou a esperar")


def test_cada_sessao_conta_as_suas_linhas(dba, sessoes):
    """Oito pessoas apagando 100 linhas cada não viram um comando de 800."""
    conexoes = sessoes(8)

    def apagar(i: int) -> int:
        return (
            conexoes[i]
            .execute(
                "delete from app.cliente where id between %s and %s", (i * 100 + 1, i * 100 + 100)
            )
            .rowcount
        )

    with ThreadPoolExecutor(8) as grupo:
        assert list(grupo.map(apagar, range(8))) == [100] * 8
    assert dba.execute("select count(*) from app.cliente").fetchone() == (200,)


def test_liberacao_de_uma_sessao_nao_vale_na_outra(sessoes):
    liberada, outra = sessoes(2)
    with liberada.transaction():
        liberada.execute("select guarda.liberar('expurgo combinado, OS-77')")
        with pytest.raises(psycopg.errors.RaiseException, match="GUARDA"):
            outra.execute("delete from app.cliente")
        assert liberada.execute("delete from app.cliente").rowcount == 1000


def test_conta_o_que_sobrou_e_nao_o_que_o_filtro_pegaria(dba, sessoes):
    """A segunda sessão espera a primeira. Quando destrava, 300 das 600 linhas
    já não existem: contar 600 bloquearia um comando que está dentro do limite."""
    primeira, segunda = sessoes(2)
    with ThreadPoolExecutor(1) as grupo:
        with primeira.transaction():
            primeira.execute("delete from app.cliente where id <= 300")
            espera = grupo.submit(segunda.execute, "delete from app.cliente where id <= 600")
            esperar_bloqueio(dba, segunda)
        assert espera.result(timeout=10).rowcount == 300


def test_bloqueio_solta_as_travas_na_hora(dba, sessoes):
    """Quem levou o bloqueio não pode segurar as linhas dos outros."""
    bloqueada, vizinha = sessoes(2)
    with pytest.raises(psycopg.errors.RaiseException, match="GUARDA"):
        bloqueada.execute("delete from app.cliente")
    vizinha.execute("set lock_timeout = '1s'")
    assert vizinha.execute("update app.cliente set valor = 1 where id = 1").rowcount == 1


def test_limite_novo_vale_no_meio_da_transacao_aberta(dba, sessoes):
    (aberta,) = sessoes(1)
    with pytest.raises(psycopg.errors.RaiseException, match="GUARDA"), aberta.transaction():
        assert aberta.execute("delete from app.cliente where id <= 50").rowcount == 50
        dba.execute(
            "insert into guarda.politica (esquema, tabela, limite_delete) values ('app', 'cliente', 10)"
        )
        aberta.execute("delete from app.cliente where id between 51 and 100")
