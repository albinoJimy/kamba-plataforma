"""O ponto de entrada da retencao diaria (KAM-280), sem base nem rede.

A purga em si mede-se no `libs/py-core/tests/test_retencao.py` e contra PostgreSQL no
`db/tests/test_retencao_bd.py`; aqui mede-se a ligacao: os dois papeis, a recusa antes
de ligar, as particoes pela pasta da base, o delegado do `lg` e o codigo de saida.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from kamba_agr import retencao, retencao_diaria

AMBIENTE = {
    "KAMBA_ENV": "staging",
    "KAMBA_DB_HOST": "postgres",
    "KAMBA_DB_PORT": "5432",
    "KAMBA_DB_NAME": "kamba_ensaio",
    "KAMBA_SECRET_DB_BATCH_PASSWORD": "senha-do-lote-de-ensaio",
    "KAMBA_SECRET_DB_MIGRATOR_PASSWORD": "senha-do-dono-de-ensaio",
}
AGORA = datetime(2026, 12, 2, 3, 0, tzinfo=timezone.utc)


class _Pg8000:
    """O `pg8000.dbapi` fingido: regista quem liga e com que papel."""

    def __init__(self) -> None:
        self.ligados: list[dict] = []

    def connect(self, **argumentos):
        self.ligados.append(argumentos)
        return types.SimpleNamespace(autocommit=True)


class TestMontar(unittest.TestCase):
    def montar(self, ambiente=AMBIENTE, **opcoes):
        return retencao_diaria.montar(ambiente, armazenamento="o-armazenamento", agora=AGORA,
                                      particoes=opcoes.pop("particoes", lambda abrir: ("gestor", abrir)))

    def test_a_purga_e_o_lote_e_as_particoes_sao_do_dono(self):
        falso = _Pg8000()
        modulo = types.ModuleType("pg8000")
        modulo.dbapi = falso
        execucao = self.montar()
        with mock.patch.dict(sys.modules, {"pg8000": modulo, "pg8000.dbapi": falso}):
            execucao.abrir_ligacao()
            _, abrir_dono = execucao.particoes
            abrir_dono()
        self.assertEqual([x["user"] for x in falso.ligados], ["kamba_batch", "kamba_migrator"])
        self.assertEqual(
            [x["password"] for x in falso.ligados], ["senha-do-lote-de-ensaio", "senha-do-dono-de-ensaio"],
        )
        self.assertEqual({x["database"] for x in falso.ligados}, {"kamba_ensaio"})
        self.assertEqual({x["application_name"] for x in falso.ligados}, {"kamba-retencao-diaria"})

    def test_a_execucao_leva_o_armazenamento_o_relogio_e_o_delegado_do_lg(self):
        with mock.patch.object(retencao, "varrer", return_value=["t1", "t2"]) as varrer, mock.patch.object(
            retencao, "podar", return_value=3
        ) as podar:
            execucao = self.montar()
            self.assertEqual(execucao.delegados["lg_checkpoints"]("a-ligacao-do-lote", AGORA), 5)
        varrer.assert_called_once_with("a-ligacao-do-lote", AGORA)
        podar.assert_called_once_with("a-ligacao-do-lote", AGORA)
        self.assertEqual(execucao.storage, "o-armazenamento")
        self.assertEqual(execucao.agora, AGORA)
        self.assertFalse(execucao.dry_run)
        self.assertIsNone(execucao.anos_fiscais, "o prazo fiscal nao esta verificado: nada fiscal se apaga")
        self.assertEqual(set(execucao.delegados), {"lg_checkpoints"})
        self.assertIn("lg_checkpoints", {c.nome for c in execucao.politica}, "o delegado tem de casar uma classe")

    def test_sem_uma_senha_recusa_antes_de_ligar(self):
        for nome in ("KAMBA_SECRET_DB_BATCH_PASSWORD", "KAMBA_SECRET_DB_MIGRATOR_PASSWORD", "KAMBA_DB_NAME"):
            with self.subTest(nome), self.assertRaises(retencao_diaria.ConfiguracaoEmFalta) as erro:
                self.montar({k: v for k, v in AMBIENTE.items() if k != nome})
            self.assertIn(nome, str(erro.exception))
            self.assertNotIn("senha-do", str(erro.exception))

    def test_uma_porta_que_nao_e_numero_recusa(self):
        with self.assertRaises(retencao_diaria.ConfiguracaoEmFalta):
            self.montar(AMBIENTE | {"KAMBA_DB_PORT": "cinco"})


class TestParticoes(unittest.TestCase):
    def test_o_gestor_vem_da_pasta_da_base(self):
        gestor = retencao_diaria.gestor_de_particoes(lambda: None)
        self.assertEqual(type(gestor).__name__, "GestorDeParticoes")

    def test_sem_o_ficheiro_recusa(self):
        with tempfile.TemporaryDirectory() as pasta, self.assertRaises(retencao_diaria.ConfiguracaoEmFalta):
            retencao_diaria.gestor_de_particoes(lambda: None, Path(pasta))

    def test_a_imagem_leva_tudo_o_que_o_gestor_importa(self):
        """KAM-564: um `import` novo no `db/particoes.py` parou a tarefa so na imagem, que da `db/` leva dois ficheiros."""
        raiz = retencao_diaria.PASTA_DA_BASE.parent
        copiados = re.search(r"^COPY ((?:db/\S+ )+)db/$", (raiz / "services/agr/Dockerfile").read_text(encoding="utf-8"), re.M)
        self.assertIsNotNone(copiados, "o Dockerfile do AGR deixou de copiar a `db/` numa linha: reve este ensaio")
        with tempfile.TemporaryDirectory() as pasta:
            (Path(pasta) / "db").mkdir()
            for ficheiro in copiados[1].split():
                shutil.copy(raiz / ficheiro, Path(pasta) / ficheiro)
            feito = subprocess.run(
                [sys.executable, "-c", "import sys; from pathlib import Path; from kamba_agr import retencao_diaria as r; "
                 "r.gestor_de_particoes(lambda: None, Path(sys.argv[1]))", str(Path(pasta) / "db")],
                cwd=pasta, capture_output=True, text=True, timeout=60,
                env={"PATH": "", "PYTHONPATH": f"{raiz / 'libs/py-core/src'}:{raiz / 'services/agr/src'}"})
        self.assertEqual(feito.returncode, 0, feito.stderr[-600:])

    def test_a_pasta_da_base_e_a_da_arvore(self):
        self.assertTrue((retencao_diaria.PASTA_DA_BASE / "particoes.py").is_file())


class TestDesfecho(unittest.TestCase):
    def test_uma_unidade_falhada_sai_com_1(self):
        falhada = types.SimpleNamespace(sev2=True)
        self.assertEqual(retencao_diaria.desfecho(falhada), (1, "retencao_com_falhas"))
        self.assertEqual(retencao_diaria.desfecho(types.SimpleNamespace(sev2=False)), (0, "retencao_ok"))


if __name__ == "__main__":
    unittest.main()
