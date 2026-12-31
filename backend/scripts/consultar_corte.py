"""
consultar_corte.py — Real e cobertura de Aperitivo e Skyy com corte por data, direto do Datasphere. SÓ LEITURA.

Uso (na pasta backend/, com o .env preenchido, ou no workflow "Consultar corte por data"):
    python scripts/consultar_corte.py --anomes 202612 --ate 2026-12-24                      # só lista as datas do modelo
    python scripts/consultar_corte.py --anomes 202612 --ate 2026-12-24 --colunas DATA_MOVIMENTO OUTRA_DATA

Para cada coluna de data, faz as MESMAS consultas da API (fontes.carregar_volume_real e carregar_cobertura_real),
só com uma condição a mais no $filter: a data. Nada é estimado nem ajustado. São quatro recortes: até o corte, só no
dia do corte (já contido no primeiro), depois do corte e o mês inteiro; o volume de até + depois tem de fechar com o do mês inteiro, e a diferença (linha sem
data) é informada, nunca distribuída.

Saída: saida/corte/corte.json, só com código de rota e totais. Nenhum código ou nome de cliente é gravado nem impresso.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from gerador import calendario, fontes  # noqa: E402
from gerador import mapeamento as M  # noqa: E402
from gerador.consulta import Consulta, e, eq, ou  # noqa: E402
from gerador.mapeamento import ColMeta as CM  # noqa: E402
from gerador.texto import limpar  # noqa: E402
from odata.config import PASTA_SAIDA, carregar_config  # noqa: E402
from odata.log import configurar_log  # noqa: E402

AGRUPADORES = [{"id": "aperitivos", "nome": "Aperitivo", "agrupador": "Aperitivo"},
               {"id": "skyy", "nome": "Skyy", "agrupador": "Skyy"}]
PRODUTOS = [a["id"] for a in AGRUPADORES]
PRIMEIRA_DATA = date(2000, 1, 1)   # tira da faixa data vazia ou '--' em coluna de texto
_NOME_DE_DATA = re.compile(r"(^|_)(DATA|DT|DTA|DATE|EMISSAO|DIA)(_|$)", re.IGNORECASE)


class ConsultaComFiltro:
    """A mesma Consulta, com uma condição a mais em toda consulta ao modelo de metas."""

    def __init__(self, cons, extra: str | None):
        self._cons, self._extra = cons, extra

    def colunas(self, objeto):
        return self._cons.colunas(objeto)

    def linhas(self, objeto, select, filtro=None, top=None, orderby=None):
        extra = self._extra if objeto == M.OBJ_META else None
        return self._cons.linhas(objeto, select, e(filtro, extra), top, orderby)

    def em_paralelo(self, tarefas):
        return self._cons.em_paralelo({n: (obj, sel, e(f, self._extra if obj == M.OBJ_META else None))
                                       for n, (obj, sel, f) in tarefas.items()})


def colunas_de_data(cons) -> dict[str, str]:
    """{coluna: tipo} das colunas do modelo que são data pelo tipo ou pelo nome."""
    saida = {}
    for c in cons.colunas(M.OBJ_META):
        tipo = cons.tipo(M.OBJ_META, c) or ""
        if "Date" in tipo or _NOME_DE_DATA.search(c):
            saida[c] = tipo
    return saida


def literal(cons, coluna: str, anomes: str):
    """Função data -> literal OData, pelo tipo da coluna; em coluna de texto, pelo formato dos valores do mês.
    Formato que não ordena como data (dd/mm/aaaa) ou desconhecido: ValueError, nunca palpite."""
    tipo = cons.tipo(M.OBJ_META, coluna) or ""
    if "DateTime" in tipo:
        return lambda d: f"{d.isoformat()}T00:00:00Z"
    if "Date" in tipo:
        return lambda d: d.isoformat()
    amostra = cons.linhas(M.OBJ_META, [coluna, CM.VOL_MES],
                          e(eq(CM.META_ANOMES, anomes), ou(CM.META_AGRUPADOR, M.AGRUPADORES_CONSULTA)), top=200)
    valores = [limpar(l.get(coluna)) for l in amostra]
    for padrao, formato in ((r"\d{8}", "%Y%m%d"), (r"\d{4}-\d{2}-\d{2}", "%Y-%m-%d")):
        if any(re.fullmatch(padrao, v) for v in valores):
            return lambda d: "'" + d.strftime(formato) + "'"
    raise ValueError(f"{coluna}: nenhum valor no formato aaaammdd ou aaaa-mm-dd na amostra do mês")


def filtros(cons, coluna: str, anomes: str, ate: date) -> tuple[str, str, str]:
    """($filter até o corte, inclusive; depois do corte; só no dia do corte). Com hora, compara com o começo do dia seguinte."""
    lit = literal(cons, coluna, anomes)
    seguinte = lit(date.fromordinal(ate.toordinal() + 1))
    return f"{coluna} ge {lit(PRIMEIRA_DATA)} and {coluna} lt {seguinte}", f"{coluna} ge {seguinte}", \
        f"{coluna} ge {lit(ate)} and {coluna} lt {seguinte}"


def medir(cons, anomes: str, gcs: list[str], extra: str | None) -> dict:
    """{rota: {produto: [volume, clientes cobertos]}} pelas funções da própria API."""
    c = ConsultaComFiltro(cons, extra)
    real = fontes.carregar_volume_real(c, anomes, gcs, None)[0]
    cob = fontes.carregar_cobertura_real(c, anomes, gcs, None) or {}
    saida: dict = {}
    for rota in sorted(set(real) | set(cob)):
        linha = {p: [round(real.get(rota, {}).get(p, 0.0), 4), sum(1 for ps in cob.get(rota, {}).values() if p in ps)]
                 for p in PRODUTOS}
        if any(v or n for v, n in linha.values()):
            saida[rota] = linha
    return saida


def por_status(cons, anomes: str, extra: str) -> dict:
    """{agrupador: {status da nota: [volume, medida de cobertura]}} de todas as linhas do recorte, sem tirar status."""
    linhas = cons.linhas(M.OBJ_META, [CM.META_AGRUPADOR, CM.NF_STATUS, CM.VOL_MES, CM.COB_REAL],
                         e(eq(CM.META_ANOMES, anomes), ou(CM.META_AGRUPADOR, M.AGRUPADORES_CONSULTA),
                           M.FILTRO_PEDIDOS_ONLINE, extra))
    saida: dict = {}
    for l in linhas:
        saida.setdefault(limpar(l.get(CM.META_AGRUPADOR)), {})[limpar(l.get(CM.NF_STATUS))] = [
            round(float(l.get(CM.VOL_MES) or 0), 2), float(l.get(CM.COB_REAL) or 0)]
    return saida


def notas_do_corte(cons, anomes: str, ate: date, coluna: str) -> list[dict]:
    """Notas dos pedidos do dia 1 do mês até o corte, pelo agrupador do PRODUTO e com ou sem chave de meta: é onde a
    nota cancelada aparece (ela perde a chave de meta e some das outras consultas). Só contagem e volume, sem número."""
    lit = literal(cons, coluna, anomes)
    inicio = date(int(anomes[:4]), int(anomes[4:]), 1)
    linhas = cons.linhas(M.OBJ_META, [CM.AGRUPADOR, CM.NF_STATUS, CM.META_ANOMES, CM.NF, CM.VOL_MES],
                         e(ou(CM.AGRUPADOR, M.AGRUPADORES_CONSULTA), M.FILTRO_PEDIDOS_ONLINE,
                           f"{coluna} ge {lit(inicio)} and {coluna} lt {lit(date.fromordinal(ate.toordinal() + 1))}"))
    grupos: dict = {}
    for l in linhas:
        chave = (limpar(l.get(CM.AGRUPADOR)), limpar(l.get(CM.NF_STATUS)), limpar(l.get(CM.META_ANOMES)))
        g = grupos.setdefault(chave, [set(), 0.0])
        g[0].add(limpar(l.get(CM.NF)))
        g[1] += float(l.get(CM.VOL_MES) or 0)
    return [{"agrupador": a, "status": s, "mes_da_meta": m, "notas": len(n), "volume": round(v, 2)}
            for (a, s, m), (n, v) in sorted(grupos.items())]


def total(medida: dict, produto: str) -> list:
    return [round(sum(l[produto][0] for l in medida.values()), 2), sum(l[produto][1] for l in medida.values())]


def consultar(cons, anomes: str, ate: date, colunas: list[str]) -> dict:
    datas = colunas_de_data(cons)
    fora = [c for c in colunas if c not in cons.colunas(M.OBJ_META)]
    if fora:
        raise ValueError(f"coluna(s) que não existem no modelo: {', '.join(fora)}")
    doc = {"anomes": anomes, "ate": ate.isoformat(), "consultado_em": calendario.agora().isoformat(timespec="seconds"),
           "colunas_de_data": datas, "mes_inteiro": None, "cortes": {}}
    if not colunas:
        return doc
    gcs = fontes.carregar_clientes(cons)[1]
    doc["mes_inteiro"] = medir(cons, anomes, gcs, None)
    for c in colunas:
        f_ate, f_depois, f_dia = filtros(cons, c, anomes, ate)
        antes, depois = medir(cons, anomes, gcs, f_ate), medir(cons, anomes, gcs, f_depois)
        sem_data = {p: round(total(doc["mes_inteiro"], p)[0] - total(antes, p)[0] - total(depois, p)[0], 2)
                    for p in PRODUTOS}
        doc["cortes"][c] = {"ate": antes, "depois": depois, "no_dia": medir(cons, anomes, gcs, f_dia),
                             "status_ate": por_status(cons, anomes, f_ate),
                             "volume_sem_data": sem_data, "notas": notas_do_corte(cons, anomes, ate, c)}
    return doc


def resumo(doc: dict) -> str:
    linhas = [f"# Corte em {doc['ate']} (mês {doc['anomes']}, consultado em {doc['consultado_em']})", "",
              "Colunas de data no modelo: " + (", ".join(f"`{c}` ({t or 'sem tipo'})" for c, t in
                                                         doc["colunas_de_data"].items()) or "nenhuma")]
    if doc["mes_inteiro"] is not None:
        linhas += ["", "| Recorte | Produto | Volume | Clientes cobertos (soma das rotas) |", "|---|---|---|---|"]
        recortes = [("mês inteiro", doc["mes_inteiro"])]
        for c, r in doc["cortes"].items():
            recortes += [(f"{c} até o corte", r["ate"]), (f"{c} só no dia do corte", r["no_dia"]),
                         (f"{c} depois do corte", r["depois"])]
        for nome, medida in recortes:
            for p in PRODUTOS:
                v, n = total(medida, p)
                linhas.append(f"| {nome} | {p} | {v} | {n} |")
        for c, r in doc["cortes"].items():
            linhas.append(f"\nStatus das notas em `{c}` até o corte [volume, cobertura]: {r['status_ate']}")
            linhas.append(f"\nVolume sem data em `{c}`: {r['volume_sem_data']}")
            linhas += [f"\nNotas dos pedidos do dia 1 até o corte em `{c}`, com e sem chave de meta:", "",
                       "| Agrupador | Status | Mês da meta | Notas | Volume |", "|---|---|---|---|---|"]
            linhas += [f"| {n['agrupador']} | {n['status']} | {n['mes_da_meta']} | {n['notas']} | {n['volume']} |"
                       for n in r["notas"]]
    return "\n".join(linhas) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--anomes", required=True, help="AAAAMM")
    ap.add_argument("--ate", required=True, type=date.fromisoformat, help="último dia que conta (AAAA-MM-DD)")
    ap.add_argument("--colunas", nargs="*", default=[], help="colunas de data do corte; sem elas, só lista as datas")
    args = ap.parse_args()
    if not re.fullmatch(r"\d{6}", args.anomes):
        ap.error("--anomes tem de ser AAAAMM")
    configurar_log("consultar_corte")
    M.incluir_agrupadores(AGRUPADORES)
    M.AGRUPADORES_CONSULTA = [a["agrupador"] for a in AGRUPADORES]
    doc = consultar(Consulta(carregar_config()), args.anomes, args.ate, args.colunas)
    pasta = PASTA_SAIDA / "corte"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "corte.json").write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    (pasta / "resumo.md").write_text(resumo(doc), encoding="utf-8")
    print(resumo(doc))
    # por rota no log também: quem não baixa o artefato lê daqui (só código de rota e totais)
    for nome, medida in [("mes_inteiro", doc["mes_inteiro"] or {})] + [
            (f"{c}.{lado}", r[lado]) for c, r in doc["cortes"].items() for lado in ("ate", "no_dia", "depois")]:
        for rota, linha in medida.items():
            print("ROTA", nome, rota, json.dumps(linha))
    return 0


if __name__ == "__main__":
    sys.exit(main())
