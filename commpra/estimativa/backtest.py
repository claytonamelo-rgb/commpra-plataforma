"""Backtest das estimativas de distribuição, simulando o atraso real de publicação da ANP.

    .venv/bin/python -m commpra.estimativa.backtest            # todos os produtos
    .venv/bin/python -m commpra.estimativa.backtest etanol     # um produto

Grava data/estimativa/backtest_<produto>.parquet (uma linha por data de corte, semana estimada e local).
"""
import sys
import time

import duckdb

from ..referencias import RAIZ
from .dados import PRODUTOS_DIST, carregar
from .metodos import estimar_backtest

SAIDA = RAIZ / "data" / "estimativa"
PRIMEIRO_CORTE = "2021-04-03"


def rodar(produto: str, con=None):
    t0 = time.time()
    s = carregar(produto, con)
    t_ini = int((s.semanas >= PRIMEIRO_CORTE).argmax())
    df = estimar_backtest(s, t_ini)
    SAIDA.mkdir(parents=True, exist_ok=True)
    arq = SAIDA / f"backtest_{produto}.parquet"
    mem = duckdb.connect()
    mem.register("df", df)
    mem.execute(f"COPY df TO '{arq}' (FORMAT parquet)")
    print(f"{produto}: {len(df):,} linhas, {s.R.shape[1]} locais, {time.time() - t0:.0f}s -> {arq.name}")


def main(argv=None):
    for p in (argv or sys.argv[1:]) or PRODUTOS_DIST:
        rodar(p)


if __name__ == "__main__":
    main()
