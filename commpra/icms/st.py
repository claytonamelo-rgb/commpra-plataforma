"""Monta e grava a tabela icms_st_etanol (ver docs/processos/icms-st-etanol.md).

    .venv/bin/python -m commpra.icms.st              # baixa o que for novo e regrava se algo mudou
    .venv/bin/python -m commpra.icms.st --sem-baixar # só recalcula
    .venv/bin/python -m commpra.icms.st --forcar     # regrava mesmo sem mudança

Roda também dentro da rotina diária (commpra.atualizar), depois da carga da ANP.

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
    try:
        con.register("novo_icms", df.assign(coletado_em=pd.Timestamp.now()))
        con.execute("DELETE FROM icms_st_etanol")
        con.execute("""INSERT INTO icms_st_etanol SELECT uf, vigencia_inicio, vigencia_fim, pmpf, aliquota,
                       icms_st_por_litro, metodo, fonte_ato, fonte_url, observacao, coletado_em FROM novo_icms""")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.unregister("novo_icms")


def _iguais(a: pd.DataFrame, b: pd.DataFrame) -> bool:
    cols = ["uf", "vigencia_inicio", "vigencia_fim", "pmpf", "aliquota", "icms_st_por_litro",
            "metodo", "fonte_ato", "fonte_url", "observacao"]
    if len(a) != len(b):
        return False
    norm = lambda d: d[cols].astype(str).sort_values(["uf", "vigencia_inicio"]).reset_index(drop=True)  # noqa: E731
    return norm(a).equals(norm(b))


def conferir(df: pd.DataFrame, hoje: dt.date) -> list:
    """Avisos do passo 5 do processo: UF sem período vigente, PMPF fora de R$ 2–8/l, salto acima de 20%."""
    avisos = []
    vig = df[df.vigencia_fim.isna()]
    faltam = sorted(set(aliquotas.UFS) - set(vig.uf))
    if faltam:
        avisos.append(f"UFs sem ICMS-ST vigente: {', '.join(faltam)}")
    fora = vig[(vig.pmpf < 2) | (vig.pmpf > 8)]
    if len(fora):
        avisos.append("PMPF fora de R$ 2–8/l: " + ", ".join(f"{r.uf} {r.pmpf:.4f}" for r in fora.itertuples()))
    for uf, g in df.sort_values("vigencia_inicio").groupby("uf"):
        if len(g) > 1 and abs(g.pmpf.iloc[-1] / g.pmpf.iloc[-2] - 1) > 0.2:
            avisos.append(f"{uf}: PMPF variou mais de 20% ({g.pmpf.iloc[-2]:.4f} → {g.pmpf.iloc[-1]:.4f})")
    return avisos


def validar_cobertura(df, atual, hoje):
    """Uma coleta parcial nunca substitui a base inteira, nem na primeira carga ou com --forcar."""
    if df.empty:
        raise ValueError("ICMS-ST: coleta vazia; tabela anterior preservada")
    vigentes = df[(df.vigencia_inicio <= hoje) &
                  (df.vigencia_fim.isna() | (df.vigencia_fim >= hoje))]
    faltam = set(aliquotas.UFS) - set(vigentes.uf)
    if faltam:
        raise ValueError("ICMS-ST: coleta incompleta, UFs sem período vigente: " + ", ".join(sorted(faltam)))
    if not atual.empty:
        inicio_antigo = atual.groupby("uf").vigencia_inicio.min()
        inicio_novo = df.groupby("uf").vigencia_inicio.min()
        perdas = [uf for uf, inicio in inicio_antigo.items()
                  if uf not in inicio_novo or inicio_novo[uf] > inicio]
        if perdas:
            raise ValueError("ICMS-ST: perda de cobertura histórica: " + ", ".join(sorted(perdas)))


def atualizar(con, log, baixar=True, forcar=False):
    """Passo da rotina diária (commpra.atualizar): baixa atos e tabelas novos, recalcula e só regrava a tabela
    se algo mudou (novo PMPF, nova alíquota ou nova semana de distribuição)."""
    if baixar:
        try:
            n = aliquotas.baixar(log=lambda *_: None)
            if n:
                log(con, "icms_st_etanol", "baixado", f"{n} tabela(s) nova(s) da Fecombustíveis")
        except Exception as e:  # noqa: BLE001
            # segue com as tabelas já guardadas: a alíquota muda pouco, e a média da distribuição precisa ser
            # recalculada mesmo assim
            log(con, "icms_st_etanol", "erro", f"tabelas da Fecombustíveis (usadas as já guardadas): {e}")
    avisos = []
    try:
        bruto = pmpf.coletar(log=lambda *_: None, baixar=baixar, avisos=avisos)
    except Exception as e:  # noqa: BLE001
        log(con, "icms_st_etanol", "erro", f"atos do CONFAZ: {e}")
        return False
    finally:
        for acao, msg in avisos:
            log(con, "icms_st_etanol", acao, msg)
    df = montar(pmpf.serie(bruto), serie_aliquotas(aliquotas.tabela(log=lambda *_: None)), dist_mensal(con),
                dt.date.today())
    atual = con.execute("SELECT * FROM icms_st_etanol").df()
    for c in ("vigencia_inicio", "vigencia_fim"):
        atual[c] = pd.to_datetime(atual[c]).dt.date.astype(object).where(atual[c].notna(), None)
    validar_cobertura(df, atual, dt.date.today())
    for a in conferir(df, dt.date.today()):
        log(con, "icms_st_etanol", "aviso", a)
    if not forcar and _iguais(df, atual):
        log(con, "icms_st_etanol", "verificado", "sem mudanças")
        return True
    gravar(con, df)
    log(con, "icms_st_etanol", "carregado", f"{len(df)} períodos, {df.uf.nunique()} UFs, até {df.vigencia_inicio.max()}")
    return True


def main():
    from ..atualizar import ERROS, _log
    ERROS.clear()
    con = carga.conectar()
    try:
        ok = atualizar(con, _log, baixar="--sem-baixar" not in sys.argv, forcar="--forcar" in sys.argv)
        if not ok or ERROS:
            return 1
        print(con.execute("SELECT uf, round(icms_st_por_litro, 3) FROM icms_st_etanol WHERE vigencia_fim IS NULL "
                          "ORDER BY 1").df().set_index("uf").T.to_string())
        return 0
    except Exception as e:
        _log(con, "icms_st_etanol", "erro", f"falha no ICMS-ST do etanol: {e}")
        return 1
    finally:
        con.close()


if __name__ == "__main__":
    sys.exit(main())
