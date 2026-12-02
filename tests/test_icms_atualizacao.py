"""Falhas de coleta e gravação: nunca alterar a base real nem acessar a internet."""
import datetime as dt
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock

import pandas as pd

from commpra import carga
from commpra.icms import aliquotas, pmpf, st


URL = "https://www.confaz.fazenda.gov.br/legislacao/atos-pmpf/2026/pmpf1_26"


def ato(preco="4,00", uf="SP"):
    return (f'<link rel="canonical" href="{URL}"><div id="content">'
            'ATO COTEPE/PMPF Nº 1, DE 2 DE JANEIRO DE 2026. Publicado no DOU de 02.01.2026. '
            'a partir do dia 16 de janeiro de 2026'
            '<table><tr><td>Item</td><td>UF</td><td>AEHC</td></tr>'
            f'<tr><td>1</td><td>{uf}</td><td>{preco}</td></tr></table></div>')


class CacheConfaz(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pasta = Path(self.tmp.name)
        self.arq = self.pasta / "2026_pmpf1_26.html"
        patch = mock.patch.object(pmpf, "PASTA", self.pasta)
        patch.start()
        self.addCleanup(patch.stop)
        patch = mock.patch.object(pmpf.time, "sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def expirar(self, segundos=None):
        vencido = time.time() - (segundos or pmpf.REVALIDAR_ANTIGOS_DIAS * 86400) - 1
        os.utime(self.arq, (vencido, vencido))

    def recente(self):
        """O ato de teste (01/2026) passa a contar como recente."""
        patch = mock.patch.object(pmpf, "RECENTES_DIAS", 100000)
        patch.start()
        self.addCleanup(patch.stop)

    def test_retificacao_mesma_url_preserva_fonte_anterior(self):
        self.recente()
        with mock.patch.object(pmpf, "listar_atos", return_value=[URL]), \
                mock.patch.object(pmpf, "_get", side_effect=[ato(), ato("4,50")]) as get:
            self.assertEqual(pmpf.coletar().pmpf.iloc[0], 4)
            self.expirar(pmpf.REVALIDAR_SEGUNDOS)
            self.assertEqual(pmpf.coletar().pmpf.iloc[0], 4.5)
            self.assertEqual(pmpf.coletar().pmpf.iloc[0], 4.5)
            self.assertEqual(get.call_count, 2)  # não baixa outra vez antes das 24h
        backups = list((self.pasta / "historico").glob("*/*.html"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), ato())

    def test_forcar_revalida_antes_do_prazo(self):
        self.arq.write_text(ato())
        with mock.patch.object(pmpf, "listar_atos", return_value=[URL]), \
                mock.patch.object(pmpf, "_get", return_value=ato("4,20")):
            self.assertEqual(pmpf.coletar(tudo=True).pmpf.iloc[0], 4.2)

    def test_offline_le_cache_legado_sem_qualquer_rede(self):
        self.arq.write_text(ato())
        self.expirar()
        with mock.patch.object(pmpf, "listar_atos", side_effect=AssertionError("rede")), \
                mock.patch.object(pmpf.requests, "get", side_effect=AssertionError("rede")):
            df = pmpf.coletar(baixar=False)
        self.assertEqual(df.pmpf.iloc[0], 4)
        self.assertEqual(df.url.iloc[0], URL)
        self.assertFalse((self.pasta / "fontes.json").exists())

    def test_offline_sem_cache_falha_explicitamente(self):
        with self.assertRaisesRegex(ValueError, "nenhum ato no cache"):
            pmpf.coletar(baixar=False)

    def test_indice_parcial_mantem_atos_guardados(self):
        self.arq.write_text(ato())
        outra = URL.replace("pmpf1_26", "pmpf2_26")
        with mock.patch.object(pmpf, "listar_atos", return_value=[outra]), \
                mock.patch.object(pmpf, "_get", return_value=ato("4,20").replace(URL, outra)):
            self.assertEqual(set(pmpf.coletar().url), {URL, outra})

    def test_indice_vazio_falha_sem_alterar_cache(self):
        self.arq.write_text(ato())
        with mock.patch.object(pmpf, "listar_atos", return_value=[]):
            with self.assertRaisesRegex(ValueError, "índice sem atos"):
                pmpf.coletar()
        self.assertEqual(self.arq.read_text(), ato())

    def test_resposta_invalida_preserva_cache(self):
        self.arq.write_text(ato())
        self.expirar()
        avisos = []
        with mock.patch.object(pmpf, "listar_atos", return_value=[URL]), \
                mock.patch.object(pmpf, "_get", return_value="<html>Indisponível</html>"):
            self.assertEqual(pmpf.coletar(avisos=avisos).pmpf.iloc[0], 4)    # segue com o cache
        self.assertEqual(self.arq.read_text(), ato())
        self.assertEqual(avisos[0][0], "aviso")
        self.assertIn("não reconhecida", avisos[0][1])

    def test_ato_perdendo_uf_preserva_cache(self):
        self.arq.write_text(ato())
        self.expirar()
        avisos = []
        with mock.patch.object(pmpf, "listar_atos", return_value=[URL]), \
                mock.patch.object(pmpf, "_get", return_value=ato(uf="RJ")):
            self.assertEqual(set(pmpf.coletar(avisos=avisos).uf), {"SP"})
        self.assertEqual(self.arq.read_text(), ato())
        self.assertIn("perdeu valores", avisos[0][1])

    def test_ato_novo_que_falha_fica_de_fora_com_erro(self):
        self.arq.write_text(ato())
        outra = URL.replace("pmpf1_26", "pmpf2_26")
        avisos = []
        with mock.patch.object(pmpf, "listar_atos", return_value=[URL, outra]), \
                mock.patch.object(pmpf, "_get", side_effect=ConnectionError("timeout")):
            df = pmpf.coletar(avisos=avisos)
        self.assertEqual(set(df.url), {URL})
        self.assertEqual([a for a, _ in avisos], ["erro"])
        self.assertIn(outra, avisos[0][1])

    def test_antigos_revalidados_aos_poucos_e_recentes_por_dia(self):
        fontes = {}
        for i in range(15):
            u = URL.replace("pmpf1_26", f"pmpf{i}_20")
            arq = self.pasta / f"2020_pmpf{i}_20.html"
            arq.write_text(ato().replace(URL, u).replace("2026", "2020").replace("02.01.2020", "02.01.20"))
            os.utime(arq, (time.time() - (40 + i) * 86400,) * 2)        # 40 a 54 dias
            fontes[arq.name] = u
        self.arq.write_text(ato())                                       # publicado há poucos dias
        os.utime(self.arq, (time.time() - 2 * 86400,) * 2)
        fontes[self.arq.name] = URL
        with mock.patch.object(pmpf, "RECENTES_DIAS", (dt.date.today() - dt.date(2026, 1, 16)).days + 1):
            sel = pmpf._a_revalidar(fontes, tudo=False)       # o ato de 2026 é recente; os de 2020, antigos
        self.assertIn(self.arq.name, sel)
        self.assertEqual(len(sel - {self.arq.name}), pmpf.MAX_ANTIGOS_POR_EXECUCAO)
        self.assertIn("2020_pmpf14_20.html", sel)                       # os mais velhos primeiro
        self.assertEqual(len(pmpf._a_revalidar(fontes, tudo=True)), 16)


def tabela():
    return pd.DataFrame([{
        "uf": uf, "vigencia_inicio": dt.date(2026, 1, 1), "vigencia_fim": None,
        "pmpf": 4.0, "aliquota": 0.12, "icms_st_por_litro": 0.06,
        "metodo": st.METODO, "fonte_ato": "1/2026", "fonte_url": URL, "observacao": "teste",
    } for uf in aliquotas.UFS])


class AtualizacaoProtegida(unittest.TestCase):
    def setUp(self):
        self.con = carga.conectar(":memory:")
        self.addCleanup(self.con.close)
        self.df = tabela()
        st.gravar(self.con, self.df)
        self.antes = self.con.execute("SELECT * FROM icms_st_etanol ORDER BY uf").fetchall()
        self.logs = []

    def log(self, con, fonte, acao, detalhe):
        self.logs.append((acao, detalhe))

    def igual_antes(self):
        self.assertEqual(self.con.execute("SELECT * FROM icms_st_etanol ORDER BY uf").fetchall(), self.antes)

    def preparar(self, df):
        # Isola a coleta, mantendo a validação e a gravação reais.
        for target, name, value in [(st.pmpf, "coletar", pd.DataFrame()),
                                    (st.pmpf, "serie", pd.DataFrame()),
                                    (st.aliquotas, "tabela", pd.DataFrame()),
                                    (st, "serie_aliquotas", pd.DataFrame()),
                                    (st, "dist_mensal", pd.DataFrame()), (st, "montar", df)]:
            patch = mock.patch.object(target, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_coleta_parcial_nao_remove_uf_mesmo_forcando(self):
        self.preparar(self.df[self.df.uf != "RJ"])
        with self.assertRaisesRegex(ValueError, "RJ"):
            st.atualizar(self.con, self.log, baixar=False, forcar=True)
        self.igual_antes()

    def test_primeira_carga_exige_27_ufs(self):
        self.con.execute("DELETE FROM icms_st_etanol")
        self.preparar(self.df[self.df.uf == "SP"])
        with self.assertRaisesRegex(ValueError, "coleta incompleta"):
            st.atualizar(self.con, self.log, baixar=False)
        self.assertEqual(self.con.execute("SELECT count(*) FROM icms_st_etanol").fetchone()[0], 0)

    def test_coleta_vazia_preserva_tabela(self):
        self.preparar(self.df.iloc[:0])
        with self.assertRaisesRegex(ValueError, "coleta vazia"):
            st.atualizar(self.con, self.log, baixar=False)
        self.igual_antes()

    def test_perda_de_historico_e_bloqueada(self):
        df = self.df.copy()
        df.loc[df.uf == "SP", "vigencia_inicio"] = dt.date(2026, 2, 1)
        self.preparar(df)
        with self.assertRaisesRegex(ValueError, "cobertura histórica: SP"):
            st.atualizar(self.con, self.log, baixar=False)
        self.igual_antes()

    def test_falha_na_insercao_reverte_delete(self):
        duplicado = pd.concat([self.df, self.df.iloc[:1]], ignore_index=True)
        with self.assertRaises(Exception):
            st.gravar(self.con, duplicado)
        self.igual_antes()

    def test_forcar_regrava_sem_apagar_antes_da_coleta(self):
        self.preparar(self.df)
        def coletar(**kwargs):
            self.igual_antes()
            return pd.DataFrame()
        st.pmpf.coletar.side_effect = coletar
        self.assertTrue(st.atualizar(self.con, self.log, baixar=False, forcar=True))
        self.assertIn("carregado", [a for a, _ in self.logs])
        self.assertEqual(self.con.execute("SELECT count(*) FROM icms_st_etanol").fetchone()[0], 27)

    def test_fonte_corrigida_sem_mudanca_numerica_e_gravada(self):
        self.preparar(self.df.assign(fonte_url=URL + "-retificacao"))
        self.assertTrue(st.atualizar(self.con, self.log, baixar=False))
        self.assertEqual(self.con.execute("SELECT DISTINCT fonte_url FROM icms_st_etanol").fetchall(),
                         [(URL + "-retificacao",)])

    def test_sem_baixar_propagado_ao_confaz(self):
        self.preparar(self.df)
        with mock.patch.object(st.aliquotas, "baixar", side_effect=AssertionError("rede")):
            self.assertTrue(st.atualizar(self.con, self.log, baixar=False))
        self.assertFalse(st.pmpf.coletar.call_args.kwargs["baixar"])
        self.igual_antes()

    def test_falha_fecombustiveis_recalcula_com_tabelas_guardadas(self):
        self.preparar(self.df)
        with mock.patch.object(st.aliquotas, "baixar", side_effect=ConnectionError("offline")):
            self.assertTrue(st.atualizar(self.con, self.log))
        self.assertEqual([a for a, _ in self.logs], ["erro", "verificado"])
        st.pmpf.coletar.assert_called_once()
        self.igual_antes()

    def test_avisos_do_confaz_vao_para_o_log(self):
        self.preparar(self.df)
        def coletar(avisos, **kw):
            avisos.append(("aviso", "CONFAZ: x: timeout; mantida a cópia guardada"))
            return pd.DataFrame()
        st.pmpf.coletar.side_effect = coletar
        self.assertTrue(st.atualizar(self.con, self.log, baixar=False))
        self.assertEqual([a for a, _ in self.logs], ["aviso", "verificado"])

    def test_cli_forcar_offline_retorna_erro_preservando_tabela(self):
        class Conexao:
            def __getattr__(_, name):
                return getattr(self.con, name)
            def close(_):
                pass  # permitir inspeção da conexão em memória depois do main
        with mock.patch.object(st.carga, "conectar", return_value=Conexao()), \
                mock.patch.object(st.aliquotas, "baixar", return_value=0), \
                mock.patch.object(st.pmpf, "coletar", side_effect=ConnectionError("offline")), \
                mock.patch.object(st.sys, "argv", ["icms.st", "--forcar"]):
            self.assertEqual(st.main(), 1)
        self.igual_antes()


if __name__ == "__main__":
    unittest.main()
