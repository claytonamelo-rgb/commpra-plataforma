"""Carga das séries semanais da ANP no DuckDB.

Cada fonte (revenda, distribuição) é recarregada por inteiro a partir dos arquivos baixados.
Isso absorve revisões retroativas da ANP sem lógica de janela.

Regra de lacunas (definida pelo negócio): quando a ANP não publica o preço de uma semana,
repete-se o último preço publicado para aquele local e produto (origem='repetido').
A repetição só preenche buracos internos da série, entre a primeira e a última semana publicadas.
Se um local deixa de ser pesquisado, a série não é prolongada até hoje.
Lacunas maiores que MAX_SEMANAS_REPETIDAS (ex.: município fora da pesquisa por anos) ficam sem preço.
"""
import datetime as dt
import sys
from pathlib import Path

import duckdb
import pandas as pd
import yaml

from .leitores import ler_planilha
from .referencias import MUNICIPIO_ALIAS, PRODUTO_ALIAS, PRODUTOS, RAIZ, carregar_locais, chave

DB = RAIZ / "data" / "commpra.duckdb"
FONTES = RAIZ / "config" / "fontes.yaml"
PASTAS = {
    "revenda": RAIZ / "data" / "raw" / "anp_precos",
    "distribuicao": RAIZ / "data" / "raw" / "anp_distribuicao_semanal",
}
CHAVE_FONTE = {"revenda": "anp_precos_revenda_semanal", "distribuicao": "anp_precos_distribuicao_semanal"}
MAX_SEMANAS_REPETIDAS = 26  # ~6 meses; cobre a alternância de grupos de 2017 (22 semanas)
TABELA = {"revenda": "preco_revenda_semanal", "distribuicao": "preco_distribuicao_semanal"}

AVISOS = [
    ("revenda", "2015-08-16", "2015-08-22", "Não houve pesquisa de preços nesta semana (fim de contrato da pesquisa). Preços repetidos da semana anterior."),
    ("revenda", "2017-07-30", "2017-12-30", "A ANP pesquisou parte dos municípios em semanas alternadas (Grupos A e B). Nas semanas sem pesquisa, o preço exibido repete o último publicado."),
    ("revenda", "2018-05-27", "2018-06-02", "Greve dos caminhoneiros: cerca de 85% menos postos pesquisados nesta semana."),
    ("revenda", "2020-08-18", "2020-10-17", "Não houve pesquisa de preços neste período. Preços repetidos da última semana publicada."),
]


def conectar(caminho=DB):
    con = duckdb.connect(str(caminho))
    con.execute((RAIZ / "commpra" / "schema.sql").read_text(encoding="utf-8"))
    return con


def carregar_referencias(con):
    locais, *_ = carregar_locais()
    con.execute("DELETE FROM local; DELETE FROM produto; DELETE FROM produto_alias; DELETE FROM aviso_periodo;")
    con.executemany("INSERT INTO local VALUES (?,?,?,?,?,?)",
                    [(l["local_id"], l["nivel"], l["nome"], l["uf"], l["regiao"], l["cod_ibge"]) for l in locais])
    con.executemany("INSERT INTO produto VALUES (?,?,?)", PRODUTOS)
    con.executemany("INSERT INTO produto_alias VALUES (?,?,?)", PRODUTO_ALIAS)
    con.executemany("INSERT INTO aviso_periodo VALUES (?,?,?,?)", AVISOS)


def _resolver_local(df: pd.DataFrame, idx_reg, idx_uf, idx_mun):
    """Adiciona local_id conforme o nível de cada planilha. Retorna (df, nomes não encontrados)."""
    faltando = set()
    if "municipio" in df:
        def f(r):
            k = (chave(r.uf_nome), chave(r.municipio))
            k = (k[0], MUNICIPIO_ALIAS.get(k, k[1]))
            lid = idx_mun.get(k)
            if lid is None:
                faltando.add((r.uf_nome, r.municipio))
            return lid
        pares = df[["uf_nome", "municipio"]].drop_duplicates()
        pares["local_id"] = [f(r) for r in pares.itertuples()]
        df = df.merge(pares, on=["uf_nome", "municipio"], how="left")
    elif "uf_nome" in df:
        df["local_id"] = df["uf_nome"].map(lambda n: idx_uf.get(chave(n)))
        faltando |= set(df.loc[df.local_id.isna(), "uf_nome"])
    elif "regiao" in df:
        df["local_id"] = df["regiao"].map(lambda n: idx_reg.get(chave(n)))
        faltando |= set(df.loc[df.local_id.isna(), "regiao"])
    else:
        df["local_id"] = "BR"
    return df, faltando


def repetir_lacunas(df: pd.DataFrame, colunas_valor) -> pd.DataFrame:
    """Completa semanas faltantes (buracos internos) repetindo o último preço publicado."""
    df = df.sort_values("semana_inicio")
    df["origem"] = "ANP"
    df["semana_ref"] = pd.NaT
    df.loc[df.preco_medio.isna(), "origem"] = None  # linha publicada sem preço ('-') também conta como lacuna
    df["semana_inicio"] = pd.to_datetime(df["semana_inicio"])
    todas = pd.date_range(df.semana_inicio.min(), df.semana_inicio.max(), freq="7D")
    saida = []
    for (lid, pid), g in df.groupby(["local_id", "produto_id"], sort=False):
        com_preco = g[g.origem == "ANP"]
        if com_preco.empty:
            continue
        g = g.drop_duplicates("semana_inicio", keep="last").set_index("semana_inicio")
        semanas = todas[(todas >= com_preco.semana_inicio.min()) & (todas <= com_preco.semana_inicio.max())]
        g = g.reindex(semanas)
        lacuna = g["origem"].isna()
        g["semana_ref"] = g.index.where(~lacuna)
        g[colunas_valor + ["semana_ref", "arquivo", "unidade"]] = g[colunas_valor + ["semana_ref", "arquivo", "unidade"]].where(~lacuna).ffill()
        g.loc[lacuna, "origem"] = "repetido"
        g.loc[~lacuna, "semana_ref"] = pd.NaT
        # Lacunas mais longas que o limite ficam sem preço (não se repete um preço antigo demais)
        tam = lacuna.groupby((~lacuna).cumsum()).transform("sum")
        g = g[~(lacuna & (tam > MAX_SEMANAS_REPETIDAS))]
        g["local_id"], g["produto_id"] = lid, pid
        saida.append(g.rename_axis("semana_inicio").reset_index())
    out = pd.concat(saida, ignore_index=True)
    out["semana_fim"] = (out["semana_inicio"] + pd.Timedelta(days=6)).dt.date
    out["semana_inicio"] = out["semana_inicio"].dt.date
    out["semana_ref"] = pd.to_datetime(out["semana_ref"]).dt.date
    return out


def arquivos_da_fonte(fonte: str, extras=()):
    """Arquivos na ordem do fontes.yaml (do mais antigo ao mais recente) + arquivos novos descobertos."""
    cfg = yaml.safe_load(FONTES.read_text(encoding="utf-8"))[CHAVE_FONTE[fonte]]
    nomes = [a["arquivo"] for a in cfg["arquivos"]] + [n for n in extras]
    return [PASTAS[fonte] / n for n in nomes]


def carregar_fonte(con, fonte: str, extras=(), log=print):
    _, idx_reg, idx_uf, idx_mun = carregar_locais()
    alias = {n: p for f, n, p in PRODUTO_ALIAS if f == fonte}
    partes = []
    for arq in arquivos_da_fonte(fonte, extras):
        if not arq.exists():
            raise FileNotFoundError(arq)
        df = ler_planilha(arq, fonte)
        df["produto_id"] = df["produto_anp"].map(alias)
        desconhecidos = set(df.loc[df.produto_id.isna(), "produto_anp"])
        if desconhecidos:
            log(f"  [{arq.name}] produtos ignorados (sem alias): {sorted(desconhecidos)}")
        df = df[df.produto_id.notna()]
        df, faltando = _resolver_local(df, idx_reg, idx_uf, idx_mun)
        if faltando:
            log(f"  [{arq.name}] locais não encontrados no IBGE: {sorted(faltando)}")
        df = df[df.local_id.notna()]
        log(f"  {arq.name}: {len(df):,} linhas")
        partes.append(df)
    df = pd.concat(partes, ignore_index=True)
    # Sobreposição entre arquivos: fica a linha do arquivo mais recente (ordem do fontes.yaml)
    df = df.drop_duplicates(["semana_inicio", "local_id", "produto_id"], keep="last")

    if fonte == "revenda":
        valores = ["postos", "preco_medio", "desvio_padrao", "preco_min", "preco_max", "coef_var"]
    else:
        valores = ["preco_medio", "desvio_padrao"]
    df = repetir_lacunas(df, valores)
    cols = ["semana_inicio", "semana_fim", "local_id", "produto_id"] + valores + ["origem", "semana_ref", "arquivo"]
    df = df[cols]
    if "postos" in df:
        df["postos"] = df["postos"].round().astype("Int64")

    tabela = TABELA[fonte]
    con.execute("BEGIN")
    con.execute(f"DELETE FROM {tabela}")
    con.register("novo", df)
    con.execute(f"INSERT INTO {tabela} SELECT {', '.join(cols)} FROM novo")
    con.unregister("novo")
    con.execute("INSERT INTO carga_log VALUES (now(), ?, 'carregado', ?)",
                [fonte, f"{len(df)} linhas; repetidas={int((df.origem == 'repetido').sum())}"])
    con.execute("COMMIT")
    log(f"{fonte}: {len(df):,} linhas gravadas ({int((df.origem == 'repetido').sum()):,} repetidas)")


def main(argv=None):
    argv = argv or sys.argv[1:]
    fontes = argv or ["revenda", "distribuicao"]
    con = conectar()
    carregar_referencias(con)
    for f in fontes:
        carregar_fonte(con, f)
    con.close()


if __name__ == "__main__":
    main()
