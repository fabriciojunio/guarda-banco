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
as $$
declare
    v_apaga boolean := tg_op operator(pg_catalog.=) 'DELETE';
    v_nivel bigint  := 1;
begin
    if pg_catalog.pg_trigger_depth() operator(pg_catalog.>) 1 then
        v_nivel := guarda.ler_contador(guarda.chave_nivel(tg_op)) operator(pg_catalog.+) 1::bigint;
    end if;

    if v_apaga then
        perform pg_catalog.set_config('guarda.nivel_delete', v_nivel::pg_catalog.text, true);
        if v_nivel operator(pg_catalog.=) 1::bigint then
            perform pg_catalog.set_config('guarda.linhas_delete', '0', true),
                    pg_catalog.set_config('guarda.teto_delete', '', true);
        end if;
    else
        perform pg_catalog.set_config('guarda.nivel_update', v_nivel::pg_catalog.text, true);
        if v_nivel operator(pg_catalog.=) 1::bigint then
            perform pg_catalog.set_config('guarda.linhas_update', '0', true),
                    pg_catalog.set_config('guarda.teto_update', '', true);
        end if;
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
--
-- Cada tabela tem a sua variável (guarda.soma_delete_<oid>), porque ler
-- e gravar um número é bem mais barato do que manter um mapa.
-- ---------------------------------------------------------------------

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
    v_sufixo    text    := lower(tg_op);
    v_nivel     bigint  := guarda.ler_contador('guarda.nivel_' || v_sufixo);
    v_linhas    bigint;
    v_teto      text;
    v_limite    integer;
    v_liberado  boolean := false;
    v_transacao integer;
    v_registrar integer;
    v_soma      text;
    v_total     bigint;
begin
    perform set_config('guarda.nivel_' || v_sufixo, greatest(v_nivel - 1, 0)::text, true);

    -- só o comando de primeiro nível registra, senão uma cascata geraria
    -- um evento por tabela filha
    if v_nivel <> 1 then
        return null;
    end if;

    v_linhas := guarda.ler_contador('guarda.linhas_' || v_sufixo);

    if v_linhas = 0 then
        return null;
    end if;

    -- o limite que a função por linha acabou de usar; em tabela
    -- particionada ele é da partição, então aí consulta de novo
    v_teto := current_setting('guarda.teto_' || v_sufixo, true);
    if split_part(v_teto, ':', 1) = tg_relid::text then
        v_limite := nullif(split_part(v_teto, ':', 2), '')::integer;
    else
        v_limite := guarda.limite(tg_table_schema, tg_table_name, tg_op);
    end if;

    if coalesce(current_setting('guarda.liberado', true), '') <> '' then
        v_liberado := guarda.esta_liberado();
    end if;

    -- uma leitura só para as duas chaves, porque isto roda a cada comando
    select coalesce(max(valor::integer) filter (where chave = 'limite_transacao_padrao'), 5000),
           coalesce(max(valor::integer) filter (where chave = 'registrar_acima_de'), 100)
      into v_transacao, v_registrar
      from guarda.config
     where chave in ('limite_transacao_padrao', 'registrar_acima_de');

    if v_limite is not null and v_transacao > 0 and not v_liberado then
        v_soma  := 'guarda.soma_' || v_sufixo || '_' || tg_relid;
        v_total := guarda.ler_contador(v_soma) + v_linhas;
        perform set_config(v_soma, v_total::text, true);

        if v_total > greatest(v_transacao, v_limite) then
            raise warning
                'GUARDA bloqueou % em %.%: transação soma % linhas, limite %. usuário=% app=% pid=%',
                tg_op, tg_table_schema, tg_table_name, v_total, greatest(v_transacao, v_limite),
                session_user,
                coalesce(current_setting('application_name', true), '?'),
                pg_backend_pid();

            raise exception
                'GUARDA: a transação já soma % linhas de % em %.%, limite %. Bloqueado.',
                v_total, tg_op, tg_table_schema, tg_table_name, greatest(v_transacao, v_limite)
                using
                    errcode = 'P0001',
                    detail  = 'Vários comandos pequenos, provavelmente um laço ou um ORM.',
                    hint    = 'Confirme em lotes menores, ou libere de propósito com '
                           || 'guarda.liberar(''motivo'') no início da transação.';
        end if;
    end if;

    -- Registra o que foi liberado na mão, e o que foi grande mesmo
    -- estando dentro do limite. O resto seria só ruído.
    if not v_liberado and v_linhas < v_registrar then
        return null;
    end if;

    insert into guarda.evento (
        resultado, comando, esquema, tabela, linhas, limite, justificativa,
        ambiente, usuario, usuario_efetivo, aplicacao, host_cliente, pid
    ) values (
        case when v_liberado then 'liberado' else 'permitido' end,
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
