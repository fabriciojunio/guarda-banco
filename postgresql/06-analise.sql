-- =====================================================================
-- Guarda: etapa 6, opcional: o que o histórico diz sobre os limites
--
-- 500 linhas é um chute que serve para começar. Depois de algumas semanas
-- guarda.evento sabe o que é normal em cada tabela, e estas views leem
-- esse histórico. Nenhuma delas muda configuração: sugerem, e uma pessoa
-- decide.
--
-- Só entram na auditoria operações a partir de registrar_acima_de linhas,
-- então os percentis descrevem as operações grandes, não todas.
-- =====================================================================

-- ---------------------------------------------------------------------
-- Uso de cada tabela nos últimos 90 dias
-- ---------------------------------------------------------------------
create or replace view guarda.uso_por_tabela as
select e.esquema,
       e.tabela,
       e.comando,
       guarda.limite(e.esquema, e.tabela, e.comando)                      as limite_atual,
       count(*) filter (where e.resultado = 'permitido')                  as permitidas,
       count(*) filter (where e.resultado = 'liberado')                   as liberadas,
       count(distinct e.ocorrido_em::date)
           filter (where e.resultado = 'liberado')                        as dias_com_liberacao,
       percentile_disc(0.50) within group (order by e.linhas)             as p50,
       percentile_disc(0.95) within group (order by e.linhas)             as p95,
       max(e.linhas) filter (where e.resultado = 'permitido')             as maior_permitida,
       percentile_disc(0.95) within group (order by e.linhas)
           filter (where e.resultado = 'liberado')                        as p95_liberadas,
       max(e.ocorrido_em)                                                 as ultima
  from guarda.evento e
 where e.resultado in ('permitido', 'liberado')
   and e.comando in ('DELETE', 'UPDATE')
   and e.linhas is not null
   and e.ocorrido_em >= now() - interval '90 days'
   -- tabela removida não precisa de limite
   and to_regclass(format('%I.%I', e.esquema, e.tabela)) is not null
 group by e.esquema, e.tabela, e.comando;

comment on view guarda.uso_por_tabela is
    'Operações grandes dos últimos 90 dias por tabela e comando, com percentis de linhas.';

-- ---------------------------------------------------------------------
-- 4817 vira 4900: limite é número que gente lê e confere
-- ---------------------------------------------------------------------
create or replace function guarda.arredondar_limite(p_valor numeric)
returns integer
language sql
immutable
as $$
    select case when p_valor <= 10 then 10
                else least(ceil(p_valor / m) * m, 2147483647)::integer end
      from (select power(10::numeric, greatest(floor(log(greatest(p_valor, 1))) - 1, 0)) as m) t;
$$;

-- ---------------------------------------------------------------------
-- Sugestões
--
-- subir   a mesma tabela foi liberada em três dias ou mais: virou rotina,
--         e rotina com liberação ensina a liberar sem olhar.
-- descer  nada chegou perto do limite em vinte operações: um limite menor
--         pegaria o acidente mais cedo sem incomodar ninguém.
-- ---------------------------------------------------------------------
create or replace view guarda.sugestao_limite as
with avaliada as (
    select u.*,
           case when u.dias_com_liberacao >= 3 then 'subir'
                when u.liberadas = 0 and u.permitidas >= 20 then 'descer' end as sentido,
           case when u.dias_com_liberacao >= 3
                then guarda.arredondar_limite(u.p95_liberadas * 1.2)
                else guarda.arredondar_limite(u.maior_permitida * 2) end as limite_sugerido
      from guarda.uso_por_tabela u
     where u.limite_atual is not null
)
select esquema, tabela, comando, limite_atual, limite_sugerido, sentido,
       case sentido
           when 'subir' then format('liberada em %s dias diferentes, 95%% até %s linhas',
                                    dias_com_liberacao, p95_liberadas)
           else format('%s operações e a maior teve %s linhas', permitidas, maior_permitida)
       end as motivo
  from avaliada
 where (sentido = 'subir'  and limite_sugerido > limite_atual)
    or (sentido = 'descer' and limite_sugerido < limite_atual)
 order by abs(ln(limite_sugerido::numeric / greatest(limite_atual, 1))) desc,
          esquema, tabela, comando;

comment on view guarda.sugestao_limite is
    'Limites que o histórico contradiz. Nada é aplicado sozinho.';

-- ---------------------------------------------------------------------
-- E se o limite fosse outro? Repassa o histórico com o limite novo.
-- ---------------------------------------------------------------------
create or replace function guarda.simular_limite(
    p_esquema text, p_tabela text, p_comando text, p_limite integer
)
returns table (operacoes bigint, pediriam_liberacao bigint, parte numeric, maior_linhas bigint)
language sql
stable
as $$
    select count(*),
           count(*) filter (where linhas > p_limite),
           round(count(*) filter (where linhas > p_limite)::numeric / nullif(count(*), 0), 4),
           max(linhas)
      from guarda.evento
     where esquema = p_esquema
       and tabela = p_tabela
       and comando = upper(p_comando)
       and resultado in ('permitido', 'liberado')
       and ocorrido_em >= now() - interval '90 days';
$$;

-- ---------------------------------------------------------------------
-- Quem mais libera, e quanto do total isso representa
--
-- Concentração alta em uma pessoa costuma ser processo mal resolvido:
-- uma carga que deveria ter política própria, ou uma tela que falta.
-- ---------------------------------------------------------------------
create or replace view guarda.liberacoes_por_pessoa as
select usuario,
       liberacoes,
       linhas,
       tabelas,
       rank() over (order by liberacoes desc)                              as posicao,
       round(liberacoes / sum(liberacoes) over (), 4)                      as parte,
       round(sum(liberacoes) over (order by liberacoes desc, usuario)
             / sum(liberacoes) over (), 4)                                 as acumulado
  from (select usuario,
               count(*)                                                    as liberacoes,
               sum(linhas)                                                 as linhas,
               count(distinct (esquema, tabela))                           as tabelas
          from guarda.evento
         where resultado = 'liberado'
           and ocorrido_em >= now() - interval '90 days'
         group by usuario) t;

-- O histórico diz quem fez o quê: mesma regra de guarda.painel_30d
revoke all on guarda.uso_por_tabela, guarda.sugestao_limite, guarda.liberacoes_por_pessoa
    from public;
revoke all on function guarda.simular_limite(text, text, text, integer) from public;

do $$
begin
    if exists (select 1 from pg_roles where rolname = guarda.txt_config('papel_admin')) then
        execute format(
            'grant select on guarda.uso_por_tabela, guarda.sugestao_limite, '
            'guarda.liberacoes_por_pessoa to %1$I', guarda.txt_config('papel_admin'));
        execute format(
            'grant execute on function guarda.simular_limite(text, text, text, integer) to %I',
            guarda.txt_config('papel_admin'));
    end if;
end;
$$;
