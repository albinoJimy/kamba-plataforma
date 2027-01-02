"""Cada processo nosso tem alvo no Prometheus, e o Prometheus chega-lhe (KAM-449).

O `pay`, o `com-pagamentos` e o `worker-canal-hnd` correram sem alvo ate ao KAM-449, e nada
ficou vermelho: as regras `consumidor-sem-alvo` e `onboarding-sem-alvo` do lint conhecem listas
escritas a mao. Aqui o ponto de partida e o compose: um servico construido por nos (`build:`)
tem alvo ou dispensa escrita, em `prod` e em `staging`, que leem o mesmo `prometheus.yml`.

Nao le o codigo a procura da rota: um servico novo sem `/metrics` tambem fica vermelho, e a
dispensa dele diz porque. Que cada alvo responde mede-se em `staging`, com o `up`.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from compose_prod import lint
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]

#: Os servicos construidos por nos sem alvo, e porque.
DISPENSAS = {
    "offboarding-dados": "so serve `/healthz`; as metricas das fases sao do `onboarding-lote` (KAM-210)",
    "gwy-canais": "so serve `/healthz` e a rota que liga um numero: um pedido por loja nova, e a falha diz-se no registo (KAM-515)",
}

#: As dos servicos que so `staging` corre.
SO_EM_STAGING = {
    "gestao": "pagina interna, sem metricas, numa rede sem o Prometheus; parada, ninguem perde nada, e a consola continua (KAM-653)",
    "gestao-porteiro": "so a pagina dos gestores o chama, na mesma rede; parado, decide-se na consola (KAM-654)",
    "conversor": "so abre ficheiros, numa rede sem o Prometheus; quando falha, quem o chamou di-lo no registo e na idade dos casos (KAM-531)",
}

#: Portas que nenhuma variavel do compose diz: a interna do `gwy` e a de omissao do `server.ts` dele.
POR_OMISSAO = {("gwy", 3010)}


def dispensas(ambiente: str) -> dict[str, str]:
    return DISPENSAS | (SO_EM_STAGING if ambiente == "staging" else {})


def alvos(configuracao: dict) -> dict[str, set[int]]:
    """{servico: portas} que o Prometheus raspa no `/metrics`, por DNS ou por endereco escrito."""
    lidos: dict[str, set[int]] = {}
    for raspagem in configuracao.get("scrape_configs") or []:
        if raspagem.get("metrics_path", "/metrics") != "/metrics":
            continue
        for descoberta in raspagem.get("dns_sd_configs") or []:
            for nome in (descoberta.get("names") or []) if descoberta.get("type") == "A" else []:
                lidos.setdefault(nome, set()).add(int(descoberta["port"]))
        for fixo in raspagem.get("static_configs") or []:
            for alvo in fixo.get("targets") or []:
                nome, _, porta = str(alvo).rpartition(":")
                lidos.setdefault(nome, set()).add(int(porta))
        # So o que o repositorio traz escrito: os ficheiros que so um dos ambientes monta (KAM-575).
        for descoberta in raspagem.get("file_sd_configs") or []:
            for caminho in descoberta.get("files") or []:
                texto = (RAIZ / "infra/compose/prometheus/alvos" / Path(caminho).name).read_text(encoding="utf-8")
                for nome, porta in re.findall(r'^- targets: \["([a-z0-9-]+):(\d+)"\]$', texto, re.MULTILINE):
                    lidos.setdefault(nome, set()).add(int(porta))
    return lidos


def _redes(ficheiro, chaves: dict) -> set[str]:
    return set(lint._lista(ficheiro, chaves, "networks")) or set(lint._submapa(ficheiro, chaves, "networks"))


def problemas(ficheiro, raspados: dict[str, set[int]], dispensas: dict[str, str]) -> list[str]:
    """O que impede o Prometheus de ler um processo nosso deste compose."""
    do_prometheus = _redes(ficheiro, ficheiro.servicos["prometheus"][1])
    achados: list[str] = []
    for nome, (_no, chaves) in sorted(ficheiro.servicos.items()):
        if "build" not in chaves:
            continue
        if nome not in raspados:
            if nome not in dispensas:
                achados.append(f"{nome}: sem alvo nem dispensa")
            continue
        if nome in dispensas:
            achados.append(f"{nome}: tem alvo e dispensa")
        if not _redes(ficheiro, chaves) & do_prometheus:
            achados.append(f"{nome}: nenhuma rede em comum com o Prometheus")
        sonda = " ".join(lint._lista(ficheiro, lint._submapa(ficheiro, chaves, "healthcheck"), "test"))
        ditas = set(lint._ambiente(ficheiro, chaves).values())
        for porta in sorted(raspados[nome]):
            if (nome, porta) not in POR_OMISSAO and str(porta) not in ditas and f":{porta}/" not in sonda:
                achados.append(f"{nome}: a porta {porta} do alvo nao e a de nenhuma variavel nem da sonda")
    achados += [f"{nome}: dispensa de um servico que nao existe" for nome in dispensas if nome not in ficheiro.servicos]
    return achados


class TestAlvos(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        dados = lint.ler(RAIZ)
        cls.composes = {"prod": dados.prod, "staging": dados.staging}
        cls.raspados = alvos(load_file(RAIZ / lint.PROMETHEUS))

    def test_todos_os_processos_tem_alvo_ou_dispensa(self) -> None:
        for ambiente, ficheiro in self.composes.items():
            with self.subTest(ambiente):
                self.assertEqual(problemas(ficheiro, self.raspados, dispensas(ambiente)), [])

    def test_sem_o_alvo_falha(self) -> None:
        for nome in ("pay", "com-pagamentos", "worker-canal-hnd"):
            for ambiente, ficheiro in self.composes.items():
                with self.subTest(nome, ambiente=ambiente):
                    menos = {k: v for k, v in self.raspados.items() if k != nome}
                    self.assertEqual(problemas(ficheiro, menos, dispensas(ambiente)), [f"{nome}: sem alvo nem dispensa"])

    def test_sem_a_dispensa_falha(self) -> None:
        self.assertEqual(
            problemas(self.composes["prod"], self.raspados, {}),
            ["gwy-canais: sem alvo nem dispensa", "offboarding-dados: sem alvo nem dispensa"],
        )

    def test_a_porta_errada_falha(self) -> None:
        achados = problemas(self.composes["prod"], self.raspados | {"pay": {3031}}, DISPENSAS)
        self.assertEqual(len(achados), 1)
        self.assertIn("pay: a porta 3031", achados[0])

    def test_uma_dispensa_a_mais_falha(self) -> None:
        achados = problemas(self.composes["prod"], self.raspados, DISPENSAS | {"pay": "x", "nenhum": "x"})
        self.assertEqual(achados, ["pay: tem alvo e dispensa", "nenhum: dispensa de um servico que nao existe"])

    def test_o_prometheus_so_na_app_nao_chega_ao_com_pagamentos(self) -> None:
        """A rede `ops` e o unico caminho: o `com-pagamentos` nao entra na `app` (KAM-449)."""
        for ambiente, ficheiro in self.composes.items():
            with self.subTest(ambiente):
                redes = _redes(ficheiro, ficheiro.servicos["com-pagamentos"][1])
                self.assertEqual(redes, {"data", "ops"})
                self.assertEqual(redes & _redes(ficheiro, ficheiro.servicos["prometheus"][1]), {"ops"})

    def test_uma_replica_por_endereco_e_varias_por_dns(self) -> None:
        """Por DNS, um processo que nao arranca perde o `up`; por endereco, so se le uma replica."""
        forma = {
            r["job_name"]: "dns" if "dns_sd_configs" in r else "endereco"
            for r in load_file(RAIZ / lint.PROMETHEUS)["scrape_configs"]
        }
        self.assertEqual(
            {j: forma[j] for j in ("pay", "com_pagamentos", "hnd")},
            {"pay": "endereco", "com_pagamentos": "endereco", "hnd": "dns"},
        )

    def test_outro_caminho_ou_outro_tipo_de_dns_nao_conta(self) -> None:
        dns = {"names": ["pay"], "type": "A", "port": 3030}
        self.assertEqual(alvos({"scrape_configs": [{"dns_sd_configs": [dns]}]}), {"pay": {3030}})
        self.assertEqual(alvos({"scrape_configs": [{"metrics_path": "/x", "dns_sd_configs": [dns]}]}), {})
        self.assertEqual(alvos({"scrape_configs": [{"dns_sd_configs": [dns | {"type": "SRV"}]}]}), {})


if __name__ == "__main__":
    unittest.main()
