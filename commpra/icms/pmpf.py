"""PMPF do etanol hidratado (AEHC) por UF, a partir dos Atos COTEPE/PMPF do CONFAZ.

    .venv/bin/python -m commpra.icms.pmpf            # baixa os atos novos e mostra o resumo
    .venv/bin/python -m commpra.icms.pmpf --tudo     # revalida agora todos os atos desde 2020

Cada ato vale "a partir do dia D" para todas as UFs listadas. As retificações substituem os valores do ato
original. O HTML de cada ato fica guardado em data/raw/confaz/ (fonte para auditoria).
"""
import datetime as dt
import html
import hashlib
import json
import os
import re
import sys
import tempfile
import time
from html.parser import HTMLParser

import pandas as pd
import requests

from ..referencias import RAIZ

UA = {"User-Agent": "commpra-coletor/1.0 (dados abertos; consulta PMPF)"}
INDICE = "https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf"
PASTA = RAIZ / "data" / "raw" / "confaz"
ANO_INICIAL = 2020
REVALIDAR_SEGUNDOS = 24 * 60 * 60        # atos recentes: revalidados uma vez por dia
RECENTES_DIAS = 60                        # "recente" = publicado ou vigente há até 60 dias
REVALIDAR_ANTIGOS_DIAS = 30               # atos antigos: revalidados a cada 30 dias...
MAX_ANTIGOS_POR_EXECUCAO = 10             # ...no máximo 10 por execução (o ciclo se espalha pelo mês)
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


class _UrlLocal(HTMLParser):
    """Recupera a URL original dos HTMLs guardados antes do manifesto de fontes."""
    def __init__(self):
        super().__init__()
        self.url = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "canonical":
            self.url = a.get("href")
        elif not self.url and tag == "meta" and a.get("property") == "og:url":
            self.url = a.get("content")


def _escrever_atomico(arq, conteudo):
    with tempfile.NamedTemporaryFile(dir=arq.parent, delete=False) as f:
        tmp = f.name
    try:
        with open(tmp, "wb") as f:
            f.write(conteudo)
        os.replace(tmp, arq)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _fontes_locais():
    manifesto = PASTA / "fontes.json"
    fontes = json.loads(manifesto.read_text(encoding="utf-8")) if manifesto.exists() else {}
    for arq in sorted(PASTA.glob("*.html")):
        if arq.name not in fontes:
            parser = _UrlLocal()
            parser.feed(arq.read_text(encoding="utf-8"))
            if not parser.url:
                raise ValueError(f"URL original ausente no cache: {arq.name}")
            fontes[arq.name] = parser.url
    return fontes


def _a_revalidar(fontes, tudo, agora=None):
    """Nomes dos atos a baixar nesta execução: os que faltam no cache; os recentes guardados há 24h ou mais;
    e até MAX_ANTIGOS_POR_EXECUCAO antigos guardados há REVALIDAR_ANTIGOS_DIAS ou mais (os mais velhos primeiro).
    Retificações costumam sair em página própria, que entra como ato novo; a revalidação pega as raras
    correções feitas no mesmo endereço sem refazer ~200 downloads por dia."""
    agora = agora or time.time()
    hoje = dt.date.fromtimestamp(agora)
    faltam, recentes, antigos = [], [], []
    for nome, url in fontes.items():
        arq = PASTA / nome
        if tudo or not arq.exists():
            faltam.append(nome)
            continue
        idade = agora - arq.stat().st_mtime
        a = ler_ato(url, arq.read_text(encoding="utf-8"))
        datas = [d for d in (a["publicado"], a["vigencia"]) if d]
        if datas and (hoje - max(datas)).days <= RECENTES_DIAS:
            if idade >= REVALIDAR_SEGUNDOS:
                recentes.append(nome)
        elif idade >= REVALIDAR_ANTIGOS_DIAS * 86400:
            antigos.append((arq.stat().st_mtime, nome))
    return set(faltam) | set(recentes) | {n for _, n in sorted(antigos)[:MAX_ANTIGOS_POR_EXECUCAO]}


def _revalidar(arq, url, log):
    """Baixa o ato e troca o cache só se a resposta for um ato válido que não perdeu UFs."""
    novo = _get(url)
    a = ler_ato(url, novo)
    if not a["numero"] and not a["aehc"]:
        raise ValueError("resposta não reconhecida como ato")
    antigo = arq.read_bytes() if arq.exists() else None
    conteudo = novo.encode("utf-8")
    if antigo is not None and antigo != conteudo:
        anterior = ler_ato(url, antigo.decode("utf-8"))
        if set(anterior["aehc"]) - set(a["aehc"]):
            raise ValueError("ato perdeu valores de UFs")
        historico = PASTA / "historico" / arq.stem
        historico.mkdir(parents=True, exist_ok=True)
        copia = historico / (hashlib.sha256(antigo).hexdigest() + ".html")
        if not copia.exists():
            _escrever_atomico(copia, antigo)
        log(f"  ato revisado: {url}")
    if antigo != conteudo:
        _escrever_atomico(arq, conteudo)
    else:
        os.utime(arq, None)  # revalidado, ainda que os bytes não tenham mudado


def coletar(tudo=False, log=print, baixar=True, avisos=None) -> pd.DataFrame:
    """Lê o cache sem rede quando baixar=False. Online, baixa os atos novos e revalida parte dos guardados
    (ver _a_revalidar; tudo=True revalida todos). Guarda as versões anteriores.
    Falha num ato não interrompe a coleta: um ato já guardado segue com a cópia do cache ("aviso"); um ato novo
    que não baixou fica de fora até a próxima execução ("erro"). Os problemas vão para a lista `avisos`
    como (acao, mensagem)."""
    avisos = [] if avisos is None else avisos
    if baixar:
        PASTA.mkdir(parents=True, exist_ok=True)
    fontes = _fontes_locais()
    if baixar:
        urls = listar_atos()
        if not urls:
            raise ValueError("CONFAZ: índice sem atos; cache e tabela anterior preservados")
        # Uma lista parcial não deve apagar os atos anteriormente coletados.
        for url in urls:
            nome = re.sub(r"[^A-Za-z0-9_-]+", "_", url.split("/atos-pmpf/")[1]) + ".html"
            fontes[nome] = url
        _escrever_atomico(PASTA / "fontes.json", json.dumps(fontes, ensure_ascii=False).encode("utf-8"))
    if not fontes:
        raise ValueError("CONFAZ: nenhum ato no cache; execute uma coleta online primeiro")
    baixar_agora = _a_revalidar(fontes, tudo) if baixar else set()
    regs = []
    for nome, url in sorted(fontes.items()):
        arq = PASTA / nome
        if nome in baixar_agora:
            try:
                _revalidar(arq, url, log)
            except Exception as e:  # noqa: BLE001
                if arq.exists():
                    avisos.append(("aviso", f"CONFAZ: {url}: {e}; mantida a cópia guardada"))
                else:
                    avisos.append(("erro", f"CONFAZ: ato novo não baixado: {url}: {e}"))
                    continue
            time.sleep(0.5)
        a = ler_ato(url, arq.read_text(encoding="utf-8"))
        if not a["aehc"]:
            log(f"  sem valores de AEHC (ex.: retificação só do título): {url}")
            continue
        for uf, p in a["aehc"].items():
            regs.append({"uf": uf, "vigencia_inicio": a["vigencia"], "pmpf": p, "ato": a["numero"],
                         "vigencia_de": a["vigencia_de"], "publicado": a["publicado"], "url": url})
    if not regs:
        raise ValueError("CONFAZ: nenhum valor de AEHC legível; tabela anterior preservada")
    return pd.DataFrame(regs)


def main():
    df = coletar(tudo="--tudo" in sys.argv)
    print(f"{df.url.nunique()} atos, {len(df)} valores; sem vigência: {df.vigencia_inicio.isna().sum()}")
    sr = serie(df)
    print(f"{len(sr)} vigências; por UF: {sr.groupby('uf').size().min()} a {sr.groupby('uf').size().max()}")
    print(sr.groupby("uf").tail(1).set_index("uf")[["vigencia_inicio", "pmpf"]].to_string())


if __name__ == "__main__":
    main()
