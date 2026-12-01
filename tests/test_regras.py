"""Testes das regras críticas, com dados sintéticos (não usam o banco real nem a internet).

    .venv/bin/python -m unittest discover -s tests -v
"""
import datetime as dt
import importlib.util
import unittest
from unittest import mock

import pandas as pd
import requests

from commpra import atualizar, carga
from commpra.estimativa import producao
from commpra.icms import aliquotas, st
from commpra.referencias import RAIZ

D = dt.date


def banco():
    """Banco em memória com o schema do projeto, um município e um produto."""
    con = carga.conectar(":memory:")
    con.execute("INSERT INTO local VALUES ('3550308', 'municipio', 'São Paulo', 'SP', 'SE', 3550308)")
    con.execute("INSERT INTO produto VALUES ('gasolina_comum', 'Gasolina comum', 'R$/l')")
    return con


def semana(i):
    """Semana i (domingo a sábado) a partir de 01/11/2026."""
    ini = D(2026, 11, 1) + dt.timedelta(weeks=i)
    return ini, ini + dt.timedelta(days=6)


def revenda(con, i, preco, origem="ANP"):
    ini, fim = semana(i)
    con.execute("INSERT INTO preco_revenda_semanal VALUES (?, ?, '3550308', 'gasolina_comum', 100, ?, "
                "NULL, NULL, NULL, NULL, ?, NULL, 'teste')", [ini, fim, preco, origem])


def distribuicao(con, i, preco):
    ini, fim = semana(i)
    con.execute("INSERT INTO preco_distribuicao_semanal VALUES (?, ?, '3550308', 'gasolina_comum', ?, NULL, "
                "'ANP', NULL, 'teste')", [ini, fim, preco])


def estimativa(con, i, preco, versao="gasolina_comum@2026-11-29T00:00:00"):
    ini, fim = semana(i)
    if not con.execute("SELECT count(*) FROM estimativa_versao WHERE versao = ?", [versao]).fetchone()[0]:
        con.execute("INSERT INTO estimativa_versao VALUES (?, 'gasolina_comum', now(), ?, ?, ?, 1)",
                    [versao, fim, ini, producao.VERSAO_MODELO])
    con.execute("INSERT INTO preco_distribuicao_estimado VALUES (?, ?, ?, '3550308', 'gasolina_comum', ?, "
                "'hier_med', 1)", [versao, ini, fim, preco])


class CargaPendente(unittest.TestCase):
    """Ponto 1: uma carga que falhou depois do download precisa ser refeita na execução seguinte."""

    def setUp(self):
        self.con = banco()

    def arquivo(self, baixado, carregado):
        self.con.execute("INSERT INTO fonte_arquivo VALUES ('revenda', 'https://x/a.xlsx', 'abc', 1, NULL, ?, ?)",
                         [baixado, carregado])

    def test_baixado_e_nunca_carregado(self):
        self.arquivo(dt.datetime(2026, 11, 30, 8), None)
        self.assertTrue(atualizar.carga_pendente(self.con, "revenda"))

    def test_baixado_depois_da_ultima_carga(self):
        self.arquivo(dt.datetime(2026, 11, 30, 8), dt.datetime(2026, 11, 29, 8))
        self.assertTrue(atualizar.carga_pendente(self.con, "revenda"))

    def test_carregado_depois_do_download(self):
        self.arquivo(dt.datetime(2026, 11, 30, 8), dt.datetime(2026, 11, 30, 9))
        self.assertFalse(atualizar.carga_pendente(self.con, "revenda"))

    def test_erro_conta_para_codigo_de_saida(self):
        atualizar.ERROS.clear()
        atualizar._log(self.con, "revenda", "erro", "falha simulada")
        atualizar._log(self.con, "revenda", "verificado", "sem mudanças")
        self.assertEqual(len(atualizar.ERROS), 1)


class PaginaDaFonte(unittest.TestCase):
    """Página da ANP fora do ar ou em outro endereço vira erro, não "zero arquivos"."""

    def resposta(self, status, texto):
        r = requests.Response()
        r.status_code, r._content, r.url = status, texto.encode(), "https://x/pagina"
        return r

    def test_pagina_404(self):
        with mock.patch.object(atualizar.requests, "get", return_value=self.resposta(404, '{"error_type": "NotFound"}')):
            with self.assertRaises(requests.HTTPError):
                atualizar._links("https://x/pagina")

    def test_pagina_sem_planilhas(self):
        with mock.patch.object(atualizar.requests, "get", return_value=self.resposta(200, "<html></html>")):
            with self.assertRaises(IOError):
                atualizar._links("https://x/pagina")

    def test_pagina_normal(self):
        html = '<a href="semanal/semanal-brasil-desde-2013.xlsx">Brasil</a>'
        with mock.patch.object(atualizar.requests, "get", return_value=self.resposta(200, html)):
            self.assertEqual(atualizar._links("https://x/pagina"), {"https://x/semanal/semanal-brasil-desde-2013.xlsx"})


class Recalibracao(unittest.TestCase):
    """Ponto 2: recalibrar com semana nova, revisão de valores antigos ou modelo novo; nunca à toa."""

    BASE = {"ultimas": {p: "2026-10-31" for p in producao.PRODUTOS_DIST}, "publicacoes": 1000,
            "versao_modelo": "2026-11-29"}

    def mudar(self, **k):
        b = {**self.BASE, "ultimas": dict(self.BASE["ultimas"])}
        b.update(k)
        return b

    def test_sem_mudanca(self):
        self.assertIsNone(producao.motivo_recalibrar(self.BASE, self.BASE))

    def test_semana_oficial_nova(self):
        atual = self.mudar()
        atual["ultimas"]["etanol"] = "2026-11-28"
        self.assertIn("etanol", producao.motivo_recalibrar(atual, self.BASE))

    def test_revisao_de_valores_antigos(self):
        self.assertIn("revisou", producao.motivo_recalibrar(self.mudar(publicacoes=1012), self.BASE))

    def test_modelo_novo(self):
        self.assertIn("modelo", producao.motivo_recalibrar(self.mudar(versao_modelo="2027-01-01"), self.BASE))

    def test_marca_no_formato_antigo(self):
        antigo = {p: "2026-10-31" for p in producao.PRODUTOS_DIST}
        self.assertIsNotNone(producao.motivo_recalibrar(self.BASE, antigo))


class Lacunas(unittest.TestCase):
    """Repetição do último preço: lacunas de até 26 semanas são preenchidas; de 27 ou mais, não."""

    def serie(self, local, lacuna):
        semanas = [D(2025, 1, 5), D(2025, 1, 5) + dt.timedelta(weeks=lacuna + 1)]
        return pd.DataFrame({"semana_inicio": semanas, "local_id": local, "produto_id": "gasolina_comum",
                             "preco_medio": [6.0, 6.5], "arquivo": "teste", "unidade": "R$/l"})

    def test_limite(self):
        self.assertEqual(carga.MAX_SEMANAS_REPETIDAS, 26)
        df = pd.concat([self.serie("A", 26), self.serie("B", 27)], ignore_index=True)
        out = carga.repetir_lacunas(df, ["preco_medio"])
        a, b = out[out.local_id == "A"], out[out.local_id == "B"]
        self.assertEqual((a.origem == "repetido").sum(), 26)
        self.assertTrue((a[a.origem == "repetido"].preco_medio == 6.0).all())
        self.assertEqual((b.origem == "repetido").sum(), 0)
        self.assertEqual(len(b), 2)


class Substituicao(unittest.TestCase):
    """A estimativa vale só enquanto não há dado oficial da semana; depois o oficial a substitui."""

    def test_oficial_substitui_estimativa(self):
        con = banco()
        for i in range(3):
            revenda(con, i, 6.30)
        distribuicao(con, 0, 5.20)
        estimativa(con, 1, 5.25)
        estimativa(con, 2, 5.27)
        distribuicao(con, 1, 5.22)          # a ANP publicou a semana 1
        v = con.execute("""SELECT semana_inicio, preco_distribuicao, distribuicao_estimada
                           FROM v_margem_posto_semanal_com_estimativa ORDER BY 1""").fetchall()
        self.assertEqual([(round(p, 2), e) for _, p, e in v], [(5.20, False), (5.22, False), (5.27, True)])
        # a estimativa da semana 1 continua guardada
        n = con.execute("SELECT count(*) FROM preco_distribuicao_estimado WHERE semana_inicio = ?",
                        [semana(1)[0]]).fetchone()[0]
        self.assertEqual(n, 1)


class Exportador(unittest.TestCase):
    """Ponto 4: exportação da maquete com a distribuição em dia (sem estimativa) e sem dados."""

    @classmethod
    def setUpClass(cls):
        arq = RAIZ / "design" / "maquete-painel" / "exportar_dados.py"
        spec = importlib.util.spec_from_file_location("exportar_dados", arq)
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)

    def test_sem_estimativa(self):
        con = banco()
        for i in range(3):
            revenda(con, i, 6.30)
            distribuicao(con, i, 5.20)
        dados = self.mod.exportar_produto(con, "gasolina_comum", semana(2)[1], n=3)
        self.assertIsNone(dados["est"])
        self.assertEqual(dados["loc"]["3550308"]["d"], [5200, 5200, 5200])

    def test_com_estimativa(self):
        con = banco()
        for i in range(3):
            revenda(con, i, 6.30)
        distribuicao(con, 0, 5.20)
        estimativa(con, 1, 5.25)
        estimativa(con, 2, 5.27)
        dados = self.mod.exportar_produto(con, "gasolina_comum", semana(2)[1], n=3)
        self.assertEqual(dados["est"], 1)

    def test_procedencia_e_icms(self):
        con = banco()
        con.execute("INSERT INTO produto VALUES ('etanol', 'Etanol hidratado', 'R$/l')")
        for i in range(3):
            ini, fim = semana(i)
            orig = "repetido" if i == 1 else "ANP"
            con.execute("INSERT INTO preco_revenda_semanal VALUES (?, ?, '3550308', 'etanol', 100, 4.2, "
                        "NULL, NULL, NULL, NULL, ?, NULL, 'teste')", [ini, fim, orig])
            con.execute("INSERT INTO preco_distribuicao_semanal VALUES (?, ?, '3550308', 'etanol', 3.6, NULL, "
                        "?, NULL, 'teste')", [ini, fim, "repetido" if i == 2 else "ANP"])
        loc = self.mod.exportar_produto(con, "etanol", semana(2)[1], n=3)["loc"]["3550308"]
        self.assertEqual(loc["rr"], [1])
        self.assertEqual(loc["dr"], [2])
        self.assertEqual(loc["ia"], [0, 1, 2])      # tabela de ICMS-ST vazia: nenhuma semana ajustada

    def test_produto_sem_dados(self):
        dados = self.mod.exportar_produto(banco(), "gasolina_comum", semana(2)[1], n=3)
        self.assertIsNone(dados["est"])
        self.assertEqual(dados["loc"], {})


class IcmsStEtanol(unittest.TestCase):
    """ICMS-ST do etanol: alíquota efetiva, limpeza da série e cálculo por UF e mês."""

    def edicoes(self, uf, valores):
        refs = [D(2023, m, 1) for m in range(1, len(valores) + 1)]
        return pd.DataFrame({"uf": uf, "referencia": refs, "aliquota_efetiva": valores, "arquivo": "x.pdf"})

    def test_efetiva(self):
        self.assertEqual(aliquotas.efetiva(17.0, 4.0491, 0.3442), 0.085)    # MT: base de 50%
        self.assertEqual(aliquotas.efetiva(25.0, 5.2492, 1.3128), 0.25)     # arredondamento do ICMS por litro
        self.assertEqual(aliquotas.efetiva(12.0, 4.0, 0.40), 0.1)           # outra base: fica a razão

    def test_valor_isolado_e_ignorado(self):
        s = st.serie_aliquotas(self.edicoes("AL", [0.19, 0.11, 0.19, 0.21]))
        self.assertEqual(list(s.aliquota), [0.19, 0.21])
        self.assertIn("ignorada", s.obs[0][0])

    def test_mudanca_com_lacuna_fica_incerta(self):
        ed = pd.DataFrame({"uf": "CE", "referencia": [D(2023, 12, 1), D(2024, 4, 1)],
                           "aliquota_efetiva": [0.15, 0.20], "arquivo": "x.pdf"})
        s = st.serie_aliquotas(ed)
        self.assertIn("não confirmada", s.obs[1][0])

    def test_montar(self):
        pm = pd.DataFrame({"uf": "SP", "vigencia_inicio": [D(2026, 9, 1), D(2026, 9, 16)], "pmpf": [3.70, 3.80],
                           "ato": ["1/2026", "2/2026"], "url": "u"})
        al = pd.DataFrame({"uf": "SP", "inicio": [D(2026, 9, 1)], "aliquota": [0.12], "edicao": "x.pdf", "obs": [[]]})
        dist = pd.DataFrame({"uf": "SP", "mes": [D(2026, 9, 1)], "preco": [3.20]})
        df = st.montar(pm, al, dist, D(2026, 10, 20))
        self.assertEqual(list(df.vigencia_inicio), [D(2026, 9, 1), D(2026, 9, 16), D(2026, 10, 1)])
        self.assertEqual(list(df.icms_st_por_litro), [0.06, 0.072, 0.072])
        self.assertEqual(df.vigencia_fim.iloc[0], D(2026, 9, 15))
        self.assertIsNone(df.vigencia_fim.iloc[-1])
        self.assertIn("usado o de 09/2026", df.observacao.iloc[-1])   # outubro sem preço publicado

    def test_view_soma_icms_st(self):
        con = banco()
        con.execute("INSERT INTO produto VALUES ('etanol', 'Etanol hidratado', 'R$/l')")
        ini, fim = semana(0)
        con.execute("INSERT INTO preco_revenda_semanal VALUES (?, ?, '3550308', 'etanol', 100, 4.2, "
                    "NULL, NULL, NULL, NULL, 'ANP', NULL, 'teste')", [ini, fim])
        con.execute("INSERT INTO preco_distribuicao_semanal VALUES (?, ?, '3550308', 'etanol', 3.6, NULL, "
                    "'ANP', NULL, 'teste')", [ini, fim])
        st.gravar(con, pd.DataFrame([{"uf": "SP", "vigencia_inicio": D(2026, 11, 1), "vigencia_fim": None,
                                      "pmpf": 4.1, "aliquota": 0.12, "icms_st_por_litro": 0.06, "metodo": st.METODO,
                                      "fonte_ato": "a", "fonte_url": "u", "observacao": ""}]))
        m, sem = con.execute("SELECT margem_bruta_posto, etanol_sem_ajuste_icms "
                             "FROM v_margem_posto_semanal_com_estimativa").fetchone()
        self.assertAlmostEqual(m, 0.54)
        self.assertFalse(sem)


    def test_rotina_so_regrava_quando_muda(self):
        con = banco()
        con.execute("INSERT INTO local VALUES ('SP', 'uf', 'São Paulo', 'SP', 'SE', 35)")
        con.execute("INSERT INTO produto VALUES ('etanol', 'Etanol hidratado', 'R$/l')")
        ini, fim = D(2020, 8, 2), D(2020, 8, 8)
        con.execute("INSERT INTO preco_distribuicao_semanal VALUES (?, ?, 'SP', 'etanol', 2.5, NULL, 'ANP', NULL, "
                    "'teste')", [ini, fim])
        bruto = pd.DataFrame({"uf": "SP", "vigencia_inicio": [D(2020, 7, 16)], "pmpf": [3.0], "ato": "1/2020",
                              "vigencia_de": "ato", "publicado": D(2020, 7, 10), "url": "u"})
        ed = pd.DataFrame({"uf": "SP", "referencia": [D(2021, 3, 1)], "aliquota_efetiva": [0.133],
                           "arquivo": "x.pdf"})
        logs = []
        log = lambda con, f, a, d: logs.append(a)  # noqa: E731
        with mock.patch.object(st.pmpf, "coletar", return_value=bruto), \
                mock.patch.object(st.aliquotas, "tabela", return_value=ed), \
                mock.patch.object(st.aliquotas, "UFS", ["SP"]), \
                mock.patch.object(st.dt, "date", wraps=dt.date) as data:
            data.today.return_value = D(2020, 9, 10)
            st.atualizar(con, log, baixar=False)
            st.atualizar(con, log, baixar=False)
            con.execute("INSERT INTO preco_distribuicao_semanal VALUES (?, ?, 'SP', 'etanol', 2.6, NULL, 'ANP', "
                        "NULL, 'teste')", [D(2020, 9, 6), D(2020, 9, 12)])
            st.atualizar(con, log, baixar=False)
        self.assertEqual([a for a in logs if a != "aviso"], ["carregado", "verificado", "carregado"])
        self.assertEqual(con.execute("SELECT round(icms_st_por_litro, 4) FROM icms_st_etanol "
                                     "ORDER BY vigencia_inicio").fetchall(), [(0.0665,), (0.0532,)])

    def test_conferir(self):
        df = pd.DataFrame({"uf": ["SP", "SP"], "vigencia_inicio": [D(2026, 10, 1), D(2026, 11, 1)],
                           "vigencia_fim": [D(2026, 10, 31), None], "pmpf": [3.0, 3.9]})
        avisos = st.conferir(df, D(2026, 11, 30))
        self.assertTrue(any("UFs sem ICMS-ST vigente" in a and "SP" not in a.split(":")[1].split(", ")
                            for a in avisos))
        self.assertTrue(any("mais de 20%" in a for a in avisos))


if __name__ == "__main__":
    unittest.main()
