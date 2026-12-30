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
| as opcoes abertas (KAM-458) sao as da ultima resposta entregue desta conversa | o `SQL_OPCOES_ABERTAS` corre com o papel da aplicacao |

As recusas da base provam-se com SQL directo, sem a guarda Python
(`linhas_da_lista`), que recusa antes de chegar aqui.
"""

from __future__ import annotations

import json

import tests_agr.test_agent_replies as resposta_do_agr
from tests.base import PRIVILEGIO_INSUFICIENTE, VIOLACAO_DE_CHECK, sqlstate

# O `tests_agr.base` poe o `services/agr/src` no caminho, e por isso vem antes.
from kamba_agr import saida  # noqa: E402
from kamba_agr.opcoes_abertas import SQL_OPCOES_ABERTAS, SQL_ULTIMA_RESPOSTA  # noqa: E402
from kamba_agr.saidas_do_ecra import so_de_saida  # noqa: E402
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


class TestOpcoesAbertas(resposta_do_agr.ComSaida):
    """KAM-458: o que o cliente tem no ecra, lido da base com o papel da aplicacao."""

    def _abertas(self, turno: str = "wamid.novo", prazo_s: float = 1800) -> list[str] | None:
        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(
                SQL_OPCOES_ABERTAS, (self.tenant, self.conversa.conversation_id, prazo_s, f"{turno}:")
            )
            linha = cursor.fetchone()
        return None if linha is None or not linha[2] else [l["id"] for l in (linha[1] or linha[0])]

    def _entregar(self, chave: str) -> None:
        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(
                "UPDATE platform.agent_replies SET entregue_at = now() WHERE tenant_id = %s AND chave = %s",
                (self.tenant, chave),
            )

    def _ultima(self, turno: str = "wamid.novo") -> list[str] | None:
        with tenant_guard.tx(self.app, self.tenant) as cursor:
            cursor.execute(
                SQL_ULTIMA_RESPOSTA, (self.tenant, self.conversa.conversation_id, 1800, f"{turno}:")
            )
            linha = cursor.fetchone()
        return None if linha is None or not linha[1] else [b["id"] for b in linha[0]]

    def test_a_ultima_resposta_e_a_ultima_que_saiu_com_ou_sem_botoes(self) -> None:
        """KAM-399: um «sim» so cancela se a pergunta ainda e a ultima mensagem que o cliente leu."""
        self.assertIsNone(self._ultima())
        self.emitir(chave="wamid.a:0", botoes=("falar_com_humano",))
        self.assertIsNone(self._ultima(), "por entregar")
        self._entregar("wamid.a:0")
        self.assertEqual(self._ultima(), ["falar_com_humano"])
        self.assertIsNone(self._ultima(turno="wamid.a"))
        # Um colega, ou o dono do telefone dele, escreveu depois da pergunta.
        for quando, visto in (("interval '1 hour'", None), ("interval '-1 hour'", ["falar_com_humano"])):
            self.semente.execute(
                f"UPDATE platform.conversations SET last_human_activity_at = now() + {quando} WHERE id = %s",
                (self.conversa.conversation_id,),
            )
            self.assertEqual(self._ultima(), visto)
        # Um aviso sem botoes tambem e a ultima, e as opcoes de antes ja nao contam para o «sim».
        self.emitir(chave="evento:1", botoes=())
        self._entregar("evento:1")
        self.assertEqual(self._ultima(), [])
        self.assertEqual(self._abertas(), ["falar_com_humano"])

    def test_so_conta_a_que_foi_entregue_e_nunca_a_deste_turno(self) -> None:
        self.emitir(chave="wamid.a:0", lista=LINHAS)
        self.assertIsNone(self._abertas())
        self._entregar("wamid.a:0")
        self.assertEqual(self._abertas(), ["opt:SKU-100", "opt:SKU-200"])
        self.assertIsNone(self._abertas(turno="wamid.a"))
        self.emitir(chave="wamid.b:0", botoes=("falar_com_humano",))
        self.assertIsNone(self._abertas(), "a ultima esta por entregar, e a de antes ja nao e essa")
        self._entregar("wamid.b:0")
        self.assertEqual(self._abertas(), ["falar_com_humano"])
        self.assertIsNone(self._abertas(prazo_s=0))

    def test_a_resposta_a_uma_imagem_nao_tapa_a_lista(self) -> None:
        """KAM-384: «o segundo», depois de uma foto, continua a ser o segundo da lista."""
        self.emitir(chave="wamid.a:0", lista=LINHAS)
        self._entregar("wamid.a:0")
        self.emitir(chave="wamid.b:0", botoes=("img:procurar", "falar_com_humano"))
        self._entregar("wamid.b:0")
        self.assertEqual(self._abertas(), ["opt:SKU-100", "opt:SKU-200"])

    def _em_lista(self, chave: str) -> list[dict[str, str]]:
        self.semente.execute("SELECT lista FROM platform.agent_replies WHERE tenant_id = %s AND chave = %s", (self.tenant, chave))
        return self.semente.fetchone()[0]

    def test_um_ecra_so_de_saidas_nao_tapa_a_lista(self) -> None:
        """KAM-599: «o segundo», depois de «onde fica a loja?», continua a ser o segundo da lista."""
        casos = [
            (f"cart:abrir:{self.tenant}", "falar_com_humano"), ("menu:pedido", "falar_com_humano"),
            ("menu:ver", "falar_com_humano"), ("falar_com_humano",), ("falar_com_humano", "menu:ver"),
            ("menu:ver", "falar_com_humano", "menu:pedido"), ("cart:abrir:c1",),
        ]
        for n, botoes in enumerate(casos):
            with self.subTest(botoes=botoes):
                self.emitir(chave=f"wamid.l{n}:0", lista=LINHAS)
                self._entregar(f"wamid.l{n}:0")
                self.emitir(chave=f"wamid.s{n}:0", botoes=botoes)
                self._entregar(f"wamid.s{n}:0")
                da_lista = ["opt:SKU-100", "opt:SKU-200"]
                self.assertEqual(self._abertas(), da_lista if so_de_saida(botoes) else list(botoes))
        # Com um texto comprido, os botoes gravam-se como lista.
        self.emitir(chave="wamid.l:0", lista=LINHAS)
        self._entregar("wamid.l:0")
        self.emitir(chave="wamid.s:0", texto="x" * 1025, botoes=("menu:ver", "falar_com_humano"))
        self._entregar("wamid.s:0")
        self.assertEqual([l["id"] for l in self._em_lista("wamid.s:0")], ["menu:ver", "falar_com_humano"])
        self.assertEqual(self._abertas(), da_lista)
        self.assertEqual([so_de_saida(b) for b in casos], [True, True, True, False, False, False, False])

    def test_uma_resposta_sem_opcoes_nao_apaga_as_de_antes(self) -> None:
        self.emitir(chave="wamid.a:0", lista=LINHAS)
        self._entregar("wamid.a:0")
        self.emitir(chave="wamid.b:0")
        self._entregar("wamid.b:0")
        self.assertEqual(self._abertas(), ["opt:SKU-100", "opt:SKU-200"])
