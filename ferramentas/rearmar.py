#!/usr/bin/env python3
"""Watchdog: garante que a proteção continue ligada.

Depois de instalado, o guard tem que ficar ligado sozinho até alguém
desligar de propósito. Em PostgreSQL e SQL Server isso já acontece dentro
do banco, porque existe trigger de DDL que adota tabela nova na hora. No
MySQL não existe trigger de DDL, e pior, o MySQL não aceita CREATE TRIGGER
em prepared statement, então nenhuma rotina dentro do banco consegue se
rearmar. Daí este programa, que roda de fora.

    python ferramentas/rearmar.py --engine mysql --conferir     # só olha
    python ferramentas/rearmar.py --engine mysql                # olha e conserta

Regra que não se quebra: tabela desligada de propósito continua desligada.
O watchdog devolve a trigger que sumiu, mas nunca mexe em
guarda.politica.ativo. Quem desligou pelo painel foi uma pessoa, e só uma
pessoa religa.

Código de saída, pensado para monitoramento:

    0  estava tudo certo, nada a fazer
    1  havia buraco e foi corrigido (ou, com --conferir, apenas encontrado)
    2  erro de conexão ou de permissão

Para deixar rodando de tempos em tempos, ver docs/operacao.md.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "painel"))

import contextlib

import repositorio as repo  # noqa: E402

SISTEMAS = ("mysql", "information_schema", "performance_schema", "sys", "guarda")


class Achado:
    """`partes` é (esquema, tabela) ou (tabela,), sem juntar com ponto.

    Nome de tabela pode ter ponto, aspas e até um comando inteiro. Quem
    corrige usa `partes`; `alvo` é só para gente ler.
    """

    def __init__(self, tipo: str, partes: str | tuple[str, ...], detalhe: str) -> None:
        self.tipo = tipo
        self.partes = (partes,) if isinstance(partes, str) else partes
        self.alvo = ".".join(self.partes)
        self.detalhe = detalhe
        self.corrigido = False

    def __str__(self) -> str:
        marca = "corrigido" if self.corrigido else "PENDENTE "
        return f"  [{marca}] {self.tipo}: {self.alvo}\n              {self.detalhe}"


# ---------------------------------------------------------------------------
# PostgreSQL
# ---------------------------------------------------------------------------
class VigiaPostgres:
    engine = "postgresql"

    def __init__(self, conexao):
        self.conexao = conexao

    def conferir(self) -> list[Achado]:
        achados: list[Achado] = []
        with self.conexao.cursor() as cur:
            cur.execute("""
                select s.esquema, s.tabela,
                       exists (select 1
                                 from pg_trigger t
                                 join pg_class c     on c.oid = t.tgrelid
                                 join pg_namespace n on n.oid = c.relnamespace
                                 join pg_proc p      on p.oid = t.tgfoid
                                where n.nspname = s.esquema
                                  and c.relname = s.tabela
                                  and p.pronamespace = 'guarda'::regnamespace)
                  from guarda.sem_protecao s
            """)
            for esquema, tabela, tem_alguma in cur.fetchall():
                if tem_alguma:
                    achados.append(
                        Achado(
                            "proteção incompleta",
                            (esquema, tabela),
                            "alguma trigger do guard foi desligada ou removida",
                        )
                    )
                else:
                    achados.append(
                        Achado(
                            "tabela sem trigger",
                            (esquema, tabela),
                            "criada fora do alcance do event trigger, ou trigger removida",
                        )
                    )

            cur.execute("""
                select evtname, evtenabled
                  from pg_event_trigger
                 where evtname like 'guarda\\_%'
            """)
            presentes = {nome: estado for nome, estado in cur.fetchall()}
            for esperado in ("guarda_et_create", "guarda_et_drop", "guarda_et_alter"):
                if esperado not in presentes:
                    achados.append(
                        Achado(
                            "event trigger sumiu",
                            esperado,
                            "sem ele o banco para de adotar tabela nova e de barrar DDL",
                        )
                    )
                elif presentes[esperado] == "D":
                    achados.append(
                        Achado(
                            "event trigger desativado",
                            esperado,
                            "está instalado mas desabilitado",
                        )
                    )
        return achados

    def corrigir(self, achados: list[Achado]) -> None:
        with self.conexao.cursor() as cur:
            cur.execute("select guarda.manutencao()")
            for achado in achados:
                # Reinstala em vez de ENABLE TRIGGER USER, que religaria também
                # trigger da aplicação que alguém desligou de propósito.
                if achado.tipo in ("tabela sem trigger", "proteção incompleta"):
                    cur.execute("select guarda.instalar(%s, %s)", achado.partes)
                    achado.corrigido = True
        self.conexao.commit()

    def registrar(self, achados: list[Achado], corrigiu: bool) -> None:
        with self.conexao.cursor() as cur:
            cur.execute(
                """
                insert into guarda.evento
                    (resultado, comando, justificativa, ambiente,
                     usuario, usuario_efetivo, aplicacao)
                values ('configuracao', %s, %s,
                        (select valor from guarda.config where chave = 'ambiente'),
                        %s, current_user, 'guarda-rearmar')
                """,
                (
                    "WATCHDOG CORRIGIU" if corrigiu else "WATCHDOG ENCONTROU",
                    "; ".join(f"{a.tipo}: {a.alvo}" for a in achados)[:1000],
                    os.environ.get("USERNAME") or os.environ.get("USER") or "watchdog",
                ),
            )
        self.conexao.commit()


# ---------------------------------------------------------------------------
# MySQL: o caso que realmente precisa disso
# ---------------------------------------------------------------------------
def _crase(nome: str) -> str:
    """Identificador do MySQL. O % dobra porque o PyMySQL formata com ele."""
    return "`" + nome.replace("`", "``").replace("%", "%%") + "`"


class VigiaMySQL:
    engine = "mysql"

    def __init__(self, conexao):
        self.conexao = conexao

    def conferir(self) -> list[Achado]:
        achados: list[Achado] = []
        with self.conexao.cursor() as cur:
            cur.execute("select esquema, tabela from guarda.sem_protecao")
            for esquema, tabela in cur.fetchall():
                if len(tabela) + 11 > 64:
                    achados.append(
                        Achado(
                            "nome longo demais",
                            (esquema, tabela),
                            "o nome da trigger passaria de 64 caracteres, precisa de apelido manual",
                        )
                    )
                else:
                    achados.append(
                        Achado(
                            "tabela sem trigger",
                            (esquema, tabela),
                            "MySQL não adota tabela nova sozinho, por isso este watchdog existe",
                        )
                    )

            cur.execute("select @@GLOBAL.sql_safe_updates")
            if int(cur.fetchone()[0]) != 1:
                achados.append(
                    Achado(
                        "sql_safe_updates desligado",
                        "servidor",
                        "a defesa nativa contra DELETE sem WHERE está fora do ar",
                    )
                )

            cur.execute("select @@GLOBAL.performance_schema")
            if int(cur.fetchone()[0]) != 1:
                achados.append(
                    Achado(
                        "performance_schema desligado",
                        "servidor",
                        "sem ele o contador de linhas não funciona, e isso o watchdog "
                        "não conserta: exige reinício do MySQL",
                    )
                )
        return achados

    def corrigir(self, achados: list[Achado]) -> None:
        with self.conexao.cursor() as cur:
            for achado in achados:
                if achado.tipo == "tabela sem trigger":
                    esquema, tabela = achado.partes
                    alvo = f"{_crase(esquema)}.{_crase(tabela)}"
                    for prefixo, evento in (("del", "DELETE"), ("upd", "UPDATE")):
                        trigger = f"{_crase(esquema)}.{_crase(f'guarda_{prefixo}_{tabela}')}"
                        # CREATE TRIGGER não pode ir por prepared statement no
                        # MySQL, mas mandar o texto direto pelo cliente funciona.
                        # Os parâmetros são escapados pelo driver, no cliente.
                        cur.execute(f"DROP TRIGGER IF EXISTS {trigger}", ())
                        cur.execute(
                            f"CREATE TRIGGER {trigger} BEFORE {evento} ON {alvo} "
                            "FOR EACH ROW CALL guarda.checar(%s, %s, %s)",
                            (esquema, tabela, evento),
                        )
                    achado.corrigido = True

                elif achado.tipo == "sql_safe_updates desligado":
                    cur.execute("SET PERSIST sql_safe_updates = ON")
                    cur.execute("SET GLOBAL sql_safe_updates = ON")
                    achado.corrigido = True
        self.conexao.commit()

    def registrar(self, achados: list[Achado], corrigiu: bool) -> None:
        with self.conexao.cursor() as cur:
            cur.execute(
                """
                insert into guarda.evento
                    (resultado, comando, justificativa, ambiente, usuario, aplicacao)
                values ('configuracao', %s, %s,
                        (select valor from guarda.config where chave = 'ambiente'),
                        %s, 'guarda-rearmar')
                """,
                (
                    "WATCHDOG CORRIGIU" if corrigiu else "WATCHDOG ENCONTROU",
                    "; ".join(f"{a.tipo}: {a.alvo}" for a in achados)[:1000],
                    os.environ.get("USERNAME") or os.environ.get("USER") or "watchdog",
                ),
            )
        self.conexao.commit()


# ---------------------------------------------------------------------------
# SQL Server
# ---------------------------------------------------------------------------
class VigiaSQLServer:
    engine = "sqlserver"

    def __init__(self, conexao):
        self.conexao = conexao

    def conferir(self) -> list[Achado]:
        achados: list[Achado] = []
        with self.conexao.cursor() as cur:
            cur.execute("""
                select s.esquema, s.tabela,
                       case when d.tabela is null then 0 else 1 end
                  from guarda.sem_protecao s
                  left join guarda.triggers_desativados d
                         on d.esquema = s.esquema and d.tabela = s.tabela
            """)
            for esquema, tabela, desativada in cur.fetchall():
                if desativada:
                    achados.append(
                        Achado(
                            "trigger desativada",
                            (esquema, tabela),
                            "DISABLE TRIGGER foi aplicado",
                        )
                    )
                else:
                    achados.append(
                        Achado(
                            "tabela sem trigger",
                            (esquema, tabela),
                            "criada fora do alcance do DDL trigger, ou trigger removida",
                        )
                    )

            cur.execute("""
                select name, is_disabled from sys.triggers
                 where parent_class_desc = 'DATABASE' and name like 'guarda[_]%'
            """)
            presentes = {nome: bool(desab) for nome, desab in cur.fetchall()}
            if not presentes:
                achados.append(
                    Achado(
                        "DDL trigger sumiu",
                        "guarda_ddl",
                        "sem ele o banco para de adotar tabela nova e de barrar DROP",
                    )
                )
            for nome, desabilitado in presentes.items():
                if desabilitado:
                    achados.append(
                        Achado("DDL trigger desativado", nome, "está instalado mas desabilitado")
                    )
        return achados

    def corrigir(self, achados: list[Achado]) -> None:
        with self.conexao.cursor() as cur:
            for achado in achados:
                if achado.tipo in ("tabela sem trigger", "trigger desativada"):
                    cur.execute("EXEC guarda.instalar ?, ?", achado.partes)
                    achado.corrigido = True
                elif achado.tipo == "DDL trigger desativado":
                    nome = achado.alvo.replace("]", "]]")
                    cur.execute(f"ENABLE TRIGGER [{nome}] ON DATABASE")
                    achado.corrigido = True
        self.conexao.commit()

    def registrar(self, achados: list[Achado], corrigiu: bool) -> None:
        with self.conexao.cursor() as cur:
            cur.execute(
                """
                insert into guarda.evento
                    (resultado, comando, justificativa, ambiente,
                     usuario, usuario_efetivo, aplicacao)
                values ('configuracao', ?, ?,
                        (select valor from guarda.config where chave = 'ambiente'),
                        ?, user_name(), 'guarda-rearmar')
                """,
                (
                    "WATCHDOG CORRIGIU" if corrigiu else "WATCHDOG ENCONTROU",
                    "; ".join(f"{a.tipo}: {a.alvo}" for a in achados)[:1000],
                    os.environ.get("USERNAME") or os.environ.get("USER") or "watchdog",
                ),
            )
        self.conexao.commit()


POSTGRES = (VigiaPostgres, repo.RepositorioPostgres.conectar)
MYSQL = (VigiaMySQL, repo.RepositorioMySQL.conectar)
SQLSERVER = (VigiaSQLServer, repo.RepositorioSQLServer.conectar)

VIGIAS: dict[str, tuple[Callable[..., Any], Callable[[str], repo.RepositorioSQL]]] = {
    "postgresql": POSTGRES,
    "postgres": POSTGRES,
    "mysql": MYSQL,
    "sqlserver": SQLSERVER,
    "mssql": SQLSERVER,
}


def criar_vigia(engine: str, dsn: str):
    engine = (engine or "").lower()
    if engine not in VIGIAS:
        raise repo.ErroDeUso(f"Engine desconhecida: {engine}")
    classe_vigia, conectar = VIGIAS[engine]
    repositorio = conectar(dsn)
    return classe_vigia(repositorio.conexao), repositorio


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="guarda-rearmar",
        description="Confere se a proteção continua ligada, e devolve o que faltar.",
    )
    ap.add_argument("--engine", required=True, help="postgresql, mysql ou sqlserver")
    ap.add_argument("--dsn", default=None, help="string de conexão, ou use GUARDA_DSN")
    ap.add_argument("--conferir", action="store_true", help="apenas relata, não altera nada")
    ap.add_argument(
        "--silencioso", action="store_true", help="não escreve nada quando está tudo certo"
    )
    args = ap.parse_args(argv)

    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            with contextlib.suppress(ValueError, OSError):
                fluxo.reconfigure(encoding="utf-8")

    dsn = args.dsn or os.environ.get("GUARDA_DSN", "")
    if not dsn:
        print("guarda-rearmar: informe --dsn ou a variável GUARDA_DSN", file=sys.stderr)
        return 2

    try:
        vigia, repositorio = criar_vigia(args.engine, dsn)
    except repo.ErroDeUso as e:
        print(f"guarda-rearmar: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"guarda-rearmar: não consegui conectar: {e}", file=sys.stderr)
        return 2

    try:
        achados = vigia.conferir()

        if not achados:
            if not args.silencioso:
                print("guarda-rearmar: proteção íntegra, nada a fazer.")
            return 0

        print(f"guarda-rearmar: {len(achados)} problema(s) na proteção:")

        if not args.conferir:
            vigia.corrigir(achados)

        for achado in achados:
            print(achado)

        vigia.registrar(achados, corrigiu=not args.conferir)

        pendentes = [a for a in achados if not a.corrigido]
        if pendentes:
            print(f"\n{len(pendentes)} item(ns) exigem uma pessoa. Veja docs/operacao.md.")
        return 1
    except Exception as e:
        print(f"guarda-rearmar: falhou no meio do caminho: {e}", file=sys.stderr)
        return 2
    finally:
        repositorio.fechar()


if __name__ == "__main__":
    sys.exit(main())
