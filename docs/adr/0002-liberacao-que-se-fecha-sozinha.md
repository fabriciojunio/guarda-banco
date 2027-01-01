# 2. Liberação que se fecha sozinha e é assinada

**Situação.** Sem saída para a operação legítima, o time desinstala o guard. Com uma chave de
liga e desliga, alguém esquece ligada.

**Decisão.** `guarda.liberar('motivo')` vale até o fim da transação no PostgreSQL e por 60
segundos no SQL Server e no MySQL. O motivo é obrigatório e vai para a auditoria.

Na versão 1 a liberação era uma variável de sessão com valor fixo, e qualquer usuário podia
escrevê-la. Agora o valor leva uma assinatura feita com um segredo que o usuário comum não lê, e
que amarra a liberação àquela transação. Copiar o valor de uma sessão para outra não funciona.

**O que foi descartado**

- *Tabela de liberações*: no bloqueio a transação é desfeita, e a linha some junto.
- *Papel com permissão de passar direto*: vira o papel padrão de todo mundo em um mês.

**O que continua em aberto.** O MySQL não esconde a variável de sessão de quem é dono dela. Lá a
liberação continua forjável, e isso está escrito nas limitações.
