-- =====================================================================
-- Guarda: trilhos de segurança contra DML/DDL destrutivo acidental
-- Etapa 1 de 5: esquema, configuração, auditoria e válvula de escape
--
-- Execute como superusuário ou dono do banco.
-- Requer PostgreSQL 13 ou superior.
-- =====================================================================

create schema if not exists guarda;
comment on schema guarda is
    'Proteção contra operações destrutivas acidentais. Ver guarda-banco/docs.';

-- ---------------------------------------------------------------------
-- Configuração global
-- ---------------------------------------------------------------------
create table if not exists guarda.config (
    chave     text primary key,
    valor     text not null,
    descricao text not null
);

insert into guarda.config (chave, valor, descricao) values
    ('ambiente',
     'producao',
     'producao | homologacao | desenvolvimento. Só informativo, aparece na auditoria.'),

    ('limite_delete_padrao',
     '500',
     'Linhas que um DELETE pode remover sem liberação explícita.'),

    ('limite_update_padrao',
     '500',
     'Linhas que um UPDATE pode alterar sem liberação explícita.'),

    ('limite_transacao_padrao',
     '5000',
     'Linhas que uma transação pode apagar (ou alterar) na mesma tabela somando vários comandos pequenos. Zero desliga.'),

    ('registrar_acima_de',
     '100',
     'Operações permitidas acima deste número de linhas vão para guarda.evento.'),

    ('exigir_justificativa',
     'sim',
     'Se sim, guarda.liberar() exige motivo com no mínimo 15 caracteres.'),

    ('papel_admin',
     'guarda_admin',
     'Papel que pode executar DDL destrutivo sem passar por guarda.liberar().'),

    ('proteger_ddl',
     'sim',
     'Se não, os event triggers de DDL param de bloquear (continuam registrando).')
on conflict (chave) do nothing;

-- Valor inválido é recusado na hora da gravação. Sem isso, um "5 mil"
-- digitado no limite só apareceria como erro em todo DELETE do banco.
do $$
begin
    if not exists (select 1 from pg_constraint where conname = 'config_valor_valido') then
        alter table guarda.config add constraint config_valor_valido check (
            case
                when chave in ('limite_delete_padrao', 'limite_update_padrao',
                               'limite_transacao_padrao', 'registrar_acima_de')
                    then valor ~ '^[0-9]{1,9}$'
                when chave in ('exigir_justificativa', 'proteger_ddl')
                    then valor in ('sim', 'nao')
                else true
            end
        );
    end if;
end;
$$;

-- ---------------------------------------------------------------------
-- Política por tabela. Tabela sem linha aqui usa os padrões globais.
-- ---------------------------------------------------------------------
create table if not exists guarda.politica (
    esquema           text    not null,
    tabela            text    not null,
    limite_delete     integer,
    limite_update     integer,
    bloquear_truncate boolean not null default true,
    ativo             boolean not null default true,
    observacao        text,
    primary key (esquema, tabela),
    constraint politica_limites_positivos
        check (coalesce(limite_delete, 1) >= 0 and coalesce(limite_update, 1) >= 0)
);

comment on column guarda.politica.ativo is
    'false desliga a proteção nesta tabela de propósito. Preencha observacao.';

-- ---------------------------------------------------------------------
-- Auditoria
-- ---------------------------------------------------------------------
create table if not exists guarda.evento (
    id              bigserial primary key,
    ocorrido_em     timestamptz not null default clock_timestamp(),
    resultado       text        not null
        check (resultado in ('permitido', 'liberado', 'bloqueado', 'configuracao')),
    comando         text        not null,
    esquema         text,
    tabela          text,
    linhas          bigint,
    limite          integer,
    justificativa   text,
    ambiente        text,
    usuario         text        not null,
    usuario_efetivo text        not null,
    aplicacao       text,
    host_cliente    text,
    pid             integer
);

create index if not exists evento_ocorrido_em_idx
    on guarda.evento (ocorrido_em desc);
create index if not exists evento_tabela_idx
    on guarda.evento (esquema, tabela, ocorrido_em desc);

comment on table guarda.evento is
    'Rastro de operações de grande porte. Atende LGPD art. 37 para exclusão de dado pessoal.';

-- ---------------------------------------------------------------------
-- Leitura de configuração
-- ---------------------------------------------------------------------
create or replace function guarda.txt_config(p_chave text)
returns text
language sql
stable
security definer
set search_path = pg_catalog, guarda
as $$
    select valor from guarda.config where chave = p_chave;
$$;

create or replace function guarda.num_config(p_chave text, p_padrao integer)
returns integer
language sql
stable
security definer
set search_path = pg_catalog, guarda
as $$
    select coalesce(
        (select nullif(btrim(valor), '')::integer from guarda.config where chave = p_chave),
        p_padrao
    );
$$;

-- ---------------------------------------------------------------------
-- Assinatura do estado de sessão
--
-- A liberação mora em variável de sessão (GUC), e qualquer usuário pode
-- escrever em variável com ponto no nome: SET guarda.liberado = 'sim'
-- é um comando válido. Por isso o valor guardado não é "sim", é um
-- resumo criptográfico que só as funções do guarda conseguem calcular.
--
-- O resumo inclui a transação, o processo e o motivo. Copiar o valor
-- para outra transação, ou trocar o motivo depois de liberar, invalida.
-- ---------------------------------------------------------------------
create table if not exists guarda.segredo (
    unico boolean primary key default true check (unico),
    valor text    not null
);

comment on table guarda.segredo is
    'Chave que assina liberação e manutenção. Só o dono do guarda lê.';

insert into guarda.segredo (valor)
select replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', '')
on conflict (unico) do nothing;

create or replace function guarda.assinar(p_uso text, p_valor text)
returns text
language sql
stable
security definer
set search_path = pg_catalog, guarda
as $$
    select encode(sha256(convert_to(
               s.valor || encode(sha256(convert_to(
                   concat_ws('|', s.valor, p_uso, pg_backend_pid(),
                             txid_current_if_assigned(), p_valor),
                   'UTF8')), 'hex'),
               'UTF8')), 'hex')
      from guarda.segredo s;
$$;

revoke all on function guarda.assinar(text, text) from public;

-- ---------------------------------------------------------------------
-- Válvula de escape
--
-- set_config com is_local = true amarra a liberação à TRANSAÇÃO atual.
-- Isso é de propósito: com autocommit ligado, o SELECT guarda.liberar()
-- vira uma transação sozinha e a liberação morre antes do DELETE chegar.
-- Ou seja, operação em massa só passa dentro de um BEGIN explícito, onde
-- você ainda consegue olhar o número de linhas e dar ROLLBACK.
-- ---------------------------------------------------------------------
create or replace function guarda.liberar(p_motivo text)
returns text
language plpgsql
security definer
set search_path = pg_catalog, guarda
as $$
begin
    if coalesce(guarda.txt_config('exigir_justificativa'), 'sim') = 'sim'
       and (p_motivo is null or length(btrim(p_motivo)) < 15) then
        raise exception 'GUARDA: informe um motivo com pelo menos 15 caracteres.'
            using hint = 'Exemplo: SELECT guarda.liberar(''expurgo LGPD ticket 4821'');';
    end if;

    -- garante que a transação tem identificador antes de assinar
    perform txid_current();
    perform set_config('guarda.motivo', coalesce(btrim(p_motivo), ''), true);
    perform set_config('guarda.liberado',
                       guarda.assinar('liberacao', coalesce(btrim(p_motivo), '')), true);

    return format(
        'Liberado nesta transação por %s. Confira o total de linhas antes do COMMIT.',
        session_user
    );
end;
$$;

comment on function guarda.liberar(text) is
    'Libera operações acima do limite APENAS na transação atual. Use dentro de BEGIN.';

create or replace function guarda.esta_liberado()
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, guarda
as $$
    -- o case evita calcular o resumo quando não há nada para conferir,
    -- que é a situação de quase todo comando
    select case
               when coalesce(current_setting('guarda.liberado', true), '') = '' then false
               else current_setting('guarda.liberado', true)
                    = guarda.assinar('liberacao',
                                     coalesce(current_setting('guarda.motivo', true), ''))
           end;
$$;

create or replace function guarda.motivo()
returns text
language sql
stable
as $$
    select nullif(current_setting('guarda.motivo', true), '');
$$;

-- ---------------------------------------------------------------------
-- Quem está rodando o comando
--
-- As funções do guarda são SECURITY DEFINER, e lá dentro current_user é
-- o dono do guarda, não quem digitou o comando. A variável "role" guarda
-- o papel assumido com SET ROLE, e é dela que sai o usuário efetivo.
-- ---------------------------------------------------------------------
create or replace function guarda.usuario_efetivo()
returns text
language sql
stable
as $$
    select coalesce(nullif(current_setting('role', true), 'none'), session_user::text);
$$;

-- ---------------------------------------------------------------------
-- Modo manutenção: permite ao superusuário mexer no próprio guard,
-- para instalar, desinstalar ou corrigir. Escopo de transação.
-- ---------------------------------------------------------------------
create or replace function guarda.manutencao()
returns text
language plpgsql
as $$
begin
    if not exists (select 1 from pg_roles where rolname = session_user and rolsuper) then
        raise exception 'GUARDA: modo manutenção é só para superusuário.';
    end if;
    perform txid_current();
    perform set_config('guarda.manutencao', guarda.assinar('manutencao', ''), true);
    return 'Modo manutenção ativo nesta transação.';
end;
$$;

create or replace function guarda.em_manutencao()
returns boolean
language sql
stable
security definer
set search_path = pg_catalog, guarda
as $$
    select case
               when coalesce(current_setting('guarda.manutencao', true), '') = '' then false
               else current_setting('guarda.manutencao', true)
                    = guarda.assinar('manutencao', '')
           end;
$$;

-- ---------------------------------------------------------------------
-- Permissões do próprio esquema: todo mundo executa as funções de
-- consulta e liberação, ninguém mexe nas tabelas direto.
-- ---------------------------------------------------------------------
revoke all on schema guarda from public;
grant usage on schema guarda to public;

revoke all on all tables in schema guarda from public;
grant select on guarda.config, guarda.politica to public;

-- A auditoria mostra quem apagou o quê e com que justificativa, e isso é
-- dado pessoal de quem trabalha no banco. Cada um vê o que fez; a tabela
-- inteira é do administrador (ver 05-papeis.sql).
revoke select on guarda.evento from public;

create or replace view guarda.meus_eventos as
select id, ocorrido_em, resultado, comando, esquema, tabela,
       linhas, limite, justificativa, aplicacao
  from guarda.evento
 where usuario = session_user;

comment on view guarda.meus_eventos is
    'O que o usuário conectado fez acima do limite de registro.';

grant select on guarda.meus_eventos to public;

grant execute on function guarda.liberar(text)        to public;
grant execute on function guarda.esta_liberado()      to public;
grant execute on function guarda.motivo()             to public;
grant execute on function guarda.txt_config(text)     to public;
grant execute on function guarda.num_config(text, integer) to public;
grant execute on function guarda.em_manutencao()      to public;

-- manutencao() checa superusuário por dentro, mas não é para estar
-- à mão de todo mundo
revoke all on function guarda.manutencao() from public;
