# guarda-banco

*[Leia em português](README.md)*

[![testes](https://github.com/fabriciojunio/guarda-banco/actions/workflows/testes.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/testes.yml)
[![qualidade](https://github.com/fabriciojunio/guarda-banco/actions/workflows/qualidade.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/qualidade.yml)
[![segurança](https://github.com/fabriciojunio/guarda-banco/actions/workflows/seguranca.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/seguranca.yml)

Protection against accidental `DELETE` and `UPDATE`, inside the database server.

The protection lives in the database, not in the client. That is the point: if each person uses DBeaver,
Workbench, SSMS, psql, a Python script or whatever they prefer, no client setting can cover them all. A
trigger on the server applies to everyone, including the script someone ran from a laptop at 7 p.m. on a
Friday.

The database objects have Portuguese names (`guarda` means "guard" and `liberar` means "release"). The other
documents in this repository are in Portuguese.

## What it really does

The core is not detecting a `DELETE` without `WHERE`. That is the easy case, and most graphical clients already
warn about it.

What destroys data in companies is the `WHERE` that someone thought matched 3 rows and matched 400 thousand. So
the guard measures **how many rows the command will affect** and aborts above a limit. A single rule covers
`DELETE` without `WHERE`, `UPDATE` without `WHERE`, a `WHERE` that is too broad, `OR` instead of `AND`, a wrong
date filter, an unexpected cascade and a few more. The full catalog is in
[docs/catalogo-incidentes.md](docs/catalogo-incidentes.md).

When the command really is intentional, you declare it:

```sql
BEGIN;
SELECT guarda.liberar('expurgo de logs anteriores a 2023, OS-4821');
DELETE FROM log_acesso WHERE criado_em < '2023-01-01';
-- check the number of rows
COMMIT;
```

The release is only valid in that transaction (or for 60 seconds, on SQL Server and MySQL). With autocommit on it
dies before the command arrives, which forces the habit that prevents the most data loss: running inside a
transaction and looking at the result before committing.

## Layers

| Layer | What it catches | Where it lives |
|--------|-----------|-----------|
| Row limit | volume: a `DELETE`/`UPDATE` that is too large | trigger on the server |
| `TRUNCATE` | wiping a whole table | trigger (PostgreSQL) or privilege |
| DDL | `DROP TABLE`, `DROP COLUMN`, `DROP SCHEMA` | event trigger / DDL trigger / privilege |
| Anti-tampering | removing or disabling the guard itself | event trigger / DDL trigger |
| Audit | who did it, from where, with what justification | `guarda.evento` table |
| Privilege | everything a trigger cannot reach | `GRANT`/`REVOKE`/`DENY` |
| Linter | `= NULL`, `OR` without parentheses, missing join | pre-commit hook |
| Dashboard | see the status, turn on and off with a mandatory reason | local screen |

## Coverage by engine

Not everything is possible in every database. What changes:

|  | PostgreSQL | SQL Server | MySQL |
|--|-----------|-----------|-------|
| Row limit | yes, aborts before deleting | yes, aborts afterwards and rolls back | yes, depends on performance_schema |
| FK cascade counts | yes | yes | **no**, MySQL does not fire triggers on cascade |
| `TRUNCATE` | its own trigger | privilege only | privilege only |
| Destructive DDL | event trigger | DDL trigger | privilege only |
| New table adopted automatically | yes | yes | no, run the generator |
| Block is audited | server log | table | no, needs a plugin |
| A release can be forged | no, it is signed | no, it is signed | **yes**, it is a session variable |
| Adds up what the transaction deleted | yes, 5,000 rows by default | no | no |

PostgreSQL is the most complete of the three, because of event triggers and statement triggers. MySQL is the most
limited, and it is worth reading [docs/limitacoes.md](docs/limitacoes.md) before promising protection to your team.

All three really run in CI on every push: PostgreSQL 13 to 18, MySQL 8.4 and SQL Server 2022, with the acceptance
test inside the database and a set of attacks from outside.

## What it costs

Measured on PostgreSQL 17, on a Windows laptop, 100 thousand rows, median of 7 runs
([custo.json](docs/medidas/custo.json)):

| Operation | Without the guard | With the guard |
|----------|------------:|------------:|
| Delete 100 thousand rows at once | 0.23 µs per row | 5.12 µs per row |
| Update 100 thousand rows at once | 2.71 µs per row | 6.79 µs per row |
| Update one row | 6.3 µs | 40.2 µs |

On a system screen nobody notices 34 millionths of a second. A load that deletes millions of rows does: half a
minute for every 6 million. That is why the nightly load deserves its own policy.

## Limits that come from history

A guessed limit fails both ways: too low and the team releases everything without reading, too high and it does not
protect. The `06-analise.sql` step reads the last 90 days of the audit and says where the number does not match the use:

```sql
SELECT * FROM guarda.sugestao_limite;

-- what would a limit of 2000 have blocked in that history?
SELECT * FROM guarda.simular_limite('public', 'pedido', 'UPDATE', 2000);
```

It suggests raising the limit when the same table was released on at least three different days, and lowering it when the
largest of twenty or more commands did not reach half of it. It is a suggestion: a person applies it, with a reason.

One thing CI showed, worth knowing before installing on MySQL: `sql_safe_updates` blocks a `DELETE` or `UPDATE`
without a key in the `WHERE` **before** the trigger runs, and `guarda.liberar()` does not override it. In other words,
on MySQL a large purge always goes in batches. This is explained in [docs/operacao.md](docs/operacao.md).

## Installation

**Run it in staging first, with the acceptance test.** Each folder has a `90-teste-aceitacao.sql` that creates its own
schema, tries some fifteen classic accidents and says what passed.

### PostgreSQL 13 or later

```bash
psql -h host -U postgres -d seu_banco -f postgresql/01-base.sql
psql -h host -U postgres -d seu_banco -f postgresql/02-guardas-dml.sql
psql -h host -U postgres -d seu_banco -f postgresql/03-guardas-ddl.sql
psql -h host -U postgres -d seu_banco -f postgresql/04-instalador.sql

# read it first: this file is a recipe and changes roles
psql -h host -U postgres -d seu_banco -f postgresql/05-papeis.sql

# optional: suggests limits from the audit history
psql -h host -U postgres -d seu_banco -f postgresql/06-analise.sql

# protect the tables
psql -h host -U postgres -d seu_banco -c "SELECT * FROM guarda.instalar_esquema('public')"

# check
psql -h host -U postgres -d seu_banco -c "SELECT * FROM guarda.sem_protecao"
```

It needs a superuser: only a superuser can create an event trigger.

### SQL Server 2016+

```
sqlcmd -S servidor -d seu_banco -i sqlserver\01-base.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\02-instalador.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\03-guardas-ddl.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\04-permissoes.sql

sqlcmd -S servidor -d seu_banco -Q "EXEC guarda.instalar_banco"
sqlcmd -S servidor -d seu_banco -Q "SELECT * FROM guarda.sem_protecao"
```

### MySQL 8.0.30 or later

Use the `mysql` client or a tool that respects `DELIMITER`.

```bash
mysql -h host -u root -p < mysql/01-base.sql
mysql -h host -u root -p < mysql/02-servidor.sql      # runs the diagnosis at the end
mysql -h host -u root -p < mysql/03-gerador-triggers.sql

# read it first: it changes privileges
mysql -h host -u root -p < mysql/04-privilegios.sql

# MySQL does not accept CREATE TRIGGER in dynamic SQL, so the generator
# returns the statements and you run them
mysql -N -B -e "CALL guarda.gerar('seu_banco')" | mysql
mysql -e "SELECT * FROM guarda.sem_protecao"
```

Check the diagnosis before considering it installed:

```sql
CALL guarda.diagnostico();
```

## Once on, it stays on

This is the promise of the system, and it is taken seriously: once installed, the protection stands on its own until a
person turns it off on purpose. It does not drop by itself, does not expire, and does not depend on anyone remembering
anything.

What supports this:

| Risk of the protection dropping | What holds it |
|--------------------------|--------------|
| The server restarted | Trigger and policy live in the database catalog, not in memory. Tested with a real restart. |
| Someone created a new table | PostgreSQL and SQL Server adopt it right away, through a DDL trigger. MySQL does not have that, which is why the watchdog exists. |
| Someone tried to remove or disable the trigger | Blocked on PostgreSQL and SQL Server. One exception: on SQL Server the standalone `DISABLE TRIGGER` command raises no DDL event, and the watchdog is what notices it. |
| A release left on by mistake | Impossible: `guarda.liberar()` is only valid in the current transaction (PostgreSQL) or expires in 60 seconds (SQL Server and MySQL). Closing by itself is the default. |
| New session, new connection, different client | Irrelevant. The protection belongs to the server, not to the session. |
| Someone removed it by force, as a superuser | The watchdog puts it back on the next pass and leaves a trace in the audit. |

The only way for the protection to stop is someone turning it off explicitly, from the dashboard or with an `UPDATE` on
`guarda.politica`, and that requires a justification and is recorded with name and time.

### Watchdog

```bash
python ferramentas/rearmar.py --engine mysql --conferir   # only reports
python ferramentas/rearmar.py --engine mysql              # reports and fixes
```

It looks for tables without a trigger, disabled triggers, event triggers that vanished and, on MySQL, `sql_safe_updates`
turned off. It puts back what is missing.

The rule it never breaks: **a table turned off on purpose stays off.** The watchdog restores a trigger that vanished, but
never touches `guarda.politica.ativo`. A person turned it off, and only a person turns it back on. Without this it would
get in the way of the nightly load someone turned off on purpose, and then the team would uninstall the whole guard.

Exit code designed for monitoring: `0` all good, `1` found (or fixed) something, `2` could not connect. To schedule it, see
[docs/operacao.md](docs/operacao.md).

On PostgreSQL and SQL Server the watchdog is a safety net, because the database already adopts tables by itself. **On MySQL
it is mandatory**: with no DDL trigger, and no `CREATE TRIGGER` in a prepared statement, MySQL has no way to rearm itself
from the inside. Every table created after the installation is born unprotected until the watchdog runs.

## Dashboard

A screen to see the status and turn the protection on or off without writing SQL.

![guarda-banco dashboard](docs/painel.png)

```bash
pip install "psycopg[binary]"      # or PyMySQL, or pyodbc

# point it to the database
export GUARDA_DSN="host=servidor port=5432 dbname=loja user=postgres"
python painel/servidor.py --engine postgresql

# just to look, with no risk of changing anything
python painel/servidor.py --engine postgresql --somente-leitura

# to see what it looks like with no database at all
python painel/servidor.py --engine demo
```

It opens at <http://127.0.0.1:8777>.

What it does:

- shows whether the protection is full, partial or off, and how many tables are in each state
- lists the tables with their limits and number of rows
- turns the protection on and off per table, and adjusts limits
- shows the latest events, including blocked attempts

Three design decisions, because the screen is exactly where someone can turn the protection off with one click:

**Mandatory reason.** Nothing changes without a justification of at least 15 characters, which goes to `guarda.evento` along
with the operating system user. The same rule as `guarda.liberar()` in the database.

![Confirmation before turning off](docs/painel-confirmacao.png)

**The confirmation shows the size of the damage.** Before turning off, the screen says how many rows that table has, so the
decision is not abstract.

**It only listens on 127.0.0.1.** The dashboard has no password, so it should not be left open on the network. If you need
remote access, use an SSH tunnel instead of `--host 0.0.0.0`. Running with `--somente-leitura` (read-only) is the safe way to
let the whole team look.

Turning off from the dashboard **does not remove the trigger**. The database keeps counting and auditing, it only stops
blocking. To really remove it there is `99-desinstalar.sql`.

### Linter (optional, for versioned migrations)

```bash
python lint/guarda_lint.py migracoes/

# in the project repository
git config guarda.lint /path/to/guarda-banco/lint/guarda_lint.py
cp /path/to/guarda-banco/lint/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

The hook reads what is going into the commit, not the file on disk, and refuses the commit if it cannot run. Each
database has its own dialect (`--dialeto postgresql`, `sqlserver` or `mysql`); without the option it tries to guess.

It only needs Python 3.10 or later, with no external dependency. In the Windows console, `chcp 65001` makes the accents
readable.

## Tests

```bash
pip install --require-hashes -r requisitos/dev.txt

pytest testes/lint testes/painel testes/ferramentas     # no database

# with a TEST server: each test creates its own database and drops it
export GUARDA_DSN="host=127.0.0.1 port=5432 dbname=postgres user=postgres"
pytest testes/postgresql
```

To validate the SQL without touching any company database, there is a script that starts a disposable PostgreSQL, installs the
guard, runs the acceptance test and tears everything down at the end:

```powershell
.\ferramentas\postgres-local.ps1
.\ferramentas\postgres-local.ps1 -Manter    # leaves it running to use the dashboard
```

It needs the PostgreSQL binaries (`scoop install postgresql`).

| Folder | Tests | What it proves |
|-------|-------:|-------------|
| `testes/postgresql` | 196 | upgrade from version 1, limit, cascade, partitions, transactions, concurrent sessions, forged releases, roles |
| `testes/painel` | 106 | HTTP attacks (other origins, DNS rebinding, malformed requests), validation, color contrast |
| `testes/lint` | 76 | rules, dialects and the blind spots that once existed |
| `testes/sqlserver` | 34 | attacks against the real server |
| `testes/mysql` | 18 | attacks against the real server |
| `testes/ferramentas` | 6 | watchdog |

Each database folder also has a `90-teste-aceitacao.sql`, which runs without Python, the way a DBA will run it: 17 cases on
PostgreSQL, 16 on SQL Server and 12 on MySQL.

The test that closes the loop turns a table off from the dashboard, confirms that the database now accepts the large `DELETE`,
turns it back on and confirms that it blocks again. It is the only way to prove that the button really changes the protection.

## Tuning

Global limit:

```sql
UPDATE guarda.config SET valor = '1000' WHERE chave = 'limite_delete_padrao';
```

Limit per table, the setting you will really use:

```sql
INSERT INTO guarda.politica (esquema, tabela, limite_delete, limite_update, observacao)
VALUES ('public', 'log_acesso', 10000, 500, 'tabela de log, expurgo diário em lotes');
```

Turning it off on one table, on purpose and with a trace:

```sql
INSERT INTO guarda.politica (esquema, tabela, ativo, observacao)
VALUES ('public', 'staging_importacao', false, 'staging recriada a cada carga, OS-4821');
```

## Before announcing it to the team

Three things decide whether this will work or become an inside joke:

1. **Run the acceptance test in staging.** Do not trust the README, trust the test output in your environment.
2. **Measure the cost.** The trigger runs for each affected row. Measure it with `ferramentas/medir_custo.py`. If your nightly
   ETL deletes millions of rows, handle those tables in the policy before turning it on in production.
3. **Agree on the escape valve.** If people do not know how to release a legitimate command, within a week someone asks to turn
   everything off. [docs/operacao.md](docs/operacao.md) is ready to paste in the team channel.

## Structure

```
docs/
  catalogo-incidentes.md   the 27 mistakes collected and where each one is caught
  implantacao.md           how to bring it to a company, starting without blocking
  operacao.md              runbook: release, investigate, tune, weekly routine
  limitacoes.md            what it does not catch and who can get past it
  adr/                     design decisions and what was discarded
  DESIGN.md                dashboard rules and colors
  medidas/                 output of the cost benchmark
postgresql/                01 to 06, acceptance test, uninstall
sqlserver/                 01 to 04, acceptance test, uninstall
mysql/                     01 to 04, test, uninstall, ProxySQL rules
painel/                    servidor.py, index.html, repositorio.py
lint/                      guarda_lint.py, pre-commit hook
ferramentas/               rearmar.py (watchdog), medir_custo.py, postgres-local.ps1
testes/                    one folder per subject
```

## What this is not

It is not a replacement for backups with PITR and tested restores. It does not protect against someone with superuser privileges
who really wants to delete. It does not catch mistakes that affect few rows, but the wrong ones. It does one specific job: turning
"I deleted the whole table" into an error message and a ten-second scare.
