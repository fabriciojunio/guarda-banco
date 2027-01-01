# guarda-banco

*[Read this in English](README.en.md)*

[![testes](https://github.com/fabriciojunio/guarda-banco/actions/workflows/testes.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/testes.yml)
[![qualidade](https://github.com/fabriciojunio/guarda-banco/actions/workflows/qualidade.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/qualidade.yml)
[![segurança](https://github.com/fabriciojunio/guarda-banco/actions/workflows/seguranca.yml/badge.svg)](https://github.com/fabriciojunio/guarda-banco/actions/workflows/seguranca.yml)

Proteção contra `DELETE` e `UPDATE` acidentais dentro do servidor de banco.

A proteção fica no banco, não no cliente. Isso é o ponto: se cada pessoa
usa DBeaver, Workbench, SSMS, psql, script Python ou o que preferir, não
existe configuração de cliente que dê conta. Trigger no servidor vale para
todos, inclusive para o script que alguém rodou do notebook às 19h de uma
sexta.

## O que ele realmente faz

O núcleo não é detectar `DELETE` sem `WHERE`. Isso é o caso fácil, e a
maioria dos clientes gráficos já avisa.

O que destrói dados em empresa é o `WHERE` que a pessoa achou que
filtrava 3 linhas e filtrava 400 mil. Então o guard mede **quantas linhas
o comando vai afetar** e aborta acima de um limite. Uma regra só cobre
`DELETE` sem `WHERE`, `UPDATE` sem `WHERE`, `WHERE` amplo demais, `OR` no
lugar de `AND`, filtro de data errado, cascata inesperada e mais uns
quantos. O catálogo completo está em [docs/catalogo-incidentes.md](docs/catalogo-incidentes.md).

Quando o comando é intencional mesmo, você declara:

```sql
BEGIN;
SELECT guarda.liberar('expurgo de logs anteriores a 2023, OS-4821');
DELETE FROM log_acesso WHERE criado_em < '2023-01-01';
-- olha o número de linhas
COMMIT;
```

A liberação vale só naquela transação (ou por 60 segundos, no SQL Server e
no MySQL). Com autocommit ligado ela morre antes do comando chegar, o que
força o hábito que mais evita perda de dados: rodar dentro de transação e
olhar o resultado antes de confirmar.

## Camadas

| Camada | O que pega | Onde fica |
|--------|-----------|-----------|
| Limite de linhas | volume: `DELETE`/`UPDATE` grande demais | trigger no servidor |
| `TRUNCATE` | limpeza de tabela inteira | trigger (PostgreSQL) ou privilégio |
| DDL | `DROP TABLE`, `DROP COLUMN`, `DROP SCHEMA` | event trigger / DDL trigger / privilégio |
| Antissabotagem | remover ou desativar o próprio guard | event trigger / DDL trigger |
| Auditoria | quem fez, de onde, com que justificativa | tabela `guarda.evento` |
| Privilégio | tudo que trigger não alcança | `GRANT`/`REVOKE`/`DENY` |
| Linter | `= NULL`, `OR` sem parênteses, junção faltando | hook de pre-commit |
| Painel | ver a situação, ligar e desligar com motivo obrigatório | tela local |

## Cobertura por engine

Nem tudo dá em todo banco. O que muda:

|  | PostgreSQL | SQL Server | MySQL |
|--|-----------|-----------|-------|
| Limite de linhas | sim, aborta antes de apagar | sim, aborta depois e desfaz | sim, depende do performance_schema |
| Cascata de FK entra na conta | sim | sim | **não**, MySQL não dispara trigger em cascata |
| `TRUNCATE` | trigger própria | só privilégio | só privilégio |
| DDL destrutivo | event trigger | DDL trigger | só privilégio |
| Tabela nova adotada sozinha | sim | sim | não, rode o gerador |
| Bloqueio fica auditado | log do servidor | tabela | não, precisa de plugin |
| Liberação pode ser forjada | não, é assinada | não, é assinada | **sim**, é variável de sessão |
| Soma o que foi apagado na transação | sim, 5.000 linhas por padrão | não | não |

O PostgreSQL é o mais completo dos três, por causa dos event triggers e
das triggers de statement. O MySQL é o mais limitado, e vale ler
[docs/limitacoes.md](docs/limitacoes.md) antes de prometer proteção para a
equipe.

Os três rodam de verdade na CI a cada push: PostgreSQL 13 a 18, MySQL 8.4 e
SQL Server 2022, com o teste de aceitação dentro do banco e uma bateria de
ataques por fora.

## Quanto custa

Medido no PostgreSQL 17, num notebook com Windows, 100 mil linhas, mediana de 7
repetições ([custo.json](docs/medidas/custo.json)):

| Operação | Sem o guard | Com o guard |
|----------|------------:|------------:|
| Apagar 100 mil linhas de uma vez | 0,23 µs por linha | 5,12 µs por linha |
| Alterar 100 mil linhas de uma vez | 2,71 µs por linha | 6,79 µs por linha |
| Alterar uma linha | 6,3 µs | 40,2 µs |

Na tela de um sistema, 34 milionésimos de segundo a mais não aparecem. Numa
carga que apaga milhões de linhas, aparecem: meio minuto a cada 6 milhões. Por
isso a carga noturna merece política própria.

## Limite que sai do histórico

Limite chutado dá errado dos dois jeitos: baixo demais, o time libera tudo sem
ler; alto demais, não protege. A etapa `06-analise.sql` lê a auditoria dos
últimos 90 dias e diz onde o número não combina com o uso:

```sql
SELECT * FROM guarda.sugestao_limite;

-- o que um limite de 2000 teria bloqueado nesse histórico?
SELECT * FROM guarda.simular_limite('public', 'pedido', 'UPDATE', 2000);
```

Ela sugere subir quando a mesma tabela foi liberada em pelo menos três dias
diferentes, e descer quando o maior comando em vinte ou mais nem chegou à metade
do limite. É sugestão: quem aplica é uma pessoa, com motivo.

Uma coisa que a CI mostrou e vale saber antes de instalar no MySQL: o
`sql_safe_updates` barra `DELETE` e `UPDATE` sem `WHERE` com chave **antes**
de a trigger rodar, e `guarda.liberar()` não passa por cima dele. Ou seja,
no MySQL o expurgo grande sempre sai em lote. Está explicado em
[docs/operacao.md](docs/operacao.md).

## Instalação

**Rode primeiro em homologação, com o teste de aceitação.** Cada pasta tem
um `90-teste-aceitacao.sql` que cria um esquema próprio, tenta uns quinze
acidentes clássicos e diz o que passou.

### PostgreSQL 13 ou superior

```bash
psql -h host -U postgres -d seu_banco -f postgresql/01-base.sql
psql -h host -U postgres -d seu_banco -f postgresql/02-guardas-dml.sql
psql -h host -U postgres -d seu_banco -f postgresql/03-guardas-ddl.sql
psql -h host -U postgres -d seu_banco -f postgresql/04-instalador.sql

# leia antes, este arquivo é receita e mexe em papéis
psql -h host -U postgres -d seu_banco -f postgresql/05-papeis.sql

# opcional: sugere limites a partir do histórico de auditoria
psql -h host -U postgres -d seu_banco -f postgresql/06-analise.sql

# proteger as tabelas
psql -h host -U postgres -d seu_banco -c "SELECT * FROM guarda.instalar_esquema('public')"

# conferir
psql -h host -U postgres -d seu_banco -c "SELECT * FROM guarda.sem_protecao"
```

Precisa de superusuário: event trigger só pode ser criado por superusuário.

### SQL Server 2016+

```
sqlcmd -S servidor -d seu_banco -i sqlserver\01-base.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\02-instalador.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\03-guardas-ddl.sql
sqlcmd -S servidor -d seu_banco -i sqlserver\04-permissoes.sql

sqlcmd -S servidor -d seu_banco -Q "EXEC guarda.instalar_banco"
sqlcmd -S servidor -d seu_banco -Q "SELECT * FROM guarda.sem_protecao"
```

### MySQL 8.0.30 ou superior

Use o cliente `mysql` ou uma ferramenta que respeite `DELIMITER`.

```bash
mysql -h host -u root -p < mysql/01-base.sql
mysql -h host -u root -p < mysql/02-servidor.sql      # roda o diagnóstico no fim
mysql -h host -u root -p < mysql/03-gerador-triggers.sql

# leia antes, mexe em privilégios
mysql -h host -u root -p < mysql/04-privilegios.sql

# o MySQL não aceita CREATE TRIGGER em SQL dinâmico, então o gerador
# devolve as instruções e você executa
mysql -N -B -e "CALL guarda.gerar('seu_banco')" | mysql
mysql -e "SELECT * FROM guarda.sem_protecao"
```

Confira o diagnóstico antes de considerar instalado:

```sql
CALL guarda.diagnostico();
```

## Depois de ligado, continua ligado

Esta é a promessa do sistema, e ela é levada a sério: uma vez instalada, a
proteção fica de pé sozinha até uma pessoa desligar de propósito. Não cai
sozinha, não expira, não depende de ninguém lembrar de nada.

O que sustenta isso:

| Risco de a proteção cair | O que segura |
|--------------------------|--------------|
| Servidor reiniciou | Trigger e política moram no catálogo do banco, não em memória. Testado com reinício de verdade. |
| Alguém criou uma tabela nova | PostgreSQL e SQL Server adotam na hora, por trigger de DDL. MySQL não tem isso, e por isso existe o watchdog. |
| Alguém tentou remover ou desabilitar a trigger | Bloqueado em PostgreSQL e SQL Server. Exceção: no SQL Server, o comando avulso `DISABLE TRIGGER` não gera evento de DDL, e quem percebe é o watchdog. |
| Liberação esquecida ligada | Impossível: `guarda.liberar()` vale só na transação atual (PostgreSQL) ou expira em 60 segundos (SQL Server e MySQL). Fechar sozinha é o padrão. |
| Sessão nova, conexão nova, cliente diferente | Irrelevante. A proteção é do servidor, não da sessão. |
| Alguém removeu na marra, com superusuário | O watchdog devolve na próxima passada e deixa rastro na auditoria. |

O único jeito de a proteção parar é alguém desligar explicitamente, pelo
painel ou por `UPDATE` em `guarda.politica`, e isso exige justificativa e
fica registrado com nome e horário.

### Watchdog

```bash
python ferramentas/rearmar.py --engine mysql --conferir   # só relata
python ferramentas/rearmar.py --engine mysql              # relata e conserta
```

Ele procura tabela sem trigger, trigger desabilitada, event trigger que
sumiu e, no MySQL, `sql_safe_updates` desligado. Devolve o que faltar.

A regra que ele nunca quebra: **tabela desligada de propósito continua
desligada.** O watchdog repõe a trigger que sumiu, mas jamais mexe em
`guarda.politica.ativo`. Quem desligou foi uma pessoa, e só uma pessoa
religa. Sem isso ele atrapalharia a carga noturna que alguém desligou de
propósito, e aí o time desinstalaria o guard inteiro.

Código de saída pensado para monitoramento: `0` tudo certo, `1` achou (ou
consertou) algo, `2` não conseguiu conectar. Para agendar, ver
[docs/operacao.md](docs/operacao.md).

No PostgreSQL e no SQL Server o watchdog é rede de segurança, porque o
banco já se adota sozinho. **No MySQL ele é obrigatório**: sem trigger de
DDL, e sem `CREATE TRIGGER` em prepared statement, não existe forma de o
MySQL se rearmar por dentro. Toda tabela criada depois da instalação nasce
desprotegida até o watchdog passar.

## Painel

Tela para ver a situação e ligar ou desligar a proteção sem precisar
escrever SQL.

![Painel do guarda-banco](docs/painel.png)

```bash
pip install "psycopg[binary]"      # ou PyMySQL, ou pyodbc

# aponta para o banco
export GUARDA_DSN="host=servidor port=5432 dbname=loja user=postgres"
python painel/servidor.py --engine postgresql

# para só olhar, sem risco de mexer
python painel/servidor.py --engine postgresql --somente-leitura

# para ver a cara dele sem banco nenhum
python painel/servidor.py --engine demo
```

Abre em <http://127.0.0.1:8777>.

O que ele faz:

- mostra se a proteção está inteira, parcial ou desligada, e quantas tabelas
  estão em cada situação
- lista as tabelas com o limite de cada uma e o número de linhas
- liga e desliga a proteção por tabela, e ajusta limites
- mostra os últimos eventos, inclusive as tentativas bloqueadas

Três decisões de desenho, porque a tela é justamente o ponto onde alguém
pode desligar a proteção com um clique:

**Motivo obrigatório.** Nada é alterado sem uma justificativa de pelo menos
15 caracteres, e ela vai para `guarda.evento` junto com o usuário do
sistema operacional. A mesma regra do `guarda.liberar()` no banco.

![Confirmação antes de desativar](docs/painel-confirmacao.png)

**A confirmação mostra o tamanho do estrago.** Antes de desativar, a tela
diz quantas linhas aquela tabela tem, para a decisão não ser abstrata.

**Escuta só em 127.0.0.1.** O painel não tem senha, então não é coisa para
ficar aberta na rede. Se precisar de acesso remoto, use túnel SSH em vez de
`--host 0.0.0.0`. Rodar com `--somente-leitura` é a forma segura de deixar o
time todo olhar.

Desativar pelo painel **não remove a trigger**. O banco continua contando e
auditando, só para de bloquear. Para remover de verdade existe o
`99-desinstalar.sql`.

### Linter (opcional, para migrações versionadas)

```bash
python lint/guarda_lint.py migracoes/

# no repositório do projeto
git config guarda.lint /caminho/do/guarda-banco/lint/guarda_lint.py
cp /caminho/do/guarda-banco/lint/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```

O hook lê o que está indo para o commit, e não o arquivo do disco, e recusa o
commit se não conseguir rodar. Cada banco tem seu dialeto (`--dialeto
postgresql`, `sqlserver` ou `mysql`); sem a opção, ele tenta adivinhar.

Só precisa de Python 3.10 ou superior, nada de dependência externa. No
console do Windows, `chcp 65001` deixa os acentos legíveis.

## Testes

```bash
pip install --require-hashes -r requisitos/dev.txt

pytest testes/lint testes/painel testes/ferramentas     # sem banco

# com um servidor de TESTE: cada teste cria o próprio banco e apaga no fim
export GUARDA_DSN="host=127.0.0.1 port=5432 dbname=postgres user=postgres"
pytest testes/postgresql
```

Para validar o SQL sem tocar em banco nenhum da empresa, existe um script
que sobe um PostgreSQL descartável, instala o guarda, roda o teste de
aceitação e derruba tudo no fim:

```powershell
.\ferramentas\postgres-local.ps1
.\ferramentas\postgres-local.ps1 -Manter    # deixa no ar para usar o painel
```

Precisa dos binários do PostgreSQL (`scoop install postgresql`).

| Pasta | Testes | O que prova |
|-------|-------:|-------------|
| `testes/postgresql` | 196 | atualização da versão 1, limite, cascata, partição, transação, sessões ao mesmo tempo, falsificação de liberação, papéis |
| `testes/painel` | 106 | ataques HTTP (outra origem, DNS rebinding, pedido torto), validação, contraste das cores |
| `testes/lint` | 76 | regras, dialetos e os pontos cegos que já existiram |
| `testes/sqlserver` | 34 | ataques com o servidor de verdade |
| `testes/mysql` | 18 | ataques com o servidor de verdade |
| `testes/ferramentas` | 6 | watchdog |

Além deles, cada pasta de banco tem um `90-teste-aceitacao.sql`, que roda sem
Python, do jeito que o DBA vai rodar: 17 casos no PostgreSQL, 16 no SQL Server e
12 no MySQL.

O teste que fecha o ciclo desliga uma tabela pelo painel, confirma que o
`DELETE` grande passa a ser aceito pelo banco, religa e confirma que volta a
bloquear. É a única forma de provar que o botão mexe na proteção de verdade.

## Ajuste

Limite global:

```sql
UPDATE guarda.config SET valor = '1000' WHERE chave = 'limite_delete_padrao';
```

Limite por tabela, que é o ajuste que você vai usar de verdade:

```sql
INSERT INTO guarda.politica (esquema, tabela, limite_delete, limite_update, observacao)
VALUES ('public', 'log_acesso', 10000, 500, 'tabela de log, expurgo diário em lotes');
```

Desligar em uma tabela, de propósito e com rastro:

```sql
INSERT INTO guarda.politica (esquema, tabela, ativo, observacao)
VALUES ('public', 'staging_importacao', false, 'staging recriada a cada carga, OS-4821');
```

## Antes de anunciar para a equipe

Três coisas que decidem se isso vai funcionar ou virar piada interna:

1. **Rodar o teste de aceitação em homologação.** Não confie no README,
   confie na saída do teste no seu ambiente.
2. **Medir o custo.** A trigger roda por linha afetada. Meça no seu servidor
   com `ferramentas/medir_custo.py`. Se o seu ETL noturno apaga milhões de
   linhas, trate essas tabelas na política antes de ligar em produção.
3. **Combinar a válvula de escape.** Se as pessoas não souberem como
   liberar quando é legítimo, em uma semana alguém pede para desligar tudo.
   [docs/operacao.md](docs/operacao.md) serve para colar no canal do time.

## Estrutura

```
docs/
  catalogo-incidentes.md   os 27 erros levantados e onde cada um é pego
  implantacao.md           roteiro para levar à empresa, começando sem bloquear
  operacao.md              runbook: liberar, investigar, ajustar, rotina semanal
  limitacoes.md            o que não pega e quem passa por cima
  adr/                     as decisões de projeto e o que foi descartado
  DESIGN.md                regras e cores do painel
  medidas/                 resultado do medidor de custo
postgresql/                01 a 06, teste de aceitação, desinstalação
sqlserver/                 01 a 04, teste de aceitação, desinstalação
mysql/                     01 a 04, teste, desinstalação, regras de ProxySQL
painel/                    servidor.py, index.html, repositorio.py
lint/                      guarda_lint.py, hook de pre-commit
ferramentas/               rearmar.py (watchdog), medir_custo.py, postgres-local.ps1
testes/                    uma pasta por assunto
```

## O que isto não é

Não é substituto de backup com PITR e restauração testada. Não protege
contra quem tem privilégio de superusuário e quer mesmo apagar. Não pega
erro que afeta poucas linhas, mas as erradas. Serve para uma coisa
específica: transformar "apaguei a tabela inteira" em uma mensagem de erro
e um susto de dez segundos.
