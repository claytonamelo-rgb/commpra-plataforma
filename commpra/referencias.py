"""Tabelas de referência: locais (IBGE) e produtos padronizados."""
import json
import re
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
IBGE_MUNICIPIOS = RAIZ / "data" / "ref" / "ibge_municipios.json"


def chave(texto) -> str:
    """Normaliza nomes para comparação: sem acento, maiúsculo, só letras e números."""
    t = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", t.upper())


PRODUTOS = [
    # produto_id, nome, unidade
    ("gasolina_comum", "Gasolina comum", "R$/l"),
    ("gasolina_aditivada", "Gasolina aditivada", "R$/l"),
    ("etanol", "Etanol hidratado", "R$/l"),
    ("diesel_s500", "Óleo diesel S500", "R$/l"),
    ("diesel_s10", "Óleo diesel S10", "R$/l"),
    ("glp", "GLP (botijão 13 kg)", "R$/13kg"),
    ("gnv", "GNV", "R$/m3"),
]

# Regra do negócio: "ÓLEO DIESEL" sem S10 = S500; gasolina é comum salvo quando dito "ADITIVADA".
PRODUTO_ALIAS = [
    ("revenda", "GASOLINA COMUM", "gasolina_comum"),
    ("revenda", "GASOLINA ADITIVADA", "gasolina_aditivada"),
    ("revenda", "ETANOL HIDRATADO", "etanol"),
    ("revenda", "OLEO DIESEL", "diesel_s500"),
    ("revenda", "ÓLEO DIESEL", "diesel_s500"),
    ("revenda", "OLEO DIESEL S10", "diesel_s10"),
    ("revenda", "ÓLEO DIESEL S10", "diesel_s10"),
    ("revenda", "GLP", "glp"),
    ("revenda", "GNV", "gnv"),
    ("distribuicao", "GASOLINA C COMUM", "gasolina_comum"),
    ("distribuicao", "GASOLINA C COMUM ADITIVADA", "gasolina_aditivada"),
    ("distribuicao", "ETANOL HIDRATADO COMUM", "etanol"),
    ("distribuicao", "ÓLEO DIESEL B S500 - COMUM", "diesel_s500"),
    ("distribuicao", "ÓLEO DIESEL B S10 - COMUM", "diesel_s10"),
]

# Grafias da ANP que não batem com o IBGE: (chave UF, chave nome ANP) -> chave nome IBGE
MUNICIPIO_ALIAS: dict = {
    ("RIODEJANEIRO", "PARATI"): "PARATY",
    ("MATOGROSSO", "SANTOANTONIODOLEVERGER"): "SANTOANTONIODELEVERGER",
}


def _uf_de(m):
    micro = m.get("microrregiao")
    if micro:
        return micro["mesorregiao"]["UF"]
    return m["regiao-imediata"]["regiao-intermediaria"]["UF"]


def carregar_locais():
    """Retorna lista de dicts (local_id, nivel, nome, uf, regiao, cod_ibge) e índices de busca."""
    dados = json.loads(IBGE_MUNICIPIOS.read_text(encoding="utf-8"))
    locais = [dict(local_id="BR", nivel="brasil", nome="Brasil", uf=None, regiao=None, cod_ibge=None)]
    regioes, ufs = {}, {}
    idx_mun = {}
    for m in dados:
        uf = _uf_de(m)
        reg = uf["regiao"]
        regioes[reg["sigla"]] = reg
        ufs[uf["sigla"]] = uf
        locais.append(dict(local_id=str(m["id"]), nivel="municipio", nome=m["nome"],
                           uf=uf["sigla"], regiao=reg["sigla"], cod_ibge=m["id"]))
        idx_mun[(chave(uf["nome"]), chave(m["nome"]))] = str(m["id"])
    for s, r in regioes.items():
        locais.append(dict(local_id="REG_" + s, nivel="regiao", nome=r["nome"], uf=None, regiao=s, cod_ibge=r["id"]))
    for s, u in ufs.items():
        locais.append(dict(local_id=s, nivel="uf", nome=u["nome"], uf=s, regiao=u["regiao"]["sigla"], cod_ibge=u["id"]))
    idx_reg = {chave(r["nome"]): "REG_" + s for s, r in regioes.items()}
    idx_uf = {chave(u["nome"]): s for s, u in ufs.items()}
    return locais, idx_reg, idx_uf, idx_mun
