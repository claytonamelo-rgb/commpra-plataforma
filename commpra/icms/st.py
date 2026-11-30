"""Monta e grava a tabela icms_st_etanol (ver docs/processos/icms-st-etanol.md).

    .venv/bin/python -m commpra.icms.st            # baixa o que for novo (CONFAZ e Fecombustíveis) e regrava
    .venv/bin/python -m commpra.icms.st --sem-baixar

Por UF e período:  icms_st_por_litro = alíquota efetiva × (PMPF − preço médio de distribuição da UF no mês)
- PMPF do AEHC: Atos COTEPE/PMPF (commpra.icms.pmpf).
- Alíquota efetiva: tabelas mensais da Fecombustíveis (commpra.icms.aliquotas) = ICMS por litro / PMPF; já
  considera reduções de base (MT: base de 50% do PMPF).
- Preço de distribuição: média das semanas oficiais da ANP da UF no mês (a ANP não publica o diário).
Um período novo começa a cada mudança de PMPF, de alíquota ou de mês. A tabela é refeita inteira a cada carga.
"""
import datetime as dt
import sys

import pandas as pd

from .. import carga
from . import aliquotas, pmpf

INICIO = dt.date(2020, 8, 1)
METODO = "aliquota*(pmpf-preco_dist)"
FOLGA_DIAS = 45          # edições da Fecombustíveis mais afastadas que isso: data da mudança fica incerta


def _br(d):
    return f"{d:%m/%Y}"


def serie_aliquotas(ed: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por UF e mudança de alíquota efetiva, a partir das edições (uf, referencia, aliquota_efetiva).
    Valor que aparece numa única edição e volta ao anterior na seguinte é tratado como erro da tabela e ignorado."""
    out = []
    for uf, g in ed.sort_values("referencia").groupby("uf"):
        refs, vals = list(g.referencia), list(g.aliquota_efetiva.round(4))
        notas = {}
        for k in range(1, len(vals) - 1):
            if vals[k] != vals[k - 1] and vals[k + 1] == vals[k - 1]:
                notas[refs[k - 1]] = (f"ignorada alíquota de {vals[k]:.2%} só na edição {_br(refs[k])} "
                                      "da Fecombustíveis")
                vals[k] = vals[k - 1]
        ant = None
        for k, (r, v) in enumerate(zip(refs, vals)):
            if v == ant:
                if refs[k - 1] in notas:
                    out[-1]["obs"].append(notas[refs[k - 1]])
                continue
            obs = []
            if ant is not None and (r - refs[k - 1]).days > FOLGA_DIAS:
                obs.append(f"alíquota mudou entre {_br(refs[k - 1])} e {_br(r)}; data exata não confirmada")
            # volta ao valor anterior depois de várias edições: manter, mas marcar para conferência
            seguintes = [x for x in vals[k + 1:] if x != v]
            if len(out) and out[-1]["uf"] == uf and seguintes and seguintes[0] == out[-1]["aliquota"]:
                obs.append(f"alíquota de {v:.2%} voltou depois a {seguintes[0]:.2%}; conferir na legislação")
            out.append({"uf": uf, "inicio": r, "aliquota": v, "edicao": g.arquivo.iloc[k], "obs": obs})
            ant = v
    return pd.DataFrame(out)


def montar(pm: pd.DataFrame, al: pd.DataFrame, dist: pd.DataFrame, hoje: dt.date) -> pd.DataFrame:
    """pm: serie do PMPF (uf, vigencia_inicio, pmpf, ato, url); al: serie_aliquotas;
    dist: (uf, mes, preco) com o preço médio de distribuição da UF no mês."""
    meses = pd.date_range(INICIO, hoje, freq="MS").date
    linhas = []
    for uf in sorted(set(pm.uf) & set(al.uf)):
        p = pm[pm.uf == uf].sort_values("vigencia_inicio")
        a = al[al.uf == uf].sort_values("inicio")
        d = dist[dist.uf == uf].set_index("mes").preco.sort_index()
        cortes = sorted({x for x in list(p.vigencia_inicio) + list(a.inicio) + list(meses) if INICIO <= x <= hoje})
        for i, ini in enumerate(cortes):
            pp = p[p.vigencia_inicio <= ini]
            if pp.empty:
                continue
            pp = pp.iloc[-1]
            aa, obs = a[a.inicio <= ini], []
            if aa.empty:
                aa = a.iloc[[0]]
                obs.append(f"alíquota anterior à primeira tabela da Fecombustíveis obtida ({_br(aa.inicio.iloc[0])}); "
                           "usada a dessa tabela")
            aa = aa.iloc[-1]
            obs += aa.obs
            mes = ini.replace(day=1)
            dd = d[d.index <= mes]
            if dd.empty:
                continue
            if dd.index[-1] != mes:
                obs.append(f"sem preço de distribuição em {_br(mes)}; usado o de {_br(dd.index[-1])}")
            preco = float(dd.iloc[-1])
            st = aa.aliquota * (pp.pmpf - preco)
            if st < 0:
                obs.append(f"preço de distribuição (R$ {preco:.4f}) acima do PMPF; ICMS-ST considerado zero")
                st = 0.0
            obs.insert(0, f"preço de distribuição: média da UF em {_br(mes)} = R$ {preco:.4f}; "
                          f"alíquota efetiva da tabela Fecombustíveis ({aa.edicao})")
            if uf == "MT":
                obs.append("MT: base de cálculo de 50% do PMPF (art. 35 do Anexo V do RICMS/MT)")
            linhas.append({"uf": uf, "vigencia_inicio": ini,
                           "vigencia_fim": cortes[i + 1] - dt.timedelta(days=1) if i + 1 < len(cortes) else None,
                           "pmpf": float(pp.pmpf), "aliquota": float(aa.aliquota), "icms_st_por_litro": round(st, 4),
                           "metodo": METODO, "fonte_ato": f"Ato COTEPE/PMPF nº {pp.ato}", "fonte_url": pp.url,
                           "observacao": "; ".join(obs)})
    return pd.DataFrame(linhas)


def dist_mensal(con) -> pd.DataFrame:
    return con.execute("""
        SELECT l.uf, CAST(date_trunc('month', d.semana_inicio) AS DATE) AS mes, avg(d.preco_medio) AS preco
        FROM preco_distribuicao_semanal d JOIN local l USING (local_id)
        WHERE l.nivel = 'uf' AND d.produto_id = 'etanol' AND d.origem = 'ANP'
        GROUP BY ALL""").df().assign(mes=lambda x: pd.to_datetime(x.mes).dt.date)


def gravar(con, df: pd.DataFrame):
    con.execute("BEGIN")
    con.execute("DELETE FROM icms_st_etanol")
    con.register("novo", df.assign(coletado_em=pd.Timestamp.now()))
    con.execute("""INSERT INTO icms_st_etanol SELECT uf, vigencia_inicio, vigencia_fim, pmpf, aliquota,
                   icms_st_por_litro, metodo, fonte_ato, fonte_url, observacao, coletado_em FROM novo""")
    con.unregister("novo")
    con.execute("COMMIT")


def main():
    baixar = "--sem-baixar" not in sys.argv
    if baixar:
        aliquotas.baixar()
    pm = pmpf.serie(pmpf.coletar())   # só baixa atos ainda não guardados
    al = serie_aliquotas(aliquotas.tabela())
    con = carga.conectar()
    df = montar(pm, al, dist_mensal(con), dt.date.today())
    gravar(con, df)
    con.execute("INSERT INTO carga_log VALUES (now(), 'icms_st_etanol', 'carregado', ?)",
                [f"{len(df)} períodos, {df.uf.nunique()} UFs, até {df.vigencia_inicio.max()}"])
    print(f"{len(df)} períodos gravados para {df.uf.nunique()} UFs")
    print(df.groupby("uf").icms_st_por_litro.describe()[["min", "50%", "max"]].round(3).T.to_string())


if __name__ == "__main__":
    main()
