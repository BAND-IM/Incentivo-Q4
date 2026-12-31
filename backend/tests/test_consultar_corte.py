"""scripts/consultar_corte.py com um Datasphere falso, sem rede: corte por data igual às consultas da API."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import consultar_corte as C  # noqa: E402
from gerador import mapeamento as M  # noqa: E402
from tests.falso import ConsultaFalsa  # noqa: E402
from tests.test_fontes_api import _cliente, _fato_nov  # noqa: E402

CM = M.ColMeta
ATE = date(2026, 11, 24)


def cenario(tipo="Edm.Date", formato=str):
    def f(pv, dia, pedido, vol, ag="Aperitivo", **x):
        l = _fato_nov("111", pv, ag, "111", data=dia, **{CM.VOL_MES: vol, CM.COB_REAL: 1}, **x)
        l["DT_TESTE"] = formato(pedido)
        return l
    fatos = [f(9001, "2026-11-20", "2026-11-19", 10),
             f(9001, "2026-11-28", "2026-11-24", 5),      # pedido no último dia, nota depois: só a data muda o recorte
             f(9002, "2026-11-28", "2026-11-25", 7),
             f(9002, "2026-11-20", "2026-11-20", 99, nf="Cancelada"),
             f(9003, "2026-11-20", "2026-11-20", 2, ag="Skyy")]
    return ConsultaFalsa({M.OBJ_META: fatos, M.OBJ_BASE_CLIENTE: [_cliente(9001, "111", "Sv. G1.1")]},
                         tipos={M.OBJ_META: {CM.DATA: "Edm.Date", "DT_TESTE": tipo}})


class TestConsultarCorte(unittest.TestCase):
    def setUp(self):
        antes = M.AGRUPADORES_CONSULTA
        M.incluir_agrupadores(C.AGRUPADORES)
        M.AGRUPADORES_CONSULTA = [a["agrupador"] for a in C.AGRUPADORES]

        def volta():
            M.incluir_agrupadores([])
            self.assertEqual(M.AGRUPADORES_CONSULTA, antes)
        self.addCleanup(volta)

    def test_cada_data_tem_o_seu_recorte(self):
        doc = C.consultar(cenario(), "202611", ATE, [CM.DATA, "DT_TESTE"])
        ap = lambda c, lado: doc["cortes"][c][lado]["111"]["aperitivos"]  # noqa: E731
        self.assertEqual(ap(CM.DATA, "ate")[0], 10)
        self.assertEqual(ap("DT_TESTE", "ate")[0], 15)       # o último dia conta
        self.assertEqual(ap("DT_TESTE", "no_dia"), [5, 1])
        self.assertEqual(ap("DT_TESTE", "depois"), [7, 1])
        self.assertEqual(doc["mes_inteiro"]["111"]["aperitivos"][0], 22)   # nota cancelada fora do volume
        self.assertEqual(doc["cortes"]["DT_TESTE"]["ate"]["111"]["skyy"], [2, 1])
        self.assertEqual(doc["cortes"]["DT_TESTE"]["volume_sem_data"], {"aperitivos": 0, "skyy": 0})

    def test_status_das_notas_ate_o_corte(self):
        st = C.consultar(cenario(), "202611", ATE, ["DT_TESTE"])["cortes"]["DT_TESTE"]["status_ate"]["Aperitivo"]
        self.assertEqual({k: v[0] for k, v in st.items()}, {"Acertado": 15, "Cancelada": 99})

    def test_nota_cancelada_sem_chave_de_meta_aparece_na_conferencia(self):
        cons = cenario()
        cons.dados[M.OBJ_META][3].update({CM.META_ANOMES: "210012", CM.META_AGRUPADOR: "--", CM.NF: "N1"})
        r = C.consultar(cons, "202611", ATE, ["DT_TESTE"])["cortes"]["DT_TESTE"]
        self.assertNotIn("Cancelada", r["status_ate"]["Aperitivo"])
        self.assertIn({"agrupador": "Aperitivo", "status": "Cancelada", "mes_da_meta": "210012", "notas": 1,
                       "volume": 99}, r["notas"])
        self.assertNotIn("N1", json.dumps(r))

    def test_linha_sem_data_e_informada_e_nao_distribuida(self):
        cons = cenario()
        cons.dados[M.OBJ_META][0]["DT_TESTE"] = None
        r = C.consultar(cons, "202611", ATE, ["DT_TESTE"])["cortes"]["DT_TESTE"]
        self.assertEqual(r["volume_sem_data"]["aperitivos"], 10)
        self.assertEqual(r["ate"]["111"]["aperitivos"][0], 5)

    def test_data_em_texto(self):
        cons = cenario("Edm.String", lambda d: d.replace("-", ""))
        self.assertEqual(C.consultar(cons, "202611", ATE, ["DT_TESTE"])["cortes"]["DT_TESTE"]["ate"]["111"]["aperitivos"][0], 15)
        ruim = cenario("Edm.String", lambda d: "/".join(reversed(d.split("-"))))
        with self.assertRaises(ValueError):
            C.consultar(ruim, "202611", ATE, ["DT_TESTE"])

    def test_data_com_hora_inclui_o_dia_inteiro(self):
        cons = cenario("Edm.DateTimeOffset", lambda d: d + "T18:30:00Z")
        self.assertEqual(C.consultar(cons, "202611", ATE, ["DT_TESTE"])["cortes"]["DT_TESTE"]["ate"]["111"]["aperitivos"][0], 15)

    def test_sem_colunas_so_lista_as_datas(self):
        cons = cenario()
        doc = C.consultar(cons, "202611", ATE, [])
        self.assertIn("DT_TESTE", doc["colunas_de_data"])
        self.assertIsNone(doc["mes_inteiro"])
        self.assertEqual(cons.chamadas, [])

    def test_coluna_inexistente(self):
        with self.assertRaises(ValueError):
            C.consultar(cenario(), "202611", ATE, ["NAO_EXISTE"])

    def test_saida_sem_cliente(self):
        doc = C.consultar(cenario(), "202611", ATE, ["DT_TESTE"])
        texto = json.dumps(doc) + C.resumo(doc)
        for pv in ("9001", "9002", "9003"):
            self.assertNotIn(pv, texto)


if __name__ == "__main__":
    unittest.main()
