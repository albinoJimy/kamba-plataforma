"""A revisao de dados das subscricoes diz o mesmo que o `registry/` (KAM-194).

As linhas de `platform.evt_subscricoes` so as escreve o `kamba_migrator`, e por
isso vem por uma revisao de dados com as linhas **escritas a mao**. Duas fontes
a dizer o mesmo divergem no dia em que alguem mexe numa so: uma `subscriptions`
nova numa vertical, ou no `registry/idx.yaml`, sem a linha correspondente, era
um evento que o publicador nunca entregava — sem erro nenhum, em lado nenhum.

Este ensaio confronta-as:

* as linhas `agr_*` da revisao sao **exactamente** as que o `consumidores()` do
  KAM-038 deriva das verticais reais (nome, tipo, versao, `exige_ordem`);
* as linhas do `idx` sao exactamente as `subscriptions` da quarta forma, com o
  `exige_ordem` derivado pela mesma regra (o prefixo `payment.`);
* a `finalidade` de cada linha esta nas `finalidades` do exemplo do contrato do
  tipo — senao o publicador nunca entregava (§7.3).

A revisao le-se pela arvore sintactica e nao por `import`: importa-la exigia o
Alembic, e o que se confronta e a constante `LINHAS`, que e o que ela escreve.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import unittest
from pathlib import Path

from kamba_agr.eventos import subscricoes

RAIZ = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(RAIZ / "tools"))

from kamba_yaml import load_file  # noqa: E402

#: O nome do ficheiro sem o numero: o numero e provisorio ate a integracao.
SUFIXO = "_subscricoes_idx_e_agr.py"


def linhas_da_revisao() -> list[tuple[str, str, str, str, str]]:
    [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{SUFIXO}"))
    arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
            return [tuple(linha) for linha in ast.literal_eval(no.value)]
    raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")


#: A revisao de dados que acrescenta ao `agr_vendedor` a referencia e o
#: `order.paid` (KAM-284). As linhas `agr_*` das duas sao, juntas, as que o
#: registo deriva.
SUFIXO_DA_REFERENCIA = "_referencia_e_paga_ao_cliente.py"
#: E a da recusa da referencia e do `order.cancelled` ao cliente (KAM-343).
SUFIXO_DO_CANCELAMENTO = "_recusa_da_referencia_ao_cliente.py"
#: E a que sobe o `payment.reference_failed` a `v3`, com a falha tecnica (KAM-343). Vem
#: depois, e a linha dela substitui a da mesma chave.
SUFIXO_DA_FALHA_TECNICA = "_falha_tecnica_da_referencia.py"
#: E a da preparacao da encomenda, com o artigo em falta (KAM-406).
SUFIXO_DA_PREPARACAO = "_preparacao_da_encomenda.py"
#: E a dos avisos guardados, nas duas verticais (KAM-475).
SUFIXO_DOS_GUARDADOS = "_avisos_guardados.py"
#: E a da encomenda nova dita ao dono (KAM-434).
SUFIXO_DOS_AVISOS_AO_DONO = "_avisos_ao_dono.py"
#: E a do pagamento que nao se concluiu (KAM-403).
SUFIXO_DOS_INCOMPLETOS = "_pagamentos_incompletos.py"
#: E a do cancelamento, que sobe o `order.exception` a `v4` (KAM-399).
SUFIXO_DO_CANCELAMENTO_DA_ENCOMENDA = "_cancelamento_da_encomenda.py"
#: E a da saida e da entrega (KAM-408).
SUFIXO_DA_ENTREGA = "_saida_e_entrega.py"
#: E a do nome de um produto que uma pessoa decidiu (KAM-503).
SUFIXO_DOS_NOMES = "_rever_nomes.py"
#: E a da encomenda que ficou sem resposta (KAM-440).
SUFIXO_DA_INCERTA = "_encomenda_incerta.py"
#: E a do painel de gestao, que sobe o `order.exception` a `v5` (KAM-411).
SUFIXO_DA_GESTAO = "_painel_de_gestao.py"
#: E a da limitacao da loja (KAM-529).
SUFIXO_DA_LIMITACAO = "_recurso_da_limitacao.py"
#: E a da passagem numa loja sem o atendimento configurado (KAM-447).
SUFIXO_DO_ATENDIMENTO = "_passagem_por_configurar.py"
#: E a dos avisos da Meta sobre o numero da loja (KAM-441).
SUFIXO_DOS_AVISOS_DA_META = "_avisos_da_meta.py"


def linhas_da_referencia() -> list[tuple[str, str, str, str, str]]:
    linhas: dict[tuple[str, str], tuple[str, str, str, str, str]] = {}
    for sufixo in (
        SUFIXO_DA_REFERENCIA,
        SUFIXO_DO_CANCELAMENTO,
        SUFIXO_DA_FALHA_TECNICA,
        SUFIXO_DA_PREPARACAO,
        SUFIXO_DOS_GUARDADOS,
        SUFIXO_DOS_AVISOS_AO_DONO,
        SUFIXO_DOS_INCOMPLETOS,
        SUFIXO_DO_CANCELAMENTO_DA_ENCOMENDA,
        SUFIXO_DA_ENTREGA,
        SUFIXO_DOS_NOMES,
        SUFIXO_DA_INCERTA,
        SUFIXO_DA_GESTAO,
        SUFIXO_DA_LIMITACAO,
        SUFIXO_DO_ATENDIMENTO,
        SUFIXO_DOS_AVISOS_DA_META,
    ):
        [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{sufixo}"))
        arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
        for no in arvore.body:
            if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
                for linha in ast.literal_eval(no.value):
                    linhas[(linha[0], linha[1])] = tuple(linha)
                break
        else:
            raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")
    return list(linhas.values())


def _bool(texto: str) -> bool:
    if texto not in ("true", "false"):
        raise AssertionError(f"exige_ordem {texto!r} nao e um literal booleano do PostgreSQL")
    return texto == "true"


class TestRevisaoContraORegisto(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from test_eventos import tabela_do_registo

        cls.linhas = linhas_da_revisao()
        cls.tabela = tabela_do_registo()

    def test_as_linhas_do_agr_sao_as_que_o_registo_deriva(self) -> None:
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in [*self.linhas, *linhas_da_referencia()]
            if consumer.startswith(subscricoes.PREFIXO_DO_CONSUMIDOR)
        }
        do_registo = {(c.nome, c.tipo, c.versao, c.exige_ordem) for c in self.tabela}
        self.assertEqual(da_revisao, do_registo)

    def test_as_linhas_do_idx_sao_as_da_quarta_forma(self) -> None:
        declaracao = load_file(RAIZ / "registry" / "idx.yaml")
        nome = declaracao["consumidor"]
        declaradas = {
            (nome, s["tipo"], int(s["versao"]), subscricoes.e_de_pagamento(s["tipo"]))
            for s in declaracao["subscriptions"]
        }
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in self.linhas
            if consumer == nome
        }
        self.assertEqual(da_revisao, declaradas)

    def test_nenhuma_linha_fica_de_fora_das_duas_fontes(self) -> None:
        declaracao = load_file(RAIZ / "registry" / "idx.yaml")
        for consumer, *_ in self.linhas:
            with self.subTest(consumer=consumer):
                self.assertTrue(
                    consumer == declaracao["consumidor"]
                    or consumer.startswith(subscricoes.PREFIXO_DO_CONSUMIDOR),
                    "uma linha que nenhuma fonte declara",
                )

    def test_sem_chaves_repetidas(self) -> None:
        chaves = [(consumer, tipo) for consumer, tipo, *_ in self.linhas]
        self.assertEqual(len(chaves), len(set(chaves)))

    def test_a_finalidade_esta_nas_do_contrato(self) -> None:
        for consumer, tipo, _versao, finalidade, _ordem in self.linhas:
            with self.subTest(consumer=consumer, tipo=tipo):
                exemplo = json.loads(
                    (RAIZ / "contratos" / "eventos" / tipo / "exemplo.json").read_text(encoding="utf-8")
                )
                self.assertIn(finalidade, exemplo["finalidades"])

    def test_o_canario_uma_subscricao_a_mais_no_registo_reprova(self) -> None:
        """O ensaio morde: com uma subscricao a mais declarada, a igualdade cai."""
        do_registo = {(c.nome, c.tipo, c.versao, c.exige_ordem) for c in self.tabela}
        do_registo.add(("agr_vendedor", "order.delivered", 1, False))
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in [*self.linhas, *linhas_da_referencia()]
            if consumer.startswith(subscricoes.PREFIXO_DO_CONSUMIDOR)
        }
        self.assertNotEqual(da_revisao, do_registo)


#: As revisoes que escrevem linhas do consumidor do CHR: a da activacao
#: (KAM-201) e a do off-boarding (KAM-098), que lhe acrescenta a suspensao e o
#: encerramento. A declaracao e uma so, o `registry/chr.yaml`.
SUFIXOS_DO_CHR = ("_subscricao_do_chr.py", "_offboarding.py")


def linhas_do_chr() -> list[tuple[str, str, str, str, str]]:
    linhas: list[tuple[str, str, str, str, str]] = []
    for sufixo in SUFIXOS_DO_CHR:
        [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{sufixo}"))
        arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
        for no in arvore.body:
            if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
                linhas.extend(tuple(linha) for linha in ast.literal_eval(no.value))
                break
        else:
            raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")
    return linhas


class TestRevisaoDaReferencia(unittest.TestCase):
    """As revisoes do KAM-284, do KAM-343, do KAM-406 e do KAM-403: sete linhas do `agr_vendedor`; as quatro do KAM-475 e a do KAM-434; a do KAM-408. Nenhuma da `0052`."""

    def test_sao_as_duas_do_vendedor_e_a_de_pagamento_exige_ordem(self) -> None:
        self.assertEqual(
            sorted(linhas_da_referencia()),
            [
                ("agr_servicos", "conversation.mode_changed", "3", "transacao", "false"),
                ("agr_servicos", "conversation.notice_held", "1", "transacao", "false"),
                ("agr_vendedor", "catalog.name_reviewed", "1", "atendimento", "false"),
                ("agr_vendedor", "channel.updated", "2", "transacao", "false"),
                ("agr_vendedor", "conversation.handoff_blocked", "1", "atendimento", "false"),
                ("agr_vendedor", "conversation.mode_changed", "3", "transacao", "false"),
                ("agr_vendedor", "conversation.notice_held", "1", "transacao", "false"),
                ("agr_vendedor", "conversation.order_uncertain", "1", "transacao", "false"),
                ("agr_vendedor", "order.cancelled", "1", "transacao", "false"),
                ("agr_vendedor", "order.created", "1", "transacao", "false"),
                ("agr_vendedor", "order.delivery_changed", "1", "transacao", "false"),
                ("agr_vendedor", "order.exception", "5", "transacao", "false"),
                ("agr_vendedor", "order.paid", "1", "transacao", "false"),
                ("agr_vendedor", "order.preparation_changed", "1", "transacao", "false"),
                ("agr_vendedor", "payment.not_completed", "1", "transacao", "true"),
                ("agr_vendedor", "payment.reference_failed", "3", "transacao", "true"),
                ("agr_vendedor", "payment.reference_issued", "1", "transacao", "true"),
                ("agr_vendedor", "tenant.limitation_changed", "1", "atendimento", "false"),
            ],
        )
        for _consumer, tipo, _versao, _finalidade, ordem in linhas_da_referencia():
            self.assertEqual(_bool(ordem), subscricoes.e_de_pagamento(tipo), tipo)

    def test_a_finalidade_esta_nas_do_contrato(self) -> None:
        for _consumer, tipo, _versao, finalidade, _ordem in linhas_da_referencia():
            with self.subTest(tipo=tipo):
                exemplo = json.loads(
                    (RAIZ / "contratos" / "eventos" / tipo / "exemplo.json").read_text(encoding="utf-8")
                )
                self.assertIn(finalidade, exemplo["finalidades"])

    def test_nenhuma_chave_repete_uma_da_0052(self) -> None:
        da_0052 = {(c, t) for c, t, *_ in linhas_da_revisao()}
        self.assertFalse(da_0052 & {(c, t) for c, t, *_ in linhas_da_referencia()})


class TestRevisaoDoChrContraORegisto(unittest.TestCase):
    """A mesma confrontacao para o consumidor do CHR (KAM-201): `registry/chr.yaml`."""

    def test_as_linhas_sao_as_da_declaracao(self) -> None:
        declaracao = load_file(RAIZ / "registry" / "chr.yaml")
        nome = declaracao["consumidor"]
        declaradas = {
            (nome, s["tipo"], int(s["versao"]), subscricoes.e_de_pagamento(s["tipo"]))
            for s in declaracao["subscriptions"]
        }
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in linhas_do_chr()
        }
        self.assertEqual(da_revisao, declaradas)

    def test_o_nome_e_o_do_efeito(self) -> None:
        """O `consumer` das filas e da marca de consumo e a constante do efeito."""
        fonte = (RAIZ / "packages" / "core-ts" / "src" / "chr" / "activacao.ts").read_text(encoding="utf-8")
        self.assertIn('export const CONSUMIDOR_DO_CHR = "chr";', fonte)
        self.assertEqual({c for c, *_ in linhas_do_chr()}, {"chr"})

    def test_o_efeito_trata_os_tipos_subscritos(self) -> None:
        """A terceira fonte: o efeito do CHR esquece o tenant em cada tipo subscrito.

        Um tipo subscrito que o efeito nao conhecesse ia a DLQ em cada entrega,
        e a *cache* continuava com o estado velho ate ao TTL (KAM-098).
        """
        fonte = (RAIZ / "packages" / "core-ts" / "src" / "chr" / "activacao.ts").read_text(encoding="utf-8")
        inicio = fonte.index("export const TIPOS_QUE_ESQUECEM_O_TENANT")
        lista = fonte[inicio : fonte.index("];", inicio)]
        for _consumer, tipo, *_ in linhas_do_chr():
            with self.subTest(tipo=tipo):
                self.assertTrue(f'"{tipo}"' in lista or tipo == "tenant.activated", tipo)
        self.assertEqual(len(linhas_do_chr()), 3)

    def test_a_finalidade_esta_nas_do_contrato(self) -> None:
        for _consumer, tipo, _versao, finalidade, _ordem in linhas_do_chr():
            with self.subTest(tipo=tipo):
                exemplo = json.loads(
                    (RAIZ / "contratos" / "eventos" / tipo / "exemplo.json").read_text(encoding="utf-8")
                )
                self.assertIn(finalidade, exemplo["finalidades"])

    def test_nenhuma_chave_repete_uma_da_0052(self) -> None:
        da_0052 = {(c, t) for c, t, *_ in linhas_da_revisao()}
        self.assertFalse(da_0052 & {(c, t) for c, t, *_ in linhas_do_chr()})


#: A revisao de dados do consumidor de Trust & Safety (KAM-200) e a sua declaracao.
SUFIXO_DE_TRUST = "_subscricoes_de_trust.py"


def linhas_de_trust() -> list[tuple[str, str, str, str, str]]:
    [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{SUFIXO_DE_TRUST}"))
    arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
            return [tuple(linha) for linha in ast.literal_eval(no.value)]
    raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")


class TestRevisaoDeTrustContraORegisto(unittest.TestCase):
    """A mesma confrontacao para o consumidor de T&S (KAM-200): `registry/trust.yaml`."""

    def test_as_linhas_sao_as_da_declaracao(self) -> None:
        declaracao = load_file(RAIZ / "registry" / "trust.yaml")
        nome = declaracao["consumidor"]
        declaradas = {
            (nome, s["tipo"], int(s["versao"]), subscricoes.e_de_pagamento(s["tipo"]))
            for s in declaracao["subscriptions"]
        }
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in linhas_de_trust()
        }
        self.assertEqual(da_revisao, declaradas)

    def test_o_nome_e_os_tipos_sao_os_do_efeito(self) -> None:
        """O `consumer` e a constante do efeito, e os tipos sao os `TIPOS_CONSUMIDOS`."""
        fonte = (RAIZ / "packages" / "core-ts" / "src" / "trust" / "efeito.ts").read_text(encoding="utf-8")
        self.assertIn('export const CONSUMIDOR_DE_TRUST = "trust";', fonte)
        self.assertEqual({c for c, *_ in linhas_de_trust()}, {"trust"})
        bloco = fonte.split("export const TIPOS_CONSUMIDOS = [", 1)[1].split("] as const;", 1)[0]
        consumidos = set(re.findall(r'"([a-z_.]+)"', bloco))
        self.assertEqual({t for _c, t, *_ in linhas_de_trust()}, consumidos)

    def test_a_finalidade_esta_nas_do_contrato(self) -> None:
        for _consumer, tipo, _versao, finalidade, _ordem in linhas_de_trust():
            with self.subTest(tipo=tipo):
                exemplo = json.loads(
                    (RAIZ / "contratos" / "eventos" / tipo / "exemplo.json").read_text(encoding="utf-8")
                )
                self.assertIn(finalidade, exemplo["finalidades"])

    def test_nenhuma_chave_repete_uma_de_outra_revisao(self) -> None:
        outras = {(c, t) for c, t, *_ in linhas_da_revisao()} | {(c, t) for c, t, *_ in linhas_do_chr()}
        self.assertFalse(outras & {(c, t) for c, t, *_ in linhas_de_trust()})


#: A revisao da resposta do AGR (KAM-224) e as suas duas declaracoes.
SUFIXO_DA_RESPOSTA = "_resposta_do_agr.py"


def linhas_da_resposta() -> list[tuple[str, str, str, str, str]]:
    [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{SUFIXO_DA_RESPOSTA}"))
    arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
            return [tuple(linha) for linha in ast.literal_eval(no.value)]
    raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")


class TestRevisaoDaRespostaContraORegisto(unittest.TestCase):
    """A mesma confrontacao para os dois consumidores da resposta do AGR (KAM-224):
    `registry/outbound.yaml` e `registry/painel.yaml`."""

    def test_as_linhas_sao_as_das_duas_declaracoes(self) -> None:
        declaradas = set()
        for nome in ("outbound", "painel"):
            declaracao = load_file(RAIZ / "registry" / f"{nome}.yaml")
            declaradas |= {
                (declaracao["consumidor"], s["tipo"], int(s["versao"]), subscricoes.e_de_pagamento(s["tipo"]))
                for s in declaracao["subscriptions"]
            }
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in linhas_da_resposta()
        }
        self.assertEqual(da_revisao, declaradas)

    def test_os_nomes_e_o_tipo_sao_os_do_efeito_e_do_produtor(self) -> None:
        """Os `consumer` sao as constantes do `contrato.ts`, e o tipo o do `saida.py`."""
        from kamba_agr import saida

        fonte = (RAIZ / "packages" / "core-ts" / "src" / "resposta" / "contrato.ts").read_text(encoding="utf-8")
        self.assertIn('export const CONSUMIDOR_DO_OUTBOUND = "outbound";', fonte)
        self.assertIn('export const CONSUMIDOR_DO_PAINEL = "painel";', fonte)
        self.assertIn(f'export const TIPO_DA_RESPOSTA = "{saida.TIPO}";', fonte)
        self.assertEqual({c for c, *_ in linhas_da_resposta()}, {"outbound", "painel"})
        self.assertEqual({t for _c, t, *_ in linhas_da_resposta()}, {saida.TIPO})

    def test_a_finalidade_e_a_do_produtor_e_esta_no_contrato(self) -> None:
        from kamba_agr import saida

        exemplo = json.loads(
            (RAIZ / "contratos" / "eventos" / saida.TIPO / "exemplo.json").read_text(encoding="utf-8")
        )
        for _consumer, _tipo, _versao, finalidade, _ordem in linhas_da_resposta():
            with self.subTest(consumer=_consumer):
                self.assertEqual(finalidade, saida.FINALIDADE)
                self.assertIn(finalidade, exemplo["finalidades"])
        self.assertIn(f"'{{{saida.FINALIDADE}}}'", saida.SQL_EMITIR)

    def test_os_canais_sao_os_mesmos_nas_tres_superficies(self) -> None:
        from kamba_agr import saida

        revisao = next((RAIZ / "db" / "migrations" / "versions").glob(f"*{SUFIXO_DA_RESPOSTA}"))
        arvore = ast.parse(revisao.read_text(encoding="utf-8"))
        canais = next(
            ast.literal_eval(no.value)
            for no in arvore.body
            if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["CANAIS"]
        )
        fonte = (RAIZ / "packages" / "core-ts" / "src" / "resposta" / "contrato.ts").read_text(encoding="utf-8")
        self.assertEqual(tuple(canais), saida.CANAIS)
        self.assertIn('export const CANAIS_DA_RESPOSTA = ["whatsapp", "painel"] as const;', fonte)
        self.assertEqual(saida.CANAIS, ("whatsapp", "painel"))

    def test_nenhuma_chave_repete_uma_de_outra_revisao(self) -> None:
        outras = (
            {(c, t) for c, t, *_ in linhas_da_revisao()}
            | {(c, t) for c, t, *_ in linhas_do_chr()}
            | {(c, t) for c, t, *_ in linhas_de_trust()}
        )
        self.assertFalse(outras & {(c, t) for c, t, *_ in linhas_da_resposta()})



#: A revisao do consumidor `dono` (KAM-215) e a sua declaracao. O ficheiro do
#: registo nao se chama `dono.yaml`, que e a persona do KAM-118.
SUFIXO_DO_DONO = "_subscricao_do_dono.py"


def linhas_do_dono() -> list[tuple[str, str, str, str, str]]:
    [ficheiro] = sorted((RAIZ / "db" / "migrations" / "versions").glob(f"*{SUFIXO_DO_DONO}"))
    arvore = ast.parse(ficheiro.read_text(encoding="utf-8"))
    for no in arvore.body:
        if isinstance(no, ast.Assign) and [getattr(a, "id", None) for a in no.targets] == ["LINHAS"]:
            return [tuple(linha) for linha in ast.literal_eval(no.value)]
    raise AssertionError(f"{ficheiro.name} nao tem a constante LINHAS")


class TestRevisaoDoDonoContraORegisto(unittest.TestCase):
    """A mesma confrontacao para o consumidor `dono` (KAM-215):
    `registry/dono_provisionamento.yaml`."""

    def test_as_linhas_sao_as_da_declaracao(self) -> None:
        declaracao = load_file(RAIZ / "registry" / "dono_provisionamento.yaml")
        nome = declaracao["consumidor"]
        declaradas = {
            (nome, s["tipo"], int(s["versao"]), subscricoes.e_de_pagamento(s["tipo"]))
            for s in declaracao["subscriptions"]
        }
        da_revisao = {
            (consumer, tipo, int(versao), _bool(ordem))
            for consumer, tipo, versao, _finalidade, ordem in linhas_do_dono()
        }
        self.assertEqual(da_revisao, declaradas)

    def test_o_nome_o_tipo_e_a_versao_sao_os_do_efeito(self) -> None:
        """O `consumer` e o `CONSUMIDOR_DO_DONO`, o tipo o `TIPO_DO_PROVISIONAMENTO`,
        e a `versao_max` a maior das `VERSOES_DO_PROVISIONAMENTO`."""
        fonte = (RAIZ / "packages" / "core-ts" / "src" / "dono" / "provisionamento.ts").read_text(
            encoding="utf-8"
        )
        self.assertIn('export const CONSUMIDOR_DO_DONO = "dono";', fonte)
        self.assertIn('export const TIPO_DO_PROVISIONAMENTO = "tenant.provisioned";', fonte)
        versoes = fonte.split("export const VERSOES_DO_PROVISIONAMENTO: readonly number[] = [", 1)[1]
        versoes = [int(v) for v in re.findall(r"\d+", versoes.split("]", 1)[0])]
        self.assertEqual(
            [(c, t, int(v)) for c, t, v, *_ in linhas_do_dono()],
            [("dono", "tenant.provisioned", max(versoes))],
        )

    def test_a_finalidade_esta_nos_exemplos_das_duas_versoes(self) -> None:
        pasta = RAIZ / "contratos" / "eventos" / "tenant.provisioned"
        for _consumer, _tipo, _versao, finalidade, _ordem in linhas_do_dono():
            for exemplo in ("exemplo.json", "exemplo.v2.json"):
                with self.subTest(exemplo=exemplo):
                    dados = json.loads((pasta / exemplo).read_text(encoding="utf-8"))
                    self.assertIn(finalidade, dados["finalidades"])

    def test_nenhuma_chave_repete_uma_de_outra_revisao(self) -> None:
        outras = (
            {(c, t) for c, t, *_ in linhas_da_revisao()}
            | {(c, t) for c, t, *_ in linhas_do_chr()}
            | {(c, t) for c, t, *_ in linhas_de_trust()}
            | {(c, t) for c, t, *_ in linhas_da_resposta()}
        )
        self.assertFalse(outras & {(c, t) for c, t, *_ in linhas_do_dono()})


if __name__ == "__main__":
    unittest.main()
