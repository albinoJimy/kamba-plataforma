"""O repositorio real passa; o canario morde, e nao se deixa esvaziar; a CLI."""

from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from unittest import mock

from supply_chain import canario
from supply_chain.canario import Copia, Mutacao, NaoSeAplica
from supply_chain.cli import VERIFICACOES, executar, executar_todas, main

from .base import ROOT, ComArvore


def _silencioso(argumentos: list[str]) -> tuple[int, str, str]:
    saida, erro = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(erro):
        codigo = main(argumentos)
    return codigo, saida.getvalue(), erro.getvalue()


#: O canario sobre o repositorio real, corrido **uma vez por modulo** (KAM-306).
#: Copia o repositorio e corre as verificacoes todas uma vez por mutacao: no
#: *runner* levava 366 s, e corria duas vezes — no `TestCanario` e no
#: `TestCLISobreORepositorio` —, 732 dos 755 s da suite. O resultado e o mesmo
#: nas duas, porque a arvore e as mutacoes sao as mesmas; o que o ensaio da CLI
#: prova a mais e a ligacao `--root ... canario` -> `canario.main` -> `correr`,
#: e essa continua a ser exercida (ver `test_canario_pela_cli`).
_CANARIO_DO_REPOSITORIO: dict[Path, tuple[list[str], list[str]]] = {}
_CORRER = canario.correr


def _canario_do_repositorio(raiz: Path) -> tuple[list[str], list[str]]:
    """`canario.correr(raiz)`, uma vez por raiz; cada chamador recebe listas suas."""
    chave = Path(raiz).resolve()
    if chave not in _CANARIO_DO_REPOSITORIO:
        _CANARIO_DO_REPOSITORIO[chave] = _CORRER(chave)
    relatorio, falhas = _CANARIO_DO_REPOSITORIO[chave]
    return list(relatorio), list(falhas)


class TestRepositorioReal(unittest.TestCase):
    def test_o_repositorio_passa_todas_as_verificacoes(self) -> None:
        achados = executar_todas(ROOT)
        self.assertEqual([str(a) for a in achados], [])

    def test_o_que_o_repositorio_tem_hoje(self) -> None:
        """Numeros fixos de proposito: quem os mexer tem de saber que mexeu."""
        from supply_chain import egress, imagens, licencas, runtime

        _, resumo = imagens.verificar(ROOT)
        # 5 Dockerfile (um `ARG` cada), 2 imagens no compose, a variavel do
        # `.env.example` e a constante de `db/gate_bd.py`; desde o KAM-011, a
        # imagem de teste do SeaweedFS (compose de armazenamento) e as duas
        # constantes de `infra/storage/`.
        #
        # **KAM-019: a sexta imagem e o Chatwoot**, do compose do spike do
        # criterio 8. As referencias sobem mais do que as imagens porque esse
        # compose tem quatro servicos e so tres imagens distintas: o `chatwoot`
        # e o `chatwoot-worker` partilham a mesma, e reutiliza os digests do
        # pgvector e do Valkey que ja ca estavam.
        self.assertGreaterEqual(resumo["referencias"], 12)
        # **KAM-030: a setima imagem e o proxy LiteLLM**, do compose do
        # `make llm-proxy`. E a **primeira com assinatura publicada** que o
        # repositorio referencia, pelo que o `verificar` passa de 0 para 1 e o
        # `por_apurar` fica nos mesmos 6: as outras seis continuam por apurar,
        # e nenhuma delas e esta.
        # **KAM-076: as imagens passam de 7 a 11.** As quatro novas sao o Caddy
        # (proxy TLS), o Envoy (proxy de saida), o Prometheus (o unico membro da
        # rede `ops`) e o Langfuse — este ultimo **so em *staging***, atras do
        # perfil `staging-obs`, e nunca em producao (ADR-018).
        #
        # O Envoy entrou no lugar do Squid **por licenca**: o Squid, o HAProxy e
        # o tinyproxy sao GPL-2.0, que o `ci/licenses.yaml` nega por prefixo.
        #
        # **KAM-080: a decima segunda e o Alertmanager.** Apache-2.0,
        # lido do `LICENSE` do projecto na etiqueta `v0.28.1` e **nao** da
        # imagem, que nao traz `/LICENSE` (medido) — a mesma armadilha que
        # o Envoy pregou neste ficheiro.
        #
        # **KAM-272: a decima terceira e o CoreDNS** que o k3s v1.37.2 traz, por
        # digest: o resolvedor de nomes do espaco da pilha no cluster, so com os
        # nomes do cluster.
        #
        # **KAM-271: de 13 para 22.** O k3s de *staging*: a pausa, o `local-path`, o
        # Traefik e o registo, que os manifestos do `infra/k3s/instalacao/` nomeiam
        # por digest; as quatro do cert-manager, de `imagens-do-cert-manager.yaml`;
        # e o Pebble, o servidor ACME do ensaio, de `imagens-do-ensaio.yaml`. O
        # CoreDNS e o mesmo do KAM-272.
        #
        # **KAM-310: de 22 para 23.** O `nginxinc/nginx-unprivileged`, a pagina da
        # politica de privacidade, **so em *staging***.
        # KAM-328: mais cinco, o cosign, o crane e o kubectl da imagem do runner, e o
        # Trivy e o Grype do workflow de release; todas por apurar.
        self.assertEqual(resumo["imagens"], 31)  # KAM-575: a 30.a compila o pgBackRest, a 31.a e a do Python do `copia-base`
        self.assertEqual(resumo["cosign"]["verificar"], 1)
        # As quatro novas entram todas `por_apurar`: ninguem verificou se os
        # projectos publicam assinatura, e `n/a` afirmaria que **nao** existe.
        # **KAM-080: de 10 para 11.** O Alertmanager entra `por_apurar`
        # pela razao das outras: ninguem apurou se o projecto publica
        # assinatura, e `n/a` afirmaria que **nao** existe.
        # **KAM-272: de 11 para 12.** O CoreDNS entra `por_apurar` pela mesma
        # razao.
        # **KAM-271: de 12 para 21.** As nove entram `por_apurar` pela mesma razao.
        # **KAM-310: de 21 para 22.** O nginx da politica de privacidade, pela mesma razao.
        self.assertEqual(resumo["cosign"]["por_apurar"], 30)  # KAM-575: as duas da imagem da copia

        _, resumo = runtime.verificar(ROOT)
        # **KAM-264: de 5 para 6.** O `db/Dockerfile`, o passo da base do compose de
        # desenvolvimento, com a mesma base Python do AGR.
        #
        # **KAM-265: de 6 para 7.** O `tools/meta-sim/Dockerfile`, o Graph falso do
        # compose de desenvolvimento, com a mesma base Node dos servicos.
        #
        # **KAM-271: de 7 para 8.** O `infra/k3s/instalacao/ensaio/Dockerfile`, o
        # no descartavel do ensaio da instalacao, com a base Python do inventario.
        #
        # **KAM-278: de 8 para 9.** O `services/pay/Dockerfile`, o servico de
        # pagamentos, com a mesma base Node dos servicos.
        # KAM-328: o decimo e o `infra/release/Dockerfile`, o do runner.
        self.assertEqual(resumo["dockerfiles"], 11)  # KAM-575: o `infra/backup/Dockerfile`
        # KAM-019: oito mais os quatro do compose do spike, todos `read_only`.
        # **KAM-030: mais um**, o proxy LiteLLM do `make llm-proxy` — tambem
        # `read_only`, com `cap_drop: ALL` e `no-new-privileges`.
        #
        # **KAM-076: de 13 para 42**, e o salto e de dois ficheiros: o compose de
        # **producao** (14 servicos) e o de ***staging*** (15 — os mesmos mais o
        # Langfuse do perfil `staging-obs`). Os 29 correm todos `read_only`, com
        # utilizador nao-root, `mem_limit` e `cpus`; o que cada um precisa de
        # escrever esta em `volumes:` ou `tmpfs:`.
        #
        # **KAM-080: de 42 para 44.** Sao **dois** e nao um: o
        # `alertmanager` entra no compose de producao **e** no de
        # *staging*, com o mesmo digest e o mesmo `mem_limit` — a regra
        # `staging-com-outras-imagens` exige-o, porque *staging* existe
        # para ensaiar o que vai correr.
        #
        # **KAM-187: de 44 para 53.** O `worker-canal` (um servico, o
        # `server.ts`) da lugar aos quatro processos que fazem o trabalho, com a
        # mesma imagem e um `command:` cada — **+3 em cada um dos tres
        # composes** (producao, *staging* e desenvolvimento, onde tres deles
        # ficam atras do perfil `consumidores`, que o `runtime` le na mesma).
        #
        # **KAM-194: de 53 para 62.** O `idx` (imagem do AGR) e as duas pontes
        # (imagem do `worker-canal`), **+3 em cada um dos tres composes** — em
        # desenvolvimento atras do perfil `consumidores`.
        #
        # **KAM-198: de 62 para 65.** O processo de lote do onboarding (imagem
        # do `onboarding-web`), **+1 em cada um dos tres composes** — em
        # desenvolvimento atras do perfil `consumidores`.
        #
        # **KAM-218: de 65 para 68.** O processo das fases de dados do
        # off-boarding (imagem do AGR), **+1 em cada um dos tres composes** — em
        # desenvolvimento atras do perfil `consumidores`.
        #
        # **KAM-215: de 68 para 70.** O consumidor `dono` (imagem do
        # `onboarding-web`), **+1 em desenvolvimento e em *staging*** e nao em
        # producao: la o `Identidade.arrancar` recusa o `EnvKeyProvider`.
        #
        # **KAM-225: de 70 para 72.** O recolector do registo do PostgreSQL
        # (imagem do AGR), **+1 em producao e em *staging*** e nao em
        # desenvolvimento: la o `postgres` nao escreve o `jsonlog`, e o
        # recolector recusava arrancar sem nada para ler.
        #
        # **KAM-241: de 72 para 73.** O consumidor `dono` entra em producao
        # (imagem do `onboarding-web`, o `dist/provisionamento.js` compilado e a
        # sonda em `bash`), **+1 so em producao**: em desenvolvimento e em
        # *staging* ja estava desde o KAM-215. A lista de saidas e a mesma.
        #
        # **KAM-264: de 73 para 74.** O `migracoes`, **+1 so em desenvolvimento**:
        # em *staging* e em producao as migracoes correm fora da pilha.
        #
        # **KAM-265: de 74 para 75.** O `graph-falso`, **+1 so em desenvolvimento**.
        #
        # **KAM-279: de 75 para 76.** O `com-pagamentos` (imagem do COM, o
        # consumidor dos eventos de pagamento), **+1 so em *staging***: em
        # desenvolvimento e em producao nao entra nesta onda.
        #
        # **KAM-278: de 76 para 77.** O `pay`, o servico de pagamentos, **+1 so em
        # *staging*** (ADR-L013, linha (m)): o compose de producao nao o tem.
        #
        # **KAM-310: de 77 para 78.** O `privacidade`, a pagina da politica de
        # privacidade, **+1 so em *staging***: o compose de producao nao o tem.
        #
        # **KAM-333: de 78 para 79.** O `worker-canal-hnd`, o anfitriao do HND,
        # **+1 so em *staging***.
        #
        # **KAM-428: de 79 para 82.** O `worker-canal-hnd`, o `pay` e o
        # `com-pagamentos` entram em producao, **+3 so la**.
        #
        # **KAM-404: de 82 para 83.** O `com-reembolsos` (o mesmo processo do
        # `com-pagamentos`, noutro modo), **+1 so em *staging***.
        #
        # **KAM-515: de 83 para 84.** O `gwy-canais` (imagem do `gwy`, a rota que liga
        # um numero), **+1 so em *staging***.
        #
        # **KAM-527: de 84 para 85.** O `alertas-sms` (imagem do `onboarding-web`, os alertas
        # graves), **+1 so em *staging***.
        # **KAM-531: de 85 para 87.** O `conversor` (imagem do `agr`) e o `antivirus`, **+2 so em *staging***.
        self.assertEqual(resumo["servicos"], 93)  # KAM-654: o porteiro dos gestores, em staging

        _, resumo = egress.verificar(ROOT)
        # Idem: as quatro listas de saidas sao **vazias** com `por_omissao:
        # negar`, e a lista vazia e a afirmacao — o Chatwoot e espelho e nao
        # canal, pelo que uma rota de saida dali so serviria um inbox de
        # WhatsApp a falar com a Graph, o correio de notificacao a levar
        # conversa de clientes para fora, ou telemetria.
        #
        # **KAM-030: o decimo terceiro e o `litellm`, e e o primeiro com a lista
        # NAO vazia** — tres FQDN de fornecedores de LLM. E a unica lista de
        # saidas da pilha com destinos, e por desenho: o `agr` continua com
        # `destinos: []` e fala com o proxy na rede interna.
        # **KAM-076: de 13 para 17 servicos com lista de saidas.** Os quatro
        # novos sao o `proxy-tls`, o `proxy-saida`, o `prometheus` e o
        # `langfuse`; tres deles com `destinos: []`, e a lista vazia e a
        # afirmacao — o Caddy recebe 443 e nao abre ligacao para fora, o
        # Prometheus raspa a pilha pela rede do compose, e o Langfuse tem a
        # telemetria propria desligada por `TELEMETRY_ENABLED: "false"`.
        # **KAM-080: de 17 para 18.** O decimo oitavo e o `alertmanager`,
        # com `destinos: []` — e a lista vazia e a afirmacao: ele **nao
        # notifica**, porque o canal de alertas nao esta escolhido e
        # escolher um acrescenta um subprocessador (KAM-069).
        # **KAM-187: de 18 para 22.** Os quatro servicos do `worker-canal` tem
        # cada um a sua lista em `infra/egress/`, todas `destinos: []` — o
        # `services/worker-canal/egress.yaml` cobre o nome da pasta, e um
        # servico de compose com outro nome pede a sua. Os destinos nao mudam.
        # **KAM-194: de 22 para 25.** O `idx` e as duas pontes, cada um com a
        # sua lista em `infra/egress/`, todas `destinos: []`.
        # **KAM-198: de 25 para 26.** O `onboarding-lote`, com a sua lista em
        # `infra/egress/` e `destinos: []`: fala com a base e e raspado.
        # **KAM-218: de 26 para 27.** O `offboarding-dados`, com a sua lista em
        # `infra/egress/` e `destinos: []`: fala com a base e com o
        # armazenamento, os dois em `data`.
        # **KAM-215: de 27 para 28.** O `onboarding-provisionamento`, com a sua
        # lista e `destinos: []`: fala com a base e com a fila, e e raspado.
        # **KAM-225: de 28 para 29.** O `registo-pg`, com a sua lista e
        # `destinos: []`: le o registo do PostgreSQL de um volume e e raspado.
        # **KAM-264: de 29 para 31.** O servico `migracoes` (`infra/egress/`) e a
        # imagem de `db/Dockerfile` (`db/egress.yaml`, que o verificador pede a um
        # Dockerfile fora de `services/`), os dois com `destinos: []`.
        # **KAM-265: de 31 para 33.** O servico `graph-falso` e a imagem de
        # `tools/meta-sim/Dockerfile`, os dois com `destinos: []`.
        # **KAM-271: de 33 para 34.** A imagem do no do ensaio da instalacao do k3s
        # (`infra/k3s/instalacao/ensaio/egress.yaml`), com `destinos: []`: nao e
        # servico de ambiente nenhum.
        # **KAM-279: de 34 para 35.** O servico `com-pagamentos`
        # (`infra/egress/`), com `destinos: []`: consome da fila e escreve na
        # base, os dois em `data`.
        # **KAM-278: de 35 para 36.** O `services/pay/egress.yaml`, e e o unico
        # destes com destino: a *sandbox* do facilitador de pagamentos.
        # **KAM-310: de 36 para 37.** O `privacidade`, com `destinos: []`: serve um
        # ficheiro ao `proxy-tls` e nao chama ninguem.
        # KAM-328: o 38.o e o `infra/release/egress.yaml`.
        # KAM-333: o 39.o e o `worker-canal-hnd`, com a Graph API (a mensagem da passagem).
        # KAM-404: o 40.o e o `com-reembolsos` (`infra/egress/`), com `destinos: []`.
        # KAM-515: o 41.o e o `gwy-canais` (`infra/egress/`), com a Graph API e o Doppler.
        # KAM-527: o 42.o e o `alertas-sms` (`infra/egress/`), com o fornecedor de SMS.
        # KAM-531: o 43.o e o `conversor`, com `destinos: []`, e o 44.o o `antivirus`.
        self.assertEqual(resumo["servicos"], 48)  # KAM-575: o `copia-base` e a imagem dele; KAM-653: o `gestao`; KAM-654: o `gestao-porteiro`
        # **E os destinos de 3 para 8**, que e a conta que importa ler devagar:
        # os 3 do `litellm` continuam, o `gwy` passa a declarar
        # `graph.facebook.com` (ADR-001 faz dele o unico servico que fala com a
        # Meta, e o `docs/tecnica/09` §3.2 regra 2 nomeia o FQDN), e o
        # `proxy-saida` declara os **quatro** que de facto abre — os tres do
        # LiteLLM mais o da Meta.
        #
        # Os quatro do proxy nao sao destinos novos: sao os mesmos, declarados
        # do lado de quem abre a ligacao. O `compose_prod lint` exige a
        # igualdade nos dois sentidos — um destino que um servico declare e o
        # proxy nao sirva, e um que o proxy sirva e nenhum servico declare, sao
        # os dois achado.
        #
        # **KAM-218: de 8 para 9.** O `onboarding-lote` passa a declarar
        # `graph.facebook.com` (a fase `canal` do off-boarding: so o
        # `subscribed_apps` do WABA). O proxy nao muda — a Graph ja era um dos
        # quatro que ele abre —, e o destino novo e o mesmo FQDN declarado por
        # um segundo servico.
        # **KAM-227: de 9 para 10** (escrito como 8 para 9 e renumerado na
        # integracao, depois do KAM-218). O `worker-canal-consumidor` corre o
        # `outbound`, que envia pelo `Saida` e por isso declara
        # `graph.facebook.com`; o ADR-001 faz do GWY o unico endpoint de
        # *webhook*, e nao o unico servico que fala com a Meta. O proxy nao
        # muda: e o mesmo destino, com um terceiro declarante.
        # **KAM-231: de 10 para 13.** O `worker-canal-entrada` corre o MED e
        # descarrega a media da Meta: declara `graph.facebook.com` (o URL da
        # media) e `lookaside.fbsbx.com` (a CDN da descarga, NAO VERIFICADO;
        # decisao do fundador de 2026-11-22). O proxy passa a abrir o
        # `lookaside.fbsbx.com` tambem, e este e o unico FQDN novo: os outros
        # dois sao declarantes novos de destinos que ja existiam.
        # **KAM-250: de 13 para 15.** O `agr` declara `api.doppler.com` (a
        # leitura das chaves virtuais do projecto Doppler delas, decisao do
        # fundador de 2026-11-24), e o proxy passa a abri-lo: um FQDN novo,
        # contado dos dois lados.
        # **KAM-278: de 15 para 16.** O `pay` declara a *sandbox* do ProxyPay. O
        # proxy de producao nao a abre: so a lista de saidas de *staging* no k3s
        # (`infra/k3s/staging/saidas.yaml`) a tem.
        # KAM-328: mais quatro, os do runner (o registo, as camadas dele e os dois do
        # Sigstore).
        # KAM-333: o `worker-canal-hnd` declara a Graph API, um declarante novo de
        # um destino que ja existia (conta por declaracao, como o `consumidor`).
        # **KAM-332: de 21 para 25.** O `onboarding-lote`, o `worker-canal-consumidor`,
        # o `worker-canal-entrada` e o `worker-canal-hnd` declaram `api.doppler.com`
        # (o *token* de cada WABA do projecto `kamba-meta-tokens`): quatro declarantes
        # novos de um destino que o proxy ja abria (KAM-250), sem FQDN novo.
        # **KAM-483: de 25 para 27.** O `onboarding-web` e o `onboarding-lote` declaram
        # `smsapi.sudomakes.com`, o fornecedor de SMS (contratado pelo fundador a 2026-12-25):
        # um FQDN novo, `so_em` *staging*, que o proxy de producao nao abre.
        # **KAM-443: de 27 para 28.** O `gwy` declara `api.doppler.com` (escreve o *token* de
        # cada numero novo no projecto `kamba-meta-tokens`): um destino que o proxy ja abria.
        # **KAM-515: de 28 para 29.** O `api.doppler.com` passa do `gwy` para o `gwy-canais`,
        # que declara tambem a Graph API: nenhum FQDN novo.
        # **KAM-522: de 29 para 31.** O `prometheus` declara a nossa entrada publica, que sonda
        # (`entrada.invalid`, o lugar do nome), e o `proxy-saida` abre-a: um FQDN novo, nosso.
        # **KAM-527: de 31 para 32.** O `alertas-sms` declara `smsapi.sudomakes.com`, um
        # declarante novo de um destino que ja existia.
        # **KAM-531: de 32 para 33.** O `antivirus` declara o `database.clamav.net`, so em `staging`.
        # **KAM-580: de 33 para 34.** O `onboarding-web` declara o `smtp.gmail.com`, so em `staging`.
        self.assertEqual(resumo["destinos"], 34)

        _, resumo = licencas.verificar(ROOT)
        self.assertEqual(resumo["estados"]["pendente_de_decisao"], 2)  # redis e valkey: D12
        self.assertEqual(resumo["estados"]["excepcao"], 1)  # KAM-531: o ClamAV, pelo ADR-L018

    def test_redis_e_valkey_estao_pendentes_e_nao_aprovados(self) -> None:
        """«A lista de licencas marca-o como pendente de decisao e nao como aprovado.»"""
        from supply_chain import licencas

        registos = {r.componente: r for r in licencas.ler_registo(ROOT)}
        for nome in ("redis", "valkey"):
            with self.subTest(nome=nome):
                self.assertEqual(registos[nome].estado, licencas.PENDENTE)
                self.assertEqual(registos[nome].decisao, "D12")

    def test_cada_linha_do_registo_tem_os_quatro_campos_do_criterio(self) -> None:
        from supply_chain import licencas

        for registo in licencas.ler_registo(ROOT):
            with self.subTest(componente=registo.componente):
                self.assertTrue(registo.versao)
                self.assertTrue(registo.licenca)
                self.assertRegex(registo.data_verificacao, r"^2026-\d{2}-\d{2}$")
                self.assertTrue(registo.fonte)


class TestCanario(unittest.TestCase):
    def test_o_canario_passa_sobre_o_repositorio(self) -> None:
        relatorio, falhas = _canario_do_repositorio(ROOT)
        self.assertEqual(falhas, [])
        self.assertEqual(len(relatorio), len(canario.MUTACOES))

    def test_ha_pelo_menos_trinta_mutacoes_e_todas_com_regras(self) -> None:
        self.assertGreaterEqual(len(canario.MUTACOES), 30)
        nomes = [m.nome for m in canario.MUTACOES]
        self.assertEqual(len(nomes), len(set(nomes)))
        for mutacao in canario.MUTACOES:
            self.assertTrue(mutacao.regras, mutacao.nome)

    def test_o_caso_semeado_do_ticket_esta_na_lista(self) -> None:
        self.assertIn("imagem-litellm-latest", {m.nome for m in canario.MUTACOES})


class TestCanarioNaoSeDeixaEnganar(ComArvore):
    """O canario sobre uma arvore minima, com listas de mutacoes de proposito erradas."""

    def setUp(self) -> None:
        super().setUp()
        self._minimo = canario.MINIMO_POR_REGRA
        canario.MINIMO_POR_REGRA = {}
        self.addCleanup(setattr, canario, "MINIMO_POR_REGRA", self._minimo)

    def test_mutacao_apanhada(self) -> None:
        relatorio, falhas = canario.correr(
            self.raiz,
            (Mutacao("a", "automerge", frozenset({"automerge-ligado"}),
                     lambda c: c.trocar("renovate.json5", r"^  automerge: false,$", "  automerge: true,")),),
        )
        self.assertEqual(falhas, [])
        self.assertEqual(len(relatorio), 1)

    def test_mutacao_que_sobrevive_falha_o_canario(self) -> None:
        _, falhas = canario.correr(
            self.raiz,
            (Mutacao("inofensiva", "um comentario a mais", frozenset({"automerge-ligado"}),
                     lambda c: c.acrescentar("Makefile", "# nada")),),
        )
        self.assertEqual(len(falhas), 1)
        self.assertIn("sobreviveu", falhas[0])

    def test_mutacao_apanhada_pela_regra_errada_falha_o_canario(self) -> None:
        _, falhas = canario.correr(
            self.raiz,
            (Mutacao("a", "automerge", frozenset({"quarentena-desligada"}),
                     lambda c: c.trocar("renovate.json5", r"^  automerge: false,$", "  automerge: true,")),),
        )
        self.assertEqual(len(falhas), 1)
        self.assertIn("esperava [quarentena-desligada] e obteve [automerge-ligado]", falhas[0])

    def test_mutacao_apanhada_por_mais_regras_do_que_as_esperadas_falha(self) -> None:
        def duas(copia: Copia) -> None:
            copia.trocar("renovate.json5", r"^  automerge: false,$", "  automerge: true,")
            copia.apagar("services/gwy/egress.yaml")

        _, falhas = canario.correr(
            self.raiz, (Mutacao("duas", "duas coisas", frozenset({"automerge-ligado"}), duas),)
        )
        self.assertEqual(len(falhas), 1)

    def test_mutacao_que_ja_nao_se_aplica_falha_o_canario(self) -> None:
        _, falhas = canario.correr(
            self.raiz,
            (Mutacao("velha", "texto que ja nao existe", frozenset({"automerge-ligado"}),
                     lambda c: c.trocar("renovate.json5", r"^  autoMerge: false,$", "x")),),
        )
        self.assertEqual(len(falhas), 1)
        self.assertIn("ja nao se aplica", falhas[0])

    def test_linha_de_base_vermelha_falha_o_canario(self) -> None:
        self.trocar("renovate.json5", "  automerge: false,\n  packageRules", "  automerge: true,\n  packageRules")
        relatorio, falhas = canario.correr(
            self.raiz,
            (Mutacao("a", "qualquer", frozenset({"egress-em-falta"}),
                     lambda c: c.apagar("services/gwy/egress.yaml")),),
        )
        self.assertEqual(relatorio, [])
        self.assertIn("linha de base vermelha", falhas[0])

    def test_lista_vazia_nao_passa_com_o_minimo_verdadeiro(self) -> None:
        canario.MINIMO_POR_REGRA = self._minimo
        _, falhas = canario.correr(self.raiz, ())
        self.assertEqual(len(falhas), len(self._minimo))

    def test_erro_de_configuracao_durante_uma_mutacao_nao_conta_como_vermelho(self) -> None:
        _, falhas = canario.correr(
            self.raiz,
            (Mutacao("parte", "estraga o inventario", frozenset({"imagem-sem-digest"}),
                     lambda c: c.escrever("ci/supply-chain/imagens.yaml", "version: 9\n")),),
        )
        self.assertEqual(len(falhas), 1)
        self.assertIn("erro: ConfiguracaoInvalida", falhas[0])

    def test_as_mutacoes_sao_repostas(self) -> None:
        antes = self.ler("renovate.json5")
        canario.correr(
            self.raiz,
            (Mutacao("a", "automerge", frozenset({"automerge-ligado"}),
                     lambda c: c.trocar("renovate.json5", r"^  automerge: false,$", "  automerge: true,")),),
        )
        self.assertEqual(self.ler("renovate.json5"), antes)

    def test_copia_repor_desfaz_escrita_troca_e_apagamento(self) -> None:
        copia = Copia(self.raiz)
        original = self.ler("Makefile")
        copia.acrescentar("Makefile", "# x")
        copia.escrever("novo/ficheiro.txt", "x")
        copia.apagar("services/gwy/egress.yaml")
        copia.repor()
        self.assertEqual(self.ler("Makefile"), original)
        self.assertFalse((self.raiz / "novo/ficheiro.txt").exists())
        self.assertTrue((self.raiz / "services/gwy/egress.yaml").is_file())
        with self.assertRaises(NaoSeAplica):
            copia.apagar("nao/existe")
        with self.assertRaises(NaoSeAplica):
            copia.ler("nao/existe")


class TestCLI(ComArvore):
    def test_check_conforme(self) -> None:
        codigo, saida, erro = _silencioso(["--root", str(self.raiz), "check"])
        self.assertEqual((codigo, erro), (0, ""))
        for nome in VERIFICACOES:
            self.assertIn(f"supply_chain: {nome}: conforme", saida)
        # O que nao se verificou diz-se em cada execucao, e nao so na documentacao.
        self.assertIn("POR APURAR", saida)
        self.assertIn("nao se ve daqui", saida)

    def test_cada_subcomando_isolado(self) -> None:
        for nome in VERIFICACOES:
            with self.subTest(nome=nome):
                codigo, saida, _ = _silencioso(["--root", str(self.raiz), nome])
                self.assertEqual(codigo, 0)
                self.assertEqual(saida.count("supply_chain:"), 1)
                self.assertEqual(executar(nome, self.raiz)[0], [])

    def test_achado_da_saida_1_com_a_regra_o_ficheiro_e_a_linha(self) -> None:
        self.trocar("infra/compose/docker-compose.dev.yml", "    read_only: true\n    networks:\n      - data\n", "    networks:\n      - data\n")
        codigo, _saida, erro = _silencioso(["--root", str(self.raiz), "check"])
        self.assertEqual(codigo, 1)
        self.assertIn("[fs-so-de-leitura] infra/compose/docker-compose.dev.yml:", erro)

    def test_erro_de_configuracao_da_saida_2_e_nao_parece_conforme(self) -> None:
        (self.raiz / "ci/supply-chain/imagens.yaml").unlink()
        codigo, _saida, erro = _silencioso(["--root", str(self.raiz), "check"])
        self.assertEqual(codigo, 2)
        self.assertIn("erro de configuracao", erro)

    def test_canario_pela_cli_falha_numa_arvore_que_nao_e_o_repositorio(self) -> None:
        """As mutacoes sao do repositorio real: noutra arvore deixam de se aplicar, e isso e falha."""
        codigo, _saida, erro = _silencioso(["--root", str(self.raiz), "canario"])
        self.assertEqual(codigo, 1)
        self.assertIn("ja nao se aplica", erro)

    def test_verificacao_desconhecida(self) -> None:
        with self.assertRaises(ValueError):
            executar("nada", self.raiz)


class TestCLISobreORepositorio(unittest.TestCase):
    def test_canario_pela_cli(self) -> None:
        """A CLI chega ao canario com a raiz do repositorio, e imprime o veredicto dele.

        O canario em si corre uma vez por modulo (`_canario_do_repositorio`): o
        `correr` que a CLI chama e substituido por um espiao que regista a raiz e
        as mutacoes com que foi chamado e devolve o resultado **real** do canario
        sobre essa raiz. Uma CLI que deixasse de chamar o canario, ou o chamasse
        sobre uma arvore derivada da do `--root` ou com outra lista, fica vermelha
        aqui. **Nao distingue** uma CLI que ignorasse o `--root`: a raiz por
        omissao e esta mesma — como nao distinguia o ensaio de antes.
        """
        chamadas: list[tuple[Path, tuple[Mutacao, ...]]] = []

        def espiao(raiz: Path, mutacoes: tuple[Mutacao, ...] = canario.MUTACOES):
            chamadas.append((Path(raiz).resolve(), mutacoes))
            if mutacoes is not canario.MUTACOES:
                return _CORRER(raiz, mutacoes)
            return _canario_do_repositorio(raiz)

        with mock.patch.object(canario, "correr", espiao):
            codigo, saida, erro = _silencioso(["--root", str(ROOT), "canario"])
        self.assertEqual(chamadas, [(ROOT.resolve(), canario.MUTACOES)])
        self.assertEqual((codigo, erro), (0, ""))
        self.assertIn("0 sobreviventes", saida)


if __name__ == "__main__":
    unittest.main()
