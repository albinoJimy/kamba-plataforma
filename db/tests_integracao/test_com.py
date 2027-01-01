"""O COM como processo (`services/com/src/server.ts`) contra a base real.

O `tests_entrada` do gate 8 ja lanca este processo, mas para os criterios do
KAM-279 (o circuito da paga) e do screening: o 8 prova esses criterios, e tira-los
de la mudava o criterio de um gate que bloqueia. Aqui o COM entra na lista
uniforme do gate 5 com a ida mais barata pela API interna que le a base: o
`/internal/list-offers`, com o contexto do *tenant* posto pela ligacao
`kamba_app` (RLS `FORCE`).

A oferta semeia-se pelo administrador, como o comando da loja de `staging` a
escreve; uma lista vazia nao distinguia «leu a base» de «nao leu nada».
"""

from __future__ import annotations

import json
import secrets
import subprocess
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import ligacao
from tests import factories
from tests_entrada import node
from tests_integracao.base import (
    ComServico,
    chave_de_32,
    json_de,
    pedir,
    porta_livre,
    url_da_base,
)

CREDENCIAL = f"gate5-com-{secrets.token_hex(12)}"

#: A primeira definicao da loja (KAM-425).
DEFINICAO = "atendimento.silencio_dono_min"


class TestOComContraABase(ComServico):
    SERVICO = "com"

    @classmethod
    def arrancar(cls) -> None:
        cls.porta = porta_livre()
        cls.com = node.lancar(
            "services/com",
            "src/server.ts",
            {
                "KAMBA_ENV": "dev",
                "KAMBA_COM_DB_URL": url_da_base("app"),
                # `<kid>:<base64 de 32 octetos>`: o `lerSegredo` de `orders/intents.ts`
                # recusa o arranque com outra forma.
                "KAMBA_SECRET_SEGREDO_INTENTS": f"v1:{chave_de_32()}",
                "KAMBA_SECRET_COM_INTERNAL_TOKEN": CREDENCIAL,
                "KAMBA_DEFINICOES_DA_LOJA": "ligada",
                "PORT": str(cls.porta),
                "HOST": "127.0.0.1",
            },
            "com",
            porta=cls.porta,
        )
        cls.processos.append(cls.com)
        cls.esperar_que_responda(cls.com, cls.porta)

    def _listar(self, tenant: str, credencial: str = CREDENCIAL) -> tuple[int, dict]:
        return self._chamar("/internal/list-offers", tenant, credencial=credencial)

    def _chamar(
        self, rota: str, tenant: str, actor: str = "agente", credencial: str = CREDENCIAL, **campos: object
    ) -> tuple[int, dict]:
        corpo = json.dumps(
            {"actor": {"kind": actor, "id": "gate5"}, "trace_id": uuid.uuid4().hex, **campos}
        ).encode()
        codigo, resposta = pedir(
            "POST",
            self.porta,
            rota,
            corpo=corpo,
            cabecalhos={
                "content-type": "application/json",
                "x-kamba-interno": credencial,
                "x-kamba-tenant": tenant,
            },
        )
        return codigo, json_de(resposta)

    def test_o_healthz_cumpre_o_contrato(self) -> None:
        self.assertHealthzConforme(self.porta)

    def test_a_lista_de_ofertas_le_a_base_no_contexto_do_tenant(self) -> None:
        cursor = self.cursor()
        tenant = factories.tenant(cursor)
        outro = factories.tenant(cursor)
        sku = f"gate5-{secrets.token_hex(4)}"
        for dono in (tenant, outro):
            cursor.execute(
                "INSERT INTO platform.offer_terms "
                "       (tenant_id, sku, nome, preco_tipo, preco_minor, currency, "
                "        preco_atualizado_at, stock_modo, stock_quantidade, estado) "
                "VALUES (%s, %s, 'Produto de ensaio', 'fixo', 1000, 'AOA', now(), "
                "        'garantido', 3, 'publicado')",
                (dono, sku if dono == tenant else f"{sku}-outro"),
            )
        codigo, resposta = self._listar(tenant)
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        skus = sorted(item["sku"] for item in resposta["valor"]["itens"])
        # So a do tenant pedido. O que isto mede e o contexto posto pela ligacao:
        # com `FORCE` e sem contexto viriam zero linhas. A oferta do outro fica de
        # fora tambem pelo `WHERE tenant_id` da consulta, e por isso esta linha
        # nao prova a RLS por si — prova-a o `tests_ten` do gate 6.
        self.assertEqual(skus, [sku])

    def _alterar(self, tenant: str, valor: int | None, versao: int, actor: str = "dono") -> tuple[int, dict]:
        return self._chamar("/internal/update-store-setting", tenant, actor, chave=DEFINICAO, valor=valor, versao=versao)

    def test_a_definicao_da_loja_grava_se_audita_se_e_nao_passa_para_outra(self) -> None:
        """KAM-425: a escrita real, o conflito, a reposicao, e o registo de quem mudou."""
        cursor = self.cursor()
        tenant, outro = factories.tenant(cursor), factories.tenant(cursor)
        codigo, resposta = self._alterar(tenant, 60, 0)
        self.assertEqual(codigo, 200, f"{resposta}{self.com.diagnostico()}")
        self.assertEqual(resposta["valor"], {
            "chave": DEFINICAO, "valor": 60, "versao": 1, "daLoja": True, "foraDoCatalogo": False,
        })
        codigo, resposta = self._alterar(tenant, 90, 0)
        self.assertEqual((codigo, resposta["valor"]["valor"]), (409, 60))
        self.assertEqual(self._alterar(tenant, 90, 1, actor="agente")[0], 400)
        self.assertEqual(self._alterar(tenant, None, 1)[0], 200)
        for quem, esperado in ((tenant, (30, 2, False)), (outro, (30, 0, False))):
            itens = self._chamar("/internal/store-settings", quem)[1]["valor"]["itens"]
            [item] = [i for i in itens if i["chave"] == DEFINICAO]
            self.assertEqual((item["valor"], item["versao"], item["daLoja"]), esperado)
        cursor.execute(
            "SELECT s.versao, s.valor, s.actor_type, s.actor_id, a.actor_id "
            "  FROM platform.tenant_settings s "
            "  JOIN platform.audit_log a ON a.tenant_id = s.tenant_id AND a.action = 'settings.update' "
            "       AND a.entity_id = s.chave || ':' || s.versao "
            " WHERE s.tenant_id = %s ORDER BY s.versao",
            (tenant,),
        )
        self.assertEqual(
            [tuple(linha) for linha in cursor.fetchall()],
            [(1, 60, "owner", "gate5", "gate5"), (2, None, "owner", "gate5", "gate5")],
        )

    def test_quem_perde_a_corrida_recebe_o_valor_de_quem_ganhou(self) -> None:
        """KAM-425: o COM leu a versao 0 e so grava depois de outra gravacao ter entrado.

        A corrida e forcada: a outra gravacao fica por confirmar, espera-se que o COM fique
        parado na tranca dela (`pg_stat_activity`), e so entao se confirma.
        """
        cursor = self.cursor()
        tenant = factories.tenant(cursor)
        with ligacao.ligar("admin") as outra, ThreadPoolExecutor(max_workers=1) as ex:
            outra.cursor().execute(
                "INSERT INTO platform.tenant_settings (tenant_id, chave, versao, valor, actor_type, actor_id) "
                "VALUES (%s, %s, 1, '60', 'owner', 'outra')",
                (tenant, DEFINICAO),
            )
            pedido = ex.submit(self._alterar, tenant, 90, 0)
            fim = time.monotonic() + 10
            parado = False
            while not parado and time.monotonic() < fim:
                cursor.execute(
                    "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                    "AND wait_event_type = 'Lock' AND query LIKE '%INSERT INTO platform.tenant_settings%'"
                )
                parado = cursor.fetchone()[0] == 1
                time.sleep(0.02)
            outra.commit()
            codigo, resposta = pedido.result()
        self.assertTrue(parado, "o COM nao chegou a esperar: a corrida nao aconteceu")
        self.assertEqual((codigo, resposta["valor"]["valor"], resposta["valor"]["versao"]), (409, 60, 1))

    def test_sem_a_credencial_interna_responde_401(self) -> None:
        codigo, _ = self._listar(str(uuid.uuid4()), credencial="errada")
        self.assertEqual(codigo, 401)


class TestPortasDoEnsaio(unittest.TestCase):
    """As portas que o ensaio sorteia, contra a lista das que o `fetch` do Node recusa.

    A 10080 saiu da gama depois de um 503 do painel no PR 849, que um COM nessa porta reproduz igual. A lista e do Node, e
    nao nossa: por isso pergunta-se-lhe, porta a porta (3 s).
    """

    GUIAO = """
const recusadas = [];
for (let porta = 10000; porta < 30000; porta++) {
  const causa = await fetch(`http://127.0.0.1:${porta}/`).then(() => "", (e) => e.cause?.message ?? "");
  if (causa === "bad port") recusadas.push(porta);
}
console.log(JSON.stringify(recusadas));
"""

    def test_o_sorteio_nao_da_uma_porta_que_o_fetch_recusa(self) -> None:
        comando = ["docker", "run", "--rm", node.IMAGEM_NODE, "node"] if node.na_rede() else ["node"]
        feito = subprocess.run(
            [*comando, "--input-type=module", "--eval", self.GUIAO], capture_output=True, text=True, timeout=120, check=True
        )
        recusadas = json.loads(feito.stdout)
        self.assertIn(10080, recusadas, "o guiao deixou de ver a recusa")
        self.assertEqual([p for p in recusadas if p >= node.PRIMEIRA_PORTA], [])
        # A mais baixa que o sorteio da, sem ocupar porta nenhuma.
        with mock.patch.object(node.secrets, "randbelow", return_value=0), mock.patch.object(node.socket, "socket"):
            self.assertEqual(porta_livre(), node.PRIMEIRA_PORTA)
