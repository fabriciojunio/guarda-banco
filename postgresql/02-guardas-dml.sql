-- =====================================================================
-- Guarda: etapa 2 de 5: funções de trigger para DELETE, UPDATE e TRUNCATE
--
-- Desenho: contador de linhas por comando, guardado em GUC de sessão
-- com escopo de transação.
--
--   BEFORE ... FOR EACH STATEMENT  -> zera o contador
--   BEFORE ... FOR EACH ROW        -> incrementa e aborta ao passar do limite
--   AFTER  ... FOR EACH STATEMENT  -> registra na auditoria
--
-- Abortar em BEFORE ROW é melhor que contar no fim: falha na linha
-- limite + 1, sem materializar milhões de linhas na memória, e sem
-- depender de transition table (que não existe em toda versão nem em
-- toda forma de particionamento).
--
-- O contador é por comando (DELETE/UPDATE) e não por tabela. Isso faz
-- um DELETE que dispara ON DELETE CASCADE somar o raio de destruição
-- inteiro, que é exatamente o que interessa medir.
-- =====================================================================

create or replace function guarda.chave_contador(p_comando text)
returns text
language sql
immutable
as $$
    select case upper(p_comando)
               when 'DELETE' then 'guarda.linhas_delete'
               else               'guarda.linhas_update'
           end;
$$;

create or replace function guarda.chave_nivel(p_comando text)
returns text
language sql
immutable
as $$
    select case upper(p_comando)
               when 'DELETE' then 'guarda.nivel_delete'
               else               'guarda.nivel_update'
           end;
$$;

create or replace function guarda.chave_teto(p_comando text)
returns text
language sql
immutable
as $$
    select case upper(p_comando)
               when 'DELETE' then 'guarda.teto_delete'
               else               'guarda.teto_update'
           end;
$$;

-- Qualquer usuário consegue escrever nestas variáveis, então a leitura
-- desconfia: texto que não é número, ou número negativo, vale zero.
create or replace function guarda.ler_contador(p_chave text)
returns bigint
language sql
stable
as $$
    select case
               when current_setting(p_chave, true) ~ '^[0-9]{1,18}$'
                   then current_setting(p_chave, true)::bigint
               else 0
           end;
$$;

-- ---------------------------------------------------------------------
-- Limite aplicável. NULL significa "sem limite" (proteção desligada
-- de propósito naquela tabela).
-- ---------------------------------------------------------------------
create or replace function guarda.limite(p_esquema text, p_tabela text, p_comando text)
returns integer
language plpgsql
stable
security definer
set search_path = pg_catalog, guarda
as $$
declare
    v_pol guarda.politica;
begin
    select * into v_pol
      from guarda.politica
     where esquema = p_esquema and tabela = p_tabela;

    -- Partição sem política própria herda a da tabela mãe, subindo até
    -- achar. Quem opera o banco pensa em "app.evento", não nas partições
    -- mensais dela.
    if not found then
        select pol.* into v_pol
          from pg_partition_ancestors(
                   to_regclass(format('%I.%I', p_esquema, p_tabela)))
               with ordinality as a (relid, nivel)
          join pg_class c         on c.oid = a.relid
          join pg_namespace n     on n.oid = c.relnamespace
          join guarda.politica pol on pol.esquema = n.nspname
                                  and pol.tabela = c.relname
         order by a.nivel
         limit 1;
    end if;

    if found and not v_pol.ativo then
        return null;
    end if;

    if upper(p_comando) = 'DELETE' then
        return coalesce(v_pol.limite_delete,
                        guarda.num_config('limite_delete_padrao', 500));
    else
        return coalesce(v_pol.limite_update,
                        guarda.num_config('limite_update_padrao', 500));
    end if;
end;
$$;

-- ---------------------------------------------------------------------
-- BEFORE STATEMENT: zera o contador, mas só no comando de primeiro nível
--
-- Um DELETE com ON DELETE CASCADE dispara um DELETE interno na tabela
-- filha, e esse comando interno tem as mesmas triggers. Sem controle de
-- nível, a filha zeraria o contador do pai a cada linha em cascata e o
-- limite nunca seria alcançado. Contando o nível, tudo que a cascata
-- remove entra na mesma conta, que é o raio de destruição real.
--
-- pg_trigger_depth() = 1 quer dizer que o comando veio direto do cliente.
-- Nesse caso o nível guardado na sessão é ignorado: quem preparou a
-- variável antes, para o contador não ser zerado, não ganha nada.
-- ---------------------------------------------------------------------
create or replace function guarda.iniciar_comando()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, guarda
as $$
declare
    v_nivel_chave text := guarda.chave_nivel(tg_op);
    v_nivel       bigint;
begin
    if pg_trigger_depth() = 1 then
        v_nivel := 1;
    else
        v_nivel := guarda.ler_contador(v_nivel_chave) + 1;
    end if;
    perform set_config(v_nivel_chave, v_nivel::text, true);

    if v_nivel = 1 then
        perform set_config(guarda.chave_contador(tg_op), '0', true);
        perform set_config(guarda.chave_teto(tg_op), '', true);
    end if;

    return null;
end;
$$;

-- ---------------------------------------------------------------------
-- BEFORE ROW: conta e decide
--
-- Esta função roda uma vez por linha, então tudo nela foi medido com
-- ferramentas/medir_custo.py. Três cuidados sustentam o tempo:
--
--   1. O limite é lido uma vez por comando e tabela, e fica guardado em
--      guarda.teto_*. Quem zera essa variável é iniciar_comando().
--   2. A liberação só é conferida quando o limite estoura, e uma vez por
--      comando e tabela: dentro do comando ela não muda.
--   3. Ela não é SECURITY DEFINER nem fixa o search_path, porque trocar
--      os dois a cada linha custa mais do que o resto somado. Em troca,
--      todo nome e todo operador aparece qualificado: assim um operador
--      falso no search_path do usuário não muda a conta.
-- ---------------------------------------------------------------------
create or replace function guarda.contar_e_checar()
returns trigger
language plpgsql
as $$
declare
    v_apaga  boolean := tg_op operator(pg_catalog.=) 'DELETE';
    v_texto  pg_catalog.text;
    v_linhas bigint := 1;
    v_limite integer;
    v_barra  boolean := false;
begin
    if v_apaga then
        v_texto := pg_catalog.current_setting('guarda.linhas_delete', true);
    else
        v_texto := pg_catalog.current_setting('guarda.linhas_update', true);
    end if;
    if v_texto operator(pg_catalog.~) '^[0-9]{1,18}$' then
        v_linhas := v_texto::bigint operator(pg_catalog.+) 1::bigint;
    end if;

    if v_apaga then
        perform pg_catalog.set_config('guarda.linhas_delete', v_linhas::pg_catalog.text, true);
        v_texto := pg_catalog.current_setting('guarda.teto_delete', true);
    else
        perform pg_catalog.set_config('guarda.linhas_update', v_linhas::pg_catalog.text, true);
        v_texto := pg_catalog.current_setting('guarda.teto_update', true);
    end if;

    -- guarda.teto_* tem a forma "oid:limite:liberado", com limite vazio
    -- para tabela sem limite
    if pg_catalog.split_part(v_texto, ':', 1)
       operator(pg_catalog.=) tg_relid::pg_catalog.text then
        v_limite := nullif(pg_catalog.split_part(v_texto, ':', 2), '')::integer;
    else
        v_limite := guarda.limite(tg_table_schema, tg_table_name, tg_op);
        v_texto  := pg_catalog.concat(tg_relid, ':', v_limite, ':');
        perform pg_catalog.set_config(
            case when v_apaga then 'guarda.teto_delete' else 'guarda.teto_update' end,
            v_texto, true);
    end if;

    if v_limite is not null
       and v_linhas operator(pg_catalog.>) v_limite::bigint
       and pg_catalog.split_part(v_texto, ':', 3) operator(pg_catalog.=) ''
    then
        v_barra := not guarda.esta_liberado();
        if not v_barra then
            perform pg_catalog.set_config(
                case when v_apaga then 'guarda.teto_delete' else 'guarda.teto_update' end,
                pg_catalog.concat(tg_relid, ':', v_limite, ':sim'), true);
        end if;
    end if;

    if not v_barra then
        if v_apaga then
            return old;
        end if;
        return new;
    end if;

    -- O RAISE EXCEPTION abaixo desfaz a transação inteira, e com ela
    -- qualquer INSERT que fizéssemos em guarda.evento. Por isso o
    -- registro do bloqueio vai para o log do servidor, que não é
    -- transacional. Ver docs/operacao.md para coletar isso.
    raise warning
        'GUARDA bloqueou % em %.%: % linhas, limite %. usuário=% app=% host=% pid=%',
        tg_op, tg_table_schema, tg_table_name, v_linhas, v_limite,
        session_user,
        coalesce(current_setting('application_name', true), '?'),
        coalesce(host(inet_client_addr()), 'local'),
        pg_backend_pid();

    raise exception
        'GUARDA: % em %.% passou de % linhas e foi bloqueado.',
        tg_op, tg_table_schema, tg_table_name, v_limite
        using
            errcode = 'P0001',
            detail  = 'Provável WHERE mais amplo do que o pretendido, ou CASCADE inesperado.',
            hint    = 'Se for intencional: BEGIN; SELECT guarda.liberar(''motivo''); '
                   || 'seu comando; -- confira as linhas e então COMMIT ou ROLLBACK;';
end;
$$;

-- ---------------------------------------------------------------------
-- Soma da transação
--
-- Um laço que apaga linha por linha, ou um ORM que emite um DELETE por
-- objeto, nunca estoura o limite por comando. Por isso o guarda também
-- soma o que a transação já fez em cada tabela.
--
-- A soma é por tabela, e o limite maior da própria tabela prevalece:
-- uma tabela de log autorizada a apagar 10 mil linhas por comando não
-- pode ser barrada por um limite geral de 5 mil.
-- ---------------------------------------------------------------------
create or replace function guarda.somar_na_transacao(
    p_comando text,
    p_tabela  oid,
    p_linhas  bigint
)
returns bigint
language plpgsql
as $$
declare
    v_chave text := p_comando || p_tabela::text;
    v_texto text := current_setting('guarda.acumulado', true);
    v_mapa  jsonb := '{}';
    v_total bigint;
begin
    -- A variável é do usuário, então só entra o que tem a forma que o
    -- guarda escreve. Conferir aqui é mais barato do que capturar a
    -- exceção, que abriria uma subtransação a cada comando.
    if v_texto ~ '^\{("(DELETE|UPDATE)[0-9]+": [0-9]{1,18}(, )?)+\}$' then
        v_mapa := v_texto::jsonb;
    end if;

    v_total := coalesce((v_mapa ->> v_chave)::bigint, 0) + p_linhas;
    perform set_config('guarda.acumulado',
                       (v_mapa || jsonb_build_object(v_chave, v_total))::text, true);
    return v_total;
end;
$$;

-- ---------------------------------------------------------------------
-- AFTER STATEMENT: auditoria do que passou
-- ---------------------------------------------------------------------
create or replace function guarda.registrar_comando()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, guarda
as $$
declare
    v_nivel_chave text := guarda.chave_nivel(tg_op);
    v_nivel       bigint;
    v_linhas      bigint;
    v_limite      integer;
    v_teto        integer;
    v_total       bigint;
begin
    v_nivel := guarda.ler_contador(v_nivel_chave);
    perform set_config(v_nivel_chave, greatest(v_nivel - 1, 0)::text, true);

    -- só o comando de primeiro nível registra, senão uma cascata geraria
    -- um evento por tabela filha
    if v_nivel <> 1 then
        return null;
    end if;

    v_linhas := guarda.ler_contador(guarda.chave_contador(tg_op));

    if v_linhas = 0 then
        return null;
    end if;

    v_limite := guarda.limite(tg_table_schema, tg_table_name, tg_op);

    if v_limite is not null and not guarda.esta_liberado() then
        v_teto  := guarda.num_config('limite_transacao_padrao', 5000);
        v_total := guarda.somar_na_transacao(tg_op, tg_relid, v_linhas);

        if v_teto > 0 and v_total > greatest(v_teto, v_limite) then
            raise warning
                'GUARDA bloqueou % em %.%: transação soma % linhas, limite %. usuário=% app=% pid=%',
                tg_op, tg_table_schema, tg_table_name, v_total, greatest(v_teto, v_limite),
                session_user,
                coalesce(current_setting('application_name', true), '?'),
                pg_backend_pid();

            raise exception
                'GUARDA: a transação já soma % linhas de % em %.%, limite %. Bloqueado.',
                v_total, tg_op, tg_table_schema, tg_table_name, greatest(v_teto, v_limite)
                using
                    errcode = 'P0001',
                    detail  = 'Vários comandos pequenos, provavelmente um laço ou um ORM.',
                    hint    = 'Confirme em lotes menores, ou libere de propósito com '
                           || 'guarda.liberar(''motivo'') no início da transação.';
        end if;
    end if;

    -- Registra o que foi liberado na mão, e o que foi grande mesmo
    -- estando dentro do limite. O resto seria só ruído.
    if not guarda.esta_liberado()
       and v_linhas < guarda.num_config('registrar_acima_de', 100) then
        return null;
    end if;

    insert into guarda.evento (
        resultado, comando, esquema, tabela, linhas, limite, justificativa,
        ambiente, usuario, usuario_efetivo, aplicacao, host_cliente, pid
    ) values (
        case when guarda.esta_liberado() then 'liberado' else 'permitido' end,
        tg_op, tg_table_schema, tg_table_name, v_linhas, v_limite, guarda.motivo(),
        guarda.txt_config('ambiente'), session_user, guarda.usuario_efetivo(),
        nullif(current_setting('application_name', true), ''),
        coalesce(host(inet_client_addr()), 'local'),
        pg_backend_pid()
    );

    return null;
end;
$$;

-- ---------------------------------------------------------------------
-- BEFORE TRUNCATE
--
-- TRUNCATE não passa por trigger de linha, então precisa de guarda
-- própria. Também não é interceptado por event trigger de DDL.
-- ---------------------------------------------------------------------
create or replace function guarda.checar_truncate()
returns trigger
language plpgsql
security definer
set search_path = pg_catalog, guarda
as $$
declare
    v_bloquear boolean;
begin
    select coalesce(bool_and(bloquear_truncate and ativo), true) into v_bloquear
      from guarda.politica
     where esquema = tg_table_schema and tabela = tg_table_name;

    if not v_bloquear then
        return null;
    end if;

    if guarda.esta_liberado() then
        insert into guarda.evento (
            resultado, comando, esquema, tabela, justificativa,
            ambiente, usuario, usuario_efetivo, aplicacao, host_cliente, pid
        ) values (
            'liberado', 'TRUNCATE', tg_table_schema, tg_table_name, guarda.motivo(),
            guarda.txt_config('ambiente'), session_user, guarda.usuario_efetivo(),
            nullif(current_setting('application_name', true), ''),
            coalesce(host(inet_client_addr()), 'local'),
            pg_backend_pid()
        );
        return null;
    end if;

    raise warning
        'GUARDA bloqueou TRUNCATE em %.%: usuário=% app=% host=%',
        tg_table_schema, tg_table_name, session_user,
        coalesce(current_setting('application_name', true), '?'),
        coalesce(host(inet_client_addr()), 'local');

    raise exception 'GUARDA: TRUNCATE em %.% bloqueado.',
        tg_table_schema, tg_table_name
        using
            detail = 'TRUNCATE não é transacionalmente reversível em toda situação '
                  || 'e não deixa rastro linha a linha.',
            hint   = 'Prefira DELETE em lotes. Se TRUNCATE é mesmo necessário: '
                  || 'BEGIN; SELECT guarda.liberar(''motivo''); TRUNCATE ...; COMMIT;';
end;
$$;
