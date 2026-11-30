"""Probabilidade de a estimativa de distribuição ficar a até ±5% do preço oficial, por local.

Medida nos erros do backtest da regra adotada (últimas JANELA semanas de cortes com dado oficial conhecido).
Para cada local, a taxa própria é puxada para a taxa do seu nível (produto e nível geográfico) quando há
poucas observações, para não exibir 100% por sorte.

    .venv/bin/python -m commpra.estimativa.acerto     # mostra as taxas por produto e nível
"""
import datetime as dt

import duckdb
import pandas as pd

from ..referencias import RAIZ
from .metodos import REGRA

PASTA = RAIZ / "data" / "estimativa"
TOLERANCIA = 0.05          # ±5% do preço oficial
JANELA = 104               # semanas de cortes usadas (2 anos)
ENCOLHIMENTO = 50          # observações "virtuais" com a taxa do nível, para cada local


def erros_adotados() -> pd.DataFrame:
    """Uma linha por corte, semana e local do backtest: estimado (regra adotada) e publicado."""
    casos = " ".join(f"WHEN '{p}' THEN {m}" for p, m in REGRA.items())
    return duckdb.connect().execute(f"""
        SELECT corte, semana, g, produto, local_id, nivel, D,
               coalesce(CASE WHEN nivel IN ('municipio', 'uf') THEN CASE produto {casos} END ELSE repasse END,
                        plano) AS est
        FROM read_parquet('{PASTA}/backtest_*.parquet')
        WHERE plano IS NOT NULL
    """).df()


def calcular(err: pd.DataFrame = None) -> pd.DataFrame:
    err = erros_adotados() if err is None else err
    err["corte"] = pd.to_datetime(err.corte)
    ini = err.corte.max() - pd.Timedelta(weeks=JANELA)
    e = err[err.corte > ini].copy()
    e["dentro"] = ((e.est - e.D).abs() <= TOLERANCIA * e.D).astype(float)
    nivel = e.groupby(["produto", "nivel"]).dentro.mean().rename("prob_nivel")
    loc = e.groupby(["produto", "nivel", "local_id"]).dentro.agg(["sum", "count"]).reset_index()
    loc = loc.join(nivel, on=["produto", "nivel"])
    loc["prob"] = (loc["sum"] + ENCOLHIMENTO * loc.prob_nivel) / (loc["count"] + ENCOLHIMENTO)
    loc["periodo"] = f"{ini.date():%Y-%m}..{err.corte.max().date():%Y-%m}"
    loc["calculado_em"] = dt.datetime.now().replace(microsecond=0)
    return loc.rename(columns={"produto": "produto_id", "count": "n"})[
        ["produto_id", "local_id", "nivel", "prob", "prob_nivel", "n", "periodo", "calculado_em"]]


def main():
    a = calcular()
    pd.set_option("display.width", 200)
    print((a.groupby(["produto_id", "nivel"]).prob_nivel.first().unstack() * 100).round(1))
    m = a[a.nivel == "municipio"]
    print("municípios, faixa da probabilidade por local (mín, mediana, máx):")
    print((m.groupby("produto_id").prob.agg(["min", "median", "max"]) * 100).round(1))


if __name__ == "__main__":
    main()
