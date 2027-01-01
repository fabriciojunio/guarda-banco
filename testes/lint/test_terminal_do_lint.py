"""O linter como o CI e o git chamam."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import guarda_lint
import pytest

LINT = Path(guarda_lint.__file__)
RUIM = "delete from cliente;\n"
AVISO = "begin;\ntruncate table staging;\ncommit;\n"


def rodar(*argumentos: str) -> int:
    return guarda_lint.main([str(a) for a in argumentos])


def test_erro_reprova_e_mostra_onde(tmp_path, capsys):
    (tmp_path / "a.sql").write_text("select 1;\n" + RUIM, encoding="utf-8")
    assert rodar(tmp_path) == 1
    saida = capsys.readouterr().out
    assert "a.sql:2: erro  [delete-sem-where]" in saida
    assert "1 arquivo(s), 1 erro(s), 0 aviso(s)" in saida


def test_aviso_nao_reprova(tmp_path, capsys):
    (tmp_path / "a.sql").write_text(AVISO, encoding="utf-8")
    assert rodar(tmp_path) == 0
    assert "aviso [truncate]" in capsys.readouterr().out
    assert rodar(tmp_path, "--so-erros") == 0
    assert "aviso [truncate]" not in capsys.readouterr().out


def test_json_para_outra_ferramenta_ler(tmp_path, capsys):
    (tmp_path / "a.sql").write_text(RUIM, encoding="utf-8")
    assert rodar(tmp_path, "--formato", "json") == 1
    (achado,) = json.loads(capsys.readouterr().out)
    assert (achado["regra"], achado["linha"]) == ("delete-sem-where", 1)


def test_caminho_errado_reprova(tmp_path, capsys):
    """Erro de digitação no CI dava verde sem ter lido nada."""
    assert rodar(tmp_path / "nao-existe.sql") == 2
    assert "não encontrado" in capsys.readouterr().err


def test_pasta_sem_sql_nao_reprova(tmp_path):
    assert rodar(tmp_path) == 0


def test_extensao_maiuscula_tambem_e_lida(tmp_path):
    (tmp_path / "CARGA.SQL").write_text(RUIM, encoding="utf-8")
    assert rodar(tmp_path) == 1


@pytest.mark.parametrize("codificacao", ["utf-8-sig", "utf-16", "cp1252"])
def test_arquivo_salvo_pelo_windows_e_lido(tmp_path, codificacao):
    """O SSMS salva em UTF-16, e a marca de ordem colava na primeira palavra."""
    (tmp_path / "a.sql").write_text(RUIM + "-- ação", encoding=codificacao)
    assert rodar(tmp_path) == 1


@pytest.fixture
def repositorio(tmp_path):
    if not shutil.which("sh"):
        pytest.skip("precisa de sh")

    def git(*argumentos: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", *argumentos], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8"
        )

    git("init", "-q")
    git("config", "user.name", "teste")
    git("config", "user.email", "teste@example.com")
    git("config", "guarda.lint", LINT.as_posix())
    gancho = tmp_path / ".git" / "hooks" / "pre-commit"
    gancho.parent.mkdir(exist_ok=True)
    gancho.write_bytes(LINT.with_name("pre-commit").read_bytes())
    gancho.chmod(0o755)
    return tmp_path, git


def test_hook_barra_o_commit_ate_de_arquivo_com_espaco(repositorio):
    pasta, git = repositorio
    (pasta / "limpeza mês.sql").write_text(RUIM, encoding="utf-8")
    git("add", "-A")
    resultado = git("commit", "-m", "x")
    assert resultado.returncode != 0
    assert "delete-sem-where" in resultado.stdout + resultado.stderr


def test_hook_le_o_indice_e_nao_o_disco(repositorio):
    pasta, git = repositorio
    arquivo = pasta / "a.sql"
    arquivo.write_text(RUIM, encoding="utf-8")
    git("add", "-A")
    arquivo.write_text("select 1;\n", encoding="utf-8")
    assert git("commit", "-m", "x").returncode != 0


def test_hook_deixa_passar_o_que_esta_certo(repositorio):
    pasta, git = repositorio
    (pasta / "a.sql").write_text("delete from cliente where id = 1;\n", encoding="utf-8")
    (pasta / "leia.txt").write_text(RUIM, encoding="utf-8")
    git("add", "-A")
    assert git("commit", "-m", "x").returncode == 0


def test_hook_sem_o_linter_falha_em_vez_de_fingir(repositorio):
    pasta, git = repositorio
    git("config", "guarda.lint", "/nao/existe.py")
    (pasta / "a.sql").write_text("select 1;\n", encoding="utf-8")
    git("add", "-A")
    assert git("commit", "-m", "x").returncode != 0
