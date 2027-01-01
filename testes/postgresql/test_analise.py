"""As views leem um histórico montado à mão, com a resposta conhecida."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
import repositorio as repo
from hypothesis import given
from hypothesis import strategies as st

ARQUIVO = Path(__file__).resolve().parents[2] / "postgresql" / "06-analise.sql"
pytestmark = pytest.mark.usefixtures("clientes")


@pytest.fixture
def historico(dba):
    dba.execute(ARQUIVO.read_text(encoding="utf-8"))

    def gravar(
        linhas, resultado="permitido", dias=None, usuario="ana", comando="DELETE", tabela="cliente"
    ):
        with dba.cursor() as cur:
            cur.executemany(
                "insert into guarda.evento (ocorrido_em, resultado, comando, esquema, tabela, "
                "linhas, usuario, usuario_efetivo) "
                "values (now() - %s * interval '1 day', %s, %s, 'app', %s, %s, %s, %s)",
                [
                    (dias[i] if dias else 1, resultado, comando, tabela, n, usuario, usuario)
                    for i, n in enumerate(linhas)
                ],
            )

    return gravar


def sugestoes(dba) -> list[tuple]:
    return dba.execute(
        "select comando, limite_atual, sentido, limite_sugerido from guarda.sugestao_limite"
    ).fetchall()


def test_sem_historico_nao_inventa_sugestao(dba, historico):
    assert sugestoes(dba) == []


def test_liberar_em_tres_dias_vira_sugestao_de_subir(dba, historico):
    historico([4000, 4100, 4000], "liberado", dias=[1, 2, 3])
    assert sugestoes(dba) == [("DELETE", 500, "subir", 5000)]


def test_tres_liberacoes_no_mesmo_dia_sao_um_caso_so(dba, historico):
    historico([4000, 4100, 4000], "liberado", dias=[1, 1, 1])
    assert sugestoes(dba) == []


def test_folga_grande_sugere_descer(dba, historico):
    historico([100] * 19 + [120])
    assert sugestoes(dba) == [("DELETE", 500, "descer", 240)]


def test_poucas_operacoes_nao_bastam_para_descer(dba, historico):
    historico([100] * 19)
    assert sugestoes(dba) == []


def test_historico_velho_nao_conta(dba, historico):
    historico([4000] * 3, "liberado", dias=[100, 101, 102])
    assert sugestoes(dba) == []


def test_tabela_removida_ou_desativada_sai_da_lista(dba, historico):
    historico([4000] * 3, "liberado", dias=[1, 2, 3], tabela="ja_foi")
    historico([4000] * 3, "liberado", dias=[1, 2, 3])
    dba.execute(
        "insert into guarda.politica (esquema, tabela, ativo) values ('app','cliente',false)"
    )
    assert sugestoes(dba) == []


def test_aplicar_a_sugestao_encerra_a_sugestao(dba, historico):
    historico([4000] * 3, "liberado", dias=[1, 2, 3])
    dba.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete) "
        "select esquema, tabela, limite_sugerido from guarda.sugestao_limite"
    )
    assert sugestoes(dba) == []


@pytest.mark.parametrize(
    ("limite", "esperado"), [(50, (4, 4, 1)), (200, (4, 2, 0.5)), (9999, (4, 0, 0))]
)
def test_simulacao_repassa_o_historico(dba, historico, limite, esperado):
    historico([100, 200, 300])
    historico([4000], "liberado")
    linha = dba.execute(
        "select * from guarda.simular_limite('app', 'cliente', 'delete', %s)", (limite,)
    ).fetchone()
    assert linha[:3] == pytest.approx(esperado)


def test_simulacao_de_tabela_sem_historico_nao_divide_por_zero(dba, historico):
    linha = dba.execute("select * from guarda.simular_limite('app','nada','DELETE',1)").fetchone()
    assert linha == (0, 0, None, None)


def test_concentracao_de_liberacoes_soma_um(dba, historico):
    historico([600] * 6, "liberado", usuario="ana")
    historico([600] * 3, "liberado", usuario="bia")
    historico([600], "liberado", usuario="caio")
    linhas = dba.execute(
        "select usuario, posicao, parte, acumulado from guarda.liberacoes_por_pessoa order by posicao"
    ).fetchall()
    assert [(u, p, float(x), float(a)) for u, p, x, a in linhas] == [
        ("ana", 1, 0.6, 0.6),
        ("bia", 2, 0.3, 0.9),
        ("caio", 3, 0.1, 1.0),
    ]


@pytest.mark.parametrize(
    "consulta",
    [
        "select * from guarda.uso_por_tabela",
        "select * from guarda.sugestao_limite",
        "select * from guarda.liberacoes_por_pessoa",
        "select * from guarda.simular_limite('app','cliente','DELETE',1)",
    ],
)
def test_usuario_comum_nao_le_o_historico_dos_outros(historico, comum, consulta):
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        comum.execute(consulta)


def test_arquivo_pode_rodar_duas_vezes(dba, historico):
    dba.execute(ARQUIVO.read_text(encoding="utf-8"))


def test_arredondar_nunca_fica_abaixo_do_pedido(dba, historico):
    @given(st.integers(min_value=0, max_value=2_000_000_000))
    def confere(valor: int) -> None:
        (limite,) = dba.execute("select guarda.arredondar_limite(%s)", (valor,)).fetchone()
        assert valor <= limite <= max(10, valor * 1.1 + 1)

    confere()


def test_painel_mostra_a_sugestao_e_aplicar_encerra(historico, conectar):
    historico([4000, 4100, 4000], "liberado", dias=[1, 2, 3])
    conexao = conectar()
    conexao.autocommit = False
    painel = repo.RepositorioPostgres(conexao)

    (sugestao,) = painel.sugestoes()
    assert (sugestao.esquema, sugestao.tabela, sugestao.comando) == ("app", "cliente", "DELETE")
    assert (sugestao.limite_atual, sugestao.limite_sugerido) == (500, 5000)
    assert "3 dias" in sugestao.motivo

    painel.salvar_tabela(
        "app", "cliente", True, sugestao.limite_sugerido, None, "limite seguindo o histórico", "ana"
    )
    assert painel.sugestoes() == []


def test_painel_funciona_sem_a_etapa_de_analise(dba, conectar):
    """A etapa 6 é opcional: sem ela o painel abre igual, só sem sugestões."""
    assert dba.execute("select to_regclass('guarda.sugestao_limite')").fetchone() == (None,)
    conexao = conectar()
    conexao.autocommit = False
    assert repo.RepositorioPostgres(conexao).sugestoes() == []
