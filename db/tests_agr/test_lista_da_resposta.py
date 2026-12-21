"""A lista da resposta do AGR contra o PostgreSQL (KAM-375, revisao `0106`).

O que os duplos de `services/agr/tests/test_saida.py` nao provam, e so a base
diz:

| Propriedade | Porque precisa da base |
|---|---|
| a resposta com lista grava as linhas e o titulo, e emite um evento sem elas | o `SQL_INSERIR_COM_LISTA` e a `evt_emitir`, na mesma transaccao |
| onze linhas, zero linhas ou um titulo acima de vinte recusam | o `agent_replies_lista_ck` e o `agent_replies_lista_titulo_ck` |
| lista sem titulo, ou titulo sem lista, recusa | o `agent_replies_lista_par_ck` |
| lista com botoes, *template* ou imagem recusa | o `agent_replies_lista_sozinha_ck` |
| o `kamba_app` nao muda a lista de uma resposta emitida | o `UPDATE` por coluna, so o `entregue_at` |

As recusas da base provam-se com SQL directo, sem a guarda Python
(`linhas_da_lista`), que recusa antes de chegar aqui.
"""

from __future__ import annotations

import json

import tests_agr.test_agent_replies as resposta_do_agr
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, sqlstate

# O `tests_agr.base` poe o `services/agr/src` no caminho, e por isso vem antes.
from kamba_agr import saida  # noqa: E402
from kamba_core import tenant_guard  # noqa: E402

LINHAS = (
    {"id": "opt:SKU-100", "titulo": "Camisa Azul", "descricao": "preço sob consulta"},
    {"id": "opt:SKU-200", "titulo": "Vestido de Festa"},
)
ARTE = "t/{tenant}/arte/2026/11/0b1c2d3e-4f50-4617-8a9b-0c1d2e3f4a5b"


def _restricao(excepcao: BaseException) -> str:
    """O nome da restricao de um erro do pg8000 (campo `n` da mensagem do servidor)."""
    for argumento in excepcao.args:
        if isinstance(argumento, dict) and "n" in argumento:
            return str(argumento["n"])
    return ""


class TestListaDaResposta(resposta_do_agr.ComSaida):
    def _listas(self) -> list[tuple]:
        self.semente.execute(
            "SELECT chave, lista, lista_titulo FROM platform.agent_replies "
            "WHERE tenant_id = %s ORDER BY criado_at",
            (self.tenant,),
        )
        return [tuple(linha) for linha in self.semente.fetchall()]

    def test_a_resposta_com_lista_grava_as_linhas_e_emite_uma_vez_sem_elas(self) -> None:
        primeira = self.emitir(chave="lista:1", lista=LINHAS)
        repetida = self.emitir(chave="lista:1", lista=LINHAS)
        self.assertIsNotNone(primeira)
        self.assertIsNone(repetida)
        self.assertEqual(self._listas(), [("lista:1", [dict(l) for l in LINHAS], saida.TITULO_DA_LISTA)])
        eventos = self._eventos()
        self.assertEqual(len(eventos), 1)
        self.assertNotIn("opt:SKU-100", str(eventos[0]))
        self.assertEqual(
            set(eventos[0]["payload"]), {"reply_id", "thread_id", "conversation_id", "contact_id", "canal"}
        )

    def test_dez_linhas_gravam_se(self) -> None:
        dez = tuple({"id": f"qty:{n}", "titulo": str(n)} for n in range(1, 11))
        self.emitir(chave="lista:10", lista=dez)
        self.assertEqual(len(self._listas()[0][1]), 10)

    def test_a_resposta_sem_lista_continua_sem_ela(self) -> None:
        self.emitir()
        self.assertEqual(self._listas(), [("wamid.ensaio:0", None, None)])

    def _inserir(self, colunas: dict[str, object]) -> None:
        c = self.conversa
        base = {
            "tenant_id": self.tenant, "chave": "k:recusa", "contact_id": c.contact_id,
            "conversation_id": c.conversation_id, "canal": "whatsapp", "texto": "ola",
        }
        base.update(colunas)
        nomes = ", ".join(base)
        marcas = ", ".join("%s::jsonb" if n in ("lista", "botoes") else "%s" for n in base)
        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(
                f"INSERT INTO platform.agent_replies ({nomes}) VALUES ({marcas})", tuple(base.values())
            )

    def test_a_base_recusa_o_que_a_meta_recusaria(self) -> None:
        onze = json.dumps([{"id": f"qty:{n}", "titulo": str(n)} for n in range(1, 12)])
        duas = json.dumps(list(LINHAS))
        # Cada caso diz **que** restricao o recusa: so o SQLSTATE deixava uma
        # restricao velha esconder a falta de uma nova.
        casos = {
            "onze linhas": ({"lista": onze, "lista_titulo": "Ver opções"}, "agent_replies_lista_ck"),
            "zero linhas": ({"lista": "[]", "lista_titulo": "Ver opções"}, "agent_replies_lista_ck"),
            "nao e array": ({"lista": '{"id": "opt:A"}', "lista_titulo": "Ver opções"}, "agent_replies_lista_ck"),
            "titulo longo": ({"lista": duas, "lista_titulo": "x" * 21}, "agent_replies_lista_titulo_ck"),
            "titulo vazio": ({"lista": duas, "lista_titulo": ""}, "agent_replies_lista_titulo_ck"),
            "sem titulo": ({"lista": duas}, "agent_replies_lista_par_ck"),
            "titulo sem lista": ({"lista_titulo": "Ver opções"}, "agent_replies_lista_par_ck"),
            "com botoes": (
                {
                    "lista": duas, "lista_titulo": "Ver opções",
                    "botoes": '[{"id": "falar_com_humano", "titulo": "Falar"}]',
                },
                "agent_replies_lista_sozinha_ck",
            ),
            "com template": (
                {"lista": duas, "lista_titulo": "Ver opções", "template_nome": "orcamento_pronto"},
                "agent_replies_lista_sozinha_ck",
            ),
            "com imagem": (
                {"lista": duas, "lista_titulo": "Ver opções", "media_ref": ARTE.format(tenant=self.tenant)},
                "agent_replies_lista_sozinha_ck",
            ),
        }
        for nome, (colunas, restricao) in casos.items():
            with self.subTest(caso=nome):
                with self.assertRaises(Exception) as erro:
                    self._inserir(colunas)
                self.assertEqual(sqlstate(erro.exception), VIOLACAO_DE_CHECK)
                self.assertEqual(_restricao(erro.exception), restricao)
        self.assertEqual(self._listas(), [])

    def test_as_fronteiras_gravam_se(self) -> None:
        """Uma linha e um titulo de vinte letras sao validos: o tecto e inclusivo dos dois lados."""
        uma = json.dumps([{"id": "opt:A", "titulo": "A"}])
        self._inserir({"lista": uma, "lista_titulo": "ç" * 20})
        self.assertEqual(self._listas(), [("k:recusa", [{"id": "opt:A", "titulo": "A"}], "ç" * 20)])

    def test_o_kamba_app_nao_muda_a_lista_de_uma_resposta_emitida(self) -> None:
        self.emitir(chave="lista:1", lista=LINHAS)
        for coluna in ("lista", "lista_titulo"):
            with self.subTest(coluna=coluna):
                with self.assertRaises(Exception) as erro:
                    with tenant_guard.tx(self.app, self.tenant) as cursor:
                        cursor.execute(
                            f"UPDATE platform.agent_replies SET {coluna} = NULL WHERE tenant_id = %s",
                            (self.tenant,),
                        )
                self.assertEqual(sqlstate(erro.exception), PRIVILEGIO_INSUFICIENTE)
        self.assertEqual(len(self._listas()[0][1]), 2)
