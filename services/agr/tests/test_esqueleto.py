"""O construtor partilhado do grafo (KAM-373 e KAM-374, padroes P11 e P12 do ADR-L015).

Cada guarda do `_conferir_coerencia` leva um ensaio que a faz levantar: com
tabelas minimas assentes no `ESQUELETO`, e pela ligacao real da vertical (a
colisao do Vendedor esta no `test_degradacao.py`; a contagem, o piso e o
esqueleto aqui). O catalogo dos tipos de no recusa ao carregar, e as arestas
derivadas sao o conjunto que as tabelas escritas a mao davam antes do KAM-374.
"""

from __future__ import annotations

import inspect
import re
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from kamba_agr import esqueleto, grafos
from kamba_agr.esqueleto import (
    ESQUELETO,
    GrafoIncoerenteError,
    TipoDeNo,
    condicionais,
    derivar_arestas,
    montar_grafo,
)
from kamba_agr.verticais import dono, servicos, vendedor
from kamba_agr.verticais.dono import arestas as tabela_do_dono
from kamba_agr.verticais.servicos import arestas as tabela_de_servicos
from kamba_agr.verticais.vendedor import arestas as tabela_do_vendedor
from langgraph.graph import END, START


def _no(_deps: Any) -> Any:
    return lambda _estado: {}


def _tabela(trabalho: tuple[tuple[str, str, str | None], ...], *, nos_a_mais: tuple[str, ...] = (), sem: tuple[Any, ...] = (), reaproveitamento: float = 1.0) -> Any:
    """Uma tabela de arestas minima com a forma das das verticais: o esqueleto, menos `sem`, mais o `trabalho`."""
    lista = tuple(
        SimpleNamespace(de=de, para=para, chave=chave, condicional=chave is not None)
        for de, para, chave in (*sorted(ESQUELETO - set(sem), key=str), *trabalho)
    )
    nos = tuple(dict.fromkeys(n for a in lista for n in (a.de, a.para) if n not in (START, END))) + nos_a_mais
    return SimpleNamespace(NOS=nos, ARESTAS=lista, reaproveitamento=lambda: reaproveitamento)


DEPS = SimpleNamespace(checkpointer=None)
#: A banda de trabalho minima: um no `a` entre o `classify` e o `compose`.
TRABALHO = (("classify", "a", "a"), ("a", "compose", None))
COERENTE = _tabela(TRABALHO)


def _nos(tabela: Any) -> dict[str, Any]:
    return dict.fromkeys(dict.fromkeys(tabela.NOS), _no)


def _encaminhadores(tabela: Any) -> dict[str, Any]:
    return dict.fromkeys(condicionais(tabela.ARESTAS), lambda _estado: "")


class TestAsGuardas(unittest.TestCase):
    def test_tabelas_coerentes_compilam(self) -> None:
        grafo = montar_grafo((_nos(COERENTE),), COERENTE, _encaminhadores(COERENTE), DEPS)
        self.assertEqual(set(grafo.get_graph().nodes) - {START, END}, set(COERENTE.NOS))

    def test_a_colisao_entre_duas_tabelas_de_nos_levanta(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "duas tabelas"):
            montar_grafo((_nos(COERENTE), {"a": _no}), COERENTE, _encaminhadores(COERENTE), DEPS)

    def test_um_nome_repetido_no_NOS_levanta_pela_contagem(self) -> None:
        """Os conjuntos batem; so a contagem ve a repeticao."""
        repetido = _tabela(TRABALHO, nos_a_mais=("a",))
        with self.assertRaisesRegex(GrafoIncoerenteError, "nome repetido"):
            montar_grafo((_nos(repetido),), repetido, _encaminhadores(repetido), DEPS)

    def test_um_no_sem_funcao_levanta(self) -> None:
        nos = _nos(COERENTE)
        del nos["a"]
        with self.assertRaisesRegex(GrafoIncoerenteError, "nos sem funcao"):
            montar_grafo((nos,), COERENTE, _encaminhadores(COERENTE), DEPS)

    def test_uma_aresta_para_um_no_que_nao_existe_levanta(self) -> None:
        fantasma = _tabela((*TRABALHO, ("a", "b", None)))
        fantasma.NOS = COERENTE.NOS  # o `b` so existe na aresta
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao existem"):
            montar_grafo((_nos(COERENTE),), fantasma, _encaminhadores(fantasma), DEPS)

    def test_uma_aresta_do_esqueleto_em_falta_levanta(self) -> None:
        sem_retry = _tabela(TRABALHO, sem=(("validate", "compose", "retry"),))
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao casa com o esqueleto"):
            montar_grafo((_nos(sem_retry),), sem_retry, _encaminhadores(sem_retry), DEPS)

    def test_uma_saida_a_mais_de_um_no_do_esqueleto_levanta(self) -> None:
        """O esqueleto e o que sai dos seus nos, para onde quer que va."""
        desvio = _tabela((*TRABALHO, ("guard_out", "a", "desvio")))
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao casa com o esqueleto"):
            montar_grafo((_nos(desvio),), desvio, _encaminhadores(desvio), DEPS)

    def test_um_no_condicional_sem_encaminhador_levanta(self) -> None:
        encaminhadores = _encaminhadores(COERENTE)
        del encaminhadores["classify"]
        with self.assertRaisesRegex(GrafoIncoerenteError, "sem encaminhador"):
            montar_grafo((_nos(COERENTE),), COERENTE, encaminhadores, DEPS)

    def test_um_no_sem_saida_levanta(self) -> None:
        """Um nome repetido no literal do `TRABALHO` perde um no, e o no fica sem saida."""
        sem_saida = _tabela(TRABALHO, nos_a_mais=("b",))
        with self.assertRaisesRegex(GrafoIncoerenteError, "sem aresta de saida: \\['b'\\]"):
            montar_grafo((_nos(sem_saida),), sem_saida, _encaminhadores(sem_saida), DEPS)

    def test_o_piso_recusa_abaixo_e_aceita_no_piso(self) -> None:
        abaixo = _tabela(TRABALHO, reaproveitamento=0.69)
        with self.assertRaisesRegex(GrafoIncoerenteError, "21.4"):
            montar_grafo((_nos(abaixo),), abaixo, _encaminhadores(abaixo), DEPS, piso=0.70)
        no_piso = _tabela(TRABALHO, reaproveitamento=0.70)
        montar_grafo((_nos(no_piso),), no_piso, _encaminhadores(no_piso), DEPS, piso=0.70)
        # Sem piso declarado nao se mede: o reaproveitamento e da vertical.
        montar_grafo((_nos(abaixo),), abaixo, _encaminhadores(abaixo), DEPS)


class TestPelasVerticais(unittest.TestCase):
    """As guardas chegam a cada vertical pela ligacao real do `build_graph`."""

    def _deps(self, modulo: Any) -> Any:
        return modulo.Dependencias(tools=None, saida=grafos.SaidaPorLigar())

    def test_os_tres_grafos_compilam_com_as_arestas_da_tabela(self) -> None:
        for modulo, tabela in ((vendedor, tabela_do_vendedor), (servicos, tabela_de_servicos), (dono, tabela_do_dono)):
            with self.subTest(vertical=modulo.__name__):
                compilado = modulo.build_graph(self._deps(modulo))
                self.assertEqual(tabela.pares_do_compilado(compilado), tabela.pares())

    def test_a_contagem_morde_em_servicos(self) -> None:
        repetido = (*tabela_de_servicos.NOS, "compose")
        with mock.patch.object(tabela_de_servicos, "NOS", repetido):
            with self.assertRaisesRegex(servicos.GrafoIncoerenteError, "nome repetido"):
                servicos.build_graph(self._deps(servicos))

    def test_o_piso_do_21_4_morde_no_arranque_do_dono(self) -> None:
        with mock.patch.object(tabela_do_dono, "REAPROVEITAMENTO_MINIMO", 0.99):
            with self.assertRaisesRegex(dono.GrafoIncoerenteError, "21.4"):
                dono.build_graph(self._deps(dono))

    def test_o_esqueleto_morde_pela_tabela_real(self) -> None:
        sem_retry = tuple(a for a in tabela_do_dono.ARESTAS if (a.de, a.para) != ("validate", "compose"))
        with mock.patch.object(tabela_do_dono, "ARESTAS", sem_retry):
            with self.assertRaisesRegex(dono.GrafoIncoerenteError, "nao casa com o esqueleto"):
                dono.build_graph(self._deps(dono))

    def test_o_erro_e_um_so_nas_tres(self) -> None:
        self.assertIs(vendedor.GrafoIncoerenteError, GrafoIncoerenteError)
        self.assertIs(servicos.GrafoIncoerenteError, GrafoIncoerenteError)
        self.assertIs(dono.GrafoIncoerenteError, GrafoIncoerenteError)


#: As arestas `(de, para, chave)` das tres tabelas escritas a mao, lidas do grafo
#: compilado antes do KAM-374 (`1cf7766a`). As derivadas tem de ser estas.
ANTES: dict[str, frozenset[tuple[str, str, str | None]]] = {
    "vendedor": frozenset(  # 50
        {
            (START, "ingest", None),
            ("ask_repeat", "send", None),
            ("cart_build", "compose", "ok"),
            ("cart_build", "handoff_prepare", "down"),
            ("classify", "cart_build", "buy"),
            ("classify", "confirm_gate", "confirm"),
            ("classify", "degraded_menu", "menu"),
            ("classify", "handoff_prepare", "human"),
            ("classify", "order_status", "status"),
            # KAM-409: o «Ver como pagar».
            ("classify", "payment_resume", "pay"),
            ("payment_resume", "send", None),
            ("classify", "retrieve", "search"),
            ("classify", "safe_reply", "other"),
            ("classify", "tools_info", "info"),
            ("compose", "validate", None),
            ("confirm_gate", "compose", "stale"),
            ("confirm_gate", "create_order", "go"),
            ("confirm_gate", "quote_request", "orcamento"),
            ("create_order", "compose", "ok"),
            ("create_order", "handoff_prepare", "down"),
            ("degraded_menu", "validate", None),
            ("draft_prepare", "draft_wait", None),
            ("draft_wait", END, "end"),
            ("draft_wait", "send", "enviar"),
            ("guard_in", "classify", "ok"),
            ("guard_in", "handoff_prepare", "human"),
            ("guard_in", "safe_reply", "safe"),
            ("guard_out", "safe_reply", "safe"),
            ("guard_out", "send", "ok"),
            ("handoff_close", END, None),
            ("handoff_prepare", "handoff_wait", "wait"),
            ("handoff_prepare", "send", "degraded"),
            ("handoff_wait", "handoff_close", None),
            ("ingest", END, "end"),
            ("ingest", "guard_in", "guard_in"),
            ("ingest", "stt", "stt"),
            ("order_status", "compose", None),
            ("quote_request", "compose", None),
            ("retrieve", "tools_read", "hit"),
            ("retrieve", "unknown_reply", "miss"),
            ("safe_reply", "send", None),
            ("send", END, "enviado"),
            ("send", "draft_prepare", "aprovar"),
            ("stt", "ask_repeat", "repeat"),
            ("stt", "guard_in", "ok"),
            ("stt", "handoff_prepare", "human"),
            ("tools_info", "compose", None),
            ("tools_read", "compose", None),
            ("unknown_reply", "send", None),
            ("validate", "compose", "retry"),
            ("validate", "guard_out", "ok"),
            ("validate", "handoff_prepare", "human"),
        }
    ),
    "servicos": frozenset(  # 47
        {
            (START, "ingest", None),
            ("ask_repeat", "send", None),
            ("book_slot", "compose", "ok"),
            ("book_slot", "handoff_prepare", "down"),
            ("cancel_booking", "compose", "ok"),
            ("cancel_booking", "handoff_prepare", "down"),
            ("check_availability", "compose", "ok"),
            ("check_availability", "handoff_prepare", "down"),
            ("classify", "cancel_booking", "cancel"),
            ("classify", "confirm_gate", "confirm"),
            ("classify", "handoff_prepare", "human"),
            ("classify", "list_services", "services"),
            ("classify", "safe_reply", "other"),
            ("classify", "slots_collect", "slots"),
            ("classify", "tools_info", "info"),
            ("compose", "validate", None),
            ("confirm_gate", "book_slot", "go"),
            ("confirm_gate", "cancel_booking", "cancel"),
            ("confirm_gate", "compose", "stale"),
            ("draft_prepare", "draft_wait", None),
            ("draft_wait", END, "end"),
            ("draft_wait", "send", "enviar"),
            ("guard_in", "classify", "ok"),
            ("guard_in", "handoff_prepare", "human"),
            ("guard_in", "safe_reply", "safe"),
            ("guard_out", "safe_reply", "safe"),
            ("guard_out", "send", "ok"),
            ("handoff_close", END, None),
            ("handoff_prepare", "handoff_wait", "wait"),
            ("handoff_prepare", "send", "degraded"),
            ("handoff_wait", "handoff_close", None),
            ("ingest", END, "end"),
            ("ingest", "guard_in", "guard_in"),
            ("ingest", "stt", "stt"),
            ("list_services", "compose", None),
            ("safe_reply", "send", None),
            ("send", END, "enviado"),
            ("send", "draft_prepare", "aprovar"),
            ("slots_collect", "check_availability", "ready"),
            ("slots_collect", "compose", "ask"),
            ("stt", "ask_repeat", "repeat"),
            ("stt", "guard_in", "ok"),
            ("stt", "handoff_prepare", "human"),
            ("tools_info", "compose", None),
            ("validate", "compose", "retry"),
            ("validate", "guard_out", "ok"),
            ("validate", "handoff_prepare", "human"),
        }
    ),
    "dono": frozenset(  # 40
        {
            (START, "ingest", None),
            ("ask_repeat", "send", None),
            ("classify", "compose", "orcamento"),
            ("classify", "confirm", "aprovacao"),
            ("classify", "confirm", "catalogo"),
            ("classify", "confirm", "confirm"),
            ("classify", "confirm", "modulos"),
            ("classify", "confirm", "pagamento"),
            ("classify", "confirm", "resposta"),
            ("classify", "confirm", "social"),
            ("classify", "handoff_prepare", "human"),
            ("classify", "safe_reply", "other"),
            ("classify", "tools_info", "info"),
            ("compose", "validate", None),
            ("confirm", "send", None),
            ("draft_prepare", "draft_wait", None),
            ("draft_wait", END, "end"),
            ("draft_wait", "send", "enviar"),
            ("guard_in", "classify", "ok"),
            ("guard_in", "handoff_prepare", "human"),
            ("guard_in", "safe_reply", "safe"),
            ("guard_out", "safe_reply", "safe"),
            ("guard_out", "send", "ok"),
            ("handoff_close", END, None),
            ("handoff_prepare", "handoff_wait", "wait"),
            ("handoff_prepare", "send", "degraded"),
            ("handoff_wait", "handoff_close", None),
            ("ingest", END, "end"),
            ("ingest", "guard_in", "guard_in"),
            ("ingest", "stt", "stt"),
            ("safe_reply", "send", None),
            ("send", END, "enviado"),
            ("send", "draft_prepare", "aprovar"),
            ("stt", "ask_repeat", "repeat"),
            ("stt", "guard_in", "ok"),
            ("stt", "handoff_prepare", "human"),
            ("tools_info", "compose", None),
            ("validate", "compose", "retry"),
            ("validate", "guard_out", "ok"),
            ("validate", "handoff_prepare", "human"),
        }
    ),
}

TABELAS = {"vendedor": tabela_do_vendedor, "servicos": tabela_de_servicos, "dono": tabela_do_dono}


class TestArestasDerivadas(unittest.TestCase):
    """O P12: as arestas derivam-se do esqueleto, das saidas do `classify` e dos tipos."""

    def test_as_arestas_derivadas_sao_as_de_antes(self) -> None:
        for vertical, tabela in TABELAS.items():
            with self.subTest(vertical=vertical):
                self.assertEqual({(a.de, a.para, a.chave) for a in tabela.ARESTAS}, ANTES[vertical])
                self.assertEqual(len(tabela.ARESTAS), len(ANTES[vertical]), "uma aresta repetida")

    def test_as_contagens_por_banda(self) -> None:
        """O esqueleto, as saidas do `classify` e as dos nos de trabalho; a soma fecha."""
        for vertical, classify, trabalho in (("vendedor", 9, 16), ("servicos", 7, 13), ("dono", 11, 2)):
            with self.subTest(vertical=vertical):
                tabela = TABELAS[vertical]
                arestas = tabela.ARESTAS
                self.assertEqual(sum(1 for a in arestas if (a.de, a.para, a.chave) in ESQUELETO), 27)
                self.assertEqual(sum(1 for a in arestas if a.de == "classify"), classify)
                self.assertEqual(sum(1 for a in arestas if a.de in tabela.TRABALHO), trabalho)
                self.assertEqual(len(arestas), 27 + classify + trabalho)

    def test_os_tipos_usados_por_vertical(self) -> None:
        usados = {v: sorted(str(tipo) for tipo, _ in t.TRABALHO.values()) for v, t in TABELAS.items()}
        self.assertEqual(
            usados,
            {
                "vendedor": ["commit", "commit", "confirm", "info", "info", "info", "info", "menu", "read", "reply", "reply"],
                "servicos": ["collect", "commit", "commit", "commit", "confirm", "info", "info"],
                "dono": ["info", "reply"],
            },
        )

    def test_o_catalogo_e_fechado_nos_sete_tipos(self) -> None:
        self.assertEqual(
            {str(t) for t in TipoDeNo}, {"info", "commit", "confirm", "collect", "read", "reply", "menu"}
        )


class TestOCatalogoRecusaAoCarregar(unittest.TestCase):
    """Um tipo fora do catalogo, ou um parametro que nao seja identificador, recusa."""

    def test_um_tipo_fora_do_catalogo_recusa(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "fora do catalogo: 'propose'"):
            derivar_arestas({"a": "a"}, {"a": ("propose", {})})

    def test_um_parametro_que_nao_e_identificador_recusa(self) -> None:
        for valor in ("state['carrinho'] is not None", "Tools_Read", "", 3, lambda estado: "b"):
            with self.subTest(valor=valor):
                with self.assertRaisesRegex(GrafoIncoerenteError, "nao e um identificador"):
                    derivar_arestas({"a": "a"}, {"a": (TipoDeNo.READ, {"segue": valor, "falha": "c"})})

    def test_uma_chave_ou_um_destino_que_nao_e_identificador_recusa(self) -> None:
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao e um identificador"):
            derivar_arestas({"intent == 'x'": "a"}, {"a": (TipoDeNo.INFO, {})})
        with self.assertRaisesRegex(GrafoIncoerenteError, "nao e um identificador"):
            derivar_arestas({"a": "a"}, {"a": (TipoDeNo.CONFIRM, {"segue": "b", "extras": {"x": "b if y else c"}})})

    def test_um_parametro_a_mais_ou_a_menos_ou_com_outra_forma_recusa(self) -> None:
        for parametros in ({"segue": "b"}, {"segue": "b", "falha": "c", "tool": "get_price_stock"}):
            with self.subTest(parametros=parametros):
                with self.assertRaisesRegex(GrafoIncoerenteError, "pede os parametros"):
                    derivar_arestas({"a": "a"}, {"a": (TipoDeNo.READ, parametros)})
        with self.assertRaisesRegex(GrafoIncoerenteError, "forma do parametro"):
            derivar_arestas({"a": "a"}, {"a": (TipoDeNo.CONFIRM, {"segue": "b", "extras": "c"})})

    def test_uma_chave_do_extras_igual_a_uma_do_tipo_recusa(self) -> None:
        for chave in ("go", "stale"):
            with self.subTest(chave=chave), self.assertRaisesRegex(GrafoIncoerenteError, "chaves repetidas"):
                derivar_arestas(
                    {},
                    {
                        "c": (TipoDeNo.CONFIRM, {"segue": "a", "extras": {chave: "b"}}),
                        "a": (TipoDeNo.INFO, {}),
                        "b": (TipoDeNo.INFO, {}),
                    },
                )

    def test_um_destino_interno_do_esqueleto_recusa(self) -> None:
        for handles, trabalho in (
            ({"human": "handoff_wait"}, {}),
            ({}, {"c": (TipoDeNo.CONFIRM, {"segue": "send", "extras": {}})}),
            ({}, {"r": (TipoDeNo.READ, {"segue": "r", "falha": "guard_out"})}),
        ):
            with self.subTest(handles=handles, trabalho=trabalho), self.assertRaisesRegex(GrafoIncoerenteError, "entradas do esqueleto"):
                derivar_arestas(handles, trabalho)

    def test_a_tabela_real_recusa_ao_carregar_o_modulo(self) -> None:
        """A fonte do `arestas.py` do Vendedor com um tipo fora do catalogo nao carrega."""
        fonte = inspect.getsource(tabela_do_vendedor)
        self.assertIn('"tools_read": (TipoDeNo.INFO, {}),', fonte)
        estragada = fonte.replace('"tools_read": (TipoDeNo.INFO, {}),', '"tools_read": ("propose", {}),')
        espaco = {"__name__": f"{tabela_do_vendedor.__package__}._ensaio", "__package__": tabela_do_vendedor.__package__}
        exec(compile(fonte, "<arestas>", "exec"), dict(espaco))  # o controlo: a fonte intacta carrega
        with self.assertRaisesRegex(GrafoIncoerenteError, "fora do catalogo"):
            exec(compile(estragada, "<arestas>", "exec"), dict(espaco))


class TestSemNomeDeVertical(unittest.TestCase):
    def test_o_construtor_nao_nomeia_vertical_nenhuma(self) -> None:
        fonte = inspect.getsource(esqueleto)
        self.assertIsNone(re.search(r"vendedor|servicos|assistente|dono", fonte, re.IGNORECASE))


if __name__ == "__main__":
    unittest.main()
