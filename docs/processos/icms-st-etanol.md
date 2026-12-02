# Processo mensal — ICMS-ST do etanol hidratado (CONFAZ)

## Por que existe

O preço de distribuição do etanol hidratado publicado pela ANP **não inclui o ICMS da substituição tributária (ICMS-ST)**. No etanol, a distribuidora recolhe o ICMS do posto antecipadamente, e esse valor entra no custo do posto. Sem o ajuste, a margem bruta do posto no etanol (`v_margem_posto_semanal`) fica superestimada.

Gasolina e diesel **não** precisam do ajuste. Desde 2023, o ICMS deles é monofásico, um valor fixo por litro (ad rem) cobrado na refinaria ou importação, e já está embutido no preço de distribuição.

## Quem faz e quando

- **Automático:** a rotina diária (`commpra.atualizar`, às 8h e às 20h pelo launchd) roda `commpra.icms.st` depois da carga da ANP. Ela baixa os atos novos do CONFAZ, revalida os recentes (até 60 dias) uma vez por dia e os antigos a cada 30 dias, no máximo 10 por execução, e procura a tabela do mês da Fecombustíveis. Recalcula a tabela e só a regrava se valores ou fontes mudarem.
- **Revisão:** o responsável pelo produto confere, uma vez por mês, os avisos e as mudanças de alíquota.
- **Controle:** a tabela `carga_log` recebe `fonte='icms_st_etanol'` com `acao` = `carregado` (tabela regravada), `verificado` (sem mudanças), `baixado` (tabela nova da Fecombustíveis), `aviso` (conferências do passo 5) ou `erro` (a rotina sai com código 1).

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

1. Baixar os Atos COTEPE/PMPF ainda não guardados, revalidar os recentes guardados há pelo menos 24 horas e até 10 antigos guardados há 30 dias ou mais, e procurar a edição da Fecombustíveis do mês corrente (as lacunas antigas não voltam a ser procuradas; `python -m commpra.icms.aliquotas --tudo` procura de novo). Atos já conhecidos continuam na coleta mesmo quando deixam de aparecer no índice.
2. Montar a série de PMPF e a de alíquotas efetivas por UF e calcular `icms_st_por_litro` por UF e período (ver Implementação).
3. Exigir períodos vigentes para as 27 UFs e preservar o início da cobertura histórica existente. Coleta vazia ou incompleta interrompe a atualização com erro, preservando a tabela anterior. PMPF vigente fora de R$ 2–8/l e variação acima de 20% continuam gerando avisos para revisão.
4. Comparar com a tabela gravada e substituí-la em uma transação só se houver diferença (ou `--forcar`). Falhas na inserção revertem a operação inteira. Falhas na coleta não iniciam a substituição.

Revisão mensal (pessoa): ler os avisos e as `observacao` novas, conferir na legislação as mudanças de alíquota e, se uma edição da Fecombustíveis estiver errada, registrar a correção aqui.

## Histórico

A carga inicial cobre desde **agosto de 2020**, início da série semanal de distribuição. A view marca `etanol_sem_ajuste_icms = true` nas semanas e UFs sem valor gravado, e o app deve exibir o aviso: "Margem do etanol sem ajuste de ICMS-ST nesta UF e período."

## Implementação (carga de 30/11/2026)

```
.venv/bin/python -m commpra.icms.st              # o mesmo passo da rotina diária, avulso
.venv/bin/python -m commpra.icms.st --sem-baixar # recalcula só com o cache local, sem rede
.venv/bin/python -m commpra.icms.st --forcar     # regrava após validar; nunca apaga antes da coleta
.venv/bin/python -m commpra.icms.pmpf --tudo    # revalida agora todos os atos do CONFAZ
```

- **PMPF** (`commpra/icms/pmpf.py`): lista de atos em https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf (uma página por ano). Lê a coluna AEHC de cada ato. A vigência vem de "a partir do dia…"; atos que só alteram outro ato valem a partir da publicação no DOU. Tabelas de retificação ("leia-se") substituem as anteriores; "***" (não alterado) é ignorado. HTML guardado em `data/raw/confaz/`. 221 atos desde 2020.
- **Alíquota** (`commpra/icms/aliquotas.py`): em vez de ler a legislação das 27 UFs, usa as tabelas mensais "Tributação dos Combustíveis por Estado" da Fecombustíveis/CNC, que trazem por UF a alíquota, o PMPF e o ICMS por litro do etanol hidratado. A **alíquota efetiva** gravada é ICMS por litro ÷ PMPF, que já considera reduções de base (MT: base de 50% do PMPF, então 17% vira 8,5%). PDFs guardados em `data/raw/fecombustiveis/`. Cada edição vale a partir da data de referência (dia 1º, às vezes dia 16).
- **Preço de distribuição:** média das semanas oficiais da ANP da UF no mês. No mês corrente, a média é parcial e muda a cada semana publicada; a rotina diária recalcula.
- **Períodos:** um novo começa a cada mudança de PMPF, de alíquota ou de mês. ICMS-ST negativo (distribuição acima do PMPF) vira zero.

### Recuperação e fontes guardadas

- `--sem-baixar` dispensa tanto o índice e os atos do CONFAZ quanto os downloads da Fecombustíveis. Se não houver cache suficiente, termina com erro; não presume ausência de mudança.
- `--forcar` ignora somente a comparação com a tabela vigente. Não ignora validações nem apaga dados antecipadamente. A execução avulsa e a rotina diária retornam código de saída 1 em caso de falha.
- O coletor mantém `data/raw/confaz/fontes.json` com as URLs originais. O cache legado também funciona offline: a URL é lida do link canônico do HTML.
- Quando um ato muda no mesmo endereço, a versão anterior é preservada em `data/raw/confaz/historico/<ato>/<sha256>.html`. Downloads substituem o cache de forma atômica; uma resposta inválida ou que perde valores de UFs não substitui o arquivo anterior.
- Os PDFs da Fecombustíveis mantêm a política de procurar edições novas; a revalidação aplica-se aos atos do CONFAZ.
- **Revalidação em partes:** baixar de novo os ~225 atos todo dia levava cerca de 20 minutos, com o banco bloqueado nesse tempo. Retificações costumam sair em página própria, que entra como ato novo. Por isso, todo dia só os atos recentes (publicados ou vigentes há até 60 dias) são conferidos; os antigos entram em rodízio, 10 por execução, cada um a cada 30 dias. `python -m commpra.icms.pmpf --tudo` revalida todos na hora.
- **Falha num ato não para a coleta:** um ato guardado que não baixou, veio com resposta inválida ou perdeu UFs segue com a cópia guardada, com `aviso` no `carga_log`. Um ato novo que não baixou fica de fora até a próxima execução e gera `erro`. Só o índice do CONFAZ indisponível (ou vazio) interrompe o ICMS-ST do dia.
- **Fecombustíveis fora do ar:** registra `erro` e recalcula com as tabelas já guardadas, para que a média mensal da distribuição continue atualizada.

### Lacunas e regras adotadas (registradas em `observacao`)

- **Edições ausentes ou ilegíveis:** não há tabela antes de 03/2021, e faltam ou não têm texto legível 2021-04 e 05, 2021-07 a 11, 2022-11 e 12, 2023-03, 2024-01 a 03, 2026-01, 05, 08 e 10. A alíquota de uma edição vale até a próxima obtida. Quando a alíquota muda entre duas edições com mais de 45 dias de intervalo, a data exata não está confirmada e a mudança só vale a partir da edição seguinte (ex.: CE, MA, MG e RN entre 12/2023 e 04/2024).
- **Antes de 03/2021:** usada a alíquota da primeira tabela obtida.
- **Valor isolado:** alíquota que aparece numa única edição e volta ao valor anterior na seguinte é tratada como erro da tabela e ignorada (AL 11% em 08/2022; BA 18% em 02/2023).
- **A conferir na legislação:** BA aparece com 22,5% nas edições de 04 a 07/2026 e volta a 12,86% em 09/2026. Mantido como está na fonte, com aviso.
- **Sem dado de distribuição no mês:** usado o último mês publicado.

### Resultado

2.837 períodos, 27 UFs. ICMS-ST mediano entre R$ 0,05/l (MT) e R$ 0,21/l (RR). Na média dos municípios, a margem bruta do etanol cai de R$ 0,09 a 0,14/l com o ajuste, conforme o ano.

### Pendente

- Conferir na legislação as mudanças de alíquota sem data confirmada e o caso de BA em 2026.
