#!/usr/bin/env python3
"""Mede quanto o guarda custa no PostgreSQL, com e sem a proteção.

    python ferramentas/medir_custo.py --linhas 100000 --repeticoes 7
    python ferramentas/medir_custo.py --saida docs/medidas/custo.json

Precisa de GUARDA_DSN apontando para um servidor de TESTE. Cria um banco
próprio, mede e derruba.

Cada cenário roda dentro de uma transação desfeita no fim, então as
repetições partem do mesmo estado. O resultado é a mediana, que não se
deixa levar por uma repetição que pegou o disco ocupado.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time
import uuid
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ETAPAS = ("01-base", "02-guardas-dml", "03-guardas-ddl", "04-instalador")
COMANDOS_CURTOS = 2000

CENARIOS = {
    "apagar_em_massa": "delete from medida",
    "alterar_em_massa": "update medida set valor = valor + 1",
}


def preparar(conexao, linhas: int, pasta_sql: Path) -> None:
    for etapa in ETAPAS:
        conexao.execute((pasta_sql / f"{etapa}.sql").read_text(encoding="utf-8"))
    conexao.execute("create table medida (id int primary key, valor int, texto text)")
    conexao.execute(
        "insert into medida select g, 0, repeat('x', 60) from generate_series(1, %s) g",
        (linhas,),
    )
    conexao.execute(
        "insert into guarda.politica (esquema, tabela, limite_delete, limite_update) "
        "values ('public', 'medida', %s, %s)",
        (linhas * 2, linhas * 2),
    )


def cronometrar_massa(conexao, comando: str, repeticoes: int) -> float:
    tempos = []
    for _ in range(repeticoes):
        conexao.execute("vacuum analyze medida")
        conexao.execute("begin")
        inicio = time.perf_counter()
        conexao.execute(comando)
        tempos.append(time.perf_counter() - inicio)
        conexao.execute("rollback")
    return statistics.median(tempos)


def cronometrar_uma_linha(conexao, repeticoes: int) -> float:
    """Tempo por comando de uma linha, que é o que a aplicação faz o dia todo.

    O laço roda dentro do servidor para medir o guarda, e não a rede.
    """
    tempos = []
    for _ in range(repeticoes):
        conexao.execute("vacuum analyze medida")
        conexao.execute("begin")
        inicio = time.perf_counter()
        conexao.execute(
            f"do $$ begin for i in 1..{COMANDOS_CURTOS} loop "
            "update medida set valor = valor + 1 where id = i; end loop; end $$"
        )
        tempos.append((time.perf_counter() - inicio) / COMANDOS_CURTOS)
        conexao.execute("rollback")
    return statistics.median(tempos)


def medir(conexao, linhas: int, repeticoes: int) -> dict[str, float]:
    resultado = {
        nome: cronometrar_massa(conexao, comando, repeticoes) / linhas * 1e6
        for nome, comando in CENARIOS.items()
    }
    resultado["alterar_uma_linha"] = cronometrar_uma_linha(conexao, repeticoes) * 1e6
    return resultado


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Mede o custo do guarda no PostgreSQL.")
    ap.add_argument("--linhas", type=int, default=100_000)
    ap.add_argument("--repeticoes", type=int, default=5)
    ap.add_argument("--sql", type=Path, default=RAIZ / "postgresql", help="pasta com os scripts")
    ap.add_argument("--saida", type=Path, default=None, help="grava o resultado em JSON")
    args = ap.parse_args(argv)

    dsn = os.environ.get("GUARDA_DSN")
    if not dsn:
        print("medir_custo: defina GUARDA_DSN com um servidor de teste", file=sys.stderr)
        return 2

    import psycopg
    from psycopg.conninfo import make_conninfo

    banco = f"guarda_custo_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute(f"create database {banco}")
        try:
            with psycopg.connect(make_conninfo(dsn, dbname=banco), autocommit=True) as conexao:
                preparar(conexao, args.linhas, args.sql)
                com = medir(conexao, args.linhas, args.repeticoes)
                conexao.execute("select guarda.desinstalar('public', 'medida')")
                sem = medir(conexao, args.linhas, args.repeticoes)
                versao = conexao.info.server_version // 10000
        finally:
            admin.execute(f"drop database {banco}")

    relatorio = {
        "postgresql": versao,
        "sistema": platform.system(),
        "linhas": args.linhas,
        "repeticoes": args.repeticoes,
        "unidade": "microssegundos por linha",
        "cenarios": {
            nome: {
                "sem_guarda": round(sem[nome], 2),
                "com_guarda": round(com[nome], 2),
                "acrescimo": round(com[nome] - sem[nome], 2),
            }
            for nome in com
        },
    }
    texto = json.dumps(relatorio, ensure_ascii=False, indent=2)
    print(texto)
    if args.saida:
        args.saida.parent.mkdir(parents=True, exist_ok=True)
        args.saida.write_text(texto + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
