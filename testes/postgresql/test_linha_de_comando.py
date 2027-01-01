"""Os programas do jeito que o cron e o terminal chamam."""

from __future__ import annotations

import threading
import urllib.request

import pytest
import rearmar
import servidor
from psycopg.conninfo import make_conninfo

pytestmark = pytest.mark.usefixtures("clientes")


@pytest.fixture
def dsn(dba) -> str:
    import os

    return make_conninfo(os.environ["GUARDA_DSN"], dbname=dba.info.dbname)


def vigia(dsn: str, *opcoes: str) -> int:
    return rearmar.main(["--engine", "postgresql", "--dsn", dsn, *opcoes])


def derrubar(dba) -> None:
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute("drop trigger guarda_conta_delete on app.cliente")


def test_banco_integro_sai_com_zero(dsn, capsys):
    assert vigia(dsn) == 0
    assert "íntegra" in capsys.readouterr().out


def test_silencioso_nao_escreve_nada_para_o_cron_nao_mandar_email(dsn, capsys):
    assert vigia(dsn, "--silencioso") == 0
    assert capsys.readouterr().out == ""


def test_conferir_acusa_sem_mexer(dba, dsn):
    derrubar(dba)
    assert vigia(dsn, "--conferir") == 1
    assert vigia(dsn, "--conferir") == 1


def test_conserta_e_registra(dba, dsn):
    derrubar(dba)
    assert vigia(dsn) == 1
    assert vigia(dsn) == 0
    comando, motivo = dba.execute(
        "select comando, justificativa from guarda.evento where aplicacao = 'guarda-rearmar'"
    ).fetchone()
    assert comando == "WATCHDOG CORRIGIU"
    assert "app.cliente" in motivo


def test_tabela_desligada_por_gente_continua_desligada(dba, dsn):
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) values ('app','cliente',false)"
    )
    derrubar(dba)
    assert vigia(dsn) == 1
    assert dba.execute("select ativo from guarda.politica").fetchone() == (False,)
    assert dba.execute("delete from app.cliente").rowcount == 1000


def test_trigger_de_ddl_ausente_exige_uma_pessoa(dba, dsn, capsys):
    with dba.transaction():
        dba.execute("select guarda.manutencao()")
        dba.execute("drop event trigger guarda_et_create")
        dba.execute("alter event trigger guarda_et_drop disable")
    assert vigia(dsn) == 1
    saida = capsys.readouterr().out
    assert "event trigger sumiu" in saida
    assert "event trigger desativado" in saida
    assert "2 item(ns) exigem uma pessoa" in saida


@pytest.mark.parametrize(
    "argumentos",
    [
        ["--engine", "oracle", "--dsn", "x"],
        ["--engine", "postgresql", "--dsn", "host=127.0.0.1 port=1"],
    ],
)
def test_erro_de_conexao_ou_de_uso_sai_com_dois(argumentos, capsys):
    assert rearmar.main(argumentos) == 2
    assert "guarda-rearmar:" in capsys.readouterr().err


def test_sem_dsn_sai_com_dois(monkeypatch):
    monkeypatch.delenv("GUARDA_DSN")
    assert rearmar.main(["--engine", "postgresql"]) == 2
    assert servidor.main(["--engine", "postgresql"]) == 2


def test_painel_sobe_pelo_terminal_e_encerra_limpo(dsn, monkeypatch, capsys):
    """Ctrl+C precisa soltar a conexão do banco."""
    recebidos = {}

    def servir(self) -> None:
        endereco = f"http://127.0.0.1:{self.server_address[1]}/api/tabelas"
        linha = threading.Thread(target=self.handle_request)
        linha.start()
        with urllib.request.urlopen(endereco, timeout=10) as resposta:
            recebidos["corpo"] = resposta.read().decode()
        linha.join()
        recebidos["estado"] = self.estado
        raise KeyboardInterrupt

    monkeypatch.setattr(servidor.Servidor, "serve_forever", servir)
    codigo = servidor.main(
        [
            "--engine",
            "postgresql",
            "--dsn",
            dsn,
            "--porta",
            "0",
            "--somente-leitura",
            "--quem",
            "ana",
        ]
    )
    assert codigo == 0
    assert '"cliente"' in recebidos["corpo"]
    assert recebidos["estado"].repositorio.conexao.closed
    assert "somente leitura" in capsys.readouterr().out
