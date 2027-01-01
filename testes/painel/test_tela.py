"""O que dá para conferir na tela sem abrir navegador."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PAGINA = (Path(__file__).resolve().parents[2] / "painel" / "index.html").read_text(encoding="utf-8")
ESTILO = PAGINA.split("<style", 1)[1].split("</style>", 1)[0]
MOTIVO = "limite seguindo o histórico"

CORES = {
    nome: (claro, escuro)
    for nome, claro, escuro in re.findall(
        r"--([\w-]+): light-dark\((#[0-9a-f]{6}), (#[0-9a-f]{6})\)", ESTILO
    )
}
CORES |= {nome: (cor, cor) for nome, cor in re.findall(r"--([\w-]+): (#[0-9a-f]{6});", ESTILO)}


def luminancia(cor: str) -> float:
    canais = [int(cor[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canais)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    maior, menor = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (maior + 0.05) / (menor + 0.05)


@pytest.mark.parametrize("tema", [0, 1], ids=["claro", "escuro"])
@pytest.mark.parametrize(
    ("frente", "fundo", "minimo"),
    [
        *[("tinta", fundo, 4.5) for fundo in ("chapa", "porta", "trilho")],
        *[("tinta-fraca", fundo, 4.5) for fundo in ("chapa", "porta", "trilho")],
        *[(estado, "porta", 4.5) for estado in ("ligado", "atencao", "desarmado")],
        # a alavanca é figura, não texto: a WCAG pede 3
        *[(estado, "trilho", 3) for estado in ("ligado", "atencao", "desarmado")],
        ("sulco", "porta", 3),
        ("placa-tinta", "placa", 4.5),
    ],
)
def test_contraste(tema, frente, fundo, minimo):
    assert contraste(CORES[frente][tema], CORES[fundo][tema]) >= minimo


def test_cor_so_existe_como_nome():
    """Fora do :root, cor escrita à mão escapa do teste de contraste."""
    corpo = ESTILO.split("\n  }\n", 1)[1]
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b", corpo) == []


def test_tela_nunca_monta_html_com_texto_do_banco():
    """Nome de tabela e justificativa são escritos por qualquer usuário."""
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write", PAGINA)


def test_sugestao_vai_ate_a_tela_e_some_depois_de_aplicada(painel):
    (sugestao,) = painel.pedir("GET", "/api/sugestoes").json()
    assert sugestao["tabela"] == "pedido"
    resposta = painel.pedir(
        "POST",
        "/api/tabela",
        {
            "esquema": sugestao["esquema"],
            "tabela": sugestao["tabela"],
            "ativo": True,
            "limite_delete": 2000,
            "limite_update": sugestao["limite_sugerido"],
            "motivo": MOTIVO,
        },
    )
    assert resposta.status == 200
    assert painel.pedir("GET", "/api/sugestoes").json() == []
