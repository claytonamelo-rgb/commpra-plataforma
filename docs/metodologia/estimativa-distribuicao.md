# Metodologia — Estimativa do preço de distribuição nas semanas ainda não publicadas

> Base para a página "Metodologias" do app. Código: `commpra/estimativa/`. Resultados: `data/estimativa/*.csv`.
> Backtest rodado em 29/11/2026 com os dados de distribuição até a semana de 25 a 31/10/2026.

## O problema

A ANP publica a revenda (postos) toda semana, mas a distribuição só uma vez por mês: todas as semanas do mês anterior de uma vez, até o último dia útil do mês seguinte. Isso vale para todos os níveis (Brasil, regiões, UFs e municípios). Por isso a margem bruta do posto (revenda − distribuição) fica sem o dado oficial nas últimas **4 a 9 semanas**.

O app estima o preço de distribuição nessas semanas e mostra a margem como **estimativa** até a ANP publicar o dado oficial.

## Como os métodos foram testados

- **Atraso simulado:** para cada semana desde 2021, o teste "volta no tempo" e usa só o que estaria publicado naquela data. A revenda vai até a semana corrente. A distribuição vai até o último mês com publicação, supondo que ela saia no prazo oficial (o caso mais conservador).
- **Escolha e teste separados:** o método é escolhido com os erros de 2022 a 2024 e avaliado em 2025 e 2026, período que ele não viu. A regressão também é ajustada só com dados anteriores a cada data.
- **Medida:** erro médio absoluto em R$/l contra o valor que a ANP publicou depois. Todo erro na distribuição é um erro igual na margem.
- **Sem dado:** quando um método não consegue estimar (ex.: semana sem revenda pesquisada), usa-se o último preço oficial. Todos os métodos são comparados nas mesmas linhas.

## Métodos testados

| Código | Método |
|---|---|
| `plano` | Repete o último preço de distribuição publicado |
| `ultima` | Revenda da semana − última margem conhecida |
| `mm4`, `mm13`, `mm52` | Revenda da semana − margem média das últimas 4, 13 ou 52 semanas (`mm52` = média móvel de 12 meses) |
| `mme4` | Revenda da semana − média exponencial da margem (meia-vida de 4 semanas) |
| `repasse` | Último preço publicado + quanto da variação da revenda depois dele vem da distribuição. É uma regressão por produto e nível, que usa também a revenda das semanas seguintes e o desvio da margem em relação à média de 12 meses |
| `hier` | Município ou UF: último preço oficial + a variação da UF estimada pelo `repasse` na série da UF |
| `hier_med` | Idem, com a variação da UF = mediana, entre os municípios da UF, da variação pela última margem (`ultima`) |
| `hier_media` | Idem, com a média das duas variações da UF |

## Resultado (erro médio em R$/l, 2025–2026, fora da amostra)

| Produto | Método (município e UF) | Município | UF | Região | Brasil | Média de 12 meses (`mm52`), município |
|---|---|---|---|---|---|---|
| Gasolina comum | `hier_med` | 0,056 | 0,070 | 0,048 | 0,040 | 0,117 |
| Gasolina aditivada | `hier_med` | 0,068 | 0,071 | 0,047 | 0,039 | 0,126 |
| Etanol hidratado | `hier_media` | 0,084 | 0,086 | 0,066 | 0,047 | 0,159 |
| Diesel S10 | `hier_media` | 0,083 | 0,081 | 0,061 | 0,052 | 0,152 |
| Diesel S500 | `hier_media` | 0,085 | 0,090 | 0,062 | 0,048 | 0,178 |

Regiões e Brasil usam `repasse`. Em relação à margem típica de 2025–2026 (R$ 0,80 a R$ 1,02/l nos municípios), o erro médio fica em **6% a 10% da margem nos municípios** e em **4% a 7% no Brasil**. A média de 12 meses erra **cerca do dobro** em todos os produtos.

O erro cresce com o tempo desde o último dado oficial. Na gasolina comum por município, 80% dos erros ficam abaixo de R$ 0,05/l na 1ª semana sem dado e de R$ 0,11/l na 8ª (coluna `p80` de `resumo_por_g.csv`, período de teste).

**Semanas sem revenda.** A estimativa usa só preços de revenda publicados pela ANP (`origem = 'ANP'`), não os repetidos pela carga. Se um local fica sem revenda publicada, o último preço de revenda vale por até 4 semanas (`FFILL_REVENDA` em `dados.py`). Depois disso, os métodos baseados na revenda do próprio local ficam sem dado. O local continua recebendo estimativa por dois caminhos: no município, pela variação estimada da sua UF (`hier_med`/`hier_media` não dependem da revenda do município na semana); e, se nenhum método consegue estimar, pela repetição do último preço oficial de distribuição (`metodo = 'plano'`). Em 30/11/2026, 8 das 9.720 estimativas vigentes usavam `plano`. Esse limite é independente das 26 semanas de repetição da carga (`MAX_SEMANAS_REPETIDAS`), que servem só para exibir a série ao usuário. Ponto em aberto: definir se um local sem revenda há muitas semanas deve deixar de receber estimativa.

**Diferenças entre o teste e a produção.**
- **Reajuste da regressão:** no backtest, a cada 13 semanas; na produção, a cada execução. O efeito dessa diferença no erro ainda não foi medido: reajustar mais vezes usa dados mais recentes, mas não garante erro menor. Medir exige um backtest com o mesmo reajuste da produção (pendente).
- **Revisões da ANP:** o backtest usa a série como está hoje, já com as revisões que a ANP fez depois de cada data simulada. O histórico de publicações (`preco_distribuicao_publicacao`) só começou em 29/11/2026; quando houver alguns meses dele, vale refazer o teste com os valores conhecidos em cada data.

## O que os testes mostraram

1. **A média de 12 meses é o pior dos métodos baseados na revenda.** A margem não é constante: o posto repassa a variação da distribuição com atraso, então a margem se comprime nas altas e se expande nas quedas. Uma janela longa demora a captar essas mudanças.
2. **Variações pequenas da revenda são, em boa parte, ruído; as grandes passam quase inteiras.** Em anos calmos (2024–2025), repetir o último preço oficial vence os métodos de margem. Em anos de grandes reajustes (2022), a última margem conhecida vence. O `repasse` aprende esse meio-termo a partir dos dados.
3. **Tendência não se extrapola.** Uma primeira versão da regressão aprendia a tendência do período anterior (alta em 2021, queda em 2022) e errava nas viradas. A versão final não tem termo de tendência.
4. **Município sozinho é ruidoso; município guiado pela UF é melhor.** A revenda de um município tem poucos postos pesquisados. Manter o nível próprio do município e aplicar a variação estimada para a sua UF foi o melhor método municipal em todos os produtos.
5. **A melhor variação da UF vem dos seus municípios.** Medir a variação da UF pela mediana das estimativas dos seus municípios (cada uma pela última margem) erra menos que estimá-la só pela série da UF. A mediana descarta os municípios com revenda atípica na semana. Na gasolina esse sinal sozinho é o melhor (erro municipal 15% menor). No etanol e no diesel, a média dos dois sinais é a melhor. A escolha por produto foi feita com 2022–2024 e confirmada em 2025–2026.
6. **Escolher um método diferente para cada município não ajuda.** O melhor método de cada município em 2022–2024 errou *mais* em 2025–2026 do que o método único do produto. A diferença entre os métodos num município é, em geral, sorte da amostra. Por isso a escolha é por produto e nível, não por município (`regras_escolha.csv` mostra o teste).
7. **Regiões e Brasil:** a estimativa direta (`repasse` na própria série) é a melhor. São séries com muitos postos e pouco ruído.

## Regra adotada no app

| Nível | Método |
|---|---|
| Município | Último preço oficial do município + variação estimada da sua UF (`hier_med` ou `hier_media`, conforme o produto) |
| UF | Último preço oficial da UF + a mesma variação |
| Região e Brasil | `repasse` aplicado à própria série |

A regra está em `commpra/estimativa/metodos.py` (`REGRA`).

- **Rotina:** `commpra.estimativa.producao` roda ao fim de cada execução de `commpra.atualizar` (2 vezes por dia). Quando algum valor muda, grava uma **versão nova** da estimativa do produto (`estimativa_versao` e `preco_distribuicao_estimado`). Nada é apagado nem sobrescrito. Sem mudança, nada é gravado.
- **Reajuste:** a regressão é reajustada a cada execução, com todo o histórico desde 2021 e simulando o atraso de publicação. Quando a ANP publica distribuição nova, a rotina refaz também o backtest e a probabilidade de acerto de ±5% (cerca de 1 minuto).
- **Substituição:** a view `v_margem_posto_semanal_com_estimativa` usa o dado oficial quando existe e, senão, a versão vigente da estimativa (`distribuicao_estimada = true`). Quando a ANP publica o mês, o oficial passa a valer sozinho; as versões estimadas continuam consultáveis.
- **Publicações oficiais:** a ANP revisa dados preliminares. `preco_distribuicao_publicacao` guarda cada valor oficial novo ou revisado, com a data em que a rotina o viu pela primeira vez (precisão de cerca de 12 horas). Os valores que já existiam em 29/11/2026 estão marcados como `carga_inicial`.
- **Placar:** `v_placar_estimativa` compara cada versão com a primeira publicação oficial e com a atual (`erro_primeira`, `erro_atual`) e diz se a estimativa ficou a até ±5% (`dentro_5pct`).
- **Probabilidade de acerto:** ver a seção abaixo.
- **Sem estimativa possível:** local sem preço oficial recente não recebe estimativa. Se o método não consegue estimar (ex.: sem revenda na UF), repete o último preço oficial (`metodo = 'plano'`).

## Probabilidade de acerto (±5%)

Para cada geografia e combustível, o app mostra um único número: a probabilidade de o preço de distribuição estimado ficar a até ±5% do valor oficial que a ANP vai publicar. Código: `commpra/estimativa/acerto.py`. Tabela: `estimativa_acerto`. Na view do app: `prob_dentro_5pct`.

- **De onde vem:** dos erros da regra adotada no backtest, nos cortes das últimas 104 semanas (2 anos), em todas as semanas sem dado oficial.
- **Por local:** cada local tem a sua taxa. Ela é puxada para a taxa do seu nível (produto e nível geográfico), como se somasse 50 observações com a taxa do nível. Assim, um município com pouco histórico não aparece com 100% por sorte.
- **Atualização:** recalculada junto com o backtest, sempre que a ANP publica distribuição nova.

Taxa por nível, cortes de dez/2024 a out/2026:

| Produto | Brasil | Regiões | UFs | Municípios |
|---|---|---|---|---|
| Gasolina comum | 100% | 99,9% | 97,5% | 98,6% |
| Gasolina aditivada | 100% | 100% | 97,4% | 98,0% |
| Etanol | 95,4% | 93,2% | 89,3% | 89,0% |
| Diesel S10 | 100% | 100% | 97,6% | 96,8% |
| Diesel S500 | 99,9% | 98,6% | 95,3% | 95,5% |

Entre municípios a taxa varia bastante: no etanol, de 47% a 99%, com mediana de 91%; na gasolina comum, de 77% a 99,9%.

**Cuidado com a leitura:** ±5% é medido sobre o preço de distribuição, não sobre a margem. A margem é pequena perto do preço (cerca de 15% a 20% dele), então um erro de 5% no preço de distribuição pode representar 25% ou mais da margem. Nos testes, a margem estimada ficou a até ±5% da real só em 45% a 62% das vezes, e a até ±10% em 69% a 86%.

## Limitações e próximos passos

- **Viés recente:** em 2025–2026 a estimativa ficou, na mediana, cerca de R$ 0,01/l acima do valor publicado (até R$ 0,03/l com 7 ou mais semanas sem dado). Ou seja, a margem foi estimada um pouco abaixo da real. Vale testar uma correção de viés com os erros dos meses recentes.
- **Fontes "de cima":** o maior ganho esperado é usar os preços de venda da Petrobras às distribuidoras e os indicadores de etanol das usinas. Eles saem antes e explicam a distribuição diretamente, sem passar pelo ruído da revenda. Antes de usar, é preciso confirmar a disponibilidade e os termos de uso.
- **Cobertura:** a estimativa só existe para os 459 municípios com série de distribuição. GNV e GLP não entram: não há série semanal de distribuição de GNV entre as fontes do projeto, e o GLP (que a ANP publica na mesma pasta) ainda não foi carregado.
- **Data de publicação:** o teste supõe a publicação no prazo oficial. Se a ANP publicar antes, o atraso real é menor e o erro também (ver erro por semanas desde o último dado oficial em `resumo_por_g.csv`).

## Como reproduzir

```bash
.venv/bin/python -m commpra.estimativa.backtest    # gera data/estimativa/backtest_<produto>.parquet
.venv/bin/python -m commpra.estimativa.avaliar     # gera as tabelas de resumo em data/estimativa/
.venv/bin/python -m commpra.estimativa.acerto      # mostra a probabilidade de ±5% por produto e nível
.venv/bin/python -m commpra.estimativa.producao    # grava uma versão nova das estimativas, se algo mudou
.venv/bin/python -m commpra.estimativa.producao --recalibrar   # força refazer backtest e probabilidade de acerto
```

Depois de mudar um método ou a `REGRA`, rodar `producao --recalibrar` e mudar `VERSAO_MODELO` em `producao.py`.

## Texto sugerido para o app

"Preço de distribuição estimado pelo [NOME DO APP] a partir dos preços de revenda, até a ANP publicar o dado oficial do mês. Nos testes dos últimos 2 anos, a estimativa ficou a até ±5% do valor oficial em X% das vezes nesta localidade. Quando a ANP publicar, o dado oficial substitui a estimativa."
