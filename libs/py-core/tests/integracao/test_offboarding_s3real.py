"""KAM-304 contra um SeaweedFS **real**: as chaves fora da forma canonica no off-boarding.

Corre-a o `infra/storage/contrato.py` (`--so py`), com o servidor descartavel e
as variaveis de ambiente dele; sem elas **falha**, como a bateria de contrato ao
lado. Nao corre no *gate* 4: esta pasta nao tem `__init__.py`.

O que mede, no servidor: a purga do tenant A apaga os objectos canonicos e os
fora da forma do prefixo dele e conta-os a parte; a exportacao regista os fora
da forma no manifesto e o resto do pacote sai; e o tenant B — com um objecto
fora da forma tambem — fica intacto.

Os objectos fora da forma escrevem-se com um `PUT` assinado directo, porque a
guarda recusa-os no `put`: e a unica forma de os ter no servidor.
"""

from __future__ import annotations

import io
import json
import os
import sys
import unittest
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import test_offboarding as apoio  # noqa: E402

from kamba_core.offboarding import exportar, purgar  # noqa: E402
from kamba_core.offboarding.exportacao import RAZAO_FORA_DA_FORMA  # noqa: E402
from kamba_core.offboarding.purga import (  # noqa: E402
    UNIDADE_DO_STO,
    UNIDADE_DO_STO_FORA_DA_FORMA,
)
from kamba_core.secrets import EnvSecretProvider  # noqa: E402
from kamba_core.storage import Ctx, ObjectMeta, criar_storage_s3, ler_config, nova_chave  # noqa: E402
from kamba_core.storage.guarda import apagar_fora_da_forma, tem_a_forma_canonica  # noqa: E402
from kamba_core.storage.s3 import PedidoHttp, transporte_por_http  # noqa: E402
from kamba_core.storage.sigv4 import Credenciais, assinar_pedido  # noqa: E402

AMBIENTE = os.environ.get("KAMBA_ENV", "dev")
CONFIG = ler_config(ambiente=AMBIENTE)
COFRE = EnvSecretProvider(ambiente=AMBIENTE)


def _pedido(metodo: str, chave: str | None, corpo: bytes = b"") -> int:
    url = f"{CONFIG.endpoint}/{CONFIG.bucket}" + ("" if chave is None else f"/{quote(chave, safe='/')}")
    cabecalhos = assinar_pedido(
        metodo=metodo,
        url=url,
        corpo=corpo,
        credenciais=Credenciais(
            COFRE.get("storage_access_key_id"),
            COFRE.get("storage_secret_access_key"),
        ),
        regiao=CONFIG.regiao,
        agora=datetime.now(UTC),
    )
    del cabecalhos["host"]
    resposta = transporte_por_http(60)(PedidoHttp(metodo, url, cabecalhos, corpo))
    b"".join(resposta.corpo)
    return resposta.estado


def setUpModule() -> None:  # noqa: N802 - nome do unittest
    # 409: ja existe (a bateria de contrato ao lado cria-o).
    estado = _pedido("PUT", None)
    if estado not in (200, 409):
        raise AssertionError(f"criar o bucket devolveu HTTP {estado}")


class ChavesForaDaFormaNoServidorReal(unittest.TestCase):
    def setUp(self) -> None:
        # Tenants novos em cada corrida: o servidor pode ter restos de outra.
        self.a = str(uuid.uuid4())
        self.b = str(uuid.uuid4())
        self.sto = criar_storage_s3(config=CONFIG, secrets=COFRE)
        # As tres ultimas: caracteres que a forma nao tem e a credencial do painel nao
        # impede (KAM-252), um `%2e%2e` que, num servidor que descodificasse duas
        # vezes, apontava para o objecto de B, e uma barra invertida — que o
        # SeaweedFS 4.48 guarda como `/` (medido), e por isso a via estreita conta
        # `\` como separador ao recusar `.` e `..`.
        self.fora_de_a = (f"t/{self.a}/solto.bin", f"t/{self.a}/foto/2026/13/x",
                          f"t/{self.a}/Foto/X.JPG",
                          f"t/{self.a}/media_imagem/2026/12/com espaço+~(x)",
                          f"t/{self.a}/%2e%2e/%2e%2e/t/{self.b}/solto.bin",
                          "t/" + self.a + "/com\\barra")
        # Como o servidor as lista.
        self.listadas_de_a = [k.replace(chr(92), "/") for k in self.fora_de_a]
        self.fora_de_b = f"t/{self.b}/solto.bin"
        for chave in (*self.fora_de_a, self.fora_de_b):
            self.assertEqual(_pedido("PUT", chave, b"fora"), 200, chave)
        for tenant in (self.a, self.b):
            ctx = Ctx(tenant)
            self.sto.put(ctx, nova_chave(ctx, "foto", apoio.D0), b"canonica",
                         ObjectMeta("image/jpeg", "foto", apoio.D0 + timedelta(days=400)))

    def tearDown(self) -> None:
        # Limpa o que o ensaio deixou do tenant B (e de A, se falhou a meio).
        for tenant in (self.a, self.b):
            ctx = Ctx(tenant)
            for ref in self.sto.list(ctx, f"t/{tenant}/"):
                if tem_a_forma_canonica(ref.key):
                    self.sto.delete(ctx, ref)
                else:
                    apagar_fora_da_forma(self.sto, ctx, ref)

    def test_a_exportacao_e_a_purga_tratam_as_fora_da_forma_e_b_fica_intacto(self) -> None:
        a, b = self.a, self.b
        base = apoio.BaseFalsa({a: apoio.com_telefones(self.sto, a, apoio.fases(pendentes="concluida"))})
        r = exportar(lambda: apoio.Ligacao(base), lambda: apoio.Ligacao(base), a, self.sto,
                     apoio.D0 + timedelta(days=2))
        self.assertEqual(
            [i for i in r["manifesto"]["indisponiveis"] if i["coleccao"].startswith("objectos/")],
            [{"coleccao": f"objectos/{k}", "razao": RAZAO_FORA_DA_FORMA} for k in sorted(self.listadas_de_a)])
        self.assertEqual(base.fases[a]["exportacao"].resultado["objectos_fora_da_forma"], 6)
        pacote = b"".join(self.sto.get(Ctx(a), r["ref"]))
        with zipfile.ZipFile(io.BytesIO(pacote)) as z:
            listados = {f["chave"] for f in json.loads(z.read("ficheiros.json"))["linhas"]}
            self.assertTrue(set(self.listadas_de_a) <= listados)
            self.assertFalse(any(n.startswith(f"t/{b}/") or n.startswith(f"objectos/t/{b}/")
                             for n in [*z.namelist(), *listados]), "nada de B no pacote de A")

        for fase in ("canal", "revogacao"):
            base.fases[a][fase] = apoio.LinhaDaFase(fase, "concluida", base.fases[a][fase].prazo_at, {})
        purgar(lambda: apoio.Ligacao(base), a, apoio.D0 + timedelta(days=31),
               apagar_contactos=lambda t: 0, armazenamento=self.sto)
        self.assertEqual(self.sto.list(Ctx(a), f"t/{a}/"), [], "o prefixo de A fica vazio")
        self.assertEqual(base.fases[a]["purga"].estado, "concluida")
        linhas = sorted((p[2], p[5], p[8]) for p in base.purge_log if p[2].startswith("sto."))
        # Canonicos: a foto, o objecto dos telefones e o pacote.
        self.assertEqual(linhas, [(UNIDADE_DO_STO, "ok", 3), (UNIDADE_DO_STO_FORA_DA_FORMA, "ok", 6)])
        # Adversarial: o tenant B fica com os dois, o fora da forma incluido.
        de_b = sorted(str(ref.key) for ref in self.sto.list(Ctx(b), f"t/{b}/"))
        self.assertEqual(len(de_b), 2)
        self.assertIn(self.fora_de_b, de_b)


if __name__ == "__main__":
    unittest.main()
