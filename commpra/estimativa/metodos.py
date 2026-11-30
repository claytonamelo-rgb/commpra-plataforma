"""Métodos candidatos para estimar o preço de distribuição D nas semanas ainda não publicadas.

Notação, para uma data de corte (semana T, a última com revenda publicada):
  L = última semana com distribuição publicada; t = semana estimada (L < t <= T)
  g = t - L (semanas desde o último dado oficial); k = T - t (semanas de revenda conhecidas depois de t)
  m = R - D, a margem bruta do posto

Famílias:
  plano        D_t = D_L                                   (ignora a revenda)
  plano2       D_t = média de D_L e D_(L-1)
  ultima       D_t = R_t - m_L                             (última margem conhecida)
  mm{w}        D_t = R_t - média de m nas w semanas até L  (inclui mm52, a média móvel de 12 meses)
  mme{h}       D_t = R_t - média exponencial de m em L (meia-vida h semanas)
  repasse      D_t = D_L + f(variações da revenda depois de L, desvio da margem) — regressão por nível,
               produto e k, reajustada a cada 13 semanas só com dados que já existiam na data de corte
  hier         município/UF: D_t = D_L + variação da UF pelo repasse aplicado à série da UF
  hier_med     idem, com a variação da UF = mediana da variação pela última margem nos seus municípios
  hier_media   idem, com a média das duas variações
"""
import numpy as np
import pandas as pd

from .dados import Series, ultima_conhecida

JANELAS = [4, 8, 13, 26, 52]
MEIAS_VIDAS = [4, 13]
K_MAX = 3            # a regressão usa a revenda até 3 semanas depois de t
REAJUSTE = 13        # semanas entre reajustes da regressão
JANELA_TREINO = None  # semanas de histórico usadas em cada ajuste (None = todo o histórico)
RIDGE = 1e-4         # penalização da regressão (por linha de treino)
LIMIAR = 0.04        # R$/l: variações da revenda abaixo disso pesam menos (termo de limiar)
MIN_MUNICIPIOS_UF = 3  # mínimo de municípios com estimativa para usar a mediana da UF
MIN_TREINO = {"municipio": 2000, "uf": 500, "agregado": 150}   # linhas mínimas para ajustar


def _nivel_grupo(nivel):
    return np.where(nivel == "municipio", "municipio", np.where(nivel == "uf", "uf", "agregado"))


def montar_linhas(s: Series, t_ini: int, L_de=None):
    """Uma linha por (T, t, local). Devolve dicionário de vetores.
    L_de[T] = última semana de distribuição conhecida na data de corte T (padrão: calendário da ANP)."""
    W, N = s.R.shape
    L_de = ultima_conhecida(s.semanas) if L_de is None else L_de
    m = s.R - s.D
    mdf = pd.DataFrame(m)
    m_ff = mdf.ffill(limit=4).to_numpy()
    D_ff = pd.DataFrame(s.D).ffill(limit=4).to_numpy()
    mm = {w: mdf.rolling(w, min_periods=max(2, w // 2)).mean().to_numpy() for w in JANELAS}
    mme = {h: mdf.ewm(halflife=h, ignore_na=True, min_periods=2).mean().to_numpy() for h in MEIAS_VIDAS}

    trip = [(T, t, L_de[T]) for T in range(t_ini, W) if L_de[T] >= 0
            for t in range(L_de[T] + 1, T + 1)]
    trip = np.array(trip)
    T, t, L = (np.repeat(trip[:, i], N) for i in range(3))
    j = np.tile(np.arange(N), len(trip))

    out = {"T": T, "t": t, "L": L, "j": j, "g": t - L, "k": T - t,
           "D": s.D[t, j], "R_t": s.R[t, j], "D_L": D_ff[L, j], "m_L": m_ff[L, j]}
    out["plano"] = out["D_L"]
    D_Lm1 = D_ff[np.maximum(L - 1, 0), j]
    out["plano2"] = np.where(np.isfinite(D_Lm1), (out["D_L"] + D_Lm1) / 2, out["D_L"])
    out["ultima"] = out["R_t"] - out["m_L"]
    for w in JANELAS:
        out[f"mm{w}"] = out["R_t"] - mm[w][L, j]
    for h in MEIAS_VIDAS:
        out[f"mme{h}"] = out["R_t"] - mme[h][L, j]
    R_L = s.R[L, j]
    for q in range(K_MAX + 1):
        x = s.R[np.minimum(t + q, T), j] - R_L
        out[f"x{q}"] = x
        out[f"h{q}"] = np.sign(x) * np.maximum(np.abs(x) - LIMIAR, 0)
    out["xm"] = out["m_L"] - mm[52][L, j]
    out["grupo"] = _nivel_grupo(s.locais.nivel.to_numpy())[j]
    return out


def _ajustar(X, y, minimo):
    ok = np.isfinite(X).all(1) & np.isfinite(y)
    X, y = X[ok], y[ok]
    if len(y) < minimo:
        return None
    lo, hi = np.percentile(np.c_[X, y], [0.5, 99.5], axis=0)
    X, y = np.clip(X, lo[:-1], hi[:-1]), np.clip(y, lo[-1], hi[-1])
    # Sem intercepto: uma tendência aprendida no passado não prevê a próxima virada de preço.
    # Ridge leve para estabilizar os coeficientes das variações (muito correlacionadas entre si).
    A = X.T @ X + RIDGE * len(y) * np.eye(X.shape[1])
    coef = np.linalg.solve(A, X.T @ y)
    return np.r_[0.0, coef]


def ajustar_repasse(lin, treino, alvo, pred):
    """Ajusta a regressão de repasse nas linhas `treino` e grava a estimativa das linhas `alvo` em `pred`."""
    kb = np.minimum(lin["k"], K_MAX)
    y = lin["D"] - lin["D_L"]
    for grp in ("municipio", "uf", "agregado"):
        gm = lin["grupo"] == grp
        for q in range(K_MAX + 1):
            cols = [f"x{i}" for i in range(q + 1)] + [f"h{i}" for i in range(q + 1)] + ["xm"]
            sel = gm & (kb == q)
            X = np.c_[tuple(lin[c] for c in cols)]
            coef = _ajustar(X[sel & treino], y[sel & treino], MIN_TREINO[grp])
            if coef is None:
                continue
            p = sel & alvo
            pred[p] = lin["D_L"][p] + coef[0] + X[p] @ coef[1:]
    return pred


def repasse(lin, L_de):
    """Regressão de repasse, ajustada fora da amostra (expanding window, reajuste a cada 13 semanas)."""
    pred = np.full(len(lin["T"]), np.nan)
    Ts = np.unique(lin["T"])
    for b0 in range(0, len(Ts), REAJUSTE):
        bloco = Ts[b0:b0 + REAJUSTE]
        T0 = bloco[0]
        treino = (lin["T"] <= T0) & (lin["t"] <= L_de[T0])
        if JANELA_TREINO:
            treino &= lin["T"] > T0 - JANELA_TREINO
        ajustar_repasse(lin, treino, np.isin(lin["T"], bloco), pred)
    return pred


def hierarquico(lin, s: Series):
    """Município e UF seguem a variação estimada da UF, medida de duas formas:
      direto   variação do `repasse` aplicado à série da própria UF
      mediana  mediana, entre os municípios da UF, da variação pela última margem (`ultima` - D_L)
    hier = direto; hier_med = mediana; hier_media = média das duas. Devolve (hier, hier_med, hier_media)."""
    locais = s.locais
    nivel = locais.nivel.to_numpy()
    col_uf = {u: i for i, u in enumerate(locais.local_id) if nivel[i] == "uf"}
    uf_de = np.array([col_uf.get(u, -1) if nv in ("municipio", "uf") else -1
                      for u, nv in zip(locais.uf, nivel)])
    linha = np.arange(len(lin["T"]))
    base = linha - lin["j"]                     # primeira linha do mesmo (T, t)
    ju = uf_de[lin["j"]]
    ok = ju >= 0
    iu = base[ok] + ju[ok]
    v_dir = np.full(len(linha), np.nan)
    v_dir[ok] = lin["repasse"][iu] - lin["D_L"][iu]

    mun = (nivel[lin["j"]] == "municipio") & ok
    var_u = lin["ultima"] - lin["D_L"]
    g = pd.DataFrame({"base": base[mun], "ju": ju[mun], "v": var_u[mun]}).dropna()
    med = g.groupby(["base", "ju"]).v.agg(["median", "count"])
    med = med[med["count"] >= MIN_MUNICIPIOS_UF]["median"]
    chave = pd.MultiIndex.from_arrays([base[ok], ju[ok]])
    v_med = np.full(len(linha), np.nan)
    v_med[ok] = med.reindex(chave).to_numpy()
    v_med = np.where(np.isfinite(v_med), v_med, v_dir)     # UF com poucos municípios: usa o direto

    D_L = lin["D_L"]
    return D_L + v_dir, D_L + v_med, D_L + (v_dir + v_med) / 2


METODOS = (["plano", "plano2", "ultima"] + [f"mm{w}" for w in JANELAS] + [f"mme{h}" for h in MEIAS_VIDAS]
           + ["repasse", "hier", "hier_med", "hier_media"])

# Regra adotada (escolhida pelo erro municipal de 2022-2024; ver docs/metodologia/estimativa-distribuicao.md):
# municípios e UFs usam o método abaixo; regiões e Brasil usam `repasse`.
REGRA = {
    "gasolina_comum": "hier_med",
    "gasolina_aditivada": "hier_med",
    "etanol": "hier_media",
    "diesel_s10": "hier_media",
    "diesel_s500": "hier_media",
}


def metodo_adotado(produto: str, nivel: str) -> str:
    return REGRA[produto] if nivel in ("municipio", "uf") else "repasse"


def estimar_backtest(s: Series, t_ini: int) -> pd.DataFrame:
    lin = montar_linhas(s, t_ini)
    L_de = ultima_conhecida(s.semanas)
    lin["repasse"] = repasse(lin, L_de)
    lin["hier"], lin["hier_med"], lin["hier_media"] = hierarquico(lin, s)
    df = pd.DataFrame({c: lin[c] for c in ["T", "t", "L", "j", "g", "k", "D", "R_t"] + METODOS})
    df = df[np.isfinite(df.D)].copy()
    df["local_id"] = s.locais.local_id.to_numpy()[df.j]
    df["nivel"] = s.locais.nivel.to_numpy()[df.j]
    df["uf"] = s.locais.uf.to_numpy()[df.j]
    df["regiao"] = s.locais.regiao.to_numpy()[df.j]
    df["corte"] = s.semanas[df["T"].to_numpy()]
    df["semana"] = s.semanas[df["t"].to_numpy()]
    df["produto"] = s.produto
    for c in METODOS + ["D", "R_t"]:
        df[c] = df[c].astype("float32")
    return df.drop(columns=["j"])
