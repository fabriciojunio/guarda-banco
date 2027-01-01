# 1. Contar linhas no servidor

**Situação.** Recusar `DELETE` sem `WHERE` pega o caso fácil. O caso caro é o `WHERE` que pega
400 mil linhas quando a pessoa esperava 3. Além disso, cada um usa um cliente diferente.

**Decisão.** Uma trigger por tabela conta as linhas do comando e aborta acima do limite.

**O que foi descartado**

- *Configuração de cliente*: vale para quem configurou. O script do notebook passa.
- *Proxy na frente do banco*: precisa interpretar SQL, vira ponto de falha e não sabe quantas
  linhas o comando vai pegar.
- *Estimar pelo `EXPLAIN`*: a estimativa erra justamente em filtro ruim e tabela sem estatística.

**Custo.** A trigger roda por linha: 4,9 µs a mais por linha apagada na medição de
[`docs/medidas/custo.json`](../medidas/custo.json). Carga grande precisa de política própria.
