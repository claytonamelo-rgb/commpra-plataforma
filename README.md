# Commpra Plataforma

Base de dados e app de preços do mercado brasileiro de combustíveis, a partir de dados públicos da ANP.

## Estrutura

| Caminho | O que é |
|---|---|
| `config/fontes.yaml` | Onde buscar cada conjunto de dados (páginas, URLs e arquivos da ANP) |
| `commpra/schema.sql` | Tabelas e a view `v_margem_posto_semanal` (DuckDB) |
| `commpra/referencias.py` | Locais (IBGE), produtos padronizados e nomes usados pela ANP |
| `commpra/leitores.py` | Leitura das planilhas da ANP |
| `commpra/carga.py` | Carga completa no banco, com repetição de lacunas |
| `commpra/atualizar.py` | Rotina diária: verifica a página, baixa o que mudou, recarrega e refaz as estimativas |
| `commpra/estimativa/` | Estimativa da distribuição nas semanas ainda não publicadas: métodos, backtest e avaliação |
| `docs/metodologia/` | Metodologias (base da página "Metodologias" do app) |
| `docs/processos/` | Processos recorrentes (ex.: ICMS-ST do etanol) |
| `data/commpra.duckdb` | Banco (não versionado) |
| `design/maquete-painel/` | Fonte da maquete do painel (artefato Design no claude.ai). `exportar_dados.py` gera em `dados/` os JSON com os dados reais que a maquete lê (rodar depois de cada atualização; para republicar, os JSON são enviados como assets do canvas e os novos endereços `/_blob/...` vão em `URLS` no `Main.dc.html`) |
| `data/estimativa/` | Resultados do backtest da estimativa (parquet não versionado) |

## Uso

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m commpra.atualizar           # baixa o que mudou e recarrega
.venv/bin/python -m commpra.atualizar --forcar  # recarrega tudo
.venv/bin/python -m commpra.estimativa.producao # só refaz as estimativas de distribuição
```

## Regras de negócio

- **Diesel:** "Óleo diesel" sem S10 é Diesel S500.
- **Gasolina:** é comum, salvo quando a planilha diz "aditivada".
- **Lacunas:** semana sem preço publicado pela ANP repete o último preço publicado (`origem='repetido'`, `semana_ref` = semana copiada), até 26 semanas (`MAX_SEMANAS_REPETIDAS`). Lacunas mais longas ficam vazias. Os períodos que exigem aviso ao usuário estão em `aviso_periodo`.
- **Distribuição:** o preço vem das séries semanais próprias da ANP (`pdc/semanal`), desde 23/08/2020. A margem bruta do posto é o preço de revenda menos o preço de distribuição, na mesma semana, local e produto.
- **Distribuição estimada:** nas semanas que a ANP ainda não publicou, o preço de distribuição é estimado (`preco_distribuicao_estimado`). O app lê `v_margem_posto_semanal_com_estimativa`, que usa o oficial quando existe e traz, por local, a probabilidade de a estimativa ficar a até ±5% do oficial (`prob_dentro_5pct`, de `estimativa_acerto`). As estimativas têm versões imutáveis, e os valores oficiais ficam guardados como publicados (`preco_distribuicao_publicacao`), para o placar. Ver `docs/metodologia/estimativa-distribuicao.md`.
- **Etanol:** o preço de distribuição é ajustado pelo ICMS-ST (tabela `icms_st_etanol`, ver `docs/processos/icms-st-etanol.md`).
