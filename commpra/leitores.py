"""Leitura das planilhas semanais da ANP (revenda e distribuição) para DataFrames padronizados."""
import datetime as dt
import shutil
import tempfile
import zipfile
from pathlib import Path

import pandas as pd
from python_calamine import CalamineWorkbook

COMUNS = {
    "DATA INICIAL": "semana_inicio",
    "DATA FINAL": "semana_fim",
    "REGIÃO": "regiao",
    "ESTADO": "uf_nome",
    "MUNICÍPIO": "municipio",
    "PRODUTO": "produto_anp",
    "NÚMERO DE POSTOS PESQUISADOS": "postos",
    "UNIDADE DE MEDIDA": "unidade",
}
# Cada fonte tem seu mapa. As planilhas de revenda também trazem colunas de distribuição,
# que são ignoradas (o preço de distribuição vem das planilhas próprias).
COLUNAS = {
    "revenda": {**COMUNS,
    "PREÇO MÉDIO REVENDA": "preco_medio",
    "DESVIO PADRÃO REVENDA": "desvio_padrao",
    "PREÇO MÍNIMO REVENDA": "preco_min",
    "PREÇO MÁXIMO REVENDA": "preco_max",
    "COEF DE VARIAÇÃO REVENDA": "coef_var",
    },
    "distribuicao": {**COMUNS,
    "PREÇO MÉDIO DISTRIBUIÇÃO": "preco_medio",   # a ANP usa as duas grafias
    "PREÇO MÉDIO DE DISTRIBUIÇÃO": "preco_medio",
    "DESVIO PADRÃO": "desvio_padrao",
    },
}
NUMERICAS = ["postos", "preco_medio", "desvio_padrao", "preco_min", "preco_max", "coef_var"]


def _abrir(caminho: Path) -> CalamineWorkbook:
    """Abre xlsx/xlsb. Alguns arquivos da ANP têm extensão errada (ex.: .xls que é xlsb)."""
    if caminho.suffix.lower() == ".xls" and zipfile.is_zipfile(caminho):
        with zipfile.ZipFile(caminho) as z:
            ext = ".xlsb" if any(n.endswith(".bin") for n in z.namelist()) else ".xlsx"
        tmp = Path(tempfile.mkdtemp()) / ("arquivo" + ext)
        shutil.copy(caminho, tmp)
        caminho = tmp
    return CalamineWorkbook.from_path(str(caminho))


def ler_planilha(caminho: Path, fonte: str) -> pd.DataFrame:
    """Lê a primeira aba, acha o cabeçalho ('DATA INICIAL') e devolve só as linhas de dados."""
    wb = _abrir(Path(caminho))
    linhas = wb.get_sheet_by_name(wb.sheet_names[0]).to_python()
    h = next(i for i, r in enumerate(linhas) if str(r[0]).strip().upper().startswith("DATA INICIAL"))
    cab = [str(c).strip().upper() for c in linhas[h]]
    mapa = COLUNAS[fonte]
    usar = {i: mapa[c] for i, c in enumerate(cab) if c in mapa}
    if len(set(usar.values())) != len(usar):
        raise ValueError(f"{caminho}: colunas duplicadas no mapeamento: {cab}")
    registros = [{n: r[i] for i, n in usar.items()} for r in linhas[h + 1:] if isinstance(r[0], dt.date)]
    df = pd.DataFrame(registros)
    for c in NUMERICAS:
        if c in df:
            df[c] = pd.to_numeric(df[c].replace({"-": None, "": None}), errors="coerce")
    df["semana_inicio"] = pd.to_datetime(df["semana_inicio"]).dt.date
    df["semana_fim"] = pd.to_datetime(df["semana_fim"]).dt.date
    df["produto_anp"] = df["produto_anp"].astype(str).str.strip()
    df["arquivo"] = Path(caminho).name
    return df
