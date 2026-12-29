"""
atualizar_corte_campari.py — Real de dezembro do Campari Club com pedidos lançados até 24/12/2026, na posição de
hoje das notas (Acertado e Em Aberto). Regras v1.22, seção 12 (decisão da Karen de 29/12/2026).

Uso (o workflow "Atualizar dados" chama a cada rodada):
    python scripts/atualizar_corte_campari.py [--arquivo ../frontend/campari-corte-202612.json]

O corte é a DATA DO PEDIDO e nunca anda. O que muda é o status das notas: nota cancelada sai do Real sozinha. As
consultas são as da API (fontes.carregar_volume_real e carregar_cobertura_real) com a data do pedido a mais no $filter.
A meta fica como está no arquivo. Quando nenhuma nota do corte estiver Em Aberto, o arquivo é marcado com
`corte.notas_fechadas` e as rodadas seguintes não consultam mais nada.

Leitura que não fecha (rota fora do arquivo, cobertura ausente, nada no Real) NÃO grava: fica o Real anterior e a
saída é 2. Só código de rota e totais; nenhum cliente e nenhum número de nota.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import consultar_corte as C  # noqa: E402
from gerador import calendario, fontes  # noqa: E402
from gerador import mapeamento as M  # noqa: E402
from gerador.consulta import Consulta  # noqa: E402
from gerador.texto import normalizar  # noqa: E402
from odata.config import carregar_config  # noqa: E402
from odata.log import configurar_log  # noqa: E402

ARQUIVO = Path(__file__).resolve().parents[2] / "frontend" / "campari-corte-202612.json"
COLUNA_PEDIDO = "DTA_PED_Pedido"
VOLUME, COBERTURA = 3, 4   # posição dos blocos em cada linha de `rotas`


class ErroCorte(Exception):
    """A leitura não serve: o arquivo anterior fica como está."""


def notas_por_status(status: dict) -> dict:
    """{"acertado": {...}, "em_aberto": {...}} por produto, com [volume, cobertura]; os outros status não entram."""
    ids = {a["agrupador"]: a["id"] for a in C.AGRUPADORES}
    saida = {"acertado": {}, "em_aberto": {}}
    for agrupador, por in status.items():
        for nome, valores in por.items():
            chave = {"ACERTADO": "acertado", "EM ABERTO": "em_aberto"}.get(normalizar(nome))
            if chave:
                saida[chave][ids[agrupador]] = valores
    return saida


def montar(atual: dict, medida: dict, notas: dict, quando: str) -> dict:
    """Arquivo do corte com o Real novo. A meta, as rotas e a mesa de cada uma não mudam."""
    novo = copy.deepcopy(atual)
    fora = sorted(set(medida) - {r[0] for r in novo["rotas"]})
    if fora:
        raise ErroCorte(f"rota com Real no corte e sem linha no arquivo: {', '.join(fora)}")
    if not any(linha["aperitivos"][0] > 0 for linha in medida.values()) or not any(l["skyy"][1] for l in medida.values()):
        raise ErroCorte("a consulta não trouxe Real de Aperitivo ou cobertura de Skyy")
    somas: dict = {}
    for r in novo["rotas"]:
        for p in C.PRODUTOS:
            volume, clientes = medida.get(r[0], {}).get(p, (0.0, 0))
            # como a API: produto sem meta de volume na rota não tem bloco de volume (a cobertura dele conta)
            if r[VOLUME].get(p):
                r[VOLUME][p][1] = round(volume, 1)
            elif p == "aperitivos" and volume:
                raise ErroCorte(f"rota {r[0]}: volume de Aperitivo sem meta no arquivo")
            else:
                volume = 0.0
            if r[COBERTURA].get(p):
                r[COBERTURA][p][1] = clientes
            elif clientes:
                r[COBERTURA][p] = [None, clientes]
            for onde in (r[1], None):
                s = somas.setdefault((onde, p), [0.0, 0])
                s[0] += volume
                s[1] += clientes
    for bloco, k, casas in (("totais", 0, 1), ("totais_cobertura", 1, 0)):
        alvos = [(None, novo[bloco]["empresa"])] + list(novo[bloco]["gerencias"].items())
        for onde, produtos in alvos:
            for p, valores in produtos.items():
                valores[1] = round(somas.get((onde, p), [0.0, 0])[k], casas or None)
    abertas = any(v or n for v, n in notas["em_aberto"].values())
    novo["corte"] = {"vendas_ate": atual["corte"]["vendas_ate"], "criterio": "data do pedido",
                     "origem": f"Datasphere, {COLUNA_PEDIDO} até o corte; notas Acertado e Em Aberto na posição de "
                               f"atualizado_em", "notas": notas, "notas_fechadas": not abertas}
    novo["gerado_em"] = novo["atualizado_em"] = quando
    return novo


def atualizar(cons, atual: dict, quando: str) -> dict:
    anomes, ate = atual["anomes"], date.fromisoformat(atual["corte"]["vendas_ate"])
    filtro = C.filtros(cons, COLUNA_PEDIDO, anomes, ate)[0]
    if COLUNA_PEDIDO not in cons.colunas(M.OBJ_META) or M.ColMeta.COB_REAL not in cons.colunas(M.OBJ_META):
        raise ErroCorte("coluna da data do pedido ou da cobertura não existe no modelo")
    gcs = fontes.carregar_clientes(cons)[1]
    # status ANTES do Real: se todas já estavam fechadas, o Real lido em seguida é o final (e a consulta para)
    notas = notas_por_status(C.por_status(cons, anomes, filtro))
    return montar(atual, C.medir(cons, anomes, gcs, filtro), notas, quando)


def texto(doc: dict) -> str:
    """JSON com uma rota por linha, para o diff do Git mostrar só o que mudou."""
    compacto = lambda x: json.dumps(x, ensure_ascii=False, separators=(",", ":"))  # noqa: E731
    cabeca = compacto({k: v for k, v in doc.items() if k != "rotas"})
    return cabeca[:-1] + ',"rotas":[\n' + ",\n".join(compacto(r) for r in doc["rotas"]) + "]}\n"


def _saida(mudou: bool) -> None:
    destino = os.getenv("GITHUB_OUTPUT")
    if destino:
        with open(destino, "a", encoding="utf-8") as f:
            f.write(f"mudou={'true' if mudou else 'false'}\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arquivo", type=Path, default=ARQUIVO)
    args = ap.parse_args()
    log = configurar_log("corte_campari")
    atual = json.loads(args.arquivo.read_text(encoding="utf-8"))
    if atual["corte"].get("notas_fechadas"):
        log.info("Corte do Campari: todas as notas fechadas em %s. Nada a consultar.", atual["atualizado_em"])
        _saida(False)
        return 0
    M.incluir_agrupadores(C.AGRUPADORES)
    M.AGRUPADORES_CONSULTA = [a["agrupador"] for a in C.AGRUPADORES]
    try:
        novo = atualizar(Consulta(carregar_config()), atual, calendario.agora().isoformat(timespec="seconds"))
    except ErroCorte as erro:
        log.error("Corte do Campari NÃO atualizado: %s", erro)
        _saida(False)
        return 2
    args.arquivo.write_text(texto(novo), encoding="utf-8")
    log.info("Corte do Campari: %s; cobertura %s; notas %s; fechadas: %s", novo["totais"]["empresa"],
             novo["totais_cobertura"]["empresa"], novo["corte"]["notas"], novo["corte"]["notas_fechadas"])
    _saida(True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
