# 3. Painel sem dependência e só local

**Situação.** O painel liga e desliga proteção de banco. Quanto mais peças, mais coisa para
atualizar e mais superfície para atacar.

**Decisão.** Servidor HTTP da biblioteca padrão do Python, uma página só, nada baixado da
internet. Escuta em `127.0.0.1` e não tem senha: o controle de acesso é a máquina e a credencial
do banco.

**O que isso obriga.** Sem senha, um site aberto no mesmo navegador vira ameaça. O painel confere
`Host` e `Origin`, exige token por execução e só aceita JSON. Os testes em
`testes/painel/test_ataques_painel.py` mandam o pedido torto por soquete, porque bibliotecas de
HTTP consertam o pedido antes de enviar.

**O que foi descartado.** Login próprio. Guardar senha é um problema maior do que o que ele
resolveria aqui. Para acesso remoto, túnel SSH.
