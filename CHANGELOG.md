# Changelog

Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.0.0/),
versionamento conforme [SemVer](https://semver.org/lang/pt-BR/).

## [2.0.0] - 2027-01-01

Revisão de segurança dos três bancos, do painel, do watchdog e do linter. Cada
falha abaixo foi reproduzida antes da correção e tem teste.

### Muda para quem já usa

- PostgreSQL mínimo passa a 13 e MySQL mínimo a 8.0.30. MariaDB saiu: nunca
  tinha sido testado
- `liberar` e `manutencao` gravam valor assinado. Script que escrevia a variável
  de sessão na mão para de funcionar, e era essa a ideia
- Existe limite por transação no PostgreSQL (`limite_transacao_padrao`, 5.000
  linhas). Expurgo em laço dentro de uma transação só pode passar a ser barrado
- O hook de pre-commit acha o linter por `git config guarda.lint`
- `ferramentas/testar.py` saiu. Os testes ficam em `testes/` e rodam com `pytest`

Para atualizar no PostgreSQL, rode de novo as etapas de 01 a 04 e depois
`guarda.instalar_esquema`. Política, configuração e auditoria da versão 1 ficam.
O último passo importa: a versão 1 não adotava tabela criada com
`CREATE TABLE AS`, e ele cobre as que ficaram de fora.

### Segurança

- **Watchdog:** tabela com nome malicioso fazia o watchdog executar SQL do
  usuário com o privilégio dele
- **Liberação forjada:** qualquer usuário escrevia a variável de sessão e se
  liberava sem justificativa (PostgreSQL e SQL Server; no MySQL continua
  possível, ver limitações)
- **Painel:** aceitava pedido de outro site aberto no navegador, e a proteção
  contra DNS rebinding não existia
- **Painel:** erro no meio deixava a transação aberta e a conexão inutilizada
- **MySQL:** o papel do dia a dia podia escrever na auditoria

### Adicionado

- Sugestão de limite a partir do histórico e simulação de um limite novo
  (`postgresql/06-analise.sql`), também no painel
- `guarda.politica_orfa`: regra que ficou de tabela que não existe mais
- Medidor de custo (`ferramentas/medir_custo.py`)
- Dialetos no linter: `postgresql`, `sqlserver` e `mysql`
- SQL Server 2022 executado na CI, e PostgreSQL de 13 a 18
- Decisões de projeto em `docs/adr` e regras de desenho em `docs/DESIGN.md`

### Corrigido

- SQL Server: painel e watchdog não funcionavam, porque a auditoria recusava os
  valores que eles gravam. Só apareceu quando rodou num servidor de verdade
- SQL Server: `SELECT INTO` quebrava com o guard instalado
- Painel mostrava como protegida a tabela com a trigger desativada
- Linter não via SQL dentro de função, arquivo em UTF-16 nem comentário aninhado

### Alterado

- Contagem no PostgreSQL gasta menos por linha
- Painel redesenhado: o que está sem proteção vem primeiro

## [1.0.0] - 2026-07-31

Primeira versão utilizável em produção. PostgreSQL e MySQL rodam na CI a
cada push. SQL Server está escrito e revisado, mas ainda não foi executado
em servidor real.

### Adicionado

- **PostgreSQL**: contagem por linha que aborta antes de apagar, proteção
  de `TRUNCATE`, event triggers para DDL destrutivo, antissabotagem e
  adoção automática de tabelas novas
- **SQL Server**: mesma ideia com trigger `AFTER` e DDL trigger
- **MySQL**: contador via `performance_schema`, com os pontos cegos
  documentados em `docs/limitacoes.md`
- **Painel** local para ver a situação e ligar ou desligar a proteção, com
  motivo obrigatório de 15 caracteres que vai para a auditoria
- **Watchdog** (`ferramentas/rearmar.py`) que devolve a proteção removida e
  adota tabela nova no MySQL, sem nunca religar o que uma pessoa desligou
  de propósito
- **Linter** de SQL para migrações, com hook de pre-commit
- Catálogo dos 27 incidentes levantados e o que cada camada pega
- Guia de implantação na empresa, em `docs/implantacao.md`
- 83 testes de Python e 17 casos de aceitação rodando dentro do banco

### Detalhes que custaram caro para descobrir

- **Cascata zerava o contador.** `DELETE` em cascata gera comando interno
  na tabela filha, que disparava o `BEFORE STATEMENT` e zerava a conta do
  pai. Corrigido com contagem de nível de aninhamento.
- **`sql_safe_updates` age antes da trigger no MySQL**, e `guarda.liberar()`
  não passa por cima dele. No MySQL, expurgo grande sempre sai em lote.
