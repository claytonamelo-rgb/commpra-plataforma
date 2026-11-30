"""Séries semanais de revenda e distribuição em matrizes (semanas x locais) e calendário de publicação."""
import datetime as dt
from dataclasses import dataclass

import duckdb
import numpy as np
import pandas as pd

from ..referencias import RAIZ

DB = RAIZ / "data" / "commpra.duckdb"
PRODUTOS_DIST = ["gasolina_comum", "gasolina_aditivada", "etanol", "diesel_s10", "diesel_s500"]
INICIO = dt.date(2020, 1, 4)        # primeira semana usada da revenda (sábado)
FFILL_REVENDA = 4                   # semanas sem revenda publicada que repetem o último preço


@dataclass
class Series:
    produto: str
    semanas: pd.DatetimeIndex        # semana_fim (sábados)
    locais: pd.DataFrame             # local_id, nivel, uf, regiao (na ordem das colunas)
    R: np.ndarray                    # revenda, semanas x locais (NaN = sem dado)
    D: np.ndarray                    # distribuição publicada pela ANP


def carregar(produto: str, con=None) -> Series:
    con = con or duckdb.connect(str(DB), read_only=True)
    q = """
        SELECT semana_fim, local_id, preco_medio
        FROM {t} WHERE produto_id = ? AND origem = 'ANP' AND semana_fim >= ?
    """
    r = con.execute(q.format(t="preco_revenda_semanal"), [produto, INICIO]).df()
    d = con.execute(q.format(t="preco_distribuicao_semanal"), [produto, INICIO]).df()
    locs = con.execute("SELECT local_id, nivel, uf, regiao FROM local").df()

    ids = sorted(set(d.local_id) & set(r.local_id))
    fim = max(r.semana_fim.max(), d.semana_fim.max())
    semanas = pd.date_range(pd.Timestamp(INICIO), pd.Timestamp(fim), freq="7D")

    def matriz(df):
        m = df.pivot_table(index="semana_fim", columns="local_id", values="preco_medio", aggfunc="first")
        return m.reindex(index=semanas, columns=ids)

    R = matriz(r).ffill(limit=FFILL_REVENDA).to_numpy(float)
    D = matriz(d).to_numpy(float)
    locais = locs.set_index("local_id").loc[ids].reset_index()
    return Series(produto, semanas, locais, R, D)


def ultimo_dia_util(ano: int, mes: int) -> dt.date:
    d = (dt.date(ano + (mes == 12), mes % 12 + 1, 1) - dt.timedelta(days=1))
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


def publicacao(ano: int, mes: int) -> dt.date:
    """Data em que a ANP publica a distribuição do mês (prazo oficial: último dia útil do mês seguinte)."""
    return ultimo_dia_util(ano + (mes == 12), mes % 12 + 1)


def ultima_conhecida(semanas: pd.DatetimeIndex) -> np.ndarray:
    """Para cada semana T (revenda publicada na sexta, véspera do sábado T), o índice da última semana
    de distribuição já publicada. A semana pertence ao mês do seu sábado (semana_fim)."""
    fins = semanas.date
    out = np.full(len(semanas), -1)
    for i, s in enumerate(fins):
        corte = s - dt.timedelta(days=1)
        # último mês M com publicacao(M) <= corte
        a, m = corte.year, corte.month
        while publicacao(a, m) > corte:
            a, m = (a - 1, 12) if m == 1 else (a, m - 1)
        ult = np.where([(x.year, x.month) <= (a, m) for x in fins])[0]
        out[i] = ult.max() if len(ult) else -1
    return out
