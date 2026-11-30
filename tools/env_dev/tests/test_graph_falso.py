"""O consumidor de dev fala com o Graph falso e nao sai para a Internet (KAM-265).

Le-se o compose, sem pilha. O que so uma pilha mostra (as ligacoes de dentro do
contentor e a resposta a chegar) mede-o o `db/ensaio_graph_falso.py`.

Cada regra tem um canario: uma alteracao ao compose que a tem de partir.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from supply_chain import arvore_yaml, dockerfile

RAIZ = Path(__file__).resolve().parents[3]
PASTA = RAIZ / "infra/compose"
COMPOSE = (PASTA / "docker-compose.dev.yml").read_text(encoding="utf-8")
CONSUMIDOR = "worker-canal-consumidor"
GRAPH = "graph-falso"
VARIAVEL = "KAMBA_META_GRAPH_BASE"


#: As chaves de cada um, por inteiro: uma a mais muda o que ele alcanca ou recebe
#: (`ports`, `volumes`, `env_file`, `extra_hosts`, `network_mode`, `privileged`).
DAS_OMISSOES = {
    "restart", "read_only", "user", "security_opt", "cap_drop", "tmpfs", "networks", "environment", "logging",
}
CHAVES = {
    CONSUMIDOR: DAS_OMISSOES | {"profiles", "build", "command", "healthcheck", "depends_on"},
    GRAPH: DAS_OMISSOES | {"build", "healthcheck"},
}


def desvios(texto: str) -> list[str]:
    """O que o compose perdeu do que o KAM-265 pede. Vazio = conforme."""
    documento = arvore_yaml.ler(texto)
    raiz = documento.mapa(documento.raiz)
    servicos = {n: documento.mapa(no) for n, no in documento.mapa(raiz["services"]).items()}
    internas = {
        nome for nome, no in documento.mapa(raiz["networks"]).items()
        if (interna := documento.mapa(no).get("internal")) is not None and interna.texto() == "true"
    }

    def das(servico: str) -> set[str]:
        # A forma de lista, que e a deste ficheiro. Um mapa (com `aliases`) da vazio.
        no = servicos[servico].get("networks")
        return set() if no is None else set(documento.itens(no))

    def valor(mapa: dict[str, arvore_yaml.No], nome: str) -> str:
        return mapa[nome].texto() if nome in mapa else ""

    achados: list[str] = []
    for nome, chaves in CHAVES.items():
        if set(servicos[nome]) != chaves:
            achados.append(f"chaves: {nome}")
    if das(CONSUMIDOR) != {"data", "graph"} or das(GRAPH) != {"graph"}:
        achados.append("redes")
    if not {"data", "graph"} <= internas:
        achados.append("rede com saida")
    if {n for n in servicos if "graph" in das(n)} - {CONSUMIDOR, GRAPH}:
        achados.append("intruso")
    do_consumidor = documento.mapa(servicos[CONSUMIDOR]["environment"])
    if valor(do_consumidor, VARIAVEL) != f"http://{GRAPH}:3026":
        achados.append("base")
    if valor(do_consumidor, "KAMBA_ENV") != "dev":
        achados.append("ambiente")
    if set(documento.mapa(servicos[GRAPH]["environment"])) != {"NODE_ENV"}:
        achados.append("ambiente do Graph falso")
    if set(documento.mapa(servicos[GRAPH]["build"])) != {"context", "dockerfile"}:
        achados.append("build do Graph falso")
    espera = documento.mapa(servicos[CONSUMIDOR]["depends_on"])
    if GRAPH not in espera or valor(documento.mapa(espera[GRAPH]), "condition") != "service_healthy":
        achados.append("espera")
    return achados


class TestCompose(unittest.TestCase):
    def test_conforme(self):
        self.assertEqual(desvios(COMPOSE), [])

    def test_canarios(self):
        """Cada alteracao dispara a sua regra, **e so ela**."""
        redes = "    networks:\n      - data\n      - graph\n    depends_on:\n"
        so_graph = "    networks:\n      - graph\n\n"
        base = f"      {VARIAVEL}: http://{GRAPH}:3026\n"
        rede = "  graph:\n    # KAM-265: o consumidor e o Graph falso, e mais ninguem. Sem rota de saida.\n    driver: bridge\n"
        ambiente = "      dockerfile: tools/meta-sim/Dockerfile\n    environment:\n      NODE_ENV: development\n"
        espera = "      graph-falso:\n        condition: service_healthy\n"
        do_perfil = "      KAMBA_CONSUMER: outbound\n      KAMBA_ENV: dev\n"
        do_gwy = "      KAMBA_AMBIENTE: dev\n"
        gwy = COMPOSE[COMPOSE.index("\n  gwy:\n"):]
        gwy = gwy[: gwy.index("    depends_on:\n")]
        self.assertIn(do_gwy, gwy)
        casos = [
            (redes, redes.replace("      - data\n", "      - app\n      - data\n"), "redes"),
            (redes, redes.replace("      - graph\n", ""), "redes"),
            (so_graph, so_graph.replace("- graph", "- app"), "redes"),
            (rede + "    internal: true\n", rede, "rede com saida"),
            (gwy, gwy.replace("      - data\n", "      - data\n      - graph\n"), "intruso"),
            (base, "", "base"),
            (base, f"      {VARIAVEL}: ${{{VARIAVEL}:-http://{GRAPH}:3026}}\n", "base"),
            (do_perfil, do_perfil.replace("dev", "${KAMBA_ENV:-dev}"), "ambiente"),
            (ambiente, ambiente + "      KAMBA_SECRET_META_APP_SECRET: ${KAMBA_SECRET_META_APP_SECRET:-}\n", "ambiente do Graph falso"),
            (ambiente, ambiente.replace("    environment", "      args:\n        X: ${KAMBA_SECRET_META_APP_SECRET:-}\n    environment"),
             "build do Graph falso"),
            (espera, "", "espera"),
            (espera, espera.replace("healthy", "started"), "espera"),
        ]
        for nome, ancora in ((CONSUMIDOR, redes), (GRAPH, so_graph)):
            for chave in (
                "ports", "extra_hosts", "network_mode", "env_file", "dns", "volumes", "privileged", "entrypoint",
                *(("command", "profiles") if nome == GRAPH else ()),
            ):
                casos.append((ancora, f"    {chave}: x\n" + ancora, f"chaves: {nome}"))
        for velho, novo, regra in casos:
            with self.subTest(velho=velho, novo=novo):
                self.assertEqual(COMPOSE.count(velho), 1, velho)
                self.assertNotEqual(velho, novo)
                self.assertEqual(desvios(COMPOSE.replace(velho, novo)), [regra])

    def test_so_o_compose_de_dev_o_tem(self):
        vistos = 0
        for caminho in sorted(PASTA.glob("docker-compose*.yml")):
            if caminho.name == "docker-compose.dev.yml":
                continue
            vistos += 1
            texto = caminho.read_text(encoding="utf-8")
            for proibido in (VARIAVEL, GRAPH, "tools/meta-sim"):
                self.assertNotIn(proibido, texto, caminho.name)
        self.assertGreaterEqual(vistos, 2)


class TestImagem(unittest.TestCase):
    def test_leva_o_que_o_servidor_importa_e_mais_nada(self):
        """Um `import` novo sem o `COPY` dele partia o arranque do contentor."""
        fonte = RAIZ / "tools/meta-sim/src"
        precisos: set[str] = set()
        por_ler = ["servidor.ts"]
        while por_ler:
            nome = por_ler.pop()
            if nome in precisos:
                continue
            precisos.add(nome)
            for alvo in re.findall(r'(?m)^(?:import|export)\b[^;]*?from "([^"]+)";', (fonte / nome).read_text(encoding="utf-8")):
                if alvo.startswith("./"):
                    por_ler.append(alvo[2:])
                else:
                    self.assertTrue(alvo.startswith("node:"), f"{nome} importa {alvo}")
        lidas = dockerfile.instrucoes((RAIZ / "tools/meta-sim/Dockerfile").read_text(encoding="utf-8"))
        copias = [x.argumentos.split() for x in lidas if x.nome == "COPY"]
        self.assertEqual(copias[0], ["tools/meta-sim/package.json", "./"])
        self.assertEqual(copias[1][-1], "src/")
        self.assertEqual({c.removeprefix("tools/meta-sim/src/") for c in copias[1][:-1]}, precisos)
        self.assertEqual(len(copias), 2)
        self.assertEqual(
            [x.argumentos for x in lidas if x.nome in ("CMD", "ENTRYPOINT")],
            ['["node", "src/servidor.ts", "--porta", "3026", "--endereco", "0.0.0.0"]'],
        )


if __name__ == "__main__":
    unittest.main()
