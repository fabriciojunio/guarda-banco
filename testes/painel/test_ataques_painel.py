"""Ataques contra o painel. Cada um funcionava antes da correção ao lado."""

from __future__ import annotations

import re
import socket

import pytest

MOTIVO = "motivo suficientemente longo"


def alvo(**extra):
    return {"esquema": "public", "tabela": "cliente", "motivo": MOTIVO, **extra}


@pytest.mark.parametrize("host", ["atacante.example", "127.0.0.1.atacante.example", ""])
@pytest.mark.parametrize("caminho", ["/", "/api/tabelas"])
def test_site_de_fora_nao_le_o_painel_por_dns_rebinding(painel, host, caminho):
    """O nome do atacante passa a apontar para 127.0.0.1 depois da página
    aberta. Para o navegador é a mesma origem, e o token iria junto."""
    resposta = painel.pedir("GET", caminho, Host=host)
    assert resposta.status == 421
    assert painel.token not in resposta.corpo


@pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "[::1]"])
def test_nomes_locais_continuam_entrando(painel, host):
    assert painel.pedir("GET", "/api/estado", Host=f"{host}:{painel.porta}").status == 200


def test_escrita_vinda_de_outra_origem_e_recusada(painel):
    resposta = painel.pedir(
        "POST", "/api/tabela", alvo(ativo=False), Origin="https://atacante.example"
    )
    assert resposta.status == 403
    assert painel.tabela("cliente").ativo


def test_formulario_simples_nao_passa_por_json(painel):
    """text/plain não dispara a consulta prévia do navegador."""
    resposta = painel.pedir("POST", "/api/tabela", alvo(ativo=False), Content_Type="text/plain")
    assert resposta.status == 415
    assert painel.tabela("cliente").ativo


@pytest.mark.parametrize("valor", ["false", "nao", 0, 1, None, []])
def test_ativo_so_aceita_booleano(painel, valor):
    """bool("false") é True: quem mandava desligar recebia ok e ficava ligado."""
    resposta = painel.pedir("POST", "/api/tabela", alvo(ativo=valor))
    assert resposta.status == 400
    assert "ativo" in resposta.json()["erro"]


def test_ativo_ausente_nao_religa_a_tabela_em_silencio(painel):
    resposta = painel.pedir("POST", "/api/tabela", {**alvo(), "tabela": "log_acesso"})
    assert resposta.status == 400
    assert not painel.tabela("log_acesso").ativo


@pytest.mark.parametrize("corpo", [b"[]", b'"texto"', b"42", b"null", b"\xff\xfe", b"{"])
def test_corpo_que_nao_e_objeto_da_400(painel, corpo):
    assert painel.pedir("POST", "/api/tabela", corpo).status == 400


@pytest.mark.parametrize("tamanho", ["abc", "-1", "1e3", "+5"])
def test_content_length_torto_da_400(painel, tamanho):
    resposta = painel.pedir("POST", "/api/tabela", alvo(ativo=False), Content_Length=tamanho)
    assert resposta.status == 400
    assert painel.tabela("cliente").ativo


def test_corpo_gigante_e_recusado_sem_ser_lido(painel):
    resposta = painel.pedir("POST", "/api/tabela", b"{}", Content_Length="99999999999")
    assert resposta.status == 413


def test_token_com_acento_e_recusado_sem_derrubar_o_pedido(painel):
    resposta = painel.pedir("POST", "/api/tabela", alvo(ativo=False), X_Guarda_Token="ção")
    assert resposta.status == 403


def test_script_injetado_na_pagina_nao_roda(painel):
    """A CSP aceita só o bloco de script que leva o nonce daquela resposta."""
    primeira, segunda = (painel.pedir("GET", "/") for _ in range(2))
    politica = primeira.cabecalhos["content-security-policy"]
    assert "unsafe-inline" not in politica
    nonce = re.search(r"script-src 'nonce-([^']+)'", politica)[1]
    assert re.findall(r"<script[^>]*>", primeira.corpo) == [f'<script nonce="{nonce}">']
    assert nonce not in segunda.cabecalhos["content-security-policy"]


def test_estilo_solto_na_pagina_nao_existe(painel):
    """Com nonce, atributo style="" é ignorado pelo navegador sem aviso."""
    assert not re.search(r"<[^>]+\sstyle=", painel.pedir("GET", "/").corpo)


def test_pagina_nao_pode_ser_embutida_nem_guardada(painel):
    cabecalhos = painel.pedir("GET", "/").cabecalhos
    assert "frame-ancestors 'none'" in cabecalhos["content-security-policy"]
    assert cabecalhos["x-frame-options"] == "DENY"
    assert cabecalhos["cache-control"] == "no-store"
    assert cabecalhos["cross-origin-resource-policy"] == "same-origin"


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


def test_conexao_parada_e_encerrada(painel, monkeypatch):
    """Sem tempo limite, cada conexão aberta e calada prende uma linha."""
    monkeypatch.setattr(painel.servidor.RequestHandlerClass, "timeout", 0.3)
    with socket.create_connection(("127.0.0.1", painel.porta), timeout=5) as calada:
        calada.sendall(b"GET / HTTP/1.1\r\nHost: ")
        assert painel.pedir("GET", "/api/estado").status == 200
        assert calada.recv(1024) == b""
