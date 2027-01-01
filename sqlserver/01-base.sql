/* =====================================================================
   Guarda: trilhos de segurança contra DML/DDL destrutivo acidental
   SQL Server: etapa 1 de 4: esquema, configuração, auditoria e liberação

   Requer SQL Server 2016 ou superior (usa SESSION_CONTEXT).
   Execute no banco a proteger, com um login que tenha db_owner.
   ===================================================================== */

SET NOCOUNT ON;
GO

IF SCHEMA_ID('guarda') IS NULL EXEC('CREATE SCHEMA guarda');
GO

/* ---------------------------------------------------------------------
   Configuração global
   --------------------------------------------------------------------- */
IF OBJECT_ID('guarda.config') IS NULL
CREATE TABLE guarda.config (
    chave     varchar(60)    NOT NULL PRIMARY KEY,
    valor     nvarchar(200)  NOT NULL,
    descricao nvarchar(400)  NOT NULL
);
GO

MERGE guarda.config AS destino
USING (VALUES
    ('ambiente', N'producao',
     N'producao | homologacao | desenvolvimento. Informativo, aparece na auditoria.'),
    ('limite_delete_padrao', N'500',
     N'Linhas que um DELETE pode remover sem liberação explícita.'),
    ('limite_update_padrao', N'500',
     N'Linhas que um UPDATE pode alterar sem liberação explícita.'),
    ('registrar_acima_de', N'100',
     N'Operações permitidas acima deste número de linhas vão para guarda.evento.'),
    ('exigir_justificativa', N'sim',
     N'Se sim, guarda.liberar exige motivo com no mínimo 15 caracteres.'),
    ('janela_liberacao_seg', N'60',
     N'Segundos de validade da liberação. Curta de propósito.'),
    ('papel_admin', N'guarda_admin',
     N'Papel de banco que faz DDL destrutivo sem passar pela liberação.'),
    ('proteger_ddl', N'sim',
     N'Se não, o DDL trigger para de bloquear e apenas registra.')
) AS origem (chave, valor, descricao)
   ON destino.chave = origem.chave
WHEN NOT MATCHED THEN
    INSERT (chave, valor, descricao) VALUES (origem.chave, origem.valor, origem.descricao);
GO

/* ---------------------------------------------------------------------
   Política por tabela
   --------------------------------------------------------------------- */
IF OBJECT_ID('guarda.politica') IS NULL
CREATE TABLE guarda.politica (
    esquema       sysname NOT NULL,
    tabela        sysname NOT NULL,
    limite_delete int     NULL,
    limite_update int     NULL,
    ativo         bit     NOT NULL CONSTRAINT politica_ativo_padrao DEFAULT (1),
    observacao    nvarchar(400) NULL,
    CONSTRAINT politica_pk PRIMARY KEY (esquema, tabela)
);
GO

/* ---------------------------------------------------------------------
   Auditoria
   --------------------------------------------------------------------- */
IF OBJECT_ID('guarda.evento') IS NULL
BEGIN
    CREATE TABLE guarda.evento (
        id              bigint IDENTITY(1,1) PRIMARY KEY,
        ocorrido_em     datetime2(3)   NOT NULL CONSTRAINT evento_data_padrao DEFAULT SYSDATETIME(),
        resultado       varchar(15)    NOT NULL,
        comando         nvarchar(300)  NOT NULL,
        esquema         sysname        NULL,
        tabela          sysname        NULL,
        linhas          bigint         NULL,
        limite          int            NULL,
        justificativa   nvarchar(400)  NULL,
        ambiente        nvarchar(40)   NULL,
        usuario         nvarchar(200)  NULL,
        usuario_efetivo nvarchar(200)  NULL,
        aplicacao       nvarchar(200)  NULL,
        host_cliente    nvarchar(100)  NULL,
        sessao          int            NULL,
        comando_texto   nvarchar(max)  NULL,
        CONSTRAINT evento_resultado_ck
            CHECK (resultado IN ('permitido', 'liberado', 'bloqueado', 'configuracao'))
    );

    CREATE INDEX evento_ocorrido_em_ix ON guarda.evento (ocorrido_em DESC);
    CREATE INDEX evento_tabela_ix      ON guarda.evento (esquema, tabela, ocorrido_em DESC);
END
GO

/* Instalações antigas nasceram com 10 posições, e 'configuracao' tem 12 */
IF COL_LENGTH('guarda.evento', 'resultado') < 15
BEGIN
    ALTER TABLE guarda.evento DROP CONSTRAINT evento_resultado_ck;
    ALTER TABLE guarda.evento ALTER COLUMN resultado varchar(15) NOT NULL;
    ALTER TABLE guarda.evento ADD CONSTRAINT evento_resultado_ck
        CHECK (resultado IN ('permitido', 'liberado', 'bloqueado', 'configuracao'));
    -- cabe "PAINEL CONFIG chave=valor", que o painel grava
    ALTER TABLE guarda.evento ALTER COLUMN comando nvarchar(300) NOT NULL;
END
GO

/* ---------------------------------------------------------------------
   Leitura de configuração
   --------------------------------------------------------------------- */
CREATE OR ALTER FUNCTION guarda.txt_config (@chave varchar(60))
RETURNS nvarchar(200)
AS
BEGIN
    RETURN (SELECT valor FROM guarda.config WHERE chave = @chave);
END
GO

CREATE OR ALTER FUNCTION guarda.num_config (@chave varchar(60), @padrao int)
RETURNS int
AS
BEGIN
    RETURN COALESCE(TRY_CONVERT(int, (SELECT valor FROM guarda.config WHERE chave = @chave)),
                    @padrao);
END
GO

/* ---------------------------------------------------------------------
   Limite aplicável. NULL significa sem limite.
   --------------------------------------------------------------------- */
CREATE OR ALTER FUNCTION guarda.limite (@esquema sysname, @tabela sysname, @comando varchar(10))
RETURNS int
AS
BEGIN
    DECLARE @ativo bit, @delete int, @update int;

    SELECT @ativo = ativo, @delete = limite_delete, @update = limite_update
      FROM guarda.politica
     WHERE esquema = @esquema AND tabela = @tabela;

    IF @ativo = 0 RETURN NULL;

    IF @comando = 'DELETE'
        RETURN COALESCE(@delete, guarda.num_config('limite_delete_padrao', 500));

    RETURN COALESCE(@update, guarda.num_config('limite_update_padrao', 500));
END
GO

/* ---------------------------------------------------------------------
   Assinatura do estado de sessão

   SESSION_CONTEXT aceita escrita de qualquer usuário, então a liberação
   não pode ser só uma data: bastaria gravar 2099 e seguir sem motivo nem
   registro. Junto da data vai um resumo que só as rotinas do guarda
   calculam, amarrado à sessão, ao prazo e ao motivo.
   --------------------------------------------------------------------- */
IF OBJECT_ID('guarda.segredo') IS NULL
CREATE TABLE guarda.segredo (
    unico bit           NOT NULL CONSTRAINT segredo_pk PRIMARY KEY
                                 CONSTRAINT segredo_unico DEFAULT (1)
                                 CONSTRAINT segredo_unico_ck CHECK (unico = 1),
    valor varbinary(32) NOT NULL
);
GO

IF NOT EXISTS (SELECT 1 FROM guarda.segredo)
    INSERT INTO guarda.segredo (valor) VALUES (CRYPT_GEN_RANDOM(32));
GO

CREATE OR ALTER FUNCTION guarda.assinar (@uso varchar(20), @valor nvarchar(500))
RETURNS varbinary(32)
AS
BEGIN
    DECLARE @segredo varbinary(32) = (SELECT valor FROM guarda.segredo);
    DECLARE @dados varbinary(8000) = CONVERT(varbinary(8000),
        CONCAT(@uso, N'|', @@SPID, N'|', @valor));
    RETURN HASHBYTES('SHA2_256', @segredo + HASHBYTES('SHA2_256', @segredo + @dados));
END
GO

/* ---------------------------------------------------------------------
   Válvula de escape

   SESSION_CONTEXT vale para a conexão inteira, não para a transação.
   Para a liberação não ficar valendo o resto do dia, ela expira em
   poucos segundos: você libera, roda o comando, e a janela fecha.
   --------------------------------------------------------------------- */
CREATE OR ALTER PROCEDURE guarda.liberar
    @motivo nvarchar(400)
AS
BEGIN
    SET NOCOUNT ON;

    IF guarda.txt_config('exigir_justificativa') = N'sim'
       AND (@motivo IS NULL OR LEN(LTRIM(RTRIM(@motivo))) < 15)
    BEGIN
        THROW 50010, 'GUARDA: informe um motivo com pelo menos 15 caracteres.', 1;
    END

    DECLARE @janela int = guarda.num_config('janela_liberacao_seg', 60);
    DECLARE @ate datetime2(3) = DATEADD(SECOND, @janela, SYSUTCDATETIME());

    DECLARE @assinatura varbinary(32) =
        guarda.assinar('liberar', CONCAT(CONVERT(varchar(30), @ate, 126), N'|', @motivo));

    EXEC sys.sp_set_session_context @key = N'guarda_liberado_ate', @value = @ate;
    EXEC sys.sp_set_session_context @key = N'guarda_motivo',       @value = @motivo;
    EXEC sys.sp_set_session_context @key = N'guarda_assinatura',   @value = @assinatura;

    DECLARE @aviso nvarchar(300) = CONCAT(
        N'Liberado por ', @janela, N' segundos. Rode em transação explícita ',
        N'(BEGIN TRANSACTION) e confira o total antes do COMMIT.');
    PRINT @aviso;
END
GO

CREATE OR ALTER PROCEDURE guarda.bloquear
AS
BEGIN
    SET NOCOUNT ON;
    EXEC sys.sp_set_session_context @key = N'guarda_liberado_ate', @value = NULL;
    EXEC sys.sp_set_session_context @key = N'guarda_motivo',       @value = NULL;
    EXEC sys.sp_set_session_context @key = N'guarda_assinatura',   @value = NULL;
END
GO

CREATE OR ALTER FUNCTION guarda.esta_liberado ()
RETURNS bit
AS
BEGIN
    DECLARE @ate datetime2(3) = TRY_CONVERT(datetime2(3), SESSION_CONTEXT(N'guarda_liberado_ate'));
    IF @ate IS NULL OR @ate <= SYSUTCDATETIME() RETURN 0;

    DECLARE @motivo nvarchar(400) = TRY_CONVERT(nvarchar(400), SESSION_CONTEXT(N'guarda_motivo'));
    IF TRY_CONVERT(varbinary(32), SESSION_CONTEXT(N'guarda_assinatura'))
       = guarda.assinar('liberar', CONCAT(CONVERT(varchar(30), @ate, 126), N'|', @motivo))
        RETURN 1;
    RETURN 0;
END
GO

/* ---------------------------------------------------------------------
   Manutenção do próprio guarda

   Com ela ligada o DDL trigger sai da frente. Só para instalar, remover
   e atualizar o guarda. Ver quem pode chamar em 04-permissoes.sql.
   --------------------------------------------------------------------- */
CREATE OR ALTER PROCEDURE guarda.manutencao
    @ligar bit
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @assinatura varbinary(32) =
        CASE WHEN @ligar = 1 THEN guarda.assinar('manutencao', N'') END;
    EXEC sys.sp_set_session_context @key = N'guarda_manutencao', @value = @assinatura;
END
GO

CREATE OR ALTER FUNCTION guarda.em_manutencao ()
RETURNS bit
AS
BEGIN
    IF TRY_CONVERT(varbinary(32), SESSION_CONTEXT(N'guarda_manutencao'))
       = guarda.assinar('manutencao', N'') RETURN 1;
    RETURN 0;
END
GO

CREATE OR ALTER FUNCTION guarda.motivo ()
RETURNS nvarchar(400)
AS
BEGIN
    RETURN CONVERT(nvarchar(400), SESSION_CONTEXT(N'guarda_motivo'));
END
GO

CREATE OR ALTER FUNCTION guarda.eh_admin ()
RETURNS bit
AS
BEGIN
    DECLARE @papel sysname = CONVERT(sysname, guarda.txt_config('papel_admin'));
    IF @papel IS NOT NULL AND IS_ROLEMEMBER(@papel) = 1 RETURN 1;
    RETURN 0;
END
GO

/* ---------------------------------------------------------------------
   Registro de auditoria

   Chamado depois do ROLLBACK dentro do trigger. Quando um trigger
   executa ROLLBACK TRANSACTION, o restante do corpo do trigger ainda
   roda, agora fora de transação, então este INSERT persiste mesmo no
   caso bloqueado. É o que permite saber quem tentou.
   --------------------------------------------------------------------- */
CREATE OR ALTER PROCEDURE guarda.registrar
    @resultado     varchar(15),
    @comando       nvarchar(300),
    @esquema       sysname       = NULL,
    @tabela        sysname       = NULL,
    @linhas        bigint        = NULL,
    @limite        int           = NULL,
    @comando_texto nvarchar(max) = NULL
WITH EXECUTE AS OWNER      -- para o usuário comum não precisar de INSERT em guarda.evento
AS
BEGIN
    SET NOCOUNT ON;

    -- o módulo roda como dono, e USER_NAME() aqui diria sempre "dbo"
    DECLARE @usuario_efetivo nvarchar(200);
    EXECUTE AS CALLER;
    SET @usuario_efetivo = USER_NAME();
    REVERT;

    INSERT INTO guarda.evento (
        resultado, comando, esquema, tabela, linhas, limite, justificativa,
        ambiente, usuario, usuario_efetivo, aplicacao, host_cliente, sessao, comando_texto
    )
    VALUES (
        @resultado, @comando, @esquema, @tabela, @linhas, @limite, guarda.motivo(),
        guarda.txt_config('ambiente'),
        ORIGINAL_LOGIN(), @usuario_efetivo, APP_NAME(),
        CONVERT(nvarchar(100), CONNECTIONPROPERTY('client_net_address')),
        @@SPID, @comando_texto
    );
END
GO
