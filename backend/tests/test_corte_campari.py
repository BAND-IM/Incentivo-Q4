"""scripts/atualizar_corte_campari.py com um Datasphere falso, sem rede."""
import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import atualizar_corte_campari as A  # noqa: E402
import consultar_corte as C  # noqa: E402
from gerador import mapeamento as M  # noqa: E402
from tests.falso import ConsultaFalsa  # noqa: E402
from tests.test_fontes_api import _cliente, _fato_nov  # noqa: E402

CM = M.ColMeta


def nota(pv, pedido, vol, ag="Aperitivo", rota="111", nf="Acertado", cob=1):
    l = _fato_nov(rota, pv, ag, rota, data=pedido, nf=nf, **{CM.VOL_MES: vol, CM.COB_REAL: cob})
    l[A.COLUNA_PEDIDO] = pedido
    return l


def arquivo():
    par = lambda a, s: {"aperitivos": a, "skyy": s}  # noqa: E731
    return {"corte": {"vendas_ate": "2026-11-24", "origem": "antiga"}, "anomes": "202611", "atualizado_em": "antes",
            "gerado_em": "antes", "fechamento_final": False,
            "totais": {"empresa": par([150.0, 1.0], [5.0, 1.0]), "gerencias": {"G1": par([150.0, 1.0], [5.0, 1.0])}},
            "totais_cobertura": {"empresa": par([None, 1], [9.0, 1]), "gerencias": {"G1": par([None, 1], [9.0, 1])}},
            "rotas": [["111", "G1", "SV.G1.1", par([100.0, 1.0], [5.0, 1.0]), par([None, 1], [5.0, 1])],
                      ["112", "G1", "SV.G1.2", {"aperitivos": [50.0, 7.0]}, par([None, 1], [4.0, 1])]]}


class TestCorteCampari(unittest.TestCase):
    def setUp(self):
        M.incluir_agrupadores(C.AGRUPADORES)
        M.AGRUPADORES_CONSULTA = [a["agrupador"] for a in C.AGRUPADORES]
        self.addCleanup(M.incluir_agrupadores, [])
        self.notas = [nota(1, "2026-11-20", 10.04), nota(2, "2026-11-24", 5, nf="Em Aberto"), nota(3, "2026-11-25", 70),
                      nota(4, "2026-11-20", 99, nf="Cancelada", cob=0), nota(1, "2026-11-20", 2, ag="Skyy"),
                      nota(5, "2026-11-20", 3, ag="Skyy", rota="112")]

    def rodar(self, atual=None):
        cons = ConsultaFalsa({M.OBJ_META: self.notas, M.OBJ_BASE_CLIENTE: [_cliente(1, "111", "Sv. G1.1")]},
                             tipos={M.OBJ_META: {A.COLUNA_PEDIDO: "Edm.Date"}})
        return A.atualizar(cons, atual or arquivo(), "agora")

    def test_real_por_data_do_pedido_e_status_da_nota(self):
        antes = arquivo()
        d = self.rodar(antes)
        self.assertEqual(json.loads(A.texto(d)), d)
        self.assertEqual(antes, arquivo())                                  # não mexe no que recebeu
        r111, r112 = d["rotas"]
        self.assertEqual(r111[3], {"aperitivos": [100.0, 15.0], "skyy": [5.0, 2.0]})
        self.assertEqual(r111[4], {"aperitivos": [None, 2], "skyy": [5.0, 1]})
        self.assertEqual(r112[3], {"aperitivos": [50.0, 0.0]})              # nota que saiu leva o Real a zero
        self.assertEqual(r112[4]["skyy"], [4.0, 1])                         # sem meta de volume, a cobertura conta
        self.assertEqual(d["totais"]["empresa"], {"aperitivos": [150.0, 15.0], "skyy": [5.0, 2.0]})
        self.assertEqual(d["totais_cobertura"]["gerencias"]["G1"], {"aperitivos": [None, 2], "skyy": [9.0, 2]})
        self.assertEqual((d["corte"]["vendas_ate"], d["corte"]["notas_fechadas"], d["atualizado_em"]),
                         ("2026-11-24", False, "agora"))

    def test_cancelamento_sai_do_real_e_as_notas_fecham(self):
        self.notas[1].update({CM.NF_STATUS: "Cancelada", CM.COB_REAL: 0})
        d = self.rodar()
        self.assertEqual(d["totais"]["empresa"]["aperitivos"][1], 10.0)
        self.assertTrue(d["corte"]["notas_fechadas"])

    def test_leitura_que_nao_serve_nao_vira_arquivo(self):
        self.notas.append(nota(9, "2026-11-20", 1, rota="999"))
        with self.assertRaises(A.ErroCorte):
            self.rodar()
        self.notas = [nota(3, "2026-11-25", 70)]
        with self.assertRaises(A.ErroCorte):
            self.rodar()
        a = copy.deepcopy(arquivo())
        del a["rotas"][0][3]["aperitivos"]
        self.setUp()
        with self.assertRaises(A.ErroCorte):
            self.rodar(a)


if __name__ == "__main__":
    unittest.main()
