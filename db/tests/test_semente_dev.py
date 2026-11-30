"""A semente da pilha de dev (KAM-266): as recusas, e as linhas contra a base.

As recusas nao tocam em base nenhuma. O resto corre numa transaccao do
administrador que nunca confirma, com os papeis por `SET LOCAL ROLE`: a semente
escreve em tabelas *append-only*, e linhas confirmadas travavam as descidas das
outras suites.

O que aqui nao se mede, porque precisa da pilha: o catalogo pelas rotas do COM, o
*token* aberto no consumidor e o indice. Esta no `db/ensaio_semente_dev.py`.
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

import ligacao
import semente_dev as semente
from tests.base import VIOLACAO_DE_CHECK, ComBase

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "libs" / "py-core" / "src"))
sys.path.insert(0, str(RAIZ / "tools"))

import kamba_yaml  # noqa: E402
from kamba_core.fluxo_piloto import FluxoBNoPiloto, verificar_arranque  # noqa: E402

#: A base do gate 8 pode trazer uma versao `actual` de outra suite: a da semente
#: entra depois de essa sair, na mesma transaccao.
KID = "kid-da-semente"

DEV = {
    "KAMBA_ENV": "dev",
    "KAMBA_DB_HOST": "postgres",
    "KAMBA_SECRET_COM_INTERNAL_TOKEN": "valor-que-nao-sai",
}


def _main(*args: str) -> tuple[int, str, str]:
    saida, erro = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
        codigo = semente.main(list(args))
    return codigo, saida.getvalue(), erro.getvalue()


class TestRecusasDentro(unittest.TestCase):
    """Dentro do contentor: sai com 2, e nenhuma ligacao se abre."""

    def _recusa(self, ambiente: dict[str, str]) -> str:
        for passo in ("semear", "indice"):
            with (
                self.subTest(passo=passo, ambiente=ambiente),
                mock.patch.dict(os.environ, ambiente, clear=True),
                mock.patch.object(ligacao, "ligar") as ligar,
                mock.patch("urllib.request.build_opener") as rede,
            ):
                codigo, saida, erro = _main("--dentro", passo, "--kid", KID)
                self.assertEqual((codigo, saida), (2, ""))
                ligar.assert_not_called()
                rede.assert_not_called()
                self.assertNotIn("valor-que-nao-sai", erro)
        return erro

    def test_ambiente_que_nao_e_dev(self) -> None:
        for valor in ("prod", "staging", "DEV", " dev", "development", ""):
            self.assertIn("KAMBA_ENV", self._recusa({**DEV, "KAMBA_ENV": valor}))

    def test_ambiente_ausente(self) -> None:
        sem = {k: v for k, v in DEV.items() if k != "KAMBA_ENV"}
        self.assertIn("nao esta definida", self._recusa(sem))

    def test_base_que_nao_e_a_da_pilha(self) -> None:
        for anfitriao in ("db.example.test", "127.0.0.1", "postgres.example.test", "POSTGRES", ""):
            self.assertIn("KAMBA_DB_HOST", self._recusa({**DEV, "KAMBA_DB_HOST": anfitriao}))
        self._recusa({k: v for k, v in DEV.items() if k != "KAMBA_DB_HOST"})

    def test_controlo_em_dev_chega_a_base(self) -> None:
        """Sem isto, um `main` que saisse sempre com 2 passava os casos de cima."""
        with (
            mock.patch.dict(os.environ, DEV, clear=True),
            mock.patch.object(ligacao, "ligar", side_effect=semente.Falha("chegou")) as ligar,
        ):
            self.assertEqual(_main("--dentro", "semear", "--kid", KID)[0], 1)
            ligar.assert_called_once()


    def test_um_erro_da_base_nao_leva_a_linha_recusada(self) -> None:
        import pg8000.dbapi

        erro = pg8000.dbapi.DatabaseError({"C": "23505", "n": "uma_uq", "D": "valor-que-nao-sai"})
        with (
            mock.patch.dict(os.environ, DEV, clear=True),
            mock.patch.object(ligacao, "ligar", side_effect=erro),
        ):
            codigo, saida, texto = _main("--dentro", "semear", "--kid", KID)
        self.assertEqual((codigo, saida), (1, ""))
        self.assertIn("23505 uma_uq", texto)
        self.assertNotIn("valor-que-nao-sai", texto)


class TestRecusasNoAnfitriao(unittest.TestCase):
    def setUp(self) -> None:
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.env = Path(pasta.name) / "ensaio.env"

    def _correr(self, texto: str, ambiente: dict[str, str] | None = None) -> tuple[int, str, str]:
        self.env.write_bytes(texto.encode())
        with (
            mock.patch.dict(os.environ, ambiente or {}, clear=True),
            mock.patch.object(semente.subprocess, "run") as correr,
        ):
            r = _main("--env", str(self.env))
            correr.assert_not_called()
        return r

    def test_o_env_sem_kamba_env_ou_com_outro(self) -> None:
        for texto in ("X=1\n", "KAMBA_ENV=\n", "KAMBA_ENV=prod\n", "KAMBA_ENV=staging\n"):
            with self.subTest(texto):
                self.assertEqual(self._correr(texto)[0], 2)

    def test_o_ambiente_do_processo_manda_sobre_o_env(self) -> None:
        self.assertEqual(self._correr("KAMBA_ENV=dev\n", {"KAMBA_ENV": "prod"})[0], 2)
        self.assertEqual(self._correr("KAMBA_ENV=dev\n", {"KAMBA_ENV": ""})[0], 2)

    def test_env_que_nao_existe(self) -> None:
        codigo, _, erro = _main("--env", str(self.env))
        self.assertEqual(codigo, 2)
        self.assertIn("gerar.py", erro)

    def test_docker_de_outra_maquina(self) -> None:
        for local in ("unix:///var/run/docker.sock", "npipe:////./pipe/docker_engine", "tcp://127.0.0.1:2375"):
            semente.exigir_docker_local(local)
        for fora in (
            "ssh://eu@servidor", "tcp://10.0.0.1:2375", "tcp://localhost.example.test:1",
            "npipe:////servidor/pipe/docker_engine", "",
        ):
            with self.subTest(fora), self.assertRaises(semente.Recusa):
                semente.exigir_docker_local(fora)

    def test_pilha_de_outro_compose(self) -> None:
        for dev in (
            "/repo/infra/compose/docker-compose.dev.yml",
            "C:\\repo\\infra\\compose\\docker-compose.dev.yml",
            "/repo/docker-compose.dev.yml,/tmp/sobreposicao.yml",
        ):
            semente.exigir_pilha_de_dev(dev)
        for outro in (
            "", "/repo/docker-compose.staging.yml", "/repo/docker-compose.prod.yml",
            "/repo/docker-compose.dev.yml,/repo/docker-compose.prod.yml", "/x/nao-docker-compose.dev.yml",
        ):
            with self.subTest(outro), self.assertRaises(semente.Recusa):
                semente.exigir_pilha_de_dev(outro)

    def test_sem_a_pilha_de_pe_nao_se_corre_contentor_nenhum(self) -> None:
        pilha = semente.Pilha(self.env, {"KAMBA_ENV": "dev"}, "x")
        vazio = mock.Mock(stdout="")
        with (
            mock.patch.object(semente, "_docker", return_value="unix:///var/run/docker.sock"),
            mock.patch.object(pilha, "correr", return_value=vazio) as correr,
            self.assertRaises(semente.Recusa),
        ):
            semente.semear(pilha, 1)
        correr.assert_called_once_with("ps", "-q", "postgres")

    LOCAL = "unix:///var/run/docker.sock"
    ETIQUETA = "/repo/infra/compose/docker-compose.dev.yml"
    VALORES = {"KAMBA_ENV": "dev", "KAMBA_SECRET_PEPPER_CONTACT_HMAC": f"dev1:{'A' * 43}="}

    def _semear(self, anfitriao: str, etiqueta: str, valores: dict[str, str]) -> None:
        """`semear` com os dois `docker` que as recusas leem, e nenhum contentor a serio."""
        pilha = semente.Pilha(self.env, valores, "x")
        self.na_base = mock.Mock(side_effect=semente.Falha("chegou"))
        with (
            mock.patch.object(semente, "_docker", side_effect=[anfitriao, etiqueta]),
            mock.patch.object(pilha, "correr", return_value=mock.Mock(stdout="abc\n")),
            mock.patch.object(pilha, "na_base", self.na_base),
        ):
            semente.semear(pilha, 1)

    def test_controlo_com_tudo_de_dev_chega_ao_contentor(self) -> None:
        with self.assertRaisesRegex(semente.Falha, "chegou"):
            self._semear(self.LOCAL, self.ETIQUETA, self.VALORES)
        self.na_base.assert_called_once_with("--dentro", "semear", "--kid", "dev1")

    def test_cada_recusa_trava_antes_do_contentor(self) -> None:
        """A ligacao das recusas, e nao so as funcoes: cada uma, sozinha, trava."""
        pepper = "KAMBA_SECRET_PEPPER_CONTACT_HMAC"
        for nome, anfitriao, etiqueta, muda in (
            ("ambiente", self.LOCAL, self.ETIQUETA, {"KAMBA_ENV": "prod"}),
            ("docker", "ssh://eu@servidor", self.ETIQUETA, {}),
            ("pilha", self.LOCAL, "/repo/docker-compose.prod.yml", {}),
            ("pepper sem kid", self.LOCAL, self.ETIQUETA, {pepper: "A" * 43 + "="}),
            ("pepper por gerar", self.LOCAL, self.ETIQUETA, {pepper: "mude-me-localmente"}),
        ):
            with self.subTest(nome):
                with self.assertRaises(semente.Recusa) as erro:
                    self._semear(anfitriao, etiqueta, {**self.VALORES, **muda})
                self.na_base.assert_not_called()
                self.assertNotIn("A" * 43, str(erro.exception))


class TestToken(unittest.TestCase):
    def test_acrescenta_no_fim_e_nao_toca_no_resto(self) -> None:
        from env_dev import gerar

        for antes in (b"A=1\n", b"A=1", b"A=1\r\nB=2\r\n", f"{semente.VARIAVEL_DO_CANAL}=\n".encode(), b""):
            with self.subTest(antes), tempfile.TemporaryDirectory() as pasta:
                env = Path(pasta) / "x.env"
                env.write_bytes(antes)
                semente.guardar_token(env, "QUJD+/==")
                depois = env.read_bytes()
                self.assertTrue(depois.startswith(antes))
                lido = gerar.ler(depois.decode())
                self.assertEqual(lido[semente.VARIAVEL_DO_CANAL], "QUJD+/==")
                if antes.startswith(b"A="):
                    self.assertEqual(lido["A"], "1")

    def test_a_variavel_e_a_da_referencia_e_o_compose_passa_a_ao_consumidor(self) -> None:
        familia, instancia = semente.REF_DO_CANAL.split("/")
        self.assertEqual(semente.VARIAVEL_DO_CANAL, f"KAMBA_SECRET_{familia.upper()}__{instancia}")
        compose = semente.COMPOSE.read_text(encoding="utf-8")
        linha = f"{semente.VARIAVEL_DO_CANAL}: ${{{semente.VARIAVEL_DO_CANAL}:-}}"
        self.assertEqual(compose.count(linha), 1)
        bloco = compose.split(f"\n  {semente.CONSUMIDOR}:\n")[1].split("\n  worker-canal-ponte-idx:\n")[0]
        self.assertIn(linha, bloco)


class TestValores(unittest.TestCase):
    def test_os_limites_sao_os_do_plano_free(self) -> None:
        planos = kamba_yaml.load_file(RAIZ / "registry" / "plans.yaml")["plans"]
        (entitlement,) = planos["free"]["entitlements"]
        self.assertEqual(entitlement["modulo"], "vendedor")
        self.assertEqual(entitlement["limites"], semente.LIMITES)

    def test_a_confianca_e_a_da_configuracao(self) -> None:
        texto = (RAIZ / "packages/core-ts/src/confianca/config.ts").read_text(encoding="utf-8")
        self.assertIn(f'"{semente.VERSAO_DA_CONFIANCA}"', texto)
        self.assertIn(f"{semente.TECTO_DO_NIVEL_ZERO:_}", texto)

    def test_as_ofertas_cabem_nos_limites(self) -> None:
        for sku, nome, preco in semente.OFERTAS:
            self.assertLess(preco, semente.LIMITES["manual_dupla_acima_minor"], sku)
            self.assertFalse(any(letra.isdigit() for letra in nome), nome)


class TestBase(ComBase):
    """`semear_base` contra a base, pelos papeis de producao."""

    def setUp(self) -> None:
        super().setUp()
        self.conexao = self.ligar("admin")
        self.cursor = self.conexao.cursor()
        self.cursor.execute("UPDATE platform.hmac_key_versions SET estado = 'retirada' WHERE estado = 'actual'")

    @contextlib.contextmanager
    def como(self, papel: str):
        """O `como` da semente, numa transaccao so. O papel e o de `ligacao.PAPEIS`."""
        self.cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (semente.TENANT,))
        self.cursor.fetchone()
        self.cursor.execute(f"SET LOCAL ROLE {ligacao.PAPEIS[papel]}")
        yield self.cursor
        self.cursor.execute("RESET ROLE")

    def _ler(self, sql: str, parametros: tuple = ()) -> list[list]:
        self.cursor.execute(sql, parametros)
        return [list(x) for x in self.cursor.fetchall()]

    def test_duas_corridas_deixam_as_mesmas_linhas(self) -> None:
        """Linha a linha, com as datas: a segunda corrida nao escreve nada."""
        tabelas = [t for t in semente.CONTADAS if t not in ("platform.offer_terms", "idx.search_doc")]
        tabelas += ["platform.events_outbox", "platform.audit_log", "platform.ts_signal"]

        def fotografia() -> dict[str, list]:
            fotos = {}
            for tabela in tabelas:
                coluna = "id" if tabela == "platform.tenants" else "tenant_id"
                filtro = (
                    "" if tabela in semente.GLOBAIS
                    else f"WHERE t.{coluna} = '{semente.TENANT}'"
                )
                # O `ctid` ve um UPDATE que grave os mesmos valores.
                fotos[tabela] = self._ler(
                    f"SELECT to_jsonb(t)::text, t.ctid::text FROM {tabela} t {filtro} ORDER BY 1"
                )
            return fotos

        semente.semear_base(self.como, KID)
        semente.conferir_base(self.como)
        primeira, contagens = fotografia(), semente.contar(self.como)
        semente.semear_base(self.como, KID)
        self.assertEqual(fotografia(), primeira)
        self.assertEqual(semente.contar(self.como), contagens)
        for tabela in tabelas:
            if tabela != "platform.ts_signal":
                self.assertTrue(primeira[tabela], f"{tabela}: a primeira corrida nao a encheu")
        # A conta nasce antes da activacao, e por isso nao e um sinal de T&S.
        self.assertEqual(primeira["platform.ts_signal"], [])
        tipos = self._ler(
            "SELECT tipo FROM platform.events_outbox WHERE tenant_id = %s ORDER BY tipo", (semente.TENANT,)
        )
        self.assertEqual(tipos, [["tenant.activated"], ["tenant.approved"], ["tenant.provisioned"]])

    def test_a_loja_fica_como_uma_mensagem_precisa(self) -> None:
        semente.semear_base(self.como, KID)
        self.assertEqual(
            self._ler(
                "SELECT c.tenant_id::text, c.id::text, c.estado, t.estado, c.origem, t.tipo, "
                "       t.medusa_merchant_id IS NOT NULL "
                "  FROM platform.tenant_channels c JOIN platform.tenants t ON t.id = c.tenant_id "
                " WHERE c.phone_number_id = %s",
                (semente.PHONE_NUMBER_ID,),
            ),
            [[semente.TENANT, semente.CANAL, "ativo", "ativo", "pme", "pme", True]],
        )
        for limite in (
            "manual_max_minor", "manual_daily_max_minor",
            "manual_max_por_contacto_24h", "manual_dupla_acima_minor",
        ):
            self.assertEqual(
                self._ler("SELECT platform.ten_tecto(%s, %s)", (semente.TENANT, limite)),
                [[semente.LIMITES[limite]]],
            )
        self.assertEqual(
            self._ler("SELECT modulo FROM platform.entitlements WHERE tenant_id = %s", (semente.TENANT,)),
            [["vendedor"]],
        )

    def test_a_guarda_do_piloto_arranca_verde(self) -> None:
        semente.semear_base(self.como, KID)
        self.cursor.execute("SET LOCAL ROLE kamba_resolver")
        verificar_arranque(self.conexao, {"KAMBA_FASE": "piloto"})
        # O controlo: a mesma guarda, com o canal semeado fora do Fluxo A.
        self.cursor.execute("RESET ROLE")
        self.cursor.execute(
            "UPDATE platform.tenant_channels SET origem = 'plataforma' WHERE id = %s", (semente.CANAL,)
        )
        self.cursor.execute("SET LOCAL ROLE kamba_resolver")
        with self.assertRaises(FluxoBNoPiloto):
            verificar_arranque(self.conexao, {"KAMBA_FASE": "piloto"})

    def test_a_versao_da_chave_de_pesquisa_fica_actual(self) -> None:
        semente.semear_base(self.como, KID)
        actual = "SELECT kid FROM platform.hmac_key_versions WHERE estado = 'actual'"
        self.assertEqual(self._ler(actual), [[KID]])
        with self.assertRaisesRegex(semente.Falha, "outra versao actual"):
            semente.semear_base(self.como, "outro-kid")
        self.assertEqual(self._ler(actual), [[KID]])

    def test_conferir_apanha_a_loja_trocada(self) -> None:
        semente.semear_base(self.como, KID)
        for sql, nome in (
            (f"UPDATE platform.tenant_channels SET estado = 'desligado' WHERE id = '{semente.CANAL}'", "canal"),
            (
                "UPDATE platform.payment_confirmers SET ativo = false "
                f"WHERE contact_id = '{semente.CONFIRMADOR}'", "confirmador",
            ),
            (f"DELETE FROM platform.payment_accounts WHERE id = '{semente.CONTA}'", "conta"),
            (f"UPDATE platform.tenants SET estado = 'suspenso' WHERE id = '{semente.TENANT}'", "tenant"),
            ("UPDATE platform.entitlements SET limites = limites - 'manual_max_minor'", "entitlements"),
            (
                "INSERT INTO platform.entitlements (tenant_id, modulo) "
                f"VALUES ('{semente.TENANT}', 'concierge')", "entitlements",
            ),
            ("DELETE FROM platform.trust_level", "confianca"),
        ):
            with self.subTest(nome):
                self.cursor.execute("SAVEPOINT s")
                self.cursor.execute(sql)
                with self.assertRaisesRegex(semente.Falha, nome):
                    semente.conferir_base(self.como)
                self.cursor.execute("ROLLBACK TO SAVEPOINT s")

    def _encomenda(self, total: int) -> str:
        """Uma encomenda de um cliente que nao e o confirmador, como o COM a escreve."""
        cliente = str(uuid.uuid4())
        with self.como("identity") as c:
            c.execute(
                "INSERT INTO platform.contacts (contact_id, tenant_id) VALUES (%s, %s)",
                (cliente, semente.TENANT),
            )
        with self.como("app") as c:
            c.execute(
                "INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, "
                " lines_snapshot) VALUES (%s, %s, %s, %s, '[]'::jsonb) RETURNING id::text",
                (semente.TENANT, cliente, f"intent-{uuid.uuid4().hex[:12]}", total),
            )
            return c.fetchone()[0]

    COBRANCA = (
        "INSERT INTO platform.payment_charges (tenant_id, order_id, account_id, provider, metodo, "
        " amount_minor, valid_until) VALUES (%s, %s, %s, 'manual', 'manual', %s, now() + interval '1 day')"
    )

    def test_uma_cobranca_de_uma_encomenda_da_loja_insere_se(self) -> None:
        semente.semear_base(self.como, KID)
        encomenda = self._encomenda(450_000)
        with self.como("app") as c:
            c.execute(self.COBRANCA, (semente.TENANT, encomenda, semente.CONTA, 450_000))
        self.assertEqual(
            self._ler(
                "SELECT estado, amount_minor FROM platform.payment_charges WHERE order_id = %s", (encomenda,)
            ),
            [["iniciada", 450_000]],
        )

    def test_controlo_a_cobranca_depende_do_que_a_semente_poe(self) -> None:
        """Acima do tecto, sem nivel de confianca, e sem a conta: as tres recusam."""
        semente.semear_base(self.como, KID)
        acima = semente.TECTO_DO_NIVEL_ZERO + 1
        grande, encomenda = self._encomenda(acima), self._encomenda(450_000)
        for nome, estrago, pedido in (
            ("tecto", "SELECT 1", (grande, semente.CONTA, acima)),
            ("nivel", "DELETE FROM platform.trust_level", (encomenda, semente.CONTA, 450_000)),
            ("conta", "SELECT 1", (encomenda, str(uuid.uuid4()), 450_000)),
        ):
            with self.subTest(nome):
                self.cursor.execute("SAVEPOINT caso")
                self.cursor.execute(estrago)
                with self.como("app") as c:
                    self.assertErroSql(VIOLACAO_DE_CHECK, c, self.COBRANCA, (semente.TENANT, *pedido))
                self.cursor.execute("ROLLBACK TO SAVEPOINT caso")


if __name__ == "__main__":
    unittest.main()
