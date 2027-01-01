"""O SQL que o vigia monta para MySQL e SQL Server, sem precisar do banco.

O CI roda os mesmos ataques em servidores de verdade. Aqui é para quem
mexe no arquivo ver a quebra em milissegundos.
"""

from __future__ import annotations

from rearmar import Achado, VigiaMySQL, VigiaSQLServer


class CursorFalso:
    def __init__(self, respostas=()):
        self.respostas = list(respostas)
        self.comandos: list[tuple[str, tuple]] = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, sql, parametros=()):
        self.comandos.append((" ".join(sql.split()), tuple(parametros)))

    def fetchall(self):
        return self.respostas.pop(0)


class ConexaoFalsa:
    def __init__(self, respostas=()):
        self.cur = CursorFalso(respostas)

    def cursor(self):
        return self.cur

    def commit(self):
        pass


def corrigir(vigia, *achados):
    conexao = ConexaoFalsa()
    vigia(conexao).corrigir(list(achados))
    return conexao.cur.comandos


def test_mysql_dobra_a_crase_do_nome():
    comandos = corrigir(
        VigiaMySQL, Achado("tabela sem trigger", ("loja", "x`; DROP USER root; -- "), "")
    )
    assert len(comandos) == 4
    for comando, _ in comandos:
        assert "x``; DROP USER root; -- " in comando
        assert comando.count("`") % 2 == 0


def test_mysql_manda_o_nome_como_parametro_para_a_checagem():
    comandos = corrigir(VigiaMySQL, Achado("tabela sem trigger", ("loja", "a'b%s"), ""))
    criacoes = [(c, p) for c, p in comandos if c.startswith("CREATE")]
    assert [p for _, p in criacoes] == [("loja", "a'b%s", "DELETE"), ("loja", "a'b%s", "UPDATE")]
    for comando, _ in criacoes:
        assert comando.endswith("CALL guarda.checar(%s, %s, %s)")
        assert "a'b%%s" in comando


def test_mysql_nao_parte_o_nome_no_ponto():
    comandos = corrigir(VigiaMySQL, Achado("tabela sem trigger", ("lo.ja", "ta.bela"), ""))
    assert "ON `lo.ja`.`ta.bela`" in comandos[1][0]


def test_sqlserver_reinstala_a_tabela_em_vez_de_religar_no_banco():
    """ENABLE TRIGGER ... ON DATABASE só vale para trigger de DDL."""
    comandos = corrigir(VigiaSQLServer, Achado("trigger desativada", ("dbo", "pe.dido"), ""))
    assert comandos == [("EXEC guarda.instalar ?, ?", ("dbo", "pe.dido"))]


def test_sqlserver_dobra_o_colchete_do_trigger_de_ddl():
    comandos = corrigir(VigiaSQLServer, Achado("DDL trigger desativado", "guarda_]x", ""))
    assert comandos == [("ENABLE TRIGGER [guarda_]]x] ON DATABASE", ())]


def test_sqlserver_diz_de_que_tabela_e_a_trigger_desligada():
    conexao = ConexaoFalsa([[("dbo", "pedido", 1)], [("guarda_ddl", False)]])
    (achado,) = VigiaSQLServer(conexao).conferir()
    assert (achado.tipo, achado.partes) == ("trigger desativada", ("dbo", "pedido"))
