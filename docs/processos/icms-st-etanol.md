# Processo mensal — ICMS-ST do etanol hidratado (CONFAZ)

## Por que existe

O preço de distribuição do etanol hidratado publicado pela ANP **não inclui o ICMS da substituição tributária (ICMS-ST)**. No etanol, a distribuidora recolhe o ICMS do posto antecipadamente, e esse valor entra no custo do posto. Sem o ajuste, a margem bruta do posto no etanol (`v_margem_posto_semanal`) fica superestimada.

Gasolina e diesel **não** precisam do ajuste. Desde 2023, o ICMS deles é monofásico, um valor fixo por litro (ad rem) cobrado na refinaria ou importação, e já está embutido no preço de distribuição.

## Quem faz e quando

- **Responsável:** Claude, por uma tarefa agendada do Claude, com revisão do responsável pelo produto.
- **Quando:** todo dia, do dia 1 ao 10 de cada mês, às 09:00. A primeira execução do mês que encontrar e gravar os valores novos registra o mês como concluído, e as execuções seguintes daquele mês terminam sem fazer nada.
- **Controle:** a tabela `carga_log` recebe `fonte='icms_st_etanol'`, `acao='concluido'` e `detalhe='AAAA-MM'` quando o mês fica completo.

## Fontes

1. **PMPF (base de cálculo do ICMS-ST):** Atos COTEPE/ICMS publicados pelo CONFAZ, com o PMPF por UF e produto ("Álcool etílico hidratado combustível – AEHC"). O CONFAZ publica, em geral, a cada 15 dias. Portal: https://www.confaz.fazenda.gov.br. Lista de atos de PMPF: https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf.
2. **Alíquota interna de ICMS do etanol por UF:** legislação estadual (RICMS e decretos de cada SEFAZ) e convênios ICMS. A alíquota muda pouco. Na carga atual, vem das tabelas mensais da Fecombustíveis (ver Implementação).
3. **Regras próprias por UF:** algumas UFs usam MVA (margem de valor agregado) em vez de PMPF, têm redução de base de cálculo ou diferimento na usina. Cada exceção vai no campo `observacao`, com a fonte legal.

## Cálculo

O preço de distribuição da ANP já inclui o ICMS próprio da distribuidora e não inclui o ICMS-ST. Por litro:

```
ICMS total devido na cadeia até o consumidor = aliquota × PMPF
ICMS-ST a somar ao preço ANP               = aliquota × PMPF − ICMS próprio da distribuidora
                                           ≈ aliquota × (PMPF − preço de distribuição ANP)   [método padrão]
```

- **Coluna `metodo`:** registrar `"aliquota*(pmpf-preco_dist)"` (padrão), `"mva"` ou outro método específico da UF.
- **Coluna `icms_st_por_litro`:** valor já calculado em R$/l, que é somado ao preço de distribuição na view. Quando o método depende do preço da semana, gravar o valor com base no preço médio de distribuição da UF no mês e indicar isso em `observacao`.
- **Vigência:** cada Ato COTEPE tem data de início. `vigencia_fim` da linha anterior = véspera do novo ato.

## Passo a passo (a cada execução)

1. Ver em `carga_log` se o mês corrente já está `concluido`. Se estiver, encerrar.
2. Localizar no CONFAZ o(s) Ato(s) COTEPE/ICMS de PMPF publicados desde a última vigência gravada em `icms_st_etanol`.
3. Para cada uma das 27 UFs: ler o PMPF do AEHC, a alíquota vigente e qualquer regra própria.
4. Gravar ou atualizar `icms_st_etanol`: fechar a vigência anterior e inserir a nova, com `fonte_ato`, `fonte_url` e `coletado_em`.
5. Conferir: nenhuma UF faltando, PMPF entre R$ 2 e R$ 8/l, variação em relação ao mês anterior abaixo de 20%. O que fugir disso vai para `observacao` e para o resumo enviado ao responsável.
6. Se todos os atos do mês anterior já estiverem publicados e gravados, registrar `concluido`. Se ainda faltar publicação, registrar `verificado` com o que falta. A próxima execução tenta de novo.
7. Enviar um resumo: UFs atualizadas, mudanças de alíquota e exceções.

## Histórico

A carga inicial cobre desde **agosto de 2020**, início da série semanal de distribuição. A view marca `etanol_sem_ajuste_icms = true` nas semanas e UFs sem valor gravado, e o app deve exibir o aviso: "Margem do etanol sem ajuste de ICMS-ST nesta UF e período."

## Implementação (carga de 30/11/2026)

```
.venv/bin/python -m commpra.icms.st              # baixa atos e tabelas novos e refaz icms_st_etanol inteira
.venv/bin/python -m commpra.icms.st --sem-baixar # só recalcula (ex.: depois de nova semana de distribuição)
```

- **PMPF** (`commpra/icms/pmpf.py`): lista de atos em https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf (uma página por ano). Lê a coluna AEHC de cada ato. A vigência vem de "a partir do dia…"; atos que só alteram outro ato valem a partir da publicação no DOU. Tabelas de retificação ("leia-se") substituem as anteriores; "***" (não alterado) é ignorado. HTML guardado em `data/raw/confaz/`. 221 atos desde 2020.
- **Alíquota** (`commpra/icms/aliquotas.py`): em vez de ler a legislação das 27 UFs, usa as tabelas mensais "Tributação dos Combustíveis por Estado" da Fecombustíveis/CNC, que trazem por UF a alíquota, o PMPF e o ICMS por litro do etanol hidratado. A **alíquota efetiva** gravada é ICMS por litro ÷ PMPF, que já considera reduções de base (MT: base de 50% do PMPF, então 17% vira 8,5%). PDFs guardados em `data/raw/fecombustiveis/`. Cada edição vale a partir da data de referência (dia 1º, às vezes dia 16).
- **Preço de distribuição:** média das semanas oficiais da ANP da UF no mês. No mês corrente, a média é parcial e muda a cada semana publicada; por isso a carga deve ser refeita depois de cada atualização da distribuição.
- **Períodos:** um novo começa a cada mudança de PMPF, de alíquota ou de mês. ICMS-ST negativo (distribuição acima do PMPF) vira zero.

### Lacunas e regras adotadas (registradas em `observacao`)

- **Edições ausentes ou ilegíveis:** não há tabela antes de 03/2021, e faltam ou não têm texto legível 2021-04 e 05, 2021-07 a 11, 2022-11 e 12, 2023-03, 2024-01 a 03, 2026-01, 05, 08 e 10. A alíquota de uma edição vale até a próxima obtida. Quando a alíquota muda entre duas edições com mais de 45 dias de intervalo, a data exata não está confirmada e a mudança só vale a partir da edição seguinte (ex.: CE, MA, MG e RN entre 12/2023 e 04/2024).
- **Antes de 03/2021:** usada a alíquota da primeira tabela obtida.
- **Valor isolado:** alíquota que aparece numa única edição e volta ao valor anterior na seguinte é tratada como erro da tabela e ignorada (AL 11% em 08/2022; BA 18% em 02/2023).
- **A conferir na legislação:** BA aparece com 22,5% nas edições de 04 a 07/2026 e volta a 12,86% em 09/2026. Mantido como está na fonte, com aviso.
- **Sem dado de distribuição no mês:** usado o último mês publicado.

### Resultado

2.837 períodos, 27 UFs. ICMS-ST mediano entre R$ 0,05/l (MT) e R$ 0,21/l (RR). Na média dos municípios, a margem bruta do etanol cai de R$ 0,09 a 0,14/l com o ajuste, conforme o ano.

### Pendente

- Automatizar: hoje a carga é manual. Ela deveria rodar depois de cada atualização da distribuição (`--sem-baixar`) e, uma vez por mês, com download.
- Conferir na legislação as mudanças de alíquota sem data confirmada e o caso de BA em 2026.
