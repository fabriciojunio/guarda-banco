"""O painel ligado num PostgreSQL de verdade, do jeito que fica em uso:
aberto o dia inteiro, com várias abas e gente errando no meio."""

from __future__ import annotations

import threading

import pytest
import repositorio as repo

MOTIVO = "ajuste combinado com o time, OS-1"

pytestmark = pytest.mark.usefixtures("clientes")


@pytest.fixture
def painel(conectar) -> repo.RepositorioPostgres:
    conexao = conectar()
    conexao.autocommit = False
    return repo.RepositorioPostgres(conexao)


def salvar(painel, tabela="cliente", esquema="app", ativo=True, limite=10):
    painel.salvar_tabela(esquema, tabela, ativo, limite, None, MOTIVO, "maria")


def estado_da_conexao(dba, painel) -> str:
    return dba.execute(
        "select state from pg_stat_activity where pid = %s", (painel.conexao.info.backend_pid,)
    ).fetchone()[0]


def test_ler_nao_deixa_transacao_aberta(dba, painel):
    """Painel esquecido aberto segurava o vacuum do banco inteiro."""
    painel.config(), painel.tabelas(), painel.eventos()
    assert estado_da_conexao(dba, painel) == "idle"


def test_recusa_no_meio_nao_deixa_transacao_aberta(dba, painel):
    with pytest.raises(repo.ErroDeUso):
        painel.salvar_config("exigir_performance_schema", "sim", MOTIVO, "maria")
    assert estado_da_conexao(dba, painel) == "idle"


def test_erro_do_banco_nao_inutiliza_o_painel(dba, painel):
    """Antes, um erro deixava a conexão abortada até reiniciar o processo."""
    dba.execute("alter table guarda.politica add constraint so_teste check (limite_delete <> 7)")
    with pytest.raises(Exception, match="so_teste"):
        salvar(painel, limite=7)
    salvar(painel, limite=8)
    assert painel.tabelas()[0].limite_delete == 8


def test_abas_ao_mesmo_tempo_nao_misturam_transacao(painel):
    """O servidor atende cada aba numa linha, e a conexão é uma só."""
    erros: list[BaseException] = []

    def aba(numero: int) -> None:
        try:
            for _ in range(5):
                painel.tabelas()
                salvar(painel, limite=numero + 1)
        except BaseException as erro:
            erros.append(erro)

    abas = [threading.Thread(target=aba, args=(n,)) for n in range(6)]
    for linha in abas:
        linha.start()
    for linha in abas:
        linha.join()
    assert erros == []
    assert len(painel.eventos(500)) == 30


def test_tabela_que_nao_existe_e_recusada(dba, painel):
    """Com o nome errado a tela dizia "ok" e a tabela certa seguia como estava."""
    with pytest.raises(repo.ErroDeUso, match="não existe"):
        salvar(painel, tabela="clientes")
    assert dba.execute("select count(*) from guarda.politica").fetchone() == (0,)


@pytest.mark.parametrize("comando", ["disable trigger guarda_conta_delete", "disable trigger all"])
def test_trigger_desativada_aparece_como_desprotegida(dba, painel, comando):
    assert painel.tabelas()[0].protegida
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute(f"alter table app.cliente {comando}")
    assert not painel.tabelas()[0].protegida


def test_config_global_de_transacao_pode_ser_ajustada(painel):
    painel.salvar_config("limite_transacao_padrao", "8000", MOTIVO, "maria")
    assert painel.config()["limite_transacao_padrao"] == "8000"


@pytest.mark.parametrize("valor", ["5_000", " ٥٠٠ ", "1e3", "+5", "5.0"])
def test_numero_em_formato_estranho_nao_chega_ao_banco(painel, valor):
    """int("5_000") funciona em Python e não em SQL."""
    with pytest.raises(repo.ErroDeUso):
        painel.salvar_config("limite_delete_padrao", valor, MOTIVO, "maria")


@pytest.mark.parametrize("valor", [True, 1.9, [5], {"a": 1}])
def test_limite_de_outro_tipo_e_recusado(painel, valor):
    """int(1.9) é 1 e int(True) também: viraria um limite que ninguém pediu."""
    with pytest.raises(repo.ErroDeUso):
        salvar(painel, limite=valor)


def test_texto_que_parece_sql_e_so_texto(dba, painel):
    veneno = "'); drop table guarda.evento; -- motivo"
    painel.salvar_tabela("app", "cliente", True, 10, None, veneno, veneno)
    evento = painel.eventos()[0]
    assert (evento.justificativa, evento.usuario) == (veneno, veneno)


def test_botao_da_tela_muda_o_que_o_banco_faz(clientes, painel):
    salvar(painel, ativo=False)
    assert clientes.execute("delete from app.cliente where id <= 600").rowcount == 600
    salvar(painel, ativo=True)
    with pytest.raises(Exception, match="GUARDA"):
        clientes.execute("delete from app.cliente")


def test_limite_global_vale_ate_a_tabela_ter_o_proprio(clientes, painel):
    painel.salvar_config("limite_delete_padrao", "20", MOTIVO, "maria")
    with pytest.raises(Exception, match="GUARDA"):
        clientes.execute("delete from app.cliente where id <= 21")
    salvar(painel, limite=30)
    assert clientes.execute("delete from app.cliente where id <= 21").rowcount == 21


def test_toda_mudanca_diz_quem_e_por_que(painel):
    salvar(painel, ativo=False)
    painel.salvar_config("proteger_ddl", "nao", MOTIVO, "joão")
    assert [(e.comando, e.usuario, e.justificativa) for e in painel.eventos()] == [
        ("PAINEL CONFIG proteger_ddl=nao", "joão", MOTIVO),
        ("PAINEL DESATIVOU", "maria", MOTIVO),
    ]
