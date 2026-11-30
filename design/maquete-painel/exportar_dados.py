"""Exporta os dados reais do banco para a maquete (um JSON por combustível + locais.json).

    .venv/bin/python design/maquete-painel/exportar_dados.py [pasta_saida]

Formato de dados/<produto>.json:
  {"fim": "2026-11-28", "n": 260, "est": <índice da 1ª semana estimada>,
   "loc": {local_id: {"r": [revenda×1000], "d": [distribuição×1000], "k": [postos], "p": prob ±5% (0-100)}}}
Índice i corresponde à semana que termina em fim − (n−1−i)·7 dias. null = sem dado.
"""
import json
import sys
from pathlib import Path

import duckdb

RAIZ = Path(__file__).resolve().parents[2]
SAIDA = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "dados"
N = 260
PRODUTOS = ["gasolina_comum", "gasolina_aditivada", "etanol", "diesel_s10", "diesel_s500"]

con = duckdb.connect(str(RAIZ / "data" / "commpra.duckdb"), read_only=True)
SAIDA.mkdir(parents=True, exist_ok=True)
fim = con.execute("SELECT max(semana_fim) FROM preco_revenda_semanal").fetchone()[0]

locais = con.execute("""
    SELECT l.local_id, l.nivel, l.nome, l.uf, l.regiao FROM local l
    WHERE l.local_id IN (SELECT DISTINCT local_id FROM v_margem_posto_semanal_com_estimativa)
    ORDER BY l.nivel, l.nome""").fetchall()
(SAIDA / "locais.json").write_text(json.dumps(
    [dict(zip(["id", "nivel", "nome", "uf", "regiao"], l)) for l in locais], ensure_ascii=False))

for p in PRODUTOS:
    df = con.execute("""
        SELECT v.local_id, (date_diff('day', v.semana_fim, ?::DATE) // 7) AS atras,
               v.preco_revenda AS r, v.preco_distribuicao_ajustado AS d, v.distribuicao_estimada AS e,
               rv.postos AS k, v.prob_dentro_5pct AS prob
        FROM v_margem_posto_semanal_com_estimativa v
        LEFT JOIN preco_revenda_semanal rv USING (semana_inicio, local_id, produto_id)
        WHERE v.produto_id = ? AND v.semana_fim > ?::DATE - INTERVAL (? * 7) DAY
    """, [fim, p, fim, N]).df()
    df["i"] = N - 1 - df.atras.astype(int)
    est = int(df.loc[df.e.fillna(False).astype(bool), "i"].min())
    loc = {}
    for lid, g in df.groupby("local_id"):
        r = [None] * N; d = [None] * N; k = [None] * N
        for i, rr, dd, kk in zip(g.i, g.r, g.d, g.k):
            if rr == rr: r[i] = round(rr * 1000)
            if dd == dd: d[i] = round(dd * 1000)
            if kk == kk: k[i] = int(kk)
        pr = g.prob.dropna()
        loc[lid] = {"r": r, "d": d, "k": k, "p": round(float(pr.iloc[-1]) * 100, 1) if len(pr) else None}
    arq = SAIDA / f"{p}.json"
    arq.write_text(json.dumps({"fim": str(fim), "n": N, "est": est, "loc": loc}, separators=(",", ":")))
    print(f"{p}: {len(loc)} locais, 1ª semana estimada i={est}, {arq.stat().st_size / 1e6:.1f} MB")
