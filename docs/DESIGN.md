# Desenho do painel

O painel é um quadro de disjuntores. Quem abre quer saber, em dois segundos, o que está
desarmado. Por isso a tela copia o quadro e não um site: chapa cinza, porta clara, alavanca
para cima quando liga, para baixo quando desliga, no meio quando caiu.

## Regras

- **A faixa amarela e preta só aparece quando falta proteção.** Se ela estivesse sempre lá,
  ninguém olharia. Com tudo ligado, o topo é uma porta lisa.
- **O que precisa de alguém vem primeiro.** Tabela sem proteção sobe para o começo da lista.
- **Estado nunca é só cor.** A posição da alavanca e a palavra ao lado dizem o mesmo.
- **Toda mudança pede motivo.** O botão fica travado até o motivo ter 15 caracteres, e o
  aviso diz o número de linhas em risco naquela tabela.
- **Número fica à direita e com algarismos da mesma largura**, para comparar de cima a baixo.

## Cores

Ficam no `:root` de [`painel/index.html`](../painel/index.html), uma para cada tema. Nenhuma
outra regra pode escrever cor à mão.

| Nome | Claro | Escuro | De onde vem |
|---|---|---|---|
| `chapa` | `#dcdad3` | `#181a18` | a caixa de metal, fundo da página |
| `porta` | `#f6f4ee` | `#242724` | a tampa do quadro, fundo dos blocos |
| `trilho` | `#e6e3da` | `#2f332f` | onde os disjuntores encaixam |
| `sulco` | `#8d897c` | `#6d7269` | a linha entre as peças |
| `tinta` | `#1d1f1c` | `#efece2` | texto |
| `tinta-fraca` | `#55564f` | `#b6b3a6` | texto de apoio |
| `ligado` | `#1b6436` | `#76d396` | protegida |
| `atencao` | `#754700` | `#ffd23f` | desligada por alguém |
| `desarmado` | `#a11c16` | `#ff958b` | sem trigger |
| `placa` | `#ffd23f` | `#ffd23f` | placa de risco elétrico |

`testes/painel/test_tela.py` lê essas cores do arquivo e reprova qualquer par de texto e fundo
abaixo de 4,5 para 1, ou de figura abaixo de 3 para 1.

## Letra

Títulos e números grandes em Bahnschrift, a letra de placa técnica que já vem no Windows, com
DIN Alternate no macOS e Roboto Condensed no Linux. O resto usa a letra do sistema. Nada é
baixado: o painel abre numa máquina sem internet.

## Tamanhos conferidos

320, 390, 1100 e 1440 px, claro e escuro. Abaixo de 760 px cada tabela vira um bloco, e o
nome da coluna passa a aparecer ao lado do valor.
