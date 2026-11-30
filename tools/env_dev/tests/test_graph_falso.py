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


def desvios(texto: str) -> list[str]:
    """O que o compose perdeu do que o KAM-265 pede. Vazio = conforme."""
    documento = arvore_yaml.ler(texto)
    raiz = documento.mapa(documento.raiz)
    servicos = {n: documento.mapa(no) for n, no in documento.mapa(raiz["services"]).items()}
    redes = documento.mapa(raiz["networks"])
    internas = {
        nome for nome, no in redes.items()
        if (interna := documento.mapa(no).get("internal")) is not None and interna.texto() == "true"
    }

    def das(servico: str) -> set[str]:
        # A forma de lista, que e a deste ficheiro: um mapa (com `aliases`) nao se le.
        return set(documento.itens(servicos[servico]["networks"]))

    achados: list[str] = []
    for nome in (CONSUMIDOR, GRAPH):
        for chave in ("ports", "extra_hosts", "network_mode", "env_file", "dns"):
            if chave in servicos[nome]:
                achados.append(f"{nome}: {chave}")
        if not das(nome) <= internas:
            achados.append(f"{nome}: rede com saida")
    if not das(CONSUMIDOR) & das(GRAPH):
        achados.append("o consumidor nao ve o Graph falso")
    if das(GRAPH) != {"graph"} or {n for n in servicos if "networks" in servicos[n] and "graph" in das(n)} != {
        CONSUMIDOR, GRAPH,
    }:
        achados.append("a rede `graph` nao e so dos dois")
    ambiente = documento.mapa(servicos[CONSUMIDOR]["environment"])
    if VARIAVEL not in ambiente or ambiente[VARIAVEL].texto() != f"http://{GRAPH}:3026":
        achados.append("a base da Graph do consumidor")
    if set(documento.mapa(servicos[GRAPH]["environment"])) != {"NODE_ENV"}:
        achados.append("o ambiente do Graph falso")
    if GRAPH not in documento.mapa(servicos[CONSUMIDOR]["depends_on"]):
        achados.append("o consumidor nao espera pelo Graph falso")
    return achados


class TestCompose(unittest.TestCase):
    def test_conforme(self):
        self.assertEqual(desvios(COMPOSE), [])

    def test_canarios(self):
        redes = "    networks:\n      - data\n      - graph\n    depends_on:\n"
        so_graph = "    networks:\n      - graph\n\n"
        base = f"      {VARIAVEL}: http://{GRAPH}:3026\n"
        rede = "  graph:\n    # KAM-265: o consumidor e o Graph falso, e mais ninguem. Sem rota de saida.\n    driver: bridge\n"
        ambiente = "      dockerfile: tools/meta-sim/Dockerfile\n    environment:\n      NODE_ENV: development\n"
        for velho, novo in (
            (redes, redes.replace("      - data\n", "      - app\n      - data\n")),
            (redes, redes.replace("      - graph\n", "")),
            (redes, "    extra_hosts:\n      - \"a:1.1.1.1\"\n" + redes),
            (so_graph, so_graph.replace("- graph", "- app")),
            (so_graph, "    ports:\n      - \"127.0.0.1:3026:3026\"\n" + so_graph),
            (so_graph, "    env_file: ../../.env\n" + so_graph),
            (ambiente, ambiente + "      KAMBA_SECRET_X: ${KAMBA_SECRET_X:-}\n"),
            (rede + "    internal: true\n", rede),
            (base, ""),
            (base, f"      {VARIAVEL}: ${{{VARIAVEL}:-http://{GRAPH}:3026}}\n"),
            ("      graph-falso:\n        condition: service_healthy\n", ""),
        ):
            with self.subTest(velho=velho, novo=novo):
                self.assertEqual(COMPOSE.count(velho), 1, velho)
                self.assertNotEqual(desvios(COMPOSE.replace(velho, novo)), [])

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
