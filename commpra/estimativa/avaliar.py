"""Avaliação do backtest: escolha do método por município e agregação.

    .venv/bin/python -m commpra.estimativa.avaliar

Lê data/estimativa/backtest_*.parquet (gerados por commpra.estimativa.backtest) e grava em data/estimativa/:
  resumo_metodos.csv     erro médio absoluto (R$/l) por produto, nível, método e período
  resumo_por_g.csv       idem, por semanas desde o último dado oficial (g), no período de teste;
                         p80 = erro absoluto abaixo do qual ficam 80% dos casos
  regras_escolha.csv     teste das regras de escolha do método por município
  escolha_municipio.csv  método escolhido para cada município e produto (para a rotina de produção)
  agregacao.csv          UF/região/Brasil: comparação dos métodos
"""
import duckdb
import pandas as pd

from ..referencias import RAIZ
from .metodos import REGRA

PASTA = RAIZ / "data" / "estimativa"
INICIO = "2022-01-01"          # avaliação começa quando todos os métodos têm histórico
TESTE = "2025-01-01"           # escolha com dados de 2022-2024; resultado medido em 2025-2026
CANDIDATOS = ["plano", "ultima", "mm4", "mm13", "mm52", "mme4", "repasse", "hier", "hier_med", "hier_media", "comb_hp"]
GANHO_MINIMO = 0.10            # método próprio do município só se errar 10% menos que o padrão
MIN_LINHAS = 300               # e se houver linhas de treino suficientes


def preparar(con):
    base = [m for m in CANDIDATOS if m not in ("plano", "comb_hp")]
    cols = ", ".join(f"coalesce({m}, plano) AS {m}" for m in base)
    con.execute(f"""
        CREATE OR REPLACE TABLE b AS
        SELECT corte, semana, g, k, produto, local_id, nivel, uf, regiao, D, R_t, plano, {cols},
               (coalesce(hier, plano) + plano) / 2 AS comb_hp,
               CASE WHEN corte < '{TESTE}' THEN 'treino' ELSE 'teste' END AS periodo
        FROM read_parquet('{PASTA}/backtest_*.parquet')
        WHERE corte >= '{INICIO}' AND plano IS NOT NULL
    """)


def erros_longos(con):
    sel = " UNION ALL ".join(
        f"SELECT corte, semana, g, produto, local_id, nivel, uf, regiao, periodo, '{m}' AS metodo, "
        f"{m} AS est, D, abs({m} - D) AS ea, {m} - D AS e FROM b" for m in CANDIDATOS)
    con.execute(f"CREATE OR REPLACE TABLE e AS {sel}")


def resumo(con):
    r = con.execute("""
        SELECT produto, nivel, periodo, metodo, count(*) n, avg(ea) mae, median(ea) mediana
        FROM e GROUP BY ALL ORDER BY produto, nivel, periodo, round(mae, 9), metodo""").df()
    r.to_csv(PASTA / "resumo_metodos.csv", index=False)
    g = con.execute("""
        SELECT produto, nivel, g, metodo, avg(ea) mae, quantile_cont(ea, 0.8) p80 FROM e WHERE periodo = 'teste'
        GROUP BY ALL ORDER BY produto, nivel, g, round(mae, 9), metodo""").df()
    g.to_csv(PASTA / "resumo_por_g.csv", index=False)
    return r


def escolher(con):
    """Regras de escolha por município, decididas no treino e medidas no teste."""
    con.execute("""
        CREATE OR REPLACE TABLE mae_loc AS
        SELECT produto, nivel, local_id, periodo, metodo, avg(ea) mae, count(*) n
        FROM e GROUP BY ALL""")
    # padrão do produto e nível: melhor método no treino
    con.execute("""
        CREATE OR REPLACE TABLE padrao AS
        SELECT produto, nivel, arg_min(metodo, mae) metodo FROM (
            SELECT produto, nivel, metodo, avg(ea) mae FROM e WHERE periodo = 'treino' GROUP BY ALL)
        GROUP BY ALL""")
    con.execute(f"""
        CREATE OR REPLACE TABLE escolha AS
        WITH tr AS (SELECT * FROM mae_loc WHERE periodo = 'treino'),
             melhor AS (SELECT produto, nivel, local_id, arg_min(metodo, mae) metodo, min(mae) mae,
                               max(n) n FROM tr GROUP BY ALL)
        SELECT m.produto, m.nivel, m.local_id, p.metodo AS padrao, m.metodo AS proprio,
               CASE WHEN m.n >= {MIN_LINHAS} AND m.mae <= (1 - {GANHO_MINIMO}) * tp.mae
                    THEN m.metodo ELSE p.metodo END AS escolhido
        FROM melhor m JOIN padrao p USING (produto, nivel)
        JOIN tr tp ON tp.produto = m.produto AND tp.local_id = m.local_id AND tp.metodo = p.metodo""")
    regras = con.execute("""
        WITH te AS (SELECT * FROM mae_loc WHERE periodo = 'teste'),
        x AS (
          SELECT s.produto, s.nivel,
                 sum(tp.mae * tp.n) / sum(tp.n) AS padrao,
                 sum(tr.mae * tr.n) / sum(tr.n) AS proprio_puro,
                 sum(te_.mae * te_.n) / sum(te_.n) AS regra_com_ganho_minimo,
                 sum(tm.mae * tm.n) / sum(tm.n) AS mm52_media_12m
          FROM escolha s
          JOIN te tp  ON tp.local_id = s.local_id AND tp.produto = s.produto AND tp.metodo = s.padrao
          JOIN te tr  ON tr.local_id = s.local_id AND tr.produto = s.produto AND tr.metodo = s.proprio
          JOIN te te_ ON te_.local_id = s.local_id AND te_.produto = s.produto AND te_.metodo = s.escolhido
          JOIN te tm  ON tm.local_id = s.local_id AND tm.produto = s.produto AND tm.metodo = 'mm52'
          GROUP BY ALL)
        SELECT x.*, p.metodo AS metodo_padrao,
               (SELECT avg((escolhido <> padrao)::int) FROM escolha s2
                 WHERE s2.produto = x.produto AND s2.nivel = x.nivel) AS pct_com_metodo_proprio
        FROM x JOIN padrao p USING (produto, nivel) ORDER BY produto, nivel""").df()
    regras.to_csv(PASTA / "regras_escolha.csv", index=False)
    con.execute("SELECT * FROM escolha ORDER BY produto, nivel, local_id").df().to_csv(
        PASTA / "escolha_municipio.csv", index=False)
    return regras


def agregar(con):
    """Grava a tabela `adotado` (regra de metodos.REGRA) e compara as opções nas UFs, regiões e Brasil."""
    casos = " ".join(f"WHEN '{p}' THEN {m}" for p, m in REGRA.items())
    con.execute(f"""
        CREATE OR REPLACE TABLE adotado AS
        SELECT produto, nivel, g, periodo, D,
               CASE WHEN nivel IN ('municipio', 'uf') THEN CASE produto {casos} END ELSE repasse END AS est
        FROM b""")
    out = con.execute("""
        SELECT produto, nivel, periodo, count(*) n, avg(abs(repasse - D)) repasse, avg(abs(ultima - D)) ultima,
               avg(abs(hier_med - D)) hier_med, avg(abs(hier_media - D)) hier_media
        FROM b WHERE nivel <> 'municipio' GROUP BY ALL ORDER BY produto, nivel, periodo""").df()
    out.to_csv(PASTA / "agregacao.csv", index=False)
    return out


def main():
    con = duckdb.connect()
    preparar(con)
    erros_longos(con)
    pd.set_option("display.width", 200)
    r = resumo(con)
    print(r[r.periodo == "teste"].pivot_table(index=["produto", "nivel"], columns="metodo", values="mae").round(3))
    print(escolher(con).round(4).to_string())
    print(agregar(con).round(4).to_string())
    print(f"Tabelas gravadas em {PASTA}")


if __name__ == "__main__":
    main()
