"""Rotina de atualização (rodar pelo menos 1x por dia).

1. Lê config/fontes.yaml.
2. Abre a página de cada fonte na ANP e confere se os links configurados continuam lá.
   Também procura arquivos novos (ex.: o arquivo municipal de um ano novo, 'semanal-municipios-2027.xlsx').
3. Baixa cada arquivo e compara o SHA-256 com a última versão. Só troca o arquivo local se mudou.
4. Se algum arquivo de uma fonte mudou, recarrega a fonte inteira no banco (absorve revisões da ANP).
   Uma carga que falhou fica pendente (carregado_em vazio ou anterior ao download) e é refeita na execução seguinte.
5. Estima a distribuição nas semanas que a ANP ainda não publicou (commpra.estimativa.producao).
6. Atualiza o ICMS-ST do etanol (commpra.icms.st): atos novos do CONFAZ, tabela nova da Fecombustíveis e
   média mensal da distribuição. Só regrava a tabela se algo mudou.
7. Registra tudo em carga_log. Se houve algum erro, sai com código 1 (o agendador e o log mostram a falha).

Uso:  .venv/bin/python -m commpra.atualizar          # verifica e atualiza
      .venv/bin/python -m commpra.atualizar --forcar # recarrega mesmo sem mudança
"""
import datetime as dt
import hashlib
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import urljoin

import requests
import yaml

from . import carga
from .estimativa import producao
from .icms import st

UA = {"User-Agent": "commpra-coletor/1.0 (dados abertos ANP; coleta 1-2x/dia)"}
# Arquivos anuais novos que devem ser adotados automaticamente, por fonte
# (aplicado ao nome do arquivo; o grupo 1 é o ano)
PADROES_NOVOS = {
    "revenda": re.compile(r"^semanal-municipios?-(\d{4})\.xlsx$"),
    "distribuicao": re.compile(r"^combustiveis-liquidos-municipios[_-]desde(\d{4})\.xlsx$"),
}


ERROS = []   # erros desta execução


def _log(con, fonte, acao, detalhe):
    if acao == "erro":
        ERROS.append(f"{fonte}: {detalhe}")
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M}] {fonte or '-'} {acao}: {detalhe}")
    con.execute("INSERT INTO carga_log VALUES (now(), ?, ?, ?)", [fonte, acao, detalhe])


def _links(pagina: str):
    r = requests.get(pagina, headers=UA, timeout=60)
    r.raise_for_status()   # ex.: a ANP mudou o endereço da página (404)
    links = {urljoin(pagina, h) for h in re.findall(r'href="([^"]+\.xls[xb]?)"', r.text)}
    if not links:
        raise IOError("nenhum link de planilha na página (layout ou endereço mudou?)")
    return links


def _baixar(url: str, destino: Path, tentativas=4) -> Path:
    """Baixa para um arquivo temporário, conferindo tamanho e integridade (xlsx/xlsb são zip)."""
    for n in range(1, tentativas + 1):
        tmp = Path(tempfile.mkdtemp()) / destino.name
        try:
            with requests.get(url, headers=UA, timeout=300, stream=True) as r:
                r.raise_for_status()
                esperado = int(r.headers.get("Content-Length") or 0)
                with open(tmp, "wb") as f:
                    for bloco in r.iter_content(1 << 20):
                        f.write(bloco)
            if esperado and tmp.stat().st_size != esperado:
                raise IOError(f"download incompleto ({tmp.stat().st_size} de {esperado} bytes)")
            if not zipfile.is_zipfile(tmp):
                raise IOError("arquivo não é uma planilha válida")
            return tmp
        except Exception as e:  # noqa: BLE001
            if n == tentativas:
                raise
            print(f"  tentativa {n} falhou para {url}: {e}")


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def carga_pendente(con, fonte) -> bool:
    """Algum arquivo da fonte foi baixado e ainda não carregado com sucesso (ex.: a carga anterior falhou)."""
    return con.execute("""SELECT count(*) > 0 FROM fonte_arquivo
                          WHERE fonte = ? AND (carregado_em IS NULL OR carregado_em < baixado_em)""",
                       [fonte]).fetchone()[0]


def atualizar(forcar=False) -> int:
    """Devolve o número de erros da execução."""
    ERROS.clear()
    con = carga.conectar()
    cfg_all = yaml.safe_load(carga.FONTES.read_text(encoding="utf-8"))
    for fonte, chave_cfg in carga.CHAVE_FONTE.items():
        cfg = cfg_all[chave_cfg]
        pasta = carga.PASTAS[fonte]
        pasta.mkdir(parents=True, exist_ok=True)
        mudou = forcar
        try:
            links = _links(cfg["pagina"])
        except Exception as e:  # noqa: BLE001
            _log(con, fonte, "erro", f"página indisponível: {e}")
            continue

        nomes = [a["arquivo"] for a in cfg["arquivos"]]
        # Arquivos novos já adotados em execuções anteriores
        nomes += [r[0] for r in con.execute(
            "SELECT regexp_extract(url, '[^/]+$') FROM fonte_arquivo WHERE fonte=? ORDER BY url", [fonte]).fetchall()
            if r[0] not in nomes]
        # Arquivos novos publicados agora (só na pasta da fonte e de ano maior que o mais recente conhecido)
        padrao = PADROES_NOVOS[fonte]
        anos = [int(m.group(1)) for n in nomes if (m := padrao.match(n))]
        ano_max = max(anos, default=0)
        for url in sorted(links):
            nome = url.rsplit("/", 1)[-1]
            m = padrao.match(nome)
            if url.startswith(cfg["base"]) and m and nome not in nomes and int(m.group(1)) > ano_max:
                nomes.append(nome)
                _log(con, fonte, "novo_arquivo", url)

        for nome in nomes:
            url = urljoin(cfg["base"], nome)
            if url not in links:
                _log(con, fonte, "aviso", f"link não encontrado na página (pode ter mudado de nome): {nome}")
            destino = pasta / nome
            historico = next((a.get("historico") for a in cfg["arquivos"] if a["arquivo"] == nome), False)
            if historico and destino.exists() and not forcar:
                continue  # arquivo de anos fechados: não muda; evita baixar ~100 MB por dia
            try:
                tmp = _baixar(url, destino)
            except Exception as e:  # noqa: BLE001
                _log(con, fonte, "erro", f"{nome}: {e}")
                continue
            sha = _sha(tmp)
            antigo = con.execute("SELECT sha256 FROM fonte_arquivo WHERE url=?", [url]).fetchone()
            if not antigo or antigo[0] != sha or not destino.exists():
                tmp.replace(destino)
                con.execute("""INSERT OR REPLACE INTO fonte_arquivo VALUES (?, ?, ?, ?, NULL, now(), NULL)""",
                            [fonte, url, sha, destino.stat().st_size])
                _log(con, fonte, "baixado", f"{nome} ({destino.stat().st_size:,} bytes)")
                mudou = True
            else:
                tmp.unlink()
        configurados = [a["arquivo"] for a in cfg["arquivos"]]
        descobertos = [n for n in nomes if n not in configurados]

        if not mudou and carga_pendente(con, fonte):
            _log(con, fonte, "retomada", "carga anterior não concluída; recarregando")
            mudou = True
        if mudou:
            try:
                carga.carregar_referencias(con)
                carga.carregar_fonte(con, fonte, extras=descobertos)
                con.execute("UPDATE fonte_arquivo SET carregado_em=now() WHERE fonte=?", [fonte])
            except Exception as e:  # noqa: BLE001
                try:
                    con.execute("ROLLBACK")
                except Exception:  # noqa: BLE001  (não havia transação aberta)
                    pass
                _log(con, fonte, "erro", f"falha na carga: {e}")
        else:
            _log(con, fonte, "verificado", "sem mudanças")
    try:
        producao.gravar(con)
    except Exception as e:  # noqa: BLE001
        try:
            con.execute("ROLLBACK")
        except Exception:  # noqa: BLE001  (não havia transação aberta)
            pass
        _log(con, "estimativa", "erro", f"falha na estimativa: {e}")
    try:
        st.atualizar(con, _log)
    except Exception as e:  # noqa: BLE001
        try:
            con.execute("ROLLBACK")
        except Exception:  # noqa: BLE001  (não havia transação aberta)
            pass
        _log(con, "icms_st_etanol", "erro", f"falha no ICMS-ST do etanol: {e}")
    if ERROS:
        print(f"{len(ERROS)} erro(s) nesta execução:", *ERROS, sep="\n  ")
    con.close()
    return len(ERROS)


if __name__ == "__main__":
    sys.exit(1 if atualizar(forcar="--forcar" in sys.argv) else 0)
