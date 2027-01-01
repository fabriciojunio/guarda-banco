"""Ataques contra o painel. Cada um funcionava antes da correção ao lado."""

from __future__ import annotations

import pytest

MOTIVO = "motivo suficientemente longo"


def alvo(**extra):
    return {"esquema": "public", "tabela": "cliente", "motivo": MOTIVO, **extra}


def test_nome_de_tabela_com_html_sai_como_dado(painel):
    malicioso = '<img src=x onerror="alert(1)">'
    resposta = painel.pedir("POST", "/api/tabela", alvo(ativo=True, tabela=malicioso))
    assert resposta.status == 400
    assert resposta.cabecalhos["content-type"].startswith("application/json")
    assert resposta.cabecalhos["x-content-type-options"] == "nosniff"


def test_tela_nunca_monta_html_com_texto(painel):
    pagina = painel.pedir("GET", "/").corpo
    for perigoso in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert perigoso not in pagina


@pytest.mark.parametrize("caminho", ["/../servidor.py", "/repositorio.py", "/%2e%2e/LICENSE"])
def test_nao_serve_arquivo_do_disco(painel, caminho):
    assert painel.pedir("GET", caminho).status == 404


def test_modo_leitura_recusa_antes_de_olhar_o_token(painel_leitura):
    resposta = painel_leitura.pedir("POST", "/api/tabela", alvo(ativo=False))
    assert resposta.status == 403
    assert painel_leitura.tabela("cliente").ativo
