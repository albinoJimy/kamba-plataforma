"""O telefone de entrada da loja de `staging` (KAM-498): o codigo do painel cifra, a base guarda, o painel le.

O `db/loja_staging.py` pede ao `onboarding-web` em execucao que leia a lista autorizada dos SMS e cifre um dos
numeros. Aqui corre-se esse mesmo programa contra a base do gate, com chaves geradas nesta corrida, troca-se o
telefone com o papel verdadeiro, e le-se o resultado pelas portas com que o painel deixa entrar. Esta nesta suite
porque e a que tem o Node, o `@kamba/core-ts` e a base ao mesmo tempo.

**O que aqui nao se mede:** o SMS a chegar e a entrada num navegador, que se veem em `staging`.

Os numeros sao ficticios, com 999.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest import mock

import ligacao
import loja_staging as loja
from tests.base import BASE_DESCARTAVEL, ComBase
from tests_lote import node

sys.path.insert(0, str(node.RAIZ / "tools"))
from k3s_staging import dados_ficticios, fonte  # noqa: E402

PRIMEIRO, SEGUNDO = "+244999000498", "999000489"
#: Uma loja com um dado que ja foi cifra e deixou de abrir.
ESTRAGADA = "00000000-0000-4000-8000-0000006180ff"
#: E uma com um dado curto de mais, mas que nenhuma medicao escreveu.
POR_CONFIRMAR = "00000000-0000-4000-8000-0000006180fe"

#: As duas portas da entrada: o caso pelo HMAC do numero que se escreve, e o telefone que o caso tem.
ENTRAR = """
const [tenantId, onboardingId, escrito] = process.argv.slice(1);
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const i = await import('@kamba/core-ts/inscricao');
const pg = (await import('pg')).default;
const cofre = new EnvSecretProvider({ ambiente: 'staging' });
const telefone = new i.Telefone(escrito, await i.anelDoPepper(cofre));
const bd = new pg.Client({ connectionString: process.env.ONBOARDING_APP_DB_URL });
await bd.connect();
const { rows } = await bd.query('SELECT id::text FROM platform.registo_casos_vivos_por_telefone($1)', [telefone.hmac]);
await bd.query('BEGIN');
await bd.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
const fase = (await bd.query('SELECT fase FROM platform.onboarding_case WHERE id = $1', [onboardingId])).rows[0]?.fase;
const lido = await i.lerTelefoneDoCaso(await i.lerAnelDoTelefone(cofre))(bd, { tenantId, onboardingId });
await bd.query('COMMIT');
await bd.end();
process.stdout.write(JSON.stringify({ fase, casos: rows.map((l) => l.id), igual: lido?.revelar() === telefone.revelar() }));
"""


LER_O_NIF = """
const [tenantId, onboardingId] = process.argv.slice(1);
const { EnvSecretProvider } = await import('@kamba/core-ts/secrets');
const i = await import('@kamba/core-ts/inscricao');
const pg = (await import('pg')).default;
const cofre = new EnvSecretProvider({ ambiente: 'staging' });
const bd = new pg.Client({ connectionString: process.env.ONBOARDING_APP_DB_URL });
await bd.connect();
await bd.query("SELECT set_config('app.tenant_id', $1, false)", [tenantId]);
const { rows } = await bd.query('SELECT nif_enc FROM platform.onboarding_case WHERE id = $1', [onboardingId]);
const anel = i.anelDosDados('kek_dados_do_caso', await cofre.getRing('kek_dados_do_caso'));
const nif = i.decifrarDadoDoCaso(anel, { tenantId, onboardingId }, 'nif_enc', rows[0].nif_enc);
const [pepper] = await i.anelDoPepper(cofre);
const vivo = await bd.query('SELECT id::text FROM platform.registo_caso_vivo_por_nif($1)', [new i.Nif(nif, pepper).hmac]);
await bd.end();
process.stdout.write(JSON.stringify({ nif, caso: vivo.rows[0]?.id }));
"""


def _anel(kid: str) -> str:
    return f"{kid}:{base64.b64encode(secrets.token_bytes(32)).decode()}"


class TestTelefoneDaLoja(ComBase):
    LOJAS = [loja.TENANT, loja.OUTRO_TENANT, ESTRAGADA, POR_CONFIRMAR]

    def setUp(self) -> None:
        super().setUp()
        # Sem `node` no PATH o ensaio corre na rede do contentor da base, onde a porta e a dela.
        onde = (os.environ["KAMBA_DB_HOST"], os.environ["KAMBA_DB_PORT"]) if shutil.which("node") else (
            "127.0.0.1", "5432")
        remendo = mock.patch.dict(os.environ, {
            "ONBOARDING_APP_DB_URL": "postgresql://kamba_app:{}@{}:{}/{}".format(
                os.environ["KAMBA_SECRET_DB_APP_PASSWORD"], *onde, BASE_DESCARTAVEL),
            # O que o painel e o lote tem, para o `dados-ficticios` (KAM-618).
            "KAMBA_ENV": "staging",
            **{variavel: "postgresql://{}:{}@{}:{}/{}".format(papel, os.environ[senha], *onde, BASE_DESCARTAVEL) for variavel, papel, senha in (
                ("ONBOARDING_IDENTITY_DB_URL", "kamba_identity", "KAMBA_SECRET_DB_IDENTITY_PASSWORD"),
                ("KAMBA_LOTE_DB_URL", "kamba_batch", "KAMBA_SECRET_DB_BATCH_PASSWORD"))},
            "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": base64.b64encode(secrets.token_bytes(32)).decode(),
            "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": _anel("tel-1"),
            "KAMBA_SECRET_KEK_DADOS_DO_CASO": _anel("dados-1"),
            "KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS": PRIMEIRO,
        })
        remendo.start()
        self.addCleanup(remendo.stop)
        self.admin = self.ligar("admin")
        self.admin.autocommit = True
        self.limpar()
        self.sql("INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', 'Loja de ensaio')", loja.TENANT)
        self.sql("INSERT INTO platform.onboarding_case (id, tenant_id, origem, nome_negocio, categoria_declarada, "
                 " nif_enc, nif_hmac, phone_enc, phone_hmac, fase) VALUES (%s, %s, 'convite', 'Loja de ensaio', %s, "
                 " %s, %s, %s, %s, 'activo')", loja.CASO, loja.TENANT, loja.CATEGORIA, b"\x00", loja._octetos("nif"),
                 *loja.TELEFONE_INVENTADO)

    def tearDown(self) -> None:
        # Antes do `super`, que fecha as ligacoes: a base e a mesma para a suite toda.
        self.limpar()
        super().tearDown()

    def sql(self, texto: str, *parametros) -> list:
        cursor = self.admin.cursor()
        cursor.execute(texto, parametros)
        return [list(x) for x in cursor.fetchall()] if cursor.description else []

    def limpar(self) -> None:
        self.sql("DELETE FROM platform.evt_dlq_aprovacoes a USING platform.events_dlq d "
                 " WHERE a.dlq_id = d.id AND d.tenant_id = ANY(%s)", self.LOJAS)
        self.sql("DELETE FROM platform.events_dlq WHERE tenant_id = ANY(%s)", self.LOJAS)
        self.sql("DELETE FROM platform.onboarding_case WHERE tenant_id = ANY(%s)", self.LOJAS)
        self.sql("DELETE FROM platform.tenants WHERE id = ANY(%s)", self.LOJAS)

    def tratar_o_provisionamento(self, estado: str = "aberta") -> None:
        self.sql("INSERT INTO platform.events_dlq (consumer, event_id, tipo, versao, tenant_id, envelope, erro, "
                 " tentativas, estado, resolvido_at, resolvido_por) VALUES ('dono', gen_random_uuid(), "
                 " 'tenant.provisioned', 2, %s, '{}', 'x', 6, %s, CASE WHEN %s <> 'aberta' THEN now() END, "
                 " CASE WHEN %s <> 'aberta' THEN 'ensaio' END)", loja.TENANT, estado, estado, estado)

    def entradas(self) -> list:
        return [x[0] for x in self.sql("SELECT estado FROM platform.events_dlq WHERE tenant_id = %s", loja.TENANT)]

    def no_node(self, programa: str, *args: str) -> dict:
        with tempfile.TemporaryDirectory() as pasta:
            r = node.correr(["--input-type=module", "-e", programa, loja.TENANT, loja.CASO, *args],
                            Path(pasta) / "saida")
        self.saida = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def perguntar(self, escolha: str = "") -> dict:
        r = self.no_node(loja.TELEFONE, escolha)
        for numero in (PRIMEIRO, SEGUNDO):
            self.assertNotIn(numero[-9:], self.saida)
        return r

    @contextlib.contextmanager
    def como(self, papel: str):
        """O `ligacoes()` do passo de dentro: uma ligacao do papel, com o tenant no contexto."""
        conexao = ligacao.ligar(papel)
        try:
            cursor = conexao.cursor()
            cursor.execute("SELECT set_config('app.tenant_id', %s, true)", (loja.TENANT,))
            yield cursor
            conexao.commit()
        finally:
            conexao.close()

    def telefone(self) -> list:
        return [bytes(x) for x in self.sql(
            "SELECT phone_enc, phone_hmac FROM platform.onboarding_case WHERE id = %s", loja.CASO)[0]]

    def test_o_telefone_da_lista_entra_e_o_segundo_semear_deixa_o_como_esta(self) -> None:
        self.tratar_o_provisionamento()
        r = self.perguntar()
        self.assertEqual(r["estado"], "cifrado")
        self.assertIs(r["noutra_loja"], False)
        self.assertEqual(loja.trocar_telefone(self.como, r["cifra"], r["hmac"], 0), {"trocado": True})
        # Uma entrada aberta reprocessava-se, e o consumidor punha este telefone como dono da conversa.
        self.assertEqual(self.entradas(), ["descartada"])
        # Escrito como uma pessoa o escreve, da a loja; outro numero nao da nenhuma.
        self.assertEqual(self.no_node(ENTRAR, "999 000 498"), {"fase": "activo", "casos": [loja.CASO], "igual": True})
        self.assertEqual(self.no_node(ENTRAR, SEGUNDO), {"fase": "activo", "casos": [], "igual": False})
        # Repetir: o painel ja diz que e verdadeiro, mesmo com outra escolha, e a troca nao lhe mexe.
        posto = self.telefone()
        self.assertEqual(self.perguntar("1"), {"estado": "verdadeiro"})
        self.assertEqual(loja.trocar_telefone(self.como, "11" * 80, "22" * 32, 0), {"trocado": False})
        self.assertEqual(self.telefone(), posto)

    def test_o_que_as_medicoes_inventaram_passa_a_abrir_e_o_resto_fica(self) -> None:
        """KAM-618: o guiao verdadeiro do `dados-ficticios`, com os papeis da base e o codigo do painel."""
        curto = ("00000000-0000-4000-8000-000000618001", loja.OUTRO_TENANT)
        estragado = ("00000000-0000-4000-8000-000000618002", ESTRAGADA)
        alheio = ("00000000-0000-4000-8000-000000618003", POR_CONFIRMAR)
        for (caso, tenant), cifra, nome in ((curto, b"m" * 16, "Medicao KAM-537 a meio"), (estragado, b"m" * 28, "Medicao KAM-537 b"),
                                            (alheio, b"m" * 16, "Medicao KAM-531 a mao")):
            self.sql("INSERT INTO platform.onboarding_case (id, tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, "
                     " phone_enc, phone_hmac, fase) VALUES (%s, %s, 'convite', %s, %s, %s, %s, %s, %s, 'cancelado')",
                     caso, tenant, nome, loja.CATEGORIA, cifra, loja._octetos("n" + caso), cifra, loja._octetos("t" + caso))
        cifras = lambda: self.sql("SELECT id::text, nif_enc, nif_hmac, phone_enc, phone_hmac FROM platform.onboarding_case "
                                  " WHERE tenant_id = ANY(%s) ORDER BY id", self.LOJAS)
        antes = {x[0]: x[1:] for x in cifras()}
        r = self.arrumar()
        # A loja de teste fica com o telefone inventado, que e do `semear`; o de 28 octetos podia ser um dado estragado.
        self.assertEqual(r.stdout.splitlines(), [
            "ficticios postos: 2 NIF e 1 telefones", "por confirmar, e ficou como estava: loja " + POR_CONFIRMAR,
            "kek_telefone_do_caso: vistas 4, ilegiveis 3, por passar 3", "kek_dados_do_caso: vistas 4, ilegiveis 2, por passar 2",
            "pepper_onboarding_ident: vistas 8, ilegiveis 5, por passar 5"], r.stderr)
        self.assertEqual(r.returncode, 3)
        depois = cifras()
        por_caso = {x[0]: x[1:] for x in depois}
        for intacto in (estragado[0], alheio[0]):
            self.assertEqual(por_caso[intacto], antes[intacto])
        self.assertEqual(por_caso[loja.CASO][2:], antes[loja.CASO][2:])
        self.assertEqual(self.no_node(LER_O_NIF), {"nif": "0000" + "%06d" % (int(loja.CASO[-8:], 16) % 1000000), "caso": loja.CASO})
        self.assertIn("ficticios postos: 0 NIF e 0 telefones", self.arrumar().stdout)
        self.assertEqual(cifras(), depois)
        self.sql("DELETE FROM platform.onboarding_case WHERE id = ANY(%s)", [estragado[0], alheio[0]])
        self.sql("UPDATE platform.onboarding_case SET phone_enc = nif_enc WHERE id = %s", loja.CASO)
        self.assertIn("pepper_onboarding_ident: vistas 4, ilegiveis 1, por passar 1", self.arrumar().stdout)
        os.environ["KAMBA_ENV"] = "prod"
        r = self.arrumar()
        self.assertEqual((r.returncode, cifras()[0][1]), (1, depois[0][1]))

    def arrumar(self) -> subprocess.CompletedProcess:
        """O guiao, com um `kubectl` que corre aqui o que se pede ao Pod, sem o lancador.

        Da lista das lojas so passam as deste ensaio: as que os outros modulos deixam na base mudavam as contagens."""
        falso = textwrap.dedent("""
            import re, subprocess, sys
            a = sys.argv[1:]
            comando = a[a.index("--") + 1 + %d:]
            lojas = "--lojas" in comando
            feito = subprocess.run(comando, cwd=%r, stdout=subprocess.PIPE if lojas else None, text=True)
            if lojas:
                nossas = [x for x in feito.stdout.splitlines() if any(loja in x for loja in %r)]
                total = [x for x in feito.stdout.splitlines() if "lojas_a_passar_" in x]
                print("\\n".join(nossas + [re.sub(r"(lojas_a_passar_)[0-9]+", r"\\g<1>%%d" %% len(nossas), x) for x in total]))
            sys.exit(feito.returncode)
        """) % (len(fonte.LANCADOR), str(node.RAIZ), list(self.LOJAS))
        node._ligar_modulos()
        return subprocess.run([sys.executable, "-c", dados_ficticios.guiao_da_arrumacao(node.RAIZ, [sys.executable, "-c", falso])], capture_output=True, text=True, timeout=600)

    def test_com_dois_numeros_escolhe_se_pela_posicao_e_de_fora_nao_ha(self) -> None:
        self.tratar_o_provisionamento()
        os.environ["KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS"] = f"{PRIMEIRO}, {SEGUNDO}"
        self.assertEqual(self.perguntar(), {"estado": "por_escolher", "numeros": 2})
        for fora in ("0", "3", "-1", "1.5", "999000477", "x"):
            with self.subTest(fora=fora):
                self.assertEqual(self.perguntar(fora), {"estado": "fora_da_lista", "numeros": 2})
        r = self.perguntar("2")
        loja.trocar_telefone(self.como, r["cifra"], r["hmac"], 0)
        self.assertEqual(self.no_node(ENTRAR, SEGUNDO), {"fase": "activo", "casos": [loja.CASO], "igual": True})

    def test_sem_lista_sem_chave_ou_com_um_numero_estragado(self) -> None:
        for lista in ("", " , "):
            os.environ["KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS"] = lista
            self.assertEqual(self.perguntar(), {"estado": "sem_lista"})
        # Um numero que nao serve: o nome do erro, e nenhum algarismo dele.
        # Tambem quando o escolhido serve: o envio recusa a lista inteira, e nenhum SMS saia.
        for lista, escolha in (("99900049", ""), (f"{PRIMEIRO} 99900049", "1")):
            os.environ["KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS"] = lista
            self.assertEqual(self.perguntar(escolha), {"estado": "erro", "erro": "IdentificadorInvalidoError"})
            self.assertIsNone(re.search(r"\d", self.saida), self.saida)
        os.environ["KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS"] = PRIMEIRO
        del os.environ["KAMBA_SECRET_KEK_TELEFONE_DO_CASO"]
        self.assertEqual(self.perguntar(), {"estado": "sem_chave", "falta": ["kek_telefone_do_caso"]})

    def test_o_mesmo_numero_escrito_de_duas_maneiras_e_um_so_e_noutra_loja_avisa(self) -> None:
        self.tratar_o_provisionamento()
        os.environ["KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS"] = f"{PRIMEIRO}, {PRIMEIRO[1:]}, {PRIMEIRO[-9:]}"
        r = self.perguntar()
        self.assertEqual(r["estado"], "cifrado")
        self.sql("INSERT INTO platform.tenants (id, tipo, nome) VALUES (%s, 'pme', 'Outra')", loja.OUTRO_TENANT)
        self.sql("INSERT INTO platform.onboarding_case (tenant_id, origem, nome_negocio, categoria_declarada, nif_enc, "
                 " nif_hmac, phone_enc, phone_hmac) VALUES (%s, 'convite', 'Outra', %s, %s, %s, %s, %s)",
                 loja.OUTRO_TENANT, loja.CATEGORIA, b"\x00", loja._octetos("outro"), b"\x00", bytes.fromhex(r["hmac"]))
        self.assertIs(self.perguntar()["noutra_loja"], True)

    def test_antes_do_provisionamento_tratado_nao_troca(self) -> None:
        r = self.perguntar()
        # Uma `reprocessada` ainda volta ao consumidor: tambem nao chega.
        for estado in (None, "reprocessada"):
            if estado:
                self.tratar_o_provisionamento(estado)
            with self.subTest(estado=estado), self.assertRaisesRegex(loja.Falha, "o dono da conversa"):
                loja.trocar_telefone(self.como, r["cifra"], r["hmac"], 0)
        self.assertEqual(self.telefone(), list(loja.TELEFONE_INVENTADO))
        with self.assertRaises(loja.Recusa):
            loja.trocar_telefone(self.como, "", r["hmac"], 0)
