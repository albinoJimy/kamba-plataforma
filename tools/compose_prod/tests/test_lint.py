"""O `compose_prod` sobre a arvore real, e o que ele recusa (KAM-076).

A pergunta que estes testes respondem e a do KAM-026/KAM-027: *o que faria esta
bateria passar com o codigo do lint apagado?* Um `varrer` que devolvesse sempre
`[]` passava o primeiro teste e falhava todos os outros — e e por isso que os
outros existem.

A prova de que cada **regra** morde nao esta aqui: esta no canario, por mutacao
da arvore real (`tools/compose_prod/canario.py`), e o `test_canario.py` ao lado
corre-o. Aqui ficam as propriedades do conjunto e as recusas de configuracao.
"""

from __future__ import annotations

import re
import sys
import tempfile
import types
import unittest
from pathlib import Path

from compose_prod import canario, cli, envoy, lint
from compose_prod.egress_dez import DESTINOS
from kamba_yaml import load_file

RAIZ = Path(__file__).resolve().parents[3]


def _copia() -> tuple[tempfile.TemporaryDirectory, Path]:
    pasta = tempfile.TemporaryDirectory(prefix="compose-prod-teste-")
    destino = Path(pasta.name)
    canario._copiar(RAIZ, destino)
    return pasta, destino


class TestArvoreReal(unittest.TestCase):
    def test_o_compose_de_producao_esta_conforme(self) -> None:
        achados, _ = lint.varrer(RAIZ)
        self.assertEqual([str(a) for a in achados], [])

    def test_leu_o_conjunto_todo_e_nao_um_ficheiro_vazio(self) -> None:
        """Um verde sobre zero servicos nao e um verde."""
        _, numeros = lint.varrer(RAIZ)
        self.assertGreaterEqual(numeros["servicos"], 13)
        self.assertEqual(numeros["presentes"], numeros["servicos"])
        self.assertEqual(numeros["proibidos"], 6, "o criterio 1 nomeia seis servicos")
        self.assertGreater(numeros["pendentes"], 0)
        self.assertEqual(numeros["regras"], len(lint.REGRAS))

    def test_os_seis_nomes_proibidos_sao_os_do_criterio_1(self) -> None:
        dados = lint.ler(RAIZ)
        self.assertEqual(
            sorted(dados.proibidos),
            ["langfuse", "minio", "n8n", "nominatim", "storefront", "typebot"],
        )

    def test_as_quatro_redes_e_so_a_edge_tem_rota(self) -> None:
        # A quinta, `sto`, e interna, e so da borda e do armazenamento (KAM-255). As duas do
        # atendimento tambem sao internas, e isolam o Chatwoot (KAM-333, KAM-428).
        self.assertEqual(
            lint.REDES,
            {"edge": False, "app": True, "data": True, "ops": True, "sto": True,
             "atendimento": True, "atendimento-dados": True, "documentos": True},
        )
        self.assertEqual(lint.SO_NA_STO, {"proxy-tls", "seaweedfs"})
        # KAM-591: a dos documentos das lojas novas, interna; quem abre ficheiros de estranhos nao esta em `data`.
        self.assertEqual(lint.NA_DOCUMENTOS, {"antivirus", "conversor", "onboarding-lote"})
        self.assertEqual(lint.REDES_DE_QUEM_ABRE, {"antivirus": {"app", "documentos"}, "conversor": {"documentos"}})

    def test_a_soma_dos_limites_reconcilia_com_o_bloco_e_com_o_kam_187(self) -> None:
        """O bloco propoe limites que somam ~23,5 GB; o KAM-187 soma-lhes 1 088 MiB.

        Nao e um numero inventado aqui: e a soma das onze linhas de limites
        propostos do bloco KAM-076, repartida pelos servicos que o compose tem
        de facto (o Chatwoot em dois contentores, o COM a sair do orcamento do
        Medusa), **mais** o que o KAM-187 acrescentou com a razao escrita.

        **Era `soma == 24064` (23,5 GiB), e mudou com uma razao, nao para o
        ensaio passar.** Os 256 MiB do `worker-canal` saiam da linha «SO e
        proxies», que fechava exacta — e eram de um processo, o `server.ts`, que
        nao consumia nada. O KAM-187 trocou-o pelos quatro processos que fazem
        o trabalho, e a memoria deles **nao sai de nenhuma linha** do bloco: o
        doc 09 §4.2 nao tem linha para o *worker* (o KAM-084 §6.2 chama-lhe
        «linha em falta»). Os quatro somam 1 344 MiB e substituem os 256:

            24 064 - 256 + (2x256 + 2x192 + 2x128 + 192) = 25 152 MiB

        Se a reparticao deixar de fechar, um dos numeros esta errado e vale
        saber qual.
        """
        dados = lint.ler(RAIZ)
        soma = sum(s.memoria_mib for s in dados.manifesto.values())
        do_bloco = 24064
        do_worker_antes = 256
        do_worker_agora = sum(
            dados.manifesto[nome].memoria_mib
            for nome in (
                "worker-canal-entrada",
                "worker-canal-agr-shim",
                "worker-canal-publicador",
                "worker-canal-consumidor",
            )
        )
        self.assertEqual(do_worker_agora, 1344, "2x256 + 2x192 + 2x128 + 192")
        self.assertNotIn("worker-canal", dados.manifesto, "o `server.ts` saiu")
        # KAM-194: as duas pontes e o `idx`, 192 MiB cada, tambem sem linha no
        # bloco — somam-se como os quatro de cima, com a razao no manifesto.
        do_kam_194 = sum(
            dados.manifesto[nome].memoria_mib
            for nome in ("worker-canal-ponte-idx", "worker-canal-ponte-agr", "idx")
        )
        self.assertEqual(do_kam_194, 576, "3x192")
        # KAM-198: o processo de lote do onboarding, uma replica — tambem sem linha
        # no bloco, pela mesma razao. 192 MiB desde o KAM-448, que corre la um
        # segundo processo, e 512 desde o KAM-591, que lhe da os documentos das lojas novas.
        do_kam_198 = dados.manifesto["onboarding-lote"].memoria_mib
        self.assertEqual(do_kam_198, 512)
        # KAM-218: o processo das fases de dados do off-boarding, 256 MiB, uma
        # replica — tambem sem linha no bloco, pela mesma razao.
        do_kam_218 = dados.manifesto["offboarding-dados"].memoria_mib
        self.assertEqual(do_kam_218, 256)
        # KAM-225: o recolector do registo do PostgreSQL, 48 MiB **medidos**
        # (`docs/evidencia/KAM-225.md` §3), uma replica — tambem sem linha no
        # bloco, pela mesma razao. Da folga de 102 MiB ate aos 80% consome 48.
        do_kam_225 = dados.manifesto["registo-pg"].memoria_mib
        self.assertEqual(do_kam_225, 48)
        # KAM-241: o consumidor `dono`, 54 MiB **medidos** sob o proprio limite
        # (`docs/evidencia/KAM-238.md` §6), uma replica — a folga inteira que o
        # KAM-225 deixou. Fica a 0,4 MiB do tecto.
        do_kam_241 = dados.manifesto["onboarding-provisionamento"].memoria_mib
        self.assertEqual(do_kam_241, 54)
        # KAM-428: os tres processos que so `staging` tinha (2x192 + 256 + 192), pagos pela
        # reserva do Medusa, que o fundador mandou retirar do Piloto (D2 do KAM-381).
        do_kam_428 = sum(
            dados.manifesto[nome].memoria_mib for nome in ("worker-canal-hnd", "pay", "com-pagamentos")
        )
        self.assertEqual(do_kam_428, 832)
        # KAM-575: o `pgbackrest` que o bloco propunha com 256 passa a `copia-base` com 768, que e o que uma
        # copia e o restauro mensal pedem (`docs/evidencia/KAM-575.md`).
        do_kam_575 = dados.manifesto["copia-base"].memoria_mib - 256
        self.assertEqual(do_kam_575, 512)
        self.assertNotIn("pgbackrest", dados.manifesto)
        # KAM-591: o `conversor` e o `antivirus` dos documentos das lojas novas.
        do_kam_591 = sum(dados.manifesto[nome].memoria_mib for nome in ("conversor", "antivirus"))
        self.assertEqual(do_kam_591, 2560)
        do_medusa = 2048
        self.assertNotIn("medusa", dados.manifesto)
        self.assertEqual(
            soma,
            do_bloco - do_worker_antes + do_worker_agora + do_kam_194 + do_kam_198 + do_kam_218
            + do_kam_225 + do_kam_241 + do_kam_428 - do_medusa + do_kam_575 + do_kam_591,
        )
        self.assertEqual(soma, 28454)

    def test_a_soma_cabe_nos_80_por_cento_da_ram_do_host(self) -> None:
        """Criterio 4: «a soma dos `mem_limit` <= 80% da RAM (<= 25,6 GB)»."""
        dados = lint.ler(RAIZ)
        soma = sum(s.memoria_mib for s in dados.manifesto.values())
        tecto = lint.HOST_RAM_MIB * lint.FRACCAO_MAXIMA_PCT / 100
        self.assertLessEqual(soma, tecto)
        self.assertEqual(tecto, 26214.4, "80% de 32 GiB")

    def test_o_tecto_vem_do_codigo_e_nao_do_manifesto(self) -> None:
        """A prova deixou de ser circular.

        A revisão adversarial mediu que subir `fraccao_maxima_pct` de 80 para
        95, ou `host_ram_mib` de 32768 para 65536, punha o *lint* verde: os dois
        lados da comparação vinham do **mesmo ficheiro** que a regra lê. Hoje o
        tecto está em código e o manifesto tem de concordar com ele.
        """
        self.assertEqual(lint.HOST_RAM_MIB, 32768, "perfil P0 do doc 09 §4.4")
        self.assertEqual(lint.FRACCAO_MAXIMA_PCT, 80, "o critério 4 fixa 80%")
        dados = lint.ler(RAIZ)
        self.assertEqual(dados.host_ram_mib, lint.HOST_RAM_MIB)
        self.assertEqual(dados.fraccao_maxima_pct, lint.FRACCAO_MAXIMA_PCT)

    def test_a_reserva_real_conta_as_replicas(self) -> None:
        """O `mem_limit` é **por contentor**, e o `deploy.replicas` é honrado.

        Este é o teste que faltava quando a revisão adversarial encontrou o
        defeito: a soma contava o total de cada serviço **uma vez**, e o GWY
        reservava 2×512 MiB onde o bloco propõe «2×0,25 GB». Prende-se a
        reconciliação nos três sentidos — o total do manifesto, o total só dos
        presentes, e `mem_limit × replicas` lido do compose.
        """
        dados = lint.ler(RAIZ)
        presentes = {n: s for n, s in dados.manifesto.items() if s.estado == "presente"}

        do_compose = 0
        for nome, (_no, chaves) in dados.prod.servicos.items():
            bruto = lint._valor(dados.prod, chaves, "mem_limit")
            self.assertIsNotNone(bruto, nome)
            por_contentor = lint._memoria_mb(bruto or "")
            self.assertIsNotNone(por_contentor, f"{nome}: {bruto!r}")
            replicas = lint._replicas(dados, chaves)
            do_compose += int(por_contentor or 0) * replicas
            # E cada serviço, um a um: total do manifesto == limite × réplicas.
            self.assertAlmostEqual(
                (por_contentor or 0) * replicas,
                float(presentes[nome].memoria_mib),
                delta=0.5,
                msg=f"{nome}: {bruto} x {replicas} != {presentes[nome].memoria_mib} MiB",
            )

        # **KAM-080: de 14 para 15 presentes, e de 20 736 para 20 992 MiB.** O
        # `alertmanager` estava `pendente` com 256 MiB **ja orcamentados** desde
        # o KAM-076, e passou a `presente`. O que isso move e a reserva **real**
        # — a dos presentes —, e nao o total do manifesto: esse continua nos
        # 24 064 MiB que o teste seguinte prende, porque o manifesto ja contava
        # os pendentes. E a distincao que estes dois numeros existem para
        # mostrar.
        #
        # **KAM-187: de 15 para 18 presentes, e de 20 992 para 22 080 MiB.** O
        # `worker-canal` (256 MiB, o `server.ts`) saiu e entraram os quatro
        # processos (1 344 MiB). Aqui o total do manifesto **muda** — ao
        # contrario do que o KAM-080 fez —, porque nenhum dos quatro estava
        # orcamentado como `pendente`.
        #
        # **KAM-194: de 18 para 21 presentes, e de 22 080 para 22 656 MiB.** As
        # duas pontes e o `idx` (3x192 MiB), uma replica cada; tambem aqui o
        # total do manifesto muda, porque nenhum estava orcamentado.
        #
        # **KAM-198: de 21 para 22 presentes, e de 22 656 para 22 784 MiB.** O
        # processo de lote do onboarding (128 MiB, uma replica), pela mesma razao.
        #
        # **KAM-218: de 22 para 23 presentes, e de 22 784 para 23 040 MiB.** O
        # processo das fases de dados do off-boarding (256 MiB, uma replica).
        # Ficavam 102 MiB de folga ate aos 80% no total do manifesto.
        #
        # **KAM-225: de 23 para 24 presentes, e de 23 040 para 23 088 MiB.** O
        # recolector do registo do PostgreSQL (48 MiB medidos, uma replica).
        # Ficam 54 MiB de folga ate aos 80% no total do manifesto.
        #
        # **KAM-241: de 24 para 25 presentes, e de 23 088 para 23 142 MiB.** O
        # consumidor `dono` (54 MiB medidos, uma replica). Ficam 0,4 MiB.
        #
        # **KAM-428: de 25 para 28 presentes, e de 23 142 para 23 974 MiB.** O
        # `worker-canal-hnd` (2x192), o `pay` (256) e o `com-pagamentos` (192). O
        # total do manifesto desce para 24 998, porque a reserva do Medusa saiu.
        #
        # **KAM-448: de 23 974 para 24 038 MiB.** O `onboarding-lote` passa de 128 para
        # 192, para la caber o comando do atendimento. O total do manifesto fica em 25 062.
        #
        # **KAM-575: de 28 para 29 presentes, e de 24 038 para 24 806 MiB.** O `copia-base` (768).
        #
        # **KAM-591: de 29 para 31 presentes, e de 24 806 para 27 686 MiB.** O `antivirus` (1536), o `conversor`
        # (1024) e o `onboarding-lote`, que passa de 192 para 512. Nao cabe em 32 GiB.
        self.assertEqual(do_compose, 27686, "a reserva real dos 31 presentes, em MiB")
        self.assertEqual(sum(s.memoria_mib for s in presentes.values()), 27686)
        self.assertEqual(len(presentes), 31)
        self.assertLessEqual(do_compose, 26214.4)

    def test_cada_variavel_obrigatoria_tem_marcador(self) -> None:
        """O `egress-dez` levanta o compose de producao, e a interpolacao e do ficheiro.

        Um `${X:?}` novo sem marcador em `egress_dez.MARCADORES` faz o
        `docker compose up proxy-saida` falhar antes de haver contentor — e o
        gate 6 fica vermelho por um servico que nem arranca. Aconteceu duas
        vezes: no PR #125 (KAM-178) e no do KAM-187.
        """
        import re

        texto = (RAIZ / lint.PROD).read_text(encoding="utf-8")
        exigidas = set(re.findall(r"\$\{([A-Za-z0-9_]+):\?", texto))
        from compose_prod import egress_dez

        self.assertEqual(sorted(exigidas - set(egress_dez.MARCADORES)), [])

    def test_o_gwy_e_o_agr_tem_duas_replicas_no_manifesto(self) -> None:
        dados = lint.ler(RAIZ)
        for nome in sorted(lint.DUAS_REPLICAS):
            self.assertEqual(dados.manifesto[nome].replicas, 2, nome)

    def test_a_configuracao_do_proxy_esta_em_dia_face_a_allowlist(self) -> None:
        """O gerado e versionado: divergir e um achado, nao uma surpresa."""
        mudou, caminho = envoy.gerar(RAIZ, escrever=False)
        self.assertFalse(mudou, f"{caminho} desactualizado; corra `compose_prod gerar`")

    def test_o_gerado_tem_cada_fqdn_com_e_sem_porta(self) -> None:
        """O `:authority` de um CONNECT traz a porta e o de um GET nao."""
        texto = (RAIZ / lint.ENVOY).read_text(encoding="utf-8")
        dados = lint.ler(RAIZ)
        for fqdn in dados.allowlist:
            self.assertIn(f'"{fqdn}"', texto)
            self.assertIn(f'"{fqdn}:443"', texto)

    def test_o_tunel_da_sonda_fecha_se_entre_duas_sondas(self) -> None:
        """KAM-522: com a ligacao guardada, um certificado estragado nao se via."""
        configuracao = load_file(RAIZ / "infra/compose/prometheus/prometheus.yml")
        sonda = next(s for s in configuracao["scrape_configs"] if s["job_name"] == "entrada_publica")
        self.assertEqual(sonda["scrape_interval"], "1m")
        self.assertLess(envoy.TUNEL_DA_SONDA_S, 60)
        texto = (RAIZ / lint.ENVOY).read_text(encoding="utf-8")
        permitidos, _, entrada = texto.partition("- name: entrada\n")
        self.assertNotIn(f'- "{envoy.ENTRADA_POR_ESCREVER}"', permitidos)
        self.assertIn(f"idle_timeout: {envoy.TUNEL_DA_SONDA_S}s", entrada.partition("- name: negados")[0])

    def test_o_gerado_nega_por_omissao_e_registra(self) -> None:
        texto = (RAIZ / lint.ENVOY).read_text(encoding="utf-8")
        self.assertIn('- "*"', texto, "falta o virtual_host que recusa tudo o mais")
        self.assertIn("status: 403", texto)
        self.assertIn("access_log", texto, "sem registo, metade do criterio 3 falta")
        self.assertIn("%REQ(:AUTHORITY)%", texto)
        self.assertNotIn("%REQ(COOKIE)%", texto, "o registo nunca leva conteudo")


class TestSemSwap(unittest.TestCase):
    """KAM-242: cada `mem_limit` com um `memswap_limit` igual (zero de *swap*).

    O canario prova que a regra `memoria-com-swap` morde (`swap-em-falta`,
    `swap-maior-que-o-limite`, `swap-ilimitado`). Aqui prende-se a arvore real,
    lida servico a servico e sem passar pela regra, e o que ela **nao** pode
    recusar: o mesmo valor escrito noutra unidade.
    """

    def test_todos_os_servicos_de_prod_tem_memswap_igual_ao_limite(self) -> None:
        """Lido do texto, linha a linha, sem o parser nem o `_memoria_mb` do lint.

        Um oraculo importado do alvo nao e oraculo: se o `_memoria_mb` passasse
        a devolver sempre `None`, comparar os dois valores lidos por ele dava
        igual. Aqui cada `mem_limit` tem de ter, na linha seguinte, um
        `memswap_limit` com o **mesmo texto** — a forma que o compose usa.
        """
        linhas = (RAIZ / lint.PROD).read_text(encoding="utf-8").splitlines()
        limites = [i for i, l in enumerate(linhas) if l.startswith("    mem_limit: ")]
        self.assertEqual(len(limites), len(lint.ler(RAIZ).prod.servicos))
        for i in limites:
            valor = linhas[i].split(": ", 1)[1]
            with self.subTest(linha=i + 1):
                self.assertEqual(linhas[i + 1], f"    memswap_limit: {valor}")

    def test_o_mesmo_valor_noutra_unidade_nao_e_achado(self) -> None:
        pasta, destino = _copia()
        with pasta:
            canario.Copia(destino).trocar(
                lint.PROD, r"^    memswap_limit: 1024m$", "    memswap_limit: 1g"
            )
            achados, _ = lint.varrer(destino)
            self.assertEqual([str(a) for a in achados], [])

    def test_zero_nao_e_igual_ao_limite(self) -> None:
        """`memswap_limit: 0` e o mesmo que nao o fixar: deixa usar swap.

        Medido: `memory.swap.max` igual ao limite (`docs/evidencia/KAM-242.md` §2).
        """
        pasta, destino = _copia()
        with pasta:
            canario.Copia(destino).trocar(
                lint.PROD, r"^    memswap_limit: 1024m$", "    memswap_limit: 0"
            )
            achados, _ = lint.varrer(destino)
            self.assertEqual(sorted({a.regra for a in achados}), ["memoria-com-swap"])


class TestGuiaoDosDezDestinos(unittest.TestCase):
    def test_sao_dez(self) -> None:
        self.assertEqual(len(DESTINOS), 10, "o criterio 3 pede dez destinos")

    def test_cada_destino_tem_razao_escrita(self) -> None:
        for destino in DESTINOS:
            self.assertTrue(destino["razao"].strip(), destino["fqdn"])

    def test_o_guiao_concorda_com_a_allowlist(self) -> None:
        """Um guiao que discorde da allowlist afirma o oposto do ficheiro."""
        allowlist = lint.ler(RAIZ).allowlist
        for destino in DESTINOS:
            self.assertEqual(
                destino["permitido"],
                destino["fqdn"] in allowlist,
                f"{destino['fqdn']}: o guiao e a allowlist discordam",
            )

    def test_ha_permitidos_e_recusados(self) -> None:
        """Um guiao so com recusas nao prova que a allowlist deixa passar."""
        permitidos = [d for d in DESTINOS if d["permitido"]]
        self.assertGreaterEqual(len(permitidos), 1)
        self.assertGreaterEqual(len(DESTINOS) - len(permitidos), 1)

    def test_o_facilitador_esta_recusado_e_a_razao_explica(self) -> None:
        """O criterio 3 nomeia-o como permitido; aqui esta recusado.

        Nenhum servico do repositorio o declara (nao ha `services/pay/`, e o
        adaptador e o KAM-056), e um destino na allowlist sem dono e o
        contrario de negar por omissao. O teste prende a **razao escrita**: se
        alguem o abrir, abre-o com dono, e este teste muda com ele.
        """
        facilitador = [d for d in DESTINOS if d["fqdn"] == "api.proxypay.co.ao"]
        self.assertEqual(len(facilitador), 1)
        self.assertFalse(facilitador[0]["permitido"])
        self.assertIn("KAM-056", facilitador[0]["razao"])


class TestConfiguracaoInvalida(unittest.TestCase):
    """Um ficheiro de politica ilegivel e saida 2, nunca um verde."""

    def test_manifesto_ausente(self) -> None:
        pasta, destino = _copia()
        with pasta:
            (destino / lint.MANIFESTO).unlink()
            with self.assertRaises(lint.ConfiguracaoInvalida):
                lint.varrer(destino)

    def test_denylist_vazia_nao_passa(self) -> None:
        """Uma *denylist* vazia passaria sempre, e o criterio 1 nomeia seis."""
        pasta, destino = _copia()
        with pasta:
            caminho = destino / lint.MANIFESTO
            texto = caminho.read_text(encoding="utf-8")
            texto = texto[: texto.index("proibidos:")] + "proibidos: []\n"
            caminho.write_text(texto, encoding="utf-8", newline="\n")
            with self.assertRaises(lint.ConfiguracaoInvalida):
                lint.varrer(destino)

    def test_pendente_sem_ticket_nao_passa(self) -> None:
        pasta, destino = _copia()
        with pasta:
            caminho = destino / lint.MANIFESTO
            texto = caminho.read_text(encoding="utf-8").replace(
                "    estado: pendente\n    ticket: KAM-080\n", "    estado: pendente\n", 1
            )
            caminho.write_text(texto, encoding="utf-8", newline="\n")
            with self.assertRaises(lint.ConfiguracaoInvalida):
                lint.varrer(destino)

    def test_allowlist_que_nao_nega_por_omissao_nao_passa(self) -> None:
        pasta, destino = _copia()
        with pasta:
            caminho = destino / lint.ALLOWLIST
            texto = caminho.read_text(encoding="utf-8").replace(
                "por_omissao: negar", "por_omissao: permitir", 1
            )
            caminho.write_text(texto, encoding="utf-8", newline="\n")
            with self.assertRaises(lint.ConfiguracaoInvalida):
                lint.varrer(destino)

    def test_compose_de_producao_ausente(self) -> None:
        pasta, destino = _copia()
        with pasta:
            (destino / lint.PROD).unlink()
            with self.assertRaises(lint.ConfiguracaoInvalida):
                lint.varrer(destino)


class TestCli(unittest.TestCase):
    def test_lint_sobre_a_arvore_real_sai_zero(self) -> None:
        self.assertEqual(cli.main(["--root", str(RAIZ), "lint"]), 0)

    def test_o_agr_sabe_o_ambiente_e_tem_o_sto_nos_dois_compose(self) -> None:
        """KAM-231 (P4 A): sem `KAMBA_ENV` o AGR lia `dev` e a recusa sem o STO nao mordia."""
        for nome, ambiente in (("prod", "prod"), ("staging", "staging")):
            texto = (RAIZ / "infra" / "compose" / f"docker-compose.{nome}.yml").read_text(encoding="utf-8")
            inicio = texto.index("\n  agr:\n")
            fim = texto.index("\n  # KAM-194. O processo do IDX", inicio)
            servico = texto[inicio:fim]
            with self.subTest(compose=nome):
                self.assertIn(f"      KAMBA_ENV: {ambiente}\n", servico)
                for variavel in (
                    "KAMBA_STORAGE_ENDPOINT", "KAMBA_STORAGE_BUCKET", "KAMBA_STORAGE_REGION",
                    "KAMBA_STORAGE_DESTINO_COUNTRY", "KAMBA_STORAGE_DESTINO_PROVIDER",
                    "KAMBA_SECRET_STORAGE_ACCESS_KEY_ID", "KAMBA_SECRET_STORAGE_SECRET_ACCESS_KEY",
                ):
                    self.assertIn(f"      {variavel}: ${{{variavel}:?", servico)

    def test_um_destino_nao_verificado_leva_a_marca_no_gerado(self) -> None:
        """KAM-231: a marca da `razao` passa ao Envoy, e so a dos destinos que a tem."""
        texto = envoy.compor(RAIZ)
        self.assertIn("# NAO VERIFICADO: `lookaside.fbsbx.com`", texto)
        self.assertNotIn("# NAO VERIFICADO: `graph.facebook.com`", texto)
        self.assertEqual(envoy._nao_verificados(RAIZ), ["lookaside.fbsbx.com"])

    def test_gerar_verificar_sobre_a_arvore_real_sai_zero(self) -> None:
        self.assertEqual(cli.main(["--root", str(RAIZ), "gerar", "--verificar"]), 0)

    def test_configuracao_invalida_sai_dois_e_nao_um(self) -> None:
        """A distincao importa: 1 e achado, 2 e politica ilegivel."""
        pasta, destino = _copia()
        with pasta:
            (destino / lint.MANIFESTO).unlink()
            self.assertEqual(cli.main(["--root", str(destino), "lint"]), 2)

    def test_achado_sai_um(self) -> None:
        pasta, destino = _copia()
        with pasta:
            copia = canario.Copia(destino)
            copia.trocar(lint.PROD, r"^      replicas: 2$", "      replicas: 1")
            self.assertEqual(cli.main(["--root", str(destino), "lint"]), 1)

    def test_gerar_verificar_apanha_o_gerado_desactualizado(self) -> None:
        pasta, destino = _copia()
        with pasta:
            caminho = destino / lint.ENVOY
            caminho.write_text("# desactualizado\n", encoding="utf-8", newline="\n")
            self.assertEqual(
                cli.main(["--root", str(destino), "gerar", "--verificar"]), 1
            )



#: As redes do `onboarding-lote` no compose de producao, em mapa (KAM-239).
REDES_DO_LOTE_EM_MAPA = (
    r"^    networks:\n      app:\n        aliases:\n          - onboarding-lote-interno\n      data: \{\}\n"
    r"      # KAM-333[^\n]*\n      atendimento: \{\}\n      documentos: \{\}$"
)


def _regras(destino: Path) -> set[str]:
    achados, _ = lint.varrer(destino)
    return {achado.regra for achado in achados}


class TestRedesEmMapa(unittest.TestCase):
    """As redes de um servico em mapa (`aliases`), lidas como em lista (KAM-239).

    A leitura mudou na decisao da coordenacao do lote 19 (2026-11-22); o
    criterio, nao. Sem o ramo do mapa no `r_redes_por_servico`, o primeiro
    ensaio dava «servico-sem-rede» ao `onboarding-lote` da arvore real e o
    segundo dava verde a uma rede proibida — medido, com o ramo tirado.
    """

    def test_o_lote_em_mapa_esta_conforme_e_na_rede_app_com_o_alias(self) -> None:
        pasta, destino = _copia()
        with pasta:
            self.assertEqual(_regras(destino), set())
            texto = (destino / lint.PROD).read_text(encoding="utf-8")
            self.assertRegex(texto, re.compile(REDES_DO_LOTE_EM_MAPA, re.M))

    def test_uma_rede_proibida_escrita_em_mapa_e_apanhada(self) -> None:
        pasta, destino = _copia()
        with pasta:
            canario.Copia(destino).trocar(
                lint.PROD,
                REDES_DO_LOTE_EM_MAPA,
                "    networks:\n      app:\n        aliases:\n          - onboarding-lote-interno\n"
                "      data: {}\n      atendimento: {}\n      documentos: {}\n      edge: {}",
            )
            self.assertEqual(_regras(destino), {"servico-em-edge"})

    def test_uma_rede_que_o_topo_nao_declara_escrita_em_mapa_e_apanhada(self) -> None:
        pasta, destino = _copia()
        with pasta:
            canario.Copia(destino).trocar(
                lint.PROD,
                REDES_DO_LOTE_EM_MAPA,
                "    networks:\n      app:\n        aliases:\n          - onboarding-lote-interno\n"
                "      data: {}\n      atendimento: {}\n      documentos: {}\n      outra: {}",
            )
            self.assertEqual(_regras(destino), {"rede-nao-declarada"})

    def test_sem_a_chave_networks_continua_a_ser_um_servico_sem_rede(self) -> None:
        pasta, destino = _copia()
        with pasta:
            canario.Copia(destino).trocar(lint.PROD, REDES_DO_LOTE_EM_MAPA, "")
            self.assertIn("servico-sem-rede", _regras(destino))

    def test_a_forma_de_lista_continua_igual(self) -> None:
        pasta, destino = _copia()
        with pasta:
            copia = canario.Copia(destino)
            copia.trocar(lint.PROD, REDES_DO_LOTE_EM_MAPA, "    networks:\n      - app\n      - data\n      - atendimento\n      - documentos")
            self.assertEqual(_regras(destino), set(), "a lista das mesmas redes, conforme")
            copia.trocar(
                lint.PROD,
                r"^    networks:\n      - app\n      - data\n      - atendimento\n      - documentos\n    # KAM-448: o comando",
                "    networks:\n      - app\n      - data\n      - atendimento\n      - documentos\n      - edge\n    # KAM-448: o comando",
            )
            self.assertEqual(_regras(destino), {"servico-em-edge"}, "e a lista com `edge`, recusada")


#: O ramo do mapa no `r_redes_por_servico`, e a mutacao que o tira (KAM-239).
RAMO_DO_MAPA = (
    '        redes = set(_lista(dados.prod, chaves, "networks")) or set(\n'
    '            _submapa(dados.prod, chaves, "networks")\n'
    "        )"
)
SEM_O_RAMO = '        redes = set(_lista(dados.prod, chaves, "networks"))'


class TestMutacaoDoRamoDoMapa(unittest.TestCase):
    """Sem o ramo do mapa, a arvore real fica vermelha: o ramo e o que a conforma.

    A mutacao aplica-se a uma copia do modulo, carregada a parte, e nao ao
    `lint` importado: o texto tem de estar la (senao a mutacao nao se aplica e
    o ensaio diz-o), e o `onboarding-lote` da arvore real, escrito em mapa, tem de
    passar a «servico-sem-rede».
    """

    def test_tirar_o_ramo_do_mapa_avermelha_a_arvore_real(self) -> None:
        fonte = Path(lint.__file__).read_text(encoding="utf-8")
        self.assertEqual(fonte.count(RAMO_DO_MAPA), 1, "a mutacao ja nao se aplica: o ramo mudou de forma")
        nome = "compose_prod.lint_mutado"
        mutado = types.ModuleType(nome)
        mutado.__dict__["__package__"] = "compose_prod"
        # A `dataclass` procura o modulo em `sys.modules`: regista-se so durante o ensaio.
        sys.modules[nome] = mutado
        try:
            exec(compile(fonte.replace(RAMO_DO_MAPA, SEM_O_RAMO), lint.__file__, "exec"), mutado.__dict__)
            achados, _ = mutado.varrer(RAIZ)
        finally:
            del sys.modules[nome]
        self.assertIn(
            ("servico-sem-rede", "onboarding-lote"),
            {(a.regra, "onboarding-lote" if "`onboarding-lote`" in a.mensagem else "") for a in achados},
        )
        self.assertEqual(lint.varrer(RAIZ)[0], [], "e com o ramo, conforme")


if __name__ == "__main__":
    unittest.main()
