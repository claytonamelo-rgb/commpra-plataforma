"""Alíquota efetiva de ICMS do etanol hidratado por UF, das tabelas mensais "Tributação dos Combustíveis por
Estado" da Fecombustíveis (https://www.fecombustiveis.org.br/tributacao).

    .venv/bin/python -m commpra.icms.aliquotas

Os PDFs ficam em data/raw/fecombustiveis/. Cada edição vale a partir da sua data de referência.
A alíquota lida é a "efetiva": já inclui adicionais de fundo de pobreza e reduções de base (ex.: MT tem base
de 50% do PMPF; a tabela traz 17%, e o ICMS por litro corresponde a 8,5%). Por isso também se guarda o ICMS
por litro da tabela, de onde sai a alíquota efetiva = ICMS / PMPF.
"""
import datetime as dt
import json
import re
import sys
import time
import zlib
from urllib.parse import quote

import pandas as pd
import requests

from ..referencias import RAIZ

UA = {"User-Agent": "Mozilla/5.0 (Macintosh) commpra-coletor/1.0"}
BASE = "https://www.galaxcms.com.br/imgs_redactor/3188/files/"
PASTA = RAIZ / "data" / "raw" / "fecombustiveis"
MESES = ["JANEIRO", "FEVEREIRO", "MARO", "ABRIL", "MAIO", "JUNHO", "JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO",
         "NOVEMBRO", "DEZEMBRO"]
UFS = ["AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE", "PI",
       "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"]
INICIO = (2020, 8)


def _candidatos(ano, m):
    M = MESES[m - 1]
    return [(1, f"Carga tributria estadual - 01 {M} {ano}.pdf"), (1, f"Carga tributria estadual - {M} {ano}.pdf"),
            (1, f"Carga tributria estadual - 01 {M} {ano}v2.pdf"), (1, f"Carga tributria estadual - {M} {ano} 1.pdf"),
            (1, f"Carga tributria estadual - {M} {ano}(1).pdf"),
            (1, f"Carga tributria estadual - {M} {ano} - 1 quinzena.pdf"),
            (16, f"Carga tributria estadual - 16 {M} {ano}.pdf")]


def baixar(log=print, tudo=False) -> int:
    """Baixa as edições ainda não guardadas até o mês corrente. Por padrão, só a partir do mês da edição mais
    recente já guardada (as lacunas antigas não voltam a ser procuradas); tudo=True procura desde INICIO.
    Devolve quantas edições novas foram baixadas."""
    PASTA.mkdir(parents=True, exist_ok=True)
    hoje = dt.date.today()
    s = requests.Session()
    guardadas = sorted(PASTA.glob("*.pdf"))
    inicio = INICIO if tudo or not guardadas else tuple(int(x) for x in guardadas[-1].name[:7].split("-"))
    novas = 0
    for ano in range(inicio[0], hoje.year + 1):
        for m in range(1, 13):
            if (ano, m) < inicio or (ano, m) > (hoje.year, hoje.month):
                continue
            for dia, nome in _candidatos(ano, m):
                arq = PASTA / f"{ano}-{m:02d}-{dia:02d}__{nome}"
                if arq.exists():
                    continue
                r = s.get(BASE + quote(nome), headers=UA, timeout=60)
                time.sleep(0.2)
                if r.status_code == 200 and r.content[:4] == b"%PDF":
                    arq.write_bytes(r.content)
                    novas += 1
                    log(f"  baixado {arq.name}")
                elif r.status_code not in (200, 403, 404):
                    r.raise_for_status()
    return novas


def _linhas(pdf: bytes):
    """Texto das páginas, linha a linha (os PDFs têm texto literal em fluxos comprimidos)."""
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            d = zlib.decompress(m.group(1))
        except Exception:  # noqa: BLE001
            continue
        itens = []
        for bt in re.findall(rb"BT(.*?)ET", d, re.S):
            tm = re.search(rb"([-\d.]+) ([-\d.]+) Tm", bt)
            if not tm:
                continue
            partes = re.findall(rb"\((.*?)(?<!\\)\)", bt)
            s = b"".join(partes).decode("latin-1").replace("\\(", "(").replace("\\)", ")")
            if s.strip():
                itens.append((round(float(tm.group(2))), float(tm.group(1)), s.strip()))
        if not itens:
            continue
        por_y = {}
        for y, x, s in itens:
            por_y.setdefault(y, []).append((x, s))
        yield [[s for _, s in sorted(v)] for _, v in sorted(por_y.items(), reverse=True)]


def _num(s):
    s = s.strip().replace("%", "").replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def ler(pdf: bytes) -> dict:
    """{UF: {"aliquota": %, "pmpf": R$/l, "icms": R$/l}} da tabela do etanol hidratado."""
    for pagina in _linhas(pdf):
        cab = " ".join(" ".join(ln) for ln in pagina[:4]).lower()
        if "hidratado" not in cab or "anidro" in cab.split("hidratado")[0][-40:]:
            continue
        out = {}
        for k, ln in enumerate(pagina):
            uf = ln[0].replace("*", "").strip() if ln else ""
            if uf not in UFS:
                continue
            i = next((j for j, c in enumerate(ln) if c.strip().endswith("%")), None)
            if i is None:
                continue
            aliq = _num(ln[i])
            nums = [x for x in map(_num, ln[i + 1:]) if x]
            seg = pagina[k + 1] if k + 1 < len(pagina) else []
            if len(seg) == 1 and _num(seg[0]):      # algumas edições põem o PMPF numa linha à parte
                nums.append(_num(seg[0]))
            if not aliq or len(nums) < 2:
                continue
            pmpf = max(nums)
            # ICMS R$/l: o valor cuja razão com o PMPF bate com a alíquota (ou metade dela, base reduzida)
            icms = min((x for x in nums if x != pmpf),
                       key=lambda x: min(abs(x / pmpf - aliq / 100), abs(x / pmpf - aliq / 200)))
            out[uf] = {"aliquota": aliq, "pmpf": pmpf, "icms": icms, "nota": "*" in ln[0]}
        if len(out) >= 20:
            return out
    return {}


def efetiva(aliquota, pmpf, icms):
    """ICMS / PMPF, ajustado à alíquota da tabela (ou à metade dela, base reduzida) quando a diferença é só
    arredondamento do ICMS por litro (até 0,05 ponto percentual)."""
    r = icms / pmpf
    for alvo in (aliquota / 100, aliquota / 200):
        if abs(r - alvo) <= 0.0005:
            return round(alvo, 4)
    return round(r, 4)


def tabela(log=print) -> pd.DataFrame:
    regs = []
    for arq in sorted(PASTA.glob("*.pdf")):
        ano, m, dia = (int(x) for x in arq.name[:10].split("-"))
        dados = ler(arq.read_bytes())
        if not dados:
            log(f"  sem tabela de etanol hidratado: {arq.name}")
            continue
        for uf, v in dados.items():
            regs.append({"uf": uf, "referencia": dt.date(ano, m, dia), "arquivo": arq.name.split("__", 1)[1], **v})
    df = pd.DataFrame(regs).drop_duplicates(["uf", "referencia"], keep="last")
    df["aliquota_efetiva"] = [efetiva(a, p, i) for a, p, i in zip(df.aliquota, df.pmpf, df.icms)]
    return df.sort_values(["uf", "referencia"]).reset_index(drop=True)


def main():
    baixar(tudo="--tudo" in sys.argv)
    df = tabela()
    print(f"{df.referencia.nunique()} edições, {df.uf.nunique()} UFs")
    piv = df.pivot_table(index="referencia", columns="uf", values="aliquota_efetiva")
    pd.set_option("display.width", 250)
    print((piv * 100).round(2).to_string())
    (PASTA / "etanol_hidratado.json").write_text(json.dumps(
        df.assign(referencia=df.referencia.astype(str)).to_dict("records"), ensure_ascii=False, indent=0))


if __name__ == "__main__":
    main()
