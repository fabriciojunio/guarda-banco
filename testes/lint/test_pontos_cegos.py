"""Textos em que o linter deixava passar um comando destrutivo, ou acusava
um que não existe. Ler SQL errado é pior do que não ler: quem usa confia."""

from __future__ import annotations

import pytest
from guarda_lint import analisar, limpar
from hypothesis import given
from hypothesis import strategies as st


def regras(sql: str, **opcoes) -> set[str]:
    return {a.regra for a in analisar(sql, **opcoes)}


@pytest.mark.parametrize(
    "sql",
    [
        # fora do MySQL a barra é uma letra como outra, e a aspa fecha o texto
        r"insert into pasta values ('C:\'); delete from cliente; select 'x';",
        # o corpo roda assim que o arquivo é aplicado
        "do $$ begin delete from cliente; end $$;",
        "do $corpo1$ begin delete from cliente; end $corpo1$;",
        "create function f() returns void language plpgsql as $$ begin delete from cliente; end $$;",
        "do $$ begin if x then delete from cliente; end if; end $$;",
        # SQL Server: GO separa lotes, e ponto e vírgula é opcional
        "select 1\nGO\ndelete from cliente\nGO",
        "begin transaction\ndelete from cliente\ncommit",
        # operador de JSON e tabela temporária do SQL Server não são comentário
        "select dados #> '{a}' from t; delete from cliente;",
        "select * into #tmp from t; delete from cliente;",
        # o MySQL executa o que está dentro de /*! */
        "create table t (a int) engine=InnoDB; /*! delete from cliente */;",
        "create table t (a int) engine=InnoDB; /*!50000 delete from cliente */;",
    ],
)
def test_delete_escondido_e_visto(sql):
    assert "delete-sem-where" in regras(sql)


@pytest.mark.parametrize(
    "sql",
    [
        r"insert into `t` values ('it\'s; delete from cliente');",
        r"insert into t values (E'it\'s; delete from cliente');",
        "# delete from cliente;\nselect 1 from `t`;",
        "/* fora /* dentro */ delete from cliente; */ select 1;",
        "select 'delete from cliente';",
        "insert into texto values ('$$'); select '$$; delete from cliente'",
    ],
)
def test_texto_e_comentario_nao_sao_acusados(sql):
    assert "delete-sem-where" not in regras(sql)


def test_merge_nao_e_update_sem_where():
    sql = "merge into t using s on t.id = s.id when matched then update set a = s.a;"
    assert regras(sql) == set()


def test_linha_apontada_dentro_do_corpo_e_a_do_arquivo():
    sql = "select 1;\ndo $$\nbegin\n  delete from cliente;\nend $$;"
    (achado,) = (a for a in analisar(sql) if a.regra == "delete-sem-where")
    assert achado.linha == 4


def test_silenciar_funciona_dentro_do_corpo():
    sql = (
        "do $$\nbegin\n  -- guarda-lint: ignorar delete-sem-where (tabela de teste)\n"
        "  delete from cliente;\nend $$;"
    )
    assert "delete-sem-where" not in regras(sql)


def test_dialeto_informado_vence_a_deteccao():
    sql = r"select 'C:\'; delete from cliente; select 'x';"
    assert "delete-sem-where" in regras(sql, dialeto="postgresql")
    assert "delete-sem-where" not in regras(sql, dialeto="mysql")


PEDACOS = st.sampled_from(
    ["'", '"', "`", "$$", "$a$", "--", "#", "/*", "*/", "/*!", "\\", ";", "\n", "\r", "\u2028",
     " ", "E'", "delete from t", "where", "update t set a = 1", "and", "or", "null", "é", "\x00"]
)  # fmt: skip
SQL_TORTO = st.lists(PEDACOS, max_size=30).map("".join)
DIALETOS = st.sampled_from(["auto", "postgresql", "sqlserver", "mysql"])


@given(SQL_TORTO, DIALETOS)
def test_nenhum_texto_derruba_o_linter(sql, dialeto):
    linhas = sql.count("\n") + 1
    assert all(1 <= a.linha <= linhas for a in analisar(sql, dialeto=dialeto))


@given(SQL_TORTO, DIALETOS)
def test_limpar_nunca_muda_a_posicao_das_coisas(sql, dialeto):
    limpo = limpar(sql, dialeto=dialeto)
    assert len(limpo) == len(sql)
    assert [i for i, c in enumerate(sql) if c == "\n"] == [
        i for i, c in enumerate(limpo) if c == "\n"
    ]


@given(SQL_TORTO)
def test_comando_em_linha_propria_no_comeco_e_sempre_visto(resto):
    """O que vem depois não pode esconder o que veio antes."""
    assert "delete-sem-where" in regras("delete from cliente;\n" + resto)
