"""Os avisos da Meta em `staging` (KAM-441): o guiao sobre o do G2, e o veredicto contra um no falso."""

from __future__ import annotations

import json
import re
import unittest
from contextlib import contextmanager
from unittest import mock

from k3s_staging import aplicar, avisos_da_meta, conversa, jornada

CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = avisos_da_meta.guiao("staging", ["k"], CONFIGURACAO)
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_avisos_da_meta()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                avisos_da_meta.guiao("staging", ["k"], CONFIGURACAO)

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            avisos_da_meta.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])


class Falhou(Exception):
    pass


class No:
    """O no falso: um canal que obedece aos avisos, com um relogio proprio. `mal` e o que nele esta estragado."""

    def __init__(self, mal: str = "") -> None:
        self.mal = mal
        self.agora = 1_000_000.0
        self.canal = {"estado": "ativo", "motivo": None, "avisos": {}}
        self.registo: list[str] = []
        self.resposta: dict[str, object] | None = None
        self.passos: dict[str, bool] = {}
        self.reposto = False
        self.numeros = "2" if mal == "outro numero" else "1"

    def proibido(self) -> bool:
        a = self.canal["avisos"].get("responder")
        return self.canal["estado"] == "desligado" or bool(a and a["ate"] > self.agora)

    def no_pod(self, _pod: str, _codigo: str, corpo: str) -> mock.Mock:
        [entrada] = json.loads(corpo)["entry"]
        valor, em = entrada["changes"][0]["value"], entrada["time"]
        evento = valor["event"]
        self.registo.append(evento)
        c, avisos = self.canal, self.canal["avisos"]
        if evento == "ACCOUNT_RESTRICTION":
            r = valor["restriction_info"][0]
            chave = "iniciar_conversas" if "BIZ" in r["restriction_type"] else "responder"
            if chave not in avisos or avisos[chave]["em"] <= em or self.mal == "o antigo ganha":
                avisos[chave] = {"activo": True, "em": em, "ate": r["expiration"]}
                c.update(estado="restrito", motivo="policy")
        elif evento == "ACCOUNT_OFFBOARDED" and self.mal != "nao desliga":
            c["estado"] = "desligado"
        elif evento == "ACCOUNT_RECONNECTED":
            c["estado"] = "restrito"
            if self.resposta and self.mal != "a resposta perde-se":
                self.resposta.update(entregue="t", envios="1")
        elif evento.startswith("MEDICAO") and self.mal == "o desconhecido muda":
            c["estado"] = "desligado"
        return mock.Mock(returncode=0, stdout="200")

    def sql(self, texto: str) -> list[list[str]]:
        q = re.search(r"/\*q:(\w+)\*/", texto)
        assert q is not None
        c, avisos = self.canal, self.canal["avisos"]
        if q[1] == "relogio":
            return [[str(self.agora)]]
        if q[1] == "numeros":
            return [[self.numeros]]
        if q[1] == "guardar":
            return [[json.dumps(c).encode().hex()]]
        if q[1] == "estado_do_canal":
            return [[c["estado"], c["motivo"] or "", str(avisos.get("iniciar_conversas", {}).get("ate", ""))]]
        if q[1] == "registados":
            alvo = re.search(r"valor_novo, '(\w+)'", texto)
            assert alvo is not None
            return [[str(self.registo.count(alvo[1]))]]
        if q[1] == "ao_dono":
            return [["0" if self.mal == "o dono nao sabe" else "1"]]
        if q[1] == "proibido":
            return [["true" if "responder" in avisos else ""]]
        if q[1] == "respostas_de":
            r = self.resposta
            return [] if r is None else [["r1", str(r["entregue"]), str(r["envios"])]]
        if q[1] == "repor":
            c.update(estado="ativo", motivo=None, avisos={})
            self.reposto = True
        return []

    def correr(self) -> bool:
        no = self

        class Cliente:
            contacto = "c1"

            def __init__(self) -> None:
                self.escritas: list[str] = []

            def consentir(self, _texto: str) -> None:
                pass

            def escrever(self, _texto: str) -> None:
                self.escritas.append(str(no.agora))
                saiu = not no.proibido() or no.mal == "responde na mesma"
                no.resposta = {"entregue": "t" if saiu else "f", "envios": "1" if saiu else "0"}

        @contextmanager
        def dono_desviado():
            yield mock.Mock(ficticio=Cliente())

        @contextmanager
        def a_repor():
            yield

        def dormir(s: float) -> None:
            no.agora += s

        def esperar(condicao, segundos=60):
            r = condicao()
            if not r:
                dormir(segundos)
            return r

        def exigir(rotulo, ok, motivo, **_):
            no.passos[rotulo] = bool(ok)
            if not ok:
                raise Falhou(motivo)

        espaco = {
            "TENANT": "t", "TRACO": "x", "WABA": "w", "TELEFONE_ID": "p", "ESPEC": {"node": ""}, "json": json, "Falhou": Falhou,
            "time": mock.Mock(time=lambda: no.agora, monotonic=lambda: no.agora, sleep=dormir),
            "sql": no.sql, "um": lambda t: (no.sql(t) or [[""]])[0][0], "no_pod": no.no_pod, "esperar": esperar, "exigir": exigir,
            "emitir": lambda passo, ok, **_: no.passos.__setitem__(passo, ok), "Cliente": Cliente, "dono_desviado": dono_desviado,
            "a_repor": a_repor, "flag_do_pod": lambda *_: "" if no.mal == "sem a flag" else "ligada",
        }
        exec(avisos_da_meta.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso, e o no e falso
        try:
            espaco["medir_os_avisos_da_meta"]()
        except Falhou:
            return False
        return True


class TestMedicao(unittest.TestCase):
    def test_passa_e_repoe_o_canal(self) -> None:
        no = No()
        self.assertTrue(no.correr(), no.passos)
        self.assertTrue(all(no.passos.values()), no.passos)
        self.assertEqual(no.canal, {"estado": "ativo", "motivo": None, "avisos": {}})

    def test_nada_se_envia_sem_a_flag_ou_com_outro_numero_na_conta(self) -> None:
        for mal in ("sem a flag", "outro numero"):
            with self.subTest(mal):
                no = No(mal)
                self.assertFalse(no.correr())
                self.assertEqual(no.registo, [])

    def test_cada_defeito_reprova_e_o_canal_volta(self) -> None:
        for mal in ("o desconhecido muda", "o dono nao sabe", "o antigo ganha", "responde na mesma", "nao desliga", "a resposta perde-se"):
            with self.subTest(mal):
                no = No(mal)
                self.assertFalse(no.correr(), no.passos)
                self.assertTrue(no.reposto)
                self.assertEqual(no.canal["estado"], "ativo")


if __name__ == "__main__":
    unittest.main()
