"""Estimativa do preço de distribuição nas semanas que a ANP ainda não publicou (rotina de produção).

    .venv/bin/python -m commpra.estimativa.producao
    .venv/bin/python -m commpra.estimativa.producao --recalibrar   # força refazer backtest e acerto

A cada execução (chamada por commpra.atualizar depois da carga):
1. Grava em preco_distribuicao_publicacao todo valor oficial novo ou revisado pela ANP.
2. Se a ANP publicou distribuição nova desde a última vez, refaz o backtest e a probabilidade de acerto
   de ±5% por local (estimativa_acerto). Leva menos de 1 minuto, uma vez por mês.
3. Estima as semanas entre o último preço oficial e a última semana de revenda. Se algum valor mudou em
   relação à versão vigente do produto, grava uma VERSÃO nova. Nada é apagado.
"""
import datetime as dt
import json

import numpy as np
import pandas as pd

from ..referencias import RAIZ
from . import acerto, backtest
from .dados import PRODUTOS_DIST, carregar, ultima_conhecida
from .metodos import ajustar_repasse, hierarquico, metodo_adotado, montar_linhas

VERSAO_MODELO = "2026-11-29"
MARCA = RAIZ / "data" / "estimativa" / "base.json"     # última semana oficial usada no backtest, por produto
INICIO_TREINO = "2021-04-03"


def registrar_publicacoes(con, log=print):
    """Guarda cada valor oficial novo ou revisado. Na primeira vez, marca tudo como carga inicial."""
    vazio = con.execute("SELECT count(*) = 0 FROM preco_distribuicao_publicacao").fetchone()[0]
    n = con.execute("""
        INSERT INTO preco_distribuicao_publicacao
        SELECT d.semana_inicio, d.local_id, d.produto_id, d.preco_medio, now(), ?
        FROM preco_distribuicao_semanal d
        LEFT JOIN (SELECT semana_inicio, local_id, produto_id, arg_max(preco_medio, visto_em) AS ultimo
                   FROM preco_distribuicao_publicacao GROUP BY ALL) p USING (semana_inicio, local_id, produto_id)
        WHERE d.origem = 'ANP' AND d.preco_medio IS NOT NULL
          AND (p.ultimo IS NULL OR abs(p.ultimo - d.preco_medio) > 1e-9)
    """, [vazio]).fetchone()[0]
    if n:
        detalhe = f"{n} valores oficiais {'(carga inicial)' if vazio else 'novos ou revisados'}"
        con.execute("INSERT INTO carga_log VALUES (now(), 'estimativa', 'publicacoes', ?)", [detalhe])
        log(f"estimativa: {detalhe}")


def _ultimas_oficiais(con):
    return {p: str(d) for p, d in con.execute("""
        SELECT produto_id, max(semana_fim) FROM preco_distribuicao_semanal WHERE origem = 'ANP' GROUP BY 1""").fetchall()}


def recalibrar_se_preciso(con, log=print, forcar=False):
    atual = _ultimas_oficiais(con)
    antes = json.loads(MARCA.read_text()) if MARCA.exists() else {}
    faltando = [p for p in PRODUTOS_DIST if not (backtest.SAIDA / f"backtest_{p}.parquet").exists()]
    vazio = con.execute("SELECT count(*) = 0 FROM estimativa_acerto").fetchone()[0]
    if not (forcar or faltando or vazio or any(atual.get(p) != antes.get(p) for p in PRODUTOS_DIST)):
        return
    log("estimativa: distribuição nova publicada; refazendo backtest e probabilidade de acerto")
    for p in PRODUTOS_DIST:
        backtest.rodar(p, con)
    a = acerto.calcular()
    con.execute("BEGIN")
    con.execute("DELETE FROM estimativa_acerto")
    con.register("a", a)
    con.execute("INSERT INTO estimativa_acerto SELECT * FROM a")
    con.unregister("a")
    con.execute("COMMIT")
    MARCA.write_text(json.dumps(atual, indent=1))


def estimar(con, produto: str) -> pd.DataFrame:
    s = carregar(produto, con)
    Tn = int(np.where(np.isfinite(s.R).any(1))[0].max())
    L_real = int(np.where(np.isfinite(s.D).any(1))[0].max())
    if L_real >= Tn:
        return pd.DataFrame()          # nada a estimar: a distribuição está em dia

    # Histórico com o atraso do calendário (nunca além do que de fato foi publicado); no corte atual, o real
    L_de = np.minimum(ultima_conhecida(s.semanas), L_real)
    L_de[Tn] = L_real
    lin = montar_linhas(s, int((s.semanas >= INICIO_TREINO).argmax()), L_de)
    lin["repasse"] = np.full(len(lin["T"]), np.nan)
    alvo = lin["T"] == Tn
    ajustar_repasse(lin, (lin["T"] < Tn) & (lin["t"] <= L_real), alvo, lin["repasse"])
    lin["hier"], lin["hier_med"], lin["hier_media"] = hierarquico(lin, s)

    nivel = s.locais.nivel.to_numpy()[lin["j"]]
    metodo = np.array([metodo_adotado(produto, n) for n in nivel])
    est = np.full(len(metodo), np.nan)
    for m in np.unique(metodo):
        sel = metodo == m
        est[sel] = lin[m][sel]
    sem_est = ~np.isfinite(est)
    est = np.where(sem_est, lin["D_L"], est)
    metodo = np.where(sem_est, "plano", metodo)

    ok = alvo & np.isfinite(est)
    df = pd.DataFrame({
        "semana_fim": s.semanas[lin["t"][ok]].date,
        "local_id": s.locais.local_id.to_numpy()[lin["j"][ok]],
        "produto_id": produto,
        "preco_estimado": est[ok],
        "metodo": metodo[ok],
        "semanas_sem_dado": lin["g"][ok],
    })
    df["semana_inicio"] = df.semana_fim - dt.timedelta(days=6)
    df.attrs.update(corte=s.semanas[Tn].date(), ultima_oficial=s.semanas[L_real].date())
    return df


def _igual_a_vigente(con, produto, df) -> bool:
    ant = con.execute("""SELECT semana_inicio::VARCHAR AS si, local_id, preco_estimado AS anterior
                         FROM v_estimativa_vigente WHERE produto_id = ?""", [produto]).df()
    if len(ant) != len(df):
        return False
    m = df.assign(si=df.semana_inicio.astype(str)).merge(ant, on=["si", "local_id"], how="left")
    return bool(np.allclose(m.preco_estimado.to_numpy(float), m.anterior.to_numpy(float), atol=1e-6))


COLUNAS = ["versao", "semana_inicio", "semana_fim", "local_id", "produto_id", "preco_estimado", "metodo",
           "semanas_sem_dado"]


def gravar(con, log=print, forcar_calibracao=False):
    registrar_publicacoes(con, log)
    recalibrar_se_preciso(con, log, forcar_calibracao)
    for p in PRODUTOS_DIST:
        df = estimar(con, p)
        if df.empty:
            log(f"estimativa {p}: distribuição em dia, nada a estimar")
            continue
        if _igual_a_vigente(con, p, df):
            log(f"estimativa {p}: sem mudança em relação à versão vigente")
            continue
        agora = dt.datetime.now().replace(microsecond=0)
        versao = f"{p}@{agora.isoformat()}"
        df["versao"] = versao
        con.execute("BEGIN")
        con.execute("INSERT INTO estimativa_versao VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [versao, p, agora, df.attrs["corte"], df.attrs["ultima_oficial"], VERSAO_MODELO, len(df)])
        con.register("novo", df[COLUNAS])
        con.execute("INSERT INTO preco_distribuicao_estimado SELECT * FROM novo")
        con.unregister("novo")
        detalhe = (f"versão {versao}: corte {df.attrs['corte']}, {df.semana_fim.nunique()} semanas após "
                   f"{df.attrs['ultima_oficial']}, {df.local_id.nunique()} locais")
        con.execute("INSERT INTO carga_log VALUES (now(), 'estimativa', 'estimado', ?)", [detalhe])
        con.execute("COMMIT")
        log(f"estimativa {detalhe}")


def main():
    import sys
    from .. import carga
    con = carga.conectar()
    gravar(con, forcar_calibracao="--recalibrar" in sys.argv)
    con.close()


if __name__ == "__main__":
    main()
