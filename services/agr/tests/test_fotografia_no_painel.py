"""A rota da fotografia nova de um produto (KAM-614), sem visao nem armazenamento.

As regras da imagem medem-se em `libs/py-core/tests/test_fotografia_do_produto.py`.
"""

from __future__ import annotations

import asyncio
import base64
import json
import threading
import unittest
import uuid
from typing import Any

from apoio import pedir
from k3s_staging.foto_do_produto import DESENHO
from kamba_agr.app import create_app
from kamba_agr.catalogo.descodificador import DescodificadorPillow
from kamba_agr.catalogo.fonte import BYTES_MAXIMOS
from kamba_agr.tls import fotografia_no_painel as fp
from kamba_core.catalogo.exif import limpar_metadados
from kamba_core.catalogo.fotografia import FotoPorConferir, FotoRecusada
from kamba_core.catalogo.imagem import analisar

A = "11111111-1111-4111-8111-111111111111"
B = "22222222-2222-4222-8222-222222222222"
ENVIO = "7c1d5e3a-2b4f-4a6c-8d0e-1f2a3b4c5d6e"
CREDENCIAL = "credencial do painel de ensaio"


class Servico:
    def __init__(self, erro: Exception | None = None) -> None:
        self.erro, self.pedidos = erro, []

    def preparar(self, tenant_id: str, corpo: bytes, envio: str, sku: str, *, sintetica: bool) -> str:
        self.pedidos.append((tenant_id, corpo, envio, sku))
        self.sinteticas = [*getattr(self, "sinteticas", []), sintetica]
        if self.erro is not None:
            raise self.erro
        return f"t/{tenant_id}/produto/2026/12/{envio}"


def enviar(painel: Any, corpo: bytes = b"imagem", **cabecalhos: str) -> tuple[int, dict[str, Any], list[str]]:
    avisos: list[str] = []
    app = create_app(rotas_internas=fp.rotas(lambda: CREDENCIAL, painel, avisos.append))
    com = {"x-kamba-interno": CREDENCIAL, "x-kamba-tenant": A, "idempotency-key": ENVIO, "x-kamba-sku": "Camisa%20%C3%A9%2F1"}
    com |= {nome.replace("_", "-"): valor for nome, valor in cabecalhos.items()}
    estado, _, cru = asyncio.run(pedir(app, fp.ROTA, "POST", corpo, com))
    return estado, json.loads(cru), avisos


class TestAFotografiaNoPainel(unittest.TestCase):
    def test_a_loja_o_envio_e_os_octetos_chegam_como_vieram(self) -> None:
        servico = Servico()
        estado, corpo, _ = enviar(fp.FotografiaNoPainel(servico))
        self.assertEqual((estado, corpo), (200, {"outcome": "guardada", "foto_ref": f"t/{A}/produto/2026/12/{ENVIO}"}))
        self.assertEqual(servico.pedidos, [(A, b"imagem", ENVIO, "Camisa é/1")])

    def test_sem_a_credencial_do_painel_nada_se_confere(self) -> None:
        servico = Servico()
        for credencial in ("", "outra"):
            self.assertEqual(enviar(fp.FotografiaNoPainel(servico), x_kamba_interno=credencial)[0], 401)
        self.assertEqual(servico.pedidos, [])

    def test_o_que_nao_tem_forma_recusa_se(self) -> None:
        servico = Servico()
        painel = fp.FotografiaNoPainel(servico)
        self.assertEqual(enviar(painel, x_kamba_tenant="loja")[0], 400)
        for envio in ("", "../../x", ENVIO.replace("4a6c", "1a6c")):
            self.assertEqual(enviar(painel, idempotency_key=envio)[0], 400)
        for sku in ("", "x" * 201):
            self.assertEqual(enviar(painel, x_kamba_sku=sku)[0], 400)
        self.assertEqual(enviar(painel, b"")[0], 400)
        self.assertEqual(enviar(painel, b"x" * (BYTES_MAXIMOS + 1))[0], 413)
        self.assertEqual(servico.pedidos, [])
        self.assertEqual(enviar(painel, b"x" * BYTES_MAXIMOS)[0], 200)

    def test_fora_de_prod_so_o_desenho_de_ensaio_e_sintetico(self) -> None:
        desenho = base64.b64decode(DESENHO)
        servico = Servico()
        painel = fp.FotografiaNoPainel(servico)
        for corpo in (desenho, desenho + b"\0", b"imagem"):
            enviar(painel, corpo, sintetica="true")
        self.assertEqual(servico.sinteticas, [True, False, False])
        analise = analisar(DescodificadorPillow().cinzento(limpar_metadados(desenho)))
        self.assertIsNone(analise.motivo_de_recusa, "o desenho passa na qualidade")

    def test_desligada_nao_finge(self) -> None:
        self.assertEqual(enviar(None)[:2], (503, {"outcome": "painel_por_ligar"}))

    def test_recusada_nao_e_o_mesmo_que_por_conferir(self) -> None:
        self.assertEqual(
            enviar(fp.FotografiaNoPainel(Servico(FotoRecusada("com_preco")))), (200, {"outcome": "recusada", "motivo": "com_preco"}, []))
        self.assertEqual(
            enviar(fp.FotografiaNoPainel(Servico(FotoPorConferir("foto_por_ler")))),
            (503, {"outcome": "por_conferir", "motivo": "foto_por_ler"}, ["foto_por_ler"]))
        estado, corpo, avisos = enviar(fp.FotografiaNoPainel(Servico(OSError("t/segredo"))))
        self.assertEqual((estado, avisos), (503, ["OSError"]))
        self.assertNotIn("segredo", json.dumps(corpo))

    def test_o_tecto_por_hora_e_de_cada_loja(self) -> None:
        agora = [0.0]
        painel = fp.FotografiaNoPainel(Servico(FotoRecusada("com_preco")), relogio=lambda: agora[0])
        estados = [enviar(painel)[0] for _ in range(fp.ENVIOS_POR_HORA + 1)]
        self.assertEqual(estados, [200] * fp.ENVIOS_POR_HORA + [429])
        self.assertEqual(enviar(painel, x_kamba_tenant=B)[0], 200)
        agora[0] = 3600.0
        self.assertEqual(enviar(painel)[0], 200)

    def test_um_envio_de_cada_vez_por_loja(self) -> None:
        solta = threading.Event()

        class Lento(Servico):
            def preparar(self, tenant_id: str, corpo: bytes, envio: str, sku: str, *, sintetica: bool) -> str:
                solta.wait(5)
                return super().preparar(tenant_id, corpo, envio, sku, sintetica=sintetica)

        async def dois() -> list[Any]:
            painel = fp.FotografiaNoPainel(Lento())
            primeiro = asyncio.create_task(painel.preparar(A, b"1", ENVIO, "S"))
            await asyncio.sleep(0)
            segundo = await painel.preparar(A, b"2", str(uuid.uuid4()), "S")
            solta.set()
            return [segundo, await primeiro is not None, await painel.preparar(A, b"3", ENVIO, "S") is not None]

        self.assertEqual(asyncio.run(dois()), [None, True, True])


if __name__ == "__main__":
    unittest.main()
