# Processo mensal — ICMS-ST do etanol hidratado (CONFAZ)

## Por que existe

O preço de distribuição do etanol hidratado publicado pela ANP **não inclui o ICMS da substituição tributária (ICMS-ST)**. No etanol, a distribuidora recolhe o ICMS do posto antecipadamente, e esse valor entra no custo do posto. Sem o ajuste, a margem bruta do posto no etanol (`v_margem_posto_semanal`) fica superestimada.

Gasolina e diesel **não** precisam do ajuste. Desde 2023, o ICMS deles é monofásico, um valor fixo por litro (ad rem) cobrado na refinaria ou importação, e já está embutido no preço de distribuição.

## Quem faz e quando

- **Responsável:** Claude, por uma tarefa agendada do Claude, com revisão do responsável pelo produto.
- **Quando:** todo dia, do dia 1 ao 10 de cada mês, às 09:00. A primeira execução do mês que encontrar e gravar os valores novos registra o mês como concluído, e as execuções seguintes daquele mês terminam sem fazer nada.
- **Controle:** a tabela `carga_log` recebe `fonte='icms_st_etanol'`, `acao='concluido'` e `detalhe='AAAA-MM'` quando o mês fica completo.

## Fontes

1. **PMPF (base de cálculo do ICMS-ST):** Atos COTEPE/ICMS publicados pelo CONFAZ, com o PMPF por UF e produto ("Álcool etílico hidratado combustível – AEHC"). O CONFAZ publica, em geral, a cada 15 dias. Portal: https://www.confaz.fazenda.gov.br. O endereço exato da lista de atos de PMPF deve ser confirmado na primeira execução e registrado aqui.
2. **Alíquota interna de ICMS do etanol por UF:** legislação estadual (RICMS e decretos de cada SEFAZ) e convênios ICMS. A alíquota muda pouco. Conferir a cada mês se houve alteração.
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

A carga inicial precisa cobrir desde **agosto de 2020**, início da série semanal de distribuição. Até lá, a view marca `etanol_sem_ajuste_icms = true` nas semanas e UFs sem valor gravado, e o app deve exibir o aviso: "Margem do etanol sem ajuste de ICMS-ST nesta UF e período."
