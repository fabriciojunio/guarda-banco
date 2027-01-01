# 4. Sugerir limite, sem aplicar

**Situação.** O limite padrão de 500 linhas é chute. A auditoria já guarda o que cada tabela
costuma sofrer.

**Decisão.** Uma view lê 90 dias de auditoria e sugere um número. Subir exige liberação em três
dias diferentes. Descer exige pelo menos vinte comandos, e o maior deles abaixo da metade do
limite. Uma pessoa aplica, com motivo.

**Por que dias diferentes.** Três liberações na mesma tarde são um trabalho só. Contar liberações
faria um incidente parecer rotina.

**Por que não aplicar sozinho.** Um limite que sobe porque o time libera muito aprende o mau
hábito. Quem quisesse um limite maior só precisaria insistir.

**O que a view não vê.** Só entra na auditoria o comando acima de `registrar_acima_de` (100
linhas). Os percentis falam das operações grandes, e não de todas.
