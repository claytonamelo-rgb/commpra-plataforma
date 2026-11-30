"""PMPF do etanol hidratado (AEHC) por UF, a partir dos Atos COTEPE/PMPF do CONFAZ.

    .venv/bin/python -m commpra.icms.pmpf            # baixa os atos novos e mostra o resumo
    .venv/bin/python -m commpra.icms.pmpf --tudo     # baixa de novo todos os atos desde 2020

Cada ato vale "a partir do dia D" para todas as UFs listadas. As retificações substituem os valores do ato
original. O HTML de cada ato fica guardado em data/raw/confaz/ (fonte para auditoria).
"""
import datetime as dt
import html
import re
import sys
import time

import pandas as pd
import requests

from ..referencias import RAIZ

UA = {"User-Agent": "commpra-coletor/1.0 (dados abertos; consulta PMPF)"}
INDICE = "https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf"
PASTA = RAIZ / "data" / "raw" / "confaz"
ANO_INICIAL = 2020
MESES = {m: i + 1 for i, m in enumerate(
    ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro",
     "novembro", "dezembro"])}
UFS = ["AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI",
       "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]


def _get(url):
    for n in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            r.raise_for_status()
            return r.text
        except Exception:  # noqa: BLE001
            if n == 3:
                raise
            time.sleep(2 * (n + 1))


def _links(url, padrao):
    t = _get(url)
    return sorted(set(re.findall(padrao, t)))


def listar_atos():
    """URLs de todos os atos de PMPF desde ANO_INICIAL (inclui retificações)."""
    anos = [u for u in _links(INDICE, r'href="(https://www\.confaz\.fazenda\.gov\.br/legislacao/atos-pmpf/(\d{4})[^"]*)"')
            if int(u[1]) >= ANO_INICIAL]
    atos = set()
    for url, _ in anos:
        for a in _links(url, r'href="(https://www\.confaz\.fazenda\.gov\.br/legislacao/atos-pmpf/[^"]*?'
                             r'(?:pmpf|PMPF)[-_ ]?\d+[^"]*)"'):
            if not re.search(r"/(?:@@|\+\+)|view$|\.(?:pdf|doc)", a):
                atos.add(a)
    return sorted(atos)


def _texto(h):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))).strip()


def _num(s):
    s = s.replace("*", "").replace(" ", "").strip()
    if not re.fullmatch(r"\d+,\d+", s):
        return None
    return float(s.replace(",", "."))


def _tabela(tb):
    """{UF: valor do AEHC} de uma tabela; None = '***' (não alterado) ou sem valor."""
    linhas = [[_texto(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
              for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S | re.I)]
    col, out = None, {}
    for ln in linhas:
        if col is None:
            col = next((j for j, c in enumerate(ln) if re.fullmatch(r"AEHC|ETANOL HIDRATADO.*|ÁLCOOL ETÍLICO HIDRATADO.*",
                                                                     c, re.I)), None)
            continue
        if len(ln) > 1 and ln[1] in UFS and col < len(ln):
            out[ln[1]] = _num(ln[col])
    return out if col is not None else None


def _data(d, m, a):
    a = int(a)
    return dt.date(a + 2000 if a < 100 else a, int(m), int(d))


def ler_ato(url, h) -> dict:
    """Número, vigência e PMPF do AEHC por UF de um ato. Tabelas posteriores na mesma página
    (retificações "leia-se") substituem as anteriores; '***' (não alterado) fica de fora."""
    corpo = h[h.find('id="content"'):]
    txt = _texto(corpo)
    m = re.search(r"ATO COTEPE/PMPF\s*N[º°o]?\s*(\d+)\s*,?\s*DE\s+\d{1,2}[º°]?\s*(?:DE\s+)?[A-ZÇa-zç]+\s+DE\s+(\d{4})", txt, re.I)
    numero = f"{int(m.group(1))}/{m.group(2)}" if m else None
    v = re.search(r"a partir d[eo] (?:dia )?(\d{1,2})[º°]?\s*(?:de\s+)?([a-zç]+)\s+de\s+(\d{4})", txt, re.I)
    p = re.search(r"Publicad[oa] no DOU de (\d{1,2})\.(\d{1,2})\.(\d{2,4})", txt)
    publicado = _data(*p.groups()) if p else None
    if v and v.group(2).lower() in MESES:
        vigencia, origem = dt.date(int(v.group(3)), MESES[v.group(2).lower()], int(v.group(1))), "ato"
    else:
        vigencia, origem = publicado, "publicacao"   # atos de alteração: valem a partir da publicação
    valores = {}
    for tb in re.findall(r"<table.*?</table>", corpo, re.S | re.I):
        t = _tabela(tb)
        if t:
            valores.update({uf: x for uf, x in t.items() if x is not None})
    return {"url": url, "numero": numero, "vigencia": vigencia, "vigencia_de": origem, "publicado": publicado,
            "altera": bool(re.search(r"\bAltera o Ato COTEPE", txt)), "aehc": valores}


def serie(df: pd.DataFrame) -> pd.DataFrame:
    """Uma linha por UF e vigência, com o PMPF em vigor a partir dela (vigencia_fim = véspera da próxima)."""
    d = df.dropna(subset=["vigencia_inicio", "pmpf"]).sort_values(["uf", "vigencia_inicio", "publicado"])
    d = d.drop_duplicates(["uf", "vigencia_inicio"], keep="last")
    d = d[d.pmpf != d.groupby("uf").pmpf.shift()]              # só mudanças de valor
    d["vigencia_fim"] = d.groupby("uf").vigencia_inicio.shift(-1) - pd.Timedelta(days=1)
    d["vigencia_fim"] = d.vigencia_fim.dt.date if hasattr(d.vigencia_fim, "dt") else d.vigencia_fim
    return d.reset_index(drop=True)


def coletar(tudo=False, log=print) -> pd.DataFrame:
    PASTA.mkdir(parents=True, exist_ok=True)
    regs = []
    for url in listar_atos():
        arq = PASTA / (re.sub(r"[^A-Za-z0-9_-]+", "_", url.split("/atos-pmpf/")[1]) + ".html")
        if tudo or not arq.exists():
            arq.write_text(_get(url), encoding="utf-8")
            time.sleep(0.5)
        a = ler_ato(url, arq.read_text(encoding="utf-8"))
        if not a["aehc"]:
            log(f"  sem valores de AEHC (ex.: retificação só do título): {url}")
            continue
        for uf, p in a["aehc"].items():
            regs.append({"uf": uf, "vigencia_inicio": a["vigencia"], "pmpf": p, "ato": a["numero"],
                         "vigencia_de": a["vigencia_de"], "publicado": a["publicado"], "url": url})
    df = pd.DataFrame(regs)
    return df


def main():
    df = coletar(tudo="--tudo" in sys.argv)
    print(f"{df.url.nunique()} atos, {len(df)} valores; sem vigência: {df.vigencia_inicio.isna().sum()}")
    sr = serie(df)
    print(f"{len(sr)} vigências; por UF: {sr.groupby('uf').size().min()} a {sr.groupby('uf').size().max()}")
    print(sr.groupby("uf").tail(1).set_index("uf")[["vigencia_inicio", "pmpf"]].to_string())


if __name__ == "__main__":
    main()
