# Metodologia — Preços de distribuição de combustíveis (ANP)

> Rascunho-base para a página "Metodologias" do app. Fonte: ANP, Nota Técnica nº 43/2020/SDR/ANP-RJ (17/07/2020), arquivo `anp-pdc-nota-tecnica.pdf` nesta pasta, e notas das planilhas publicadas em
> https://www.gov.br/anp/pt-br/assuntos/precos-e-defesa-da-concorrencia/precos/precos-de-distribuicao-de-combustiveis

## O que é

Preço médio de venda praticado pelas **distribuidoras** aos postos revendedores (e demais clientes da etapa seguinte da cadeia), por produto, mês e local (Brasil, região, UF e município).

## De onde vêm os dados

- Até 17/08/2020 o preço de distribuição era coletado em campo pelo Levantamento de Preços e de Margens de Comercialização de Combustíveis (LPMCC), perguntando ao posto quanto pagou à distribuidora.
- Desde 18/08/2020 a fonte é o **SIMP (Sistema de Informações de Movimentação de Produtos)**: os próprios agentes regulados declaram à ANP o valor unitário e a modalidade de frete de **todas** as notas fiscais eletrônicas de venda (Resolução ANP nº 729/2018). É, portanto, o universo das operações, não uma amostra.
- A pesquisa de campo passou a se chamar Levantamento de Preços de Combustíveis (LPC) e cobre só a revenda.

## Como o preço é calculado

1. **Exclusão de vendas entre congêneres:** vendas entre agentes da mesma qualificação (ex.: distribuidora para distribuidora) são descartadas. O objetivo é medir o preço entre etapas da cadeia.
2. **Média ponderada aparada (truncada):** as operações são ordenadas por preço, e uma mesma porcentagem é descartada em cada extremo. A regra é descartar até 25% de cada lado, buscando ficar em torno de 5% de cada lado (10% do total). Isso reduz o efeito de erros de preenchimento dos valores unitários.
3. **Ponderação por volume:** cada preço pesa pela quantidade vendida na operação, em litros ou kg.

   PMPA(c, g, t) = Σᵢ₌ₐᵇ (qᵢ · pᵢ) / Σᵢ₌ₐᵇ qᵢ

   onde c = produto, g = nível geográfico, t = período; qᵢ = quantidade e pᵢ = preço unitário da operação i; a e b são a primeira e a última observação não descartadas.
4. **O que o preço inclui:** todos os tributos incidentes e o frete, quando aplicável. **Exceção:** no **etanol hidratado**, o preço **não inclui o ICMS da substituição tributária**.

## Cobertura e regras de divulgação

- **Período:** mensal desde setembro de 2020.
- **UF:** o preço é divulgado por UF de **destino** do produto, quando há pelo menos três distribuidoras vendendo no estado no mês. Sem preço não quer dizer que o produto não foi vendido.
- **Municípios:** os 459 municípios do antigo LPMCC, independentemente do número de distribuidoras.
- **Produtos (Brasil/região/UF):** Gasolina C comum, aditivada e premium; Etanol hidratado comum e aditivado; Diesel B S10 e S500, comum, aditivado e para geração de energia elétrica; Diesel B S1800 não rodoviário.
- **Produtos (municípios):** Gasolina C comum, Gasolina C comum aditivada, Etanol hidratado comum, Diesel B S10 comum e Diesel B S500 comum.
- **Preliminares:** os dados são preliminares e podem ser reprocessados pelos informantes (Resolução ANP nº 729/2018). Meses já publicados podem mudar.
- **Calendário:** a ANP atualiza até o último dia útil do mês seguinte ao de referência. Feriado nacional ou no RJ na última semana adia a publicação em um dia útil.
- **Restrições de divulgação:** a ANP não publica dados por operação nem por agente econômico. Isso evita facilitar conluio entre distribuidoras.

## Avisos ao usuário (texto sugerido para o app)

- "Preço médio ponderado por volume, com descarte de extremos, calculado pela ANP a partir das notas fiscais declaradas pelas distribuidoras. Inclui tributos e frete, exceto o ICMS-ST no etanol hidratado."
- "Dados preliminares, sujeitos a revisão pela ANP."
- "Até ago/2020 os preços de distribuição vinham de pesquisa de campo (LPMCC). Desde set/2020 vêm das notas fiscais (SIMP). As séries não são diretamente comparáveis."
