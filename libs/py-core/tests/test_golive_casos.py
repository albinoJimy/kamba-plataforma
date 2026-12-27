"""O gate de go-live nas duas linguagens (KAM-442).

A activacao automatica de uma loja e em TypeScript (`packages/core-ts/src/
activacao/golive.ts`) e os semeadores sao em Python (KAM-371). As duas correm os
mesmos casos, os do `policy/golive.casos.json`; o outro lado esta em
`packages/core-ts/tests/golive.test.ts`.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from kamba_core.destinos.golive import (
    DestinoActivo,
    Falta,
    GoLiveNegado,
    avaliar_go_live,
    destinos_do_tenant,
    exigir_go_live,
)
from kamba_core.destinos.porta import TransferenciaNegada

FICHEIRO = json.loads(
    (Path(__file__).resolve().parents[3] / "policy" / "golive.casos.json").read_text("utf-8")
)
TENANT = "11111111-1111-4111-8111-111111111111"


def codigo(falta: Falta) -> str:
    """O codigo do ficheiro, da frase que o `avaliar_go_live` escreve."""
    if falta.especie == "destino":
        return "destino_sem_apd_ref" if "nao tem `apd_ref`" in falta.detalhe else "destino_nao_autorizado"
    if falta.especie == "mapa":
        if falta.detalhe.startswith("sem referencia"):
            return "mapa_em_falta"
        return "mapa_desactualizado" if "nao e a do mapa vivo" in falta.detalhe else "mapa_sem_forma"
    return f"{falta.especie}_em_falta"


class TestCasosDoGoLive(unittest.TestCase):
    def test_ha_casos_das_tres_condicoes_e_de_leitura_ilegivel(self) -> None:
        faltas = {f for c in FICHEIRO["casos"] for f in c.get("faltas", ())}
        self.assertEqual(
            faltas,
            {"destino_nao_autorizado", "destino_sem_apd_ref", "dpa_em_falta", "mapa_em_falta", "mapa_sem_forma",
             "mapa_desactualizado"},
        )
        self.assertTrue(any(c.get("ilegivel") for c in FICHEIRO["casos"]))

    def test_cada_caso_em_cada_ambiente(self) -> None:
        for caso in FICHEIRO["casos"]:
            with self.subTest(caso=caso["nome"]):
                if caso.get("ilegivel"):
                    # Levanta antes de olhar para o ambiente: nenhum activa.
                    with self.assertRaises(TransferenciaNegada):
                        destinos_do_tenant(lambda _t, c=caso: c["destinos"], TENANT)
                    continue
                destinos: tuple[DestinoActivo, ...] = destinos_do_tenant(
                    lambda _t, c=caso: c["destinos"], TENANT
                )
                vivo = caso.get("vivo", FICHEIRO["mapa_vivo"])
                faltas = avaliar_go_live(destinos, caso["dpa"], caso["mapa"], vivo)
                self.assertEqual([codigo(f) for f in faltas], caso["faltas"])
                for ambiente, efeito in FICHEIRO["ambientes"].items():
                    argumentos = (ambiente, TENANT, destinos, caso["dpa"], caso["mapa"], vivo)
                    if faltas and efeito == "recusa":
                        with self.assertRaises(GoLiveNegado, msg=ambiente):
                            exigir_go_live(*argumentos)
                    else:
                        self.assertEqual(len(exigir_go_live(*argumentos)), len(faltas), ambiente)


if __name__ == "__main__":
    unittest.main()
