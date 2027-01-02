"""Os textos do PARAR em `staging` (KAM-585): o guiao sobre o do G2, os textos da arvore e o veredicto, com um no falso."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from k3s_staging import aplicar, conversa, jornada, textos_do_parar

RAIZ = Path(__file__).resolve().parents[3]
CONFIGURACAO = {"POSTGRES_USER": "admin", "KAMBA_DB_NAME": "base"}


class TestGuiao(unittest.TestCase):
    def test_troca_o_laco_do_g2_pela_medicao_e_compila(self) -> None:
        texto = textos_do_parar.guiao("staging", ["k"], CONFIGURACAO, textos_do_parar.da_arvore(RAIZ))
        texto.encode("ascii")
        compile(texto, "guiao", "exec")
        self.assertNotIn(conversa.LACO_DO_G2, texto)
        self.assertIn("    medir_os_textos_do_parar()\n", texto)

    def test_um_g2_mudado_recusa_em_vez_de_correr_outra_coisa(self) -> None:
        with mock.patch.object(jornada, "guiao", return_value="outro guiao\n"):
            with self.assertRaises(aplicar.Recusado):
                textos_do_parar.guiao("staging", ["k"], CONFIGURACAO, {})

    def test_so_staging(self) -> None:
        with self.assertRaises(aplicar.Recusado):
            textos_do_parar.comando(mock.Mock(), mock.Mock(ambiente="prod", ssh="x", chave="y"), transporte=["nada"])

    def test_le_os_dois_textos_da_arvore(self) -> None:
        lidos = textos_do_parar.da_arvore(RAIZ)
        self.assertEqual(len({*lidos["textos"]}), 2)
        with mock.patch.object(Path, "read_text", return_value="nada"):
            with self.assertRaises(aplicar.Recusado):
                textos_do_parar.da_arvore(RAIZ)


class Falhou(Exception):
    pass


DA_ARVORE = {"versao": "4", "textos": ["a", "b"]}


class No:
    """O no falso. `defeito` e o que se parte."""

    def __init__(self, defeito: str = "") -> None:
        self.defeito = defeito
        self.contacto, self.wamids, self.chaves = "c", [], []
        self.escritas, self.da_ultima, self.por_entregar = [], 0, 0
        self.modo, self.avisos = "bot", 0

    def escrever(self, texto: str) -> None:
        self.wamids.append(f"wamid.{len(self.wamids)}")
        retoma = texto in ("continuar", "Continuar.") and self.defeito != "nao retoma"
        self.escritas.append(f"t{len(self.escritas)}")
        self.da_ultima = self.por_entregar = 0
        accao = {"saber_mais": "enviar_politica", "PARAR": "registar_revogacao"}.get(texto, "aviso")
        if texto == "PARAR":
            self.modo, self.avisos = "pausada", 0
        elif self.modo == "humano":
            accao = "nada" if self.defeito == "botao mudo" else "ja_com_a_loja"
        elif self.modo == "pausada" and retoma and (self.avisos or self.defeito == "retoma sem aviso"):
            self.modo, accao = "bot", "agr"
        elif self.modo == "pausada" and self.avisos == 2:
            self.modo, accao = "humano", "passou"
        elif self.modo == "pausada":
            # So conta como visto depois de entregue, como no `SQL_AVISOS_DO_TECTO`.
            self.por_entregar = 1
            self.da_ultima = {"sem aviso de pausa": 0, "dois avisos de pausa": 2}.get(self.defeito, 1)
        if self.defeito == f"aviso em vez de {texto}":
            accao = "aviso"
        self.chaves += [f"{accao}:{self.wamids[-1]}"] * (2 if self.defeito == f"dobra {texto}" else 1)

    tocar = escrever

    def exigir_saida(self, _rotulo: str) -> None:
        pass

    def exigir_modo(self, _rotulo: str, modo: str) -> None:
        if self.defeito == "nao pausa" or self.modo != modo:
            raise Falhou(modo)

    def sql(self, pergunta: str) -> list[list[str]]:
        if "q:motivos" in pergunta:
            return [["falar_com_a_loja" if self.defeito == "motivo falso" else "sem_escolha_no_aviso"]]
        if "q:entregue" in pergunta:
            self.avisos += self.por_entregar
            return []
        if "q:avisos-de-pausa" in pergunta:
            assert f"> '{self.escritas[-1]}'" in pergunta and ":pausa$" in pergunta
            return [["id", "failed", "1"]] * self.da_ultima
        return [["id", "failed", "1"] for c in self.chaves if f"= '{c}'" in pergunta]

    def kubectl(self, *_partes: str, **_opcoes: object) -> SimpleNamespace:
        lido = dict(DA_ARVORE, versao="3") if self.defeito == "Pod antigo" else DA_ARVORE
        return SimpleNamespace(returncode=0, stdout="" if self.defeito == "Pod calado" else json.dumps(lido))


def medir(defeito: str = "") -> None:
    no = No(defeito)
    espaco = {
        "json": json, "Falhou": Falhou, "Cliente": lambda: no, "sql": no.sql, "kubectl": no.kubectl, "ESPACO": "e", "NA_PASTA": "p",
        "ESPEC": {"lancador": []}, "NODE_DO_PARAR": "n", "DA_ARVORE": DA_ARVORE, "FINAIS": ("recusado_pelo_destino",),
        "REPETICAO": ":r[0-9]+(:pausa)?$", "esperar": lambda condicao, _segundos=0: condicao(),
        "de": lambda _l: "recusado_pelo_destino", "emitir": lambda *_a, **_k: None,
        "pods_de": lambda _d: [] if defeito == "sem Pods" else ["pod/1", "pod/2"],
    }
    exec(textos_do_parar.MEDICAO, espaco)  # noqa: S102 - o guiao e nosso
    espaco["medir_os_textos_do_parar"]()


class TestVeredicto(unittest.TestCase):
    def test_passa_com_os_textos_certos(self) -> None:
        medir()

    def test_cada_defeito_reprova(self) -> None:
        for defeito in ("Pod antigo", "Pod calado", "sem Pods", "aviso em vez de saber_mais", "aviso em vez de PARAR", "dobra PARAR", "nao pausa",
                        "nao retoma", "retoma sem aviso", "motivo falso", "botao mudo", "sem aviso de pausa", "dois avisos de pausa"):
            with self.subTest(defeito), self.assertRaises(Falhou):
                medir(defeito)


if __name__ == "__main__":
    unittest.main()
