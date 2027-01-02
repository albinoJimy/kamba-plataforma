#!/usr/bin/python3 -I
"""O portao do acesso de excepcao a um host da KAMBA (KAM-259, KAM-263, KAM-308, KAM-484).

Decisao do fundador de 2026-11-25, opcao A. A conta `breakglass` entra por SSH e
o `sshd` corre **sempre** este programa: ele e a *shell* de login da conta, e o
`ForceCommand` do `sshd` aponta para ele (`cloud-init.yaml.tftpl`). Corre em
tres papeis:

    entrada   como `breakglass`, sem fazer nada alem de `exec` de um dos
              comandos que o `sudoers` da conta autoriza, todos sem argumentos
              variaveis: o `sessao`, ou uma das accoes da lista fechada.
    sessao    como root:
                1. le o pedido: quem (a impressao digital da chave com que a
                   sessao entrou), com que perfil (o da chave, de um ficheiro
                   so de root), onde (o ambiente e o host), porque (a razao)
                   e ate quando (o prazo, obrigatorio, no maximo sete dias), e
                   da a sessao um identificador proprio;
                2. escreve `breakglass.open` no `audit_log` pelo `psql` do
                   contentor da base, e espera pelo fim da escrita;
                3. **so depois** guarda o estado da sessao (so de root) e abre
                   a *shell* como `breakglass`, num *scope* do systemd com
                   tempo limite no prazo;
                4. quando a *shell* fecha — por saida, por prazo ou por sinal —
                   para o *scope* (e com ele tudo o que a sessao lancou),
                   termina o que a sessao deixou dentro de um contentor,
                   reinicia cada servico em que ela entrou (com a sua linha
                   `breakglass.action` antes, e sem a linha nao reinicia),
                   apaga o estado e escreve `breakglass.close`. Se um servico
                   ficou por reiniciar, escreve antes, no *journald* do host,
                   a sessao e os servicos por reiniciar (KAM-308).
    accao     como root, chamado de dentro da *shell* da sessao (KAM-263):
                1. descobre a sessao pelo *scope* em que o proprio processo
                   corre, e le o estado que o passo 3 guardou: o actor e o
                   perfil vem dali, e nunca do pedido da accao;
                2. recusa a accao fora do perfil, o servico fora da lista
                   fechada e a sessao fora do prazo, sem escrever nada;
                3. na entrada num contentor, anota o servico no estado da
                   sessao, para que o fim da sessao o reinicie;
                4. escreve `breakglass.action` no `audit_log`, com a accao, o
                   servico e o identificador da sessao no resumo;
                5. **so depois** corre a accao.

Se a escrita falhar (passo 2 da sessao, passos 3 e 4 da accao), sai com 69 e **sem**
a *shell* ou a accao: e a falha fechada que os blocos do KAM-259 e do KAM-263
pedem. O fecho corre num `finally`, num processo de root fora do *scope*. Um
servico por reiniciar no fim sai com 71; se tambem o registo local falhou, 74;
e se a linha de fecho nao se escreveu, 70, que passa a frente dos dois: e a
linha do `audit_log` que falta, e o aviso de cada falha fica no terminal.

O `-I` da primeira linha e parte do portao: o Python isolado nao le o
`PYTHONPATH` nem os `site-packages` da casa da conta.

## Os perfis (decisao do fundador de 2026-11-27, bloco do KAM-262)

    operacao   o estado dos servicos, os registos de um servico e o reinicio de
               um servico. Em `staging` e em `prod`.
    revisao    a entrada num contentor, como o utilizador sem privilegios do
               servico. So em `staging`: e o acesso A5 do revisor do KAM-074.
               No fim da sessao, o portao reinicia os servicos em que ela
               entrou (decisao do fundador de 2026-12-05).
    pagamentos parar e retomar as confirmacoes de uma loja, libertar ou
               recusar um pagamento retido, e descartar um `payment.*` da fila
               de mortos (KAM-484, decisao do fundador de 2026-12-25). Em
               `staging` e em `prod`. **Sem *shell***: a sessao e uma consola
               do proprio portao, porque a conta e a mesma para todas as chaves
               e quem decide nao pode partilhar com ninguem o que corre antes
               da decisao. A linha da chave traz tambem o codigo da pessoa
               (`pagamentos:<pessoa>`): e ele que a base recebe, e duas chaves
               da mesma pessoa levam o mesmo. Decide tambem os nomes, se
               uma loja fica limitada (KAM-529) e se uma loja que parou antes de
               nascer se repete ou se desfaz (KAM-530), e marca como vistas as anomalias
               dos pagamentos (KAM-533). Responde tambem aos casos que nenhuma
               outra lista mostra: um numero trocado, um teste falhado e a
               suspensao de uma loja (KAM-540). E publica os textos dos contratos (KAM-546).
    documentos ver os documentos de um registo e decidi-lo (KAM-531), emitir a ligacao com que um
               comerciante se regista (KAM-649, tambem nos pagamentos), e devolver a
               loja ao dono que perdeu o telemovel (KAM-556): duas pessoas, cada
               uma com metade do codigo que ele escreve. A mesma consola, com a
               linha da chave `documentos:<pessoa>`. Em `staging` e em `prod`.
    nomes      so aprovar ou recusar o nome de um produto que ficou por rever
               (KAM-503): a mesma consola, e basta uma pessoa. A linha da chave
               e `nomes:<pessoa>`. Em `staging` e em `prod`.

Cada chave da lista declara o seu perfil; uma chave sem perfil valido nao abre
sessao, e uma chave de revisao em `prod` tambem nao.

## Como se pede

    ssh -t breakglass@<host> '<prazo ISO 8601 com fuso> <razao>'

    ssh -t breakglass@<host> '2026-12-01T18:00:00+01:00 revisao independente, area 6'

O portao responde com o identificador da sessao, o perfil e o prazo, que quem
pediu regista com a razao (para o revisor do KAM-074, no `relatorio.md` §2).
Dentro da sessao, as accoes do perfil:

    /usr/local/sbin/kamba-breakglass estado
    /usr/local/sbin/kamba-breakglass logs <servico>
    /usr/local/sbin/kamba-breakglass reiniciar <servico>
    /usr/local/sbin/kamba-breakglass contentor <servico>

Na consola (pagamentos e nomes) escreve-se `ajuda`. O motivo pede-se a seguir ao comando.

## Quem escreve a linha

O papel `kamba_breakglass` (revisoes `0093` e `0099`), cuja credencial esta num
ficheiro so de root, pela porta `platform.breakglass_registar`. O papel so
escreve as tres accoes de *break-glass* na cadeia de plataforma, e liga pelas
ligacoes que a base reserva (`reserved_connections`, KAM-308): com as dos
servicos esgotadas, a linha ainda se escreve. Desde a `0142` (KAM-484) executa
tambem as decisoes de pagamento, desde a `0151` a dos nomes (KAM-503) e desde a
`0163` a das limitacoes (KAM-529), desde a `0171` a das lojas por nascer (KAM-530, KAM-537), desde a `0173` marca as anomalias vistas (KAM-533), desde a
`0181` responde aos casos por ver (KAM-540), desde a `0187` publica os contratos (KAM-546), desde a `0197` devolve a loja ao dono
que perdeu o telemovel (KAM-556), desde a `0198` grava as autorizacoes da APD (KAM-558), desde a `0213` le o custo de cada loja (KAM-081), e desde a `0235` regista as visitas as lojas (KAM-677), e mais ninguem as executa. Continua sem ler nem
escrever tabela nenhuma.

## Estado

O nucleo (`sessao`, `accao`, `validar`, `validar_accao`, os resumos, o perfil
da chave, o estado da sessao e os comandos de cada accao) e a escrita pelo
`psql` do contentor da base estao ensaiados contra um PostgreSQL real em
`db/tests/test_breakglass.py`, e a entrada num contentor contra o contentor da
base do ensaio. O que so existe num host — o `sshd`, o `sudo`, o
`systemd-run`, o *scope* que identifica a sessao, a conta e o compose dos
servicos — **NAO FOI VERIFICADO**, porque nenhum host existe ainda
(`infra/README.md` §5), como o resto do `host-base`.

So biblioteca padrao: o host nao tem dependencias Python da KAMBA.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

#: As tres accoes do dominio de `audit_log.action` (revisoes `0093` e `0099`).
ACCAO_ABRIR = "breakglass.open"
ACCAO_FECHAR = "breakglass.close"
ACCAO_DA_SESSAO = "breakglass.action"
ACCOES = (ACCAO_ABRIR, ACCAO_FECHAR, ACCAO_DA_SESSAO)

#: O tecto do prazo: decisao do fundador de 2026-11-25.
TECTO = timedelta(days=7)

#: Os ambientes onde a conta existe. `dev` nao tem host.
AMBIENTES = ("staging", "prod")

#: Os perfis, e o que cada um pode fazer (decisao do fundador de 2026-11-27).
PERFIL_OPERACAO = "operacao"
PERFIL_REVISAO = "revisao"
PERFIL_PAGAMENTOS = "pagamentos"
#: So os nomes de produtos que esperam por uma pessoa (KAM-503). Quem decide pagamentos tambem os decide.
PERFIL_NOMES = "nomes"
#: So os documentos e os casos dos registos (KAM-531). Quem decide pagamentos nao os abre, e quem os abre nao decide
#: pagamentos: a nenhuma das duas chaves serve a outra.
PERFIL_DOCUMENTOS = "documentos"
#: Os perfis da consola, em que a chave diz de que pessoa e.
PERFIS_DA_CONSOLA = (PERFIL_PAGAMENTOS, PERFIL_NOMES, PERFIL_DOCUMENTOS)
ACCOES_DE_NOMES = {
    "nomes": "nomes                       os nomes de produtos por rever",
    "aprovar-nome": "aprovar-nome <id>           uma pessoa; o dono recebe o aviso",
    "recusar-nome": "recusar-nome <id>           uma pessoa; o dono recebe o aviso",
}
#: As accoes da consola de pagamentos (KAM-484), e o que cada uma leva.
ACCOES_DE_PAGAMENTOS = {
    "retidos": "retidos                     os pagamentos retidos",
    "libertar": "libertar <id>               duas pessoas",
    "recusar": "recusar <id>                uma pessoa",
    "lojas": "lojas <parte do nome>       procura o id de uma loja",
    "loja": "loja <id>                   quem confirma nela, e o que espera por confirmar",
    "paradas": "paradas                     as confirmacoes paradas",
    "parar": "parar <loja> [<pessoa>]     uma pessoa, e vale logo; sem <pessoa>, a loja toda",
    "retomar": "retomar <id>                duas pessoas, e por onde cada uma provou o numero",
    "mortos": "mortos                      os payment.* na fila de mortos",
    "descartar": "descartar <id>              duas pessoas",
    "limitacoes": "limitacoes                  as lojas que uma pessoa tem de ver: limitar, ou nao",
    "nao-limitar": "nao-limitar <id>            uma pessoa; levanta a limitacao, ou nao a aplica",
    "limitar": "limitar <id>                uma pessoa; limita a loja, ou mante-na limitada",
    "anomalias": "anomalias                   o que a verificacao dos pagamentos encontrou e ninguem viu",
    "anomalia-vista": "anomalia-vista <id>         uma pessoa; so diz que a viu, nao muda o pagamento",
    "por-nascer": "por-nascer                  as lojas aprovadas que pararam antes de nascer",
    "repetir-loja": "repetir-loja <id>           uma pessoa; tenta outra vez criar a loja",
    "desfazer-loja": "desfazer-loja <id>          uma pessoa; cancela o registo e apaga o que se criou",
    "casos": "casos                       o que o sistema passou a uma pessoa e nao esta noutra lista",
    "soltar-numero": "soltar-numero <id>          uma pessoa; o dono pode voltar a ligar o numero",
    "manter-numero": "manter-numero <id>          uma pessoa; o dono continua preso, e pode soltar-se depois",
    "visto": "visto <id>                  uma pessoa; fecha um teste falhado, nao muda a loja",
    "suspender-loja": "suspender-loja <id>         uma pessoa; os clientes deixam de poder comprar",
    "nao-suspender": "nao-suspender <id>          uma pessoa; a mudanca da conta ou do NIF fica aceite",
    "levantar-suspensao": "levantar-suspensao <id>     outra pessoa, e nao quem suspendeu",
    "loja-entregou": "loja-entregou <id>          uma pessoa; a encomenda foi entregue, e o dinheiro dela deixa de contar",
    "nao-entregou": "nao-entregou <id>           uma pessoa; conta ate a loja devolver, e com duas ela so vende a quem paga ao receber",
    "contratos": "contratos                   os textos dos contratos por publicar, e quantas lojas voltam a aceitar",
    "ver-contrato": "ver-contrato <tipo>         o texto inteiro; so depois se publica",
    "publicar-contrato": "publicar-contrato <tipo> <versao> <data>  uma pessoa, e nao se desfaz; a data e `ja` ou AAAA-MM-DD",
    "autorizacoes": "autorizacoes                as autorizacoes da APD, para todas as lojas, e o que falta para uma loja abrir",
    "propor-autorizacao": "propor-autorizacao <fornecedor> <pais> <finalidade>  a primeira de duas pessoas, com o documento da APD",
    "confirmar-autorizacao": "confirmar-autorizacao <id>  a segunda pessoa, com o mesmo documento; passa a valer para todas as lojas",
    "retirar-autorizacao": "retirar-autorizacao <id>    uma pessoa; as lojas ficam sem esse fornecedor em menos de um minuto",
    "visitas": "visitas                     as visitas a lojas que esperam por outra pessoa, e as que valem",
    "registar-visita": "registar-visita <loja> <data>  a primeira de duas pessoas; quem foi a loja diz a morada e o que viu",
    "confirmar-visita": "confirmar-visita <id>       a segunda pessoa; sem ela a visita nao conta",
    "anular-visita": "anular-visita <id>          uma pessoa se ainda nao foi confirmada, duas se ja vale; a loja desce em minutos",
    "mensalidades": "mensalidades                o que cada loja paga a KAMBA, o que esta por pagar, e a conta onde se recebe",
    "custos": "custos [<mes>] [<custo fixo em dolares>] [<cambio>]  o que cada loja custou, o que paga, e quantas pagam o custo fixo",
    "aprovar-mes": "aprovar-mes <id>            duas pessoas, cada uma depois de ver o dinheiro no extracto",
    "nao-encontrada": "nao-encontrada <id>         uma pessoa; procurou no extracto a transferencia que o dono declarou, e nao esta la",
    "avisado": "avisado <id>                uma pessoa; diz que falou com o dono, porque o SMS nao lhe chegou",
    "acordo": "acordo <loja> <valor> [<data>]  uma pessoa; o que a loja paga por cima da base, em kwanzas, a partir do mes seguinte",
    "modulo": "modulo <loja> <modulo> [<data>]  uma pessoa; liga um modulo com preco decidido, a partir do mes seguinte",
    "plano": "plano <loja> <free|vendedor>  uma pessoa; muda os limites de venda da loja, ja na encomenda seguinte",
    "acabar-parcela": "acabar-parcela <id>         uma pessoa; acaba um acordo ou desliga um modulo, no mes seguinte",
    "propor-conta": "propor-conta                a primeira de duas pessoas; a conta onde a KAMBA recebe",
    "confirmar-conta": "confirmar-conta <id>        a segunda pessoa, que escreve o IBAN inteiro",
    "convidar": "convidar [<origem>] [<dias>]  uma pessoa; da a ligacao com que um comerciante abre o registo da loja dele",
    **ACCOES_DE_NOMES,
}
ACCOES_DE_DOCUMENTOS = {
    "documentos": "documentos                  os registos que esperam por uma pessoa, e os documentos de cada um",
    "abrir": "abrir <documento>           da um endereco que mostra o documento uma vez, em cinco minutos",
    "aprovar-caso": "aprovar-caso <id>           uma pessoa, ou duas se a lista o disser",
    "recusar-caso": "recusar-caso <id>           uma pessoa; o dono pode recorrer uma vez, e decide-o outra",
    "pedir-documento": "pedir-documento <id> <tipo>  nif, alvara, bi ou banco; o dono volta a manda-lo",
    "lojas": ACCOES_DE_PAGAMENTOS["lojas"],
    "convidar": ACCOES_DE_PAGAMENTOS["convidar"],
    "recuperacoes": "recuperacoes                os pedidos para devolver uma loja ao dono que perdeu o telemovel",
    "abrir-recuperacao": "abrir-recuperacao <loja>    uma pessoa; ainda nada muda na loja",
    "confirmar-dono": "confirmar-dono <id>         duas pessoas, depois de `abrir` o bilhete; cada uma da metade do codigo ao dono",
    "parar-recuperacao": "parar-recuperacao <id>      uma pessoa; as metades deixam de servir, e a troca a espera cancela-se",
}
#: Todas as accoes da consola, seja qual for o perfil.
ACCOES_DA_CONSOLA = {**ACCOES_DE_PAGAMENTOS, **ACCOES_DE_DOCUMENTOS}
ACCOES_DO_PERFIL = {
    PERFIL_OPERACAO: ("estado", "logs", "reiniciar"),
    PERFIL_REVISAO: ("contentor",),
    PERFIL_PAGAMENTOS: tuple(ACCOES_DE_PAGAMENTOS),
    PERFIL_NOMES: tuple(ACCOES_DE_NOMES),
    PERFIL_DOCUMENTOS: tuple(ACCOES_DE_DOCUMENTOS),
}
#: Onde cada perfil vale: o de revisao so em `staging`.
AMBIENTES_DO_PERFIL = {
    PERFIL_OPERACAO: ("staging", "prod"),
    PERFIL_REVISAO: ("staging",),
    PERFIL_PAGAMENTOS: ("staging", "prod"),
    PERFIL_NOMES: ("staging", "prod"),
    PERFIL_DOCUMENTOS: ("staging", "prod"),
}
#: Todas as accoes que se chamam de dentro da *shell* de uma sessao. So o `estado` nao leva servico.
ACCOES_DA_SESSAO = ("estado", "logs", "reiniciar", "contentor")
ACCOES_SEM_SERVICO = ("estado",)

#: A base nunca entra na lista da entrada num contentor: `docs/tecnica/08`
#: §3.3, regra (5), e o A3 do pacote do revisor. Vale mesmo que a lista do
#: host a traga.
SERVICOS_SEM_ENTRADA = ("postgres",)

#: Quantas linhas de registo se leem de cada contentor.
LINHAS_DE_REGISTO = 500

#: A razao entra so no `payload_hash`, nunca em claro na base. O tecto impede
#: que um pedido traga um texto arbitrariamente grande.
RAZAO_MAXIMA = 500

#: O `entity_id` e `<ambiente>/<host>` (um convite junta-lhe mais: `Sessao.entidade_de`), e o `audit_log` limita-o a 256.
TECTO_DO_TEXTO = 256

#: A porta da base. `%s`, que e o estilo do `pg8000` e do `psycopg`.
SQL_REGISTAR = "SELECT platform.breakglass_registar(%s, %s, %s, %s)"

#: A mesma chamada, para o `psql`: as variaveis `:'x'` sao citadas pelo proprio
#: `psql`, e nenhum argumento e concatenado no texto.
SQL_DO_PSQL = (
    "SELECT platform.breakglass_registar("
    ":'accao', :'actor', :'host', decode(:'resumo', 'hex'));\n"
)

#: O papel com que o `psql` entra.
PAPEL = "kamba_breakglass"

#: A conta, e onde o portao vive no host.
CONTA = "breakglass"
PROGRAMA = "/usr/local/sbin/kamba-breakglass"
SUDO = "/usr/bin/sudo"

#: Onde o portao le a configuracao (escrita pelo `cloud-init`, so de root).
CONFIGURACAO = "/etc/kamba/breakglass.env"
#: O perfil de cada chave (escrito pelo `cloud-init`, so de root).
PERFIS = "/etc/kamba/breakglass-perfis"
#: O ficheiro que diz que host e este (`cloud-init`, KAM-075).
FICHEIRO_DO_AMBIENTE = "/etc/kamba/ambiente"
#: Onde o portao guarda o estado das sessoes abertas (memoria, so de root).
ESTADO_DAS_SESSOES = "/run/kamba-breakglass"

#: A variavel que marca, dentro de um contentor, o que a sessao la lancou.
MARCA = "KAMBA_BREAKGLASS_SESSAO"

#: Quanto se le do ficheiro do `ExposeAuthInfo`: chega para uma chave.
LEITURA_MAXIMA = 64 * 1024

#: Codigos de saida (`sysexits.h`).
SAIDA_PEDIDO_INVALIDO = 64
SAIDA_SEM_REGISTO = 69
SAIDA_FECHO_SEM_REGISTO = 70
#: O fecho escreveu-se, mas o fim da sessao ficou por completar (um servico
#: em que ela entrou ficou por reiniciar, por exemplo).
SAIDA_FIM_INCOMPLETO = 71
#: O fim deixou servicos por reiniciar, e a nota deles no *journald* do host
#: tambem nao se escreveu (KAM-308).
SAIDA_SEM_REGISTO_LOCAL = 74

#: O *socket* nativo do *journald*, e o identificador das entradas do portao.
#: O portao corre como root, pelo que a entrada vai para o diario do sistema,
#: que so root e os grupos `adm`, `systemd-journal` e `wheel` leem. As contas
#: do `host-base` com nome nao estao nesses grupos; a conta por omissao da
#: imagem pode estar no `adm`, e ja e root pelo `sudo`. NAO VERIFICADO num host.
JOURNALD = "/run/systemd/journal/socket"
#: Segundos: um *journald* encravado nao pendura o fecho, que ignora os sinais.
PRAZO_DO_JOURNALD = 5.0
IDENTIFICADOR_NO_JOURNAL = "kamba-breakglass"

#: O `SIGKILL` nao existe em todas as plataformas onde os ensaios correm.
SINAL_DE_MORTE = getattr(signal, "SIGKILL", 9)

_HEX = re.compile(r"^[0-9a-f]{64}$")
_SESSAO = re.compile(r"^[0-9a-f]{32}$")
#: O codigo de uma pessoa: vai para a base como quem decidiu.
_PESSOA = re.compile(r"[a-z][a-z0-9-]{1,31}")
_SERVICO = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
#: O *scope* que o portao cria, como root, fica no `system.slice`: o caminho
#: inteiro, e nao um sufixo, porque um nome igual noutro sitio da arvore nao e
#: o da sessao.
_SCOPE = re.compile(r"^/system\.slice/kamba-breakglass-([0-9a-f]{32})\.scope$")
#: A sessao de login que o `sshd` abre pelo `pam_systemd`.
_LOGIN = re.compile(r"^/user\.slice/user-[0-9]+\.slice/session-[0-9a-z]+\.scope$")


class PedidoInvalido(ValueError):
    """O pedido nao passa: sai sem escrever nada, sem shell e sem accao."""


@dataclasses.dataclass(frozen=True)
class Pedido:
    actor: str
    ambiente: str
    host: str
    razao: str
    prazo: datetime
    #: O identificador da sessao: distingue duas sessoes do mesmo pedido.
    sessao: str
    #: O perfil da chave, lido do ficheiro de perfis e nunca do pedido.
    perfil: str
    #: Quem e, no perfil de pagamentos: da mesma linha do ficheiro (KAM-484).
    pessoa: str = ""

    @property
    def entidade(self) -> str:
        """O `entity_id` da linha: o ambiente e o host."""
        return f"{self.ambiente}/{self.host}"


@dataclasses.dataclass(frozen=True)
class Sessao:
    """O que uma accao sabe da sessao aberta: o estado que o portao guardou."""

    sessao: str
    actor: str
    perfil: str
    ambiente: str
    host: str
    prazo: datetime
    pessoa: str = ""

    @property
    def entidade(self) -> str:
        return f"{self.ambiente}/{self.host}"

    def entidade_de(self, pedido: PedidoDeAccao) -> str:
        """O `entity_id` da linha de uma accao. Um convite diz-se em claro, porque nao deixa rasto noutro lado: uma decisao
        fica na tabela do que decidiu, e o resumo sozinho nao se le (KAM-649)."""
        if pedido.accao != "convidar":
            return self.entidade
        origem, ate = pedido.dados
        return f"{self.entidade}/convite/{origem}/ate/{ate}/por/{self.pessoa}"


@dataclasses.dataclass(frozen=True)
class PedidoDeAccao:
    """O que quem esta na sessao pede: a accao e o servico, e mais nada."""

    accao: str
    servico: str = ""
    #: O que a consola de pagamentos recebeu, ja conferido (KAM-484).
    dados: tuple[str, ...] = ()


@dataclasses.dataclass(frozen=True)
class Listas:
    """As listas fechadas do host: que servicos cada accao alcanca."""

    #: Os servicos dos registos e do reinicio (perfil de operacao).
    operacao: tuple[str, ...] = ()
    #: Os servicos da entrada num contentor (perfil de revisao).
    contentor: tuple[str, ...] = ()


# Entre aspas: o primeiro servidor de `staging` tem Python 3.8, onde estes tipos nao se escrevem
# de outra forma (KAM-484).
#: `gravar(accao, actor, entity_id, payload_hash)`; levanta se nao escreveu.
Gravar = "Callable[[str, str, str, bytes], None]"
#: `abrir_shell(segundos)` -> codigo de saida da shell.
AbrirShell = "Callable[[float], int]"
#: `correr(pedido, segundos)` -> codigo de saida da accao.
Correr = "Callable[[PedidoDeAccao, float], int]"


def agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def nova_sessao() -> str:
    return uuid.uuid4().hex


def _impressao_de_blob(base64_da_chave: str) -> str:
    try:
        blob = base64.b64decode(base64_da_chave, validate=True)
    except ValueError as erro:
        raise PedidoInvalido("a chave nao e base64") from erro
    digest = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii")
    return "SHA256:" + digest.rstrip("=")


def impressao_digital(info_de_autenticacao: str) -> str:
    """A impressao `SHA256:` da chave com que a sessao entrou.

    Le o ficheiro do `ExposeAuthInfo` do `sshd` (`SSH_USER_AUTH`), cujas
    linhas sao `publickey <tipo> <base64> [comentario]`. A impressao e a do
    `ssh-keygen -l`: SHA-256 do *blob* da chave, em base64 sem `=`. O nome da
    pessoa nao entra: a correspondencia impressao -> pessoa vive fora do
    repositorio, com as chaves.
    """
    for linha in info_de_autenticacao.splitlines():
        partes = linha.split()
        if len(partes) >= 3 and partes[0] == "publickey":
            return _impressao_de_blob(partes[2])
    raise PedidoInvalido("a sessao nao entrou por chave publica")


def perfil_da_chave(perfis: str, actor: str) -> tuple[str, str]:
    """O perfil da chave `actor`, no ficheiro de perfis do host, e a pessoa.

    A pessoa so existe nos perfis da consola, onde e obrigatoria, e e vazia
    nos outros (KAM-484).

    Cada linha e `<perfil>[:<pessoa>] <tipo> <base64> [comentario]`, escrita pelo
    `cloud-init` a partir da lista do ambiente. A chave confere-se pela
    impressao digital, como o actor. Sem linha, com duas linhas que discordam
    ou com um perfil fora do conjunto fechado, a sessao nao abre (falha
    fechada; *proposta* do bloco do KAM-263, a confirmar com o Responsavel de
    Seguranca).
    """
    encontrados: set[str] = set()
    for linha in perfis.splitlines():
        partes = linha.split()
        if not partes or partes[0].startswith("#"):
            continue
        if len(partes) < 3:
            raise PedidoInvalido("o ficheiro de perfis tem uma linha fora da forma")
        try:
            impressao = _impressao_de_blob(partes[2])
        except PedidoInvalido:
            continue
        if impressao == actor:
            encontrados.add(partes[0])
    if not encontrados:
        raise PedidoInvalido("a chave nao tem perfil")
    if len(encontrados) > 1:
        raise PedidoInvalido("a chave tem mais de um perfil")
    [declarado] = encontrados
    perfil, separador, pessoa = declarado.partition(":")
    if perfil not in ACCOES_DO_PERFIL:
        raise PedidoInvalido(f"perfil desconhecido: {perfil!r}")
    if separador and not pessoa:
        raise PedidoInvalido("a chave nao diz de que pessoa e")
    return perfil, pessoa


def ler_comando(comando: str) -> tuple[datetime, str]:
    """`'<prazo> <razao>'` -> (prazo, razao). O prazo leva fuso."""
    partes = (comando or "").strip().split(None, 1)
    if len(partes) != 2:
        raise PedidoInvalido(
            "pede-se assim: ssh -t breakglass@<host> '<prazo ISO 8601 com fuso> <razao>'"
        )
    try:
        prazo = datetime.fromisoformat(partes[0])
    except ValueError as erro:
        raise PedidoInvalido(f"prazo ilegivel: {partes[0]!r}") from erro
    return prazo, partes[1].strip()


def _validar_onde_e_quem(ambiente: str, host: str, actor: str, sessao: str, perfil: str,
                         pessoa: str = "") -> None:
    if ambiente not in AMBIENTES:
        raise PedidoInvalido(f"ambiente sem break-glass: {ambiente!r}")
    if not host or "/" in host or any(c.isspace() for c in host):
        raise PedidoInvalido("o host tem de ser um nome sem espacos nem barras")
    if len(f"{ambiente}/{host}") > TECTO_DO_TEXTO:
        raise PedidoInvalido("o nome do host e demasiado longo")
    if not actor or len(actor) > TECTO_DO_TEXTO:
        raise PedidoInvalido("sem actor")
    if not _SESSAO.match(sessao or ""):
        raise PedidoInvalido("sem identificador de sessao")
    if perfil not in ACCOES_DO_PERFIL:
        raise PedidoInvalido(f"perfil desconhecido: {perfil!r}")
    if ambiente not in AMBIENTES_DO_PERFIL[perfil]:
        raise PedidoInvalido(f"o perfil {perfil} nao vale em {ambiente}")
    # Quem decide tem de ter identidade; as outras chaves nao a declaram.
    if perfil in PERFIS_DA_CONSOLA and not _PESSOA.fullmatch(pessoa or ""):
        raise PedidoInvalido("a chave nao diz de que pessoa e")
    if perfil not in PERFIS_DA_CONSOLA and pessoa:
        raise PedidoInvalido(f"o perfil {perfil} nao leva pessoa")


def validar(pedido: Pedido, agora: datetime) -> None:
    """Recusa o pedido antes de escrever seja o que for."""
    _validar_onde_e_quem(pedido.ambiente, pedido.host, pedido.actor, pedido.sessao, pedido.perfil,
                         pedido.pessoa)
    if not pedido.razao:
        raise PedidoInvalido("a razao e obrigatoria")
    if len(pedido.razao) > RAZAO_MAXIMA:
        raise PedidoInvalido(f"a razao tem no maximo {RAZAO_MAXIMA} caracteres")
    if pedido.prazo.tzinfo is None:
        raise PedidoInvalido("o prazo leva fuso horario (por exemplo +01:00)")
    if pedido.prazo <= agora:
        raise PedidoInvalido("o prazo ja passou")
    if pedido.prazo > agora + TECTO:
        raise PedidoInvalido("o prazo passa o tecto de sete dias")


def _prazo_utc(prazo: datetime) -> str:
    return prazo.astimezone(timezone.utc).isoformat(timespec="seconds")


def _sha256_de(campos: list[str]) -> bytes:
    texto = json.dumps(campos, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texto.encode("utf-8")).digest()


def resumo(pedido: Pedido) -> bytes:
    """O `payload_hash` das duas linhas da sessao.

    SHA-256 de uma lista JSON montada campo a campo, por ordem fixa, com o
    prazo em UTC. A razao so existe aqui: a base guarda o hash, que e o que o
    `docs/tecnica/08` §7.1 manda para o `audit_log`. As duas linhas da mesma
    sessao levam o mesmo resumo, e o identificador da sessao faz com que duas
    sessoes do mesmo pedido levem resumos diferentes. O perfil entra desde o
    KAM-263: e o ambito da sessao (`docs/tecnica/08` §6).
    """
    return _sha256_de([
        pedido.sessao, pedido.actor, pedido.ambiente, pedido.host, pedido.razao,
        _prazo_utc(pedido.prazo), pedido.perfil, *([pedido.pessoa] if pedido.pessoa else []),
    ])


def resumo_da_accao(sessao_aberta: Sessao, pedido: PedidoDeAccao) -> bytes:
    """O `payload_hash` de uma linha `breakglass.action`.

    O original e `["accao", sessao, actor, ambiente, host, accao, servico]`:
    o identificador da sessao, que o portao mostrou a quem a abriu, mais o
    que a propria linha diz em claro (o actor, o ambiente e o host) e a accao
    e o servico, de listas fechadas. Quem tem o identificador confere cada
    linha da sessao contra as accoes possiveis; quem nao o tem, nao. Na consola
    de pagamentos juntam-se no fim os dados dela: o id, o motivo e a prova.
    """
    return _sha256_de([
        "accao", sessao_aberta.sessao, sessao_aberta.actor, sessao_aberta.ambiente,
        sessao_aberta.host, pedido.accao, pedido.servico, *pedido.dados,
    ])


def sessao_do_pedido(pedido: Pedido) -> Sessao:
    return Sessao(
        sessao=pedido.sessao, actor=pedido.actor, perfil=pedido.perfil,
        ambiente=pedido.ambiente, host=pedido.host, prazo=pedido.prazo, pessoa=pedido.pessoa,
    )


# --- O estado das sessoes abertas ---------------------------------------------


def estado_em_json(sessao_aberta: Sessao) -> str:
    return json.dumps(
        {
            "sessao": sessao_aberta.sessao, "actor": sessao_aberta.actor,
            "perfil": sessao_aberta.perfil, "ambiente": sessao_aberta.ambiente,
            "host": sessao_aberta.host, "prazo": _prazo_utc(sessao_aberta.prazo),
        },
        sort_keys=True,
    )


def sessao_de_json(texto: str, identificador: str) -> Sessao:
    """O estado guardado, conferido campo a campo. Qualquer desvio recusa."""
    try:
        dados = json.loads(texto)
        sessao_aberta = Sessao(
            sessao=dados["sessao"], actor=dados["actor"], perfil=dados["perfil"],
            ambiente=dados["ambiente"], host=dados["host"],
            prazo=datetime.fromisoformat(dados["prazo"]),
        )
    except (ValueError, KeyError, TypeError) as erro:
        raise PedidoInvalido("o estado da sessao esta ilegivel") from erro
    if sessao_aberta.sessao != identificador:
        raise PedidoInvalido("o estado nao e o desta sessao")
    return sessao_aberta


def _caminho_do_estado(pasta: str, identificador: str) -> str:
    if not _SESSAO.match(identificador or ""):
        raise PedidoInvalido("sem identificador de sessao")
    return os.path.join(pasta, f"{identificador}.json")


def publicar_sessao(pasta: str, sessao_aberta: Sessao) -> None:
    """Guarda o estado, so de root e so se nao existir ja (`O_EXCL`)."""
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    caminho = _caminho_do_estado(pasta, sessao_aberta.sessao)
    descritor = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descritor, "w", encoding="utf-8") as ficheiro:
        ficheiro.write(estado_em_json(sessao_aberta))


def ler_sessao(pasta: str, identificador: str) -> Sessao:
    try:
        with open(_caminho_do_estado(pasta, identificador), encoding="utf-8") as ficheiro:
            return sessao_de_json(ficheiro.read(LEITURA_MAXIMA), identificador)
    except OSError as erro:
        raise PedidoInvalido("nao ha sessao aberta com este identificador") from erro


def _caminho_das_entradas(pasta: str, identificador: str) -> str:
    return _caminho_do_estado(pasta, identificador)[: -len(".json")] + ".entradas"


def anotar_entrada(pasta: str, identificador: str, servico: str) -> None:
    """Anota, so de root, o servico em que a sessao vai entrar: e por aqui que
    o fim da sessao sabe que servicos reiniciar. Escreve antes da entrada, e
    so volta com a linha no disco. Uma linha por servico: o ficheiro nunca
    passa do tamanho da lista da entrada."""
    if not _SERVICO.match(servico or ""):
        raise PedidoInvalido("o servico tem de ser um nome da lista")
    if servico in entradas_da_sessao(pasta, identificador):
        return
    descritor = os.open(
        _caminho_das_entradas(pasta, identificador),
        os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600,
    )
    with os.fdopen(descritor, "a", encoding="utf-8") as ficheiro:
        ficheiro.write(f"{servico}\n")
        ficheiro.flush()
        os.fsync(ficheiro.fileno())


def entradas_da_sessao(pasta: str, identificador: str) -> tuple[str, ...]:
    """Os servicos em que a sessao entrou, sem repeticoes e por ordem."""
    try:
        with open(_caminho_das_entradas(pasta, identificador), encoding="utf-8") as ficheiro:
            texto = ficheiro.read(LEITURA_MAXIMA + 1)
    except FileNotFoundError:
        return ()
    if len(texto) > LEITURA_MAXIMA:
        raise PedidoInvalido("as entradas da sessao passam o tecto")
    return tuple(sorted({linha.strip() for linha in texto.splitlines() if linha.strip()}))


def retirar_sessao(pasta: str, identificador: str) -> None:
    for caminho in (_caminho_do_estado(pasta, identificador),
                    _caminho_das_entradas(pasta, identificador)):
        try:
            os.unlink(caminho)
        except FileNotFoundError:
            pass


def _caminhos_do_systemd(texto: str) -> list[str]:
    """Os caminhos das hierarquias que o systemd gere: a unificada (`0::`) e,
    em v1, a `name=systemd`. As dos controladores de v1 nao contam."""
    caminhos = []
    for linha in texto.splitlines():
        partes = linha.split(":", 2)
        if len(partes) != 3:
            continue
        _, controladores, caminho = partes
        if controladores == "" or "name=systemd" in controladores.split(","):
            caminhos.append(caminho)
    return caminhos


def sessao_do_cgroup(texto: str) -> str:
    """O identificador da sessao pelo *scope* em que o processo corre.

    O `/proc/self/cgroup` de uma accao chamada de dentro da *shell* da sessao
    nomeia o *scope* `/system.slice/kamba-breakglass-<identificador>.scope`
    que o portao criou como root. Conta o caminho inteiro de cada hierarquia
    do systemd, e cada uma tem de ser esse *scope*: fora dele, noutro sitio da
    arvore com o mesmo nome, ou com duas sessoes, recusa. E por isso que o
    actor sai daqui e nao de um argumento. NAO VERIFICADO num host.
    """
    caminhos = _caminhos_do_systemd(texto)
    encontrados = set()
    for caminho in caminhos:
        casou = _SCOPE.match(caminho)
        if not casou:
            raise PedidoInvalido("a accao so corre dentro de uma sessao aberta")
        encontrados.add(casou.group(1))
    if len(encontrados) != 1:
        raise PedidoInvalido("a accao so corre dentro de uma sessao aberta")
    return encontrados.pop()


def de_um_login(texto: str) -> None:
    """A sessao so abre a partir da sessao de login do `sshd`.

    O `sessao` corre pelo `ForceCommand`, dentro da sessao de login que o
    `pam_systemd` cria. Chamado de dentro de uma sessao aberta, ou de qualquer
    outro sitio da arvore, recusa: sem isto, o perfil e o actor da sessao nova
    vinham de quem ja la esta. NAO VERIFICADO num host.
    """
    caminhos = _caminhos_do_systemd(texto)
    if not caminhos or not all(_LOGIN.match(c) for c in caminhos):
        raise PedidoInvalido("a sessao so abre a partir de um login")


# --- A sessao -----------------------------------------------------------------


def _avisar(texto: str, erro) -> None:
    """Um aviso que nunca rebenta: no fecho, o terminal de quem pediu pode ja
    ter fechado, e um `print` para ele levanta. O fecho nao pode parar por isso."""
    try:
        print(texto, file=erro, flush=True)
    except (OSError, ValueError):
        pass


class _Sinal(Exception):
    """Um SIGHUP ou SIGTERM a meio da sessao: sai pelo `finally` e regista o fecho."""


def _ao_sinal(numero, _quadro):  # pragma: no cover - exercitado num host
    raise _Sinal(numero)


def _nada(_pedido: Pedido) -> None:
    return None


def sessao(
    pedido: Pedido,
    gravar: Gravar,
    abrir_shell: AbrirShell,
    agora: Callable[[], datetime] = agora_utc,
    erro=sys.stderr,
    publicar: Callable[[Pedido], None] = _nada,
    retirar: Callable[[Pedido], None] = _nada,
) -> int:
    """Uma sessao de break-glass. Devolve o codigo de saida.

    **A ordem e o produto**: o `gravar` da abertura tem de voltar sem erro
    antes de o `publicar` (o estado que as accoes leem) e o `abrir_shell`
    serem chamados. Uma excepcao na escrita da abertura devolve
    `SAIDA_SEM_REGISTO` sem nunca chamar nenhum dos dois. No fim, o `retirar`
    corre antes da escrita do fecho, e uma falha dele nao impede o fecho.
    """
    try:
        validar(pedido, agora())
    except PedidoInvalido as motivo:
        print(f"break-glass recusado: {motivo}", file=erro)
        return SAIDA_PEDIDO_INVALIDO

    payload = resumo(pedido)
    try:
        gravar(ACCAO_ABRIR, pedido.actor, pedido.entidade, payload)
    except Exception as falha:  # noqa: BLE001 - qualquer falha fecha a porta
        print(
            f"break-glass recusado: a escrita no audit_log falhou ({type(falha).__name__}); "
            "sem a linha nao ha shell",
            file=erro,
        )
        return SAIDA_SEM_REGISTO

    print(
        f"break-glass: sessao {pedido.sessao} aberta ate {pedido.prazo.isoformat()}, "
        f"perfil {pedido.perfil}",
        file=erro,
    )
    codigo = 0
    try:
        publicar(pedido)
        restante = (pedido.prazo - agora()).total_seconds()
        codigo = abrir_shell(max(restante, 0.0))
    except _Sinal:  # pragma: no cover - exercitado num host
        codigo = 129
    finally:
        try:
            retirar(pedido)
        except Exception as falha:  # noqa: BLE001
            _avisar(
                f"break-glass: o fim da sessao nao se completou ({type(falha).__name__}: {falha})",
                erro,
            )
            codigo = falha.codigo if isinstance(falha, FimIncompleto) else SAIDA_FIM_INCOMPLETO
        try:
            gravar(ACCAO_FECHAR, pedido.actor, pedido.entidade, payload)
        except Exception as falha:  # noqa: BLE001
            _avisar(f"break-glass: a escrita do fecho falhou ({type(falha).__name__})", erro)
            codigo = SAIDA_FECHO_SEM_REGISTO
    return codigo


# --- As accoes da sessao (KAM-263) --------------------------------------------


def validar_accao(sessao_aberta: Sessao, pedido: PedidoDeAccao, listas: Listas,
                  agora: datetime) -> None:
    """Recusa a accao antes de escrever seja o que for."""
    _validar_onde_e_quem(
        sessao_aberta.ambiente, sessao_aberta.host, sessao_aberta.actor,
        sessao_aberta.sessao, sessao_aberta.perfil, sessao_aberta.pessoa,
    )
    if sessao_aberta.prazo.tzinfo is None or sessao_aberta.prazo <= agora:
        raise PedidoInvalido("a sessao ja passou o prazo")
    if pedido.accao not in ACCOES_DA_SESSAO and pedido.accao not in ACCOES_DA_CONSOLA:
        raise PedidoInvalido(f"accao desconhecida: {pedido.accao!r}")
    if pedido.accao not in ACCOES_DO_PERFIL[sessao_aberta.perfil]:
        raise PedidoInvalido(f"a accao {pedido.accao} nao e do perfil {sessao_aberta.perfil}")
    if pedido.accao in ACCOES_DA_CONSOLA:
        return
    if pedido.accao in ACCOES_SEM_SERVICO:
        if pedido.servico:
            raise PedidoInvalido(f"a accao {pedido.accao} nao leva servico")
        return
    if not _SERVICO.match(pedido.servico or ""):
        raise PedidoInvalido("o servico tem de ser um nome da lista")
    if pedido.accao == "contentor":
        if pedido.servico in SERVICOS_SEM_ENTRADA or pedido.servico not in listas.contentor:
            raise PedidoInvalido(f"o servico {pedido.servico} nao esta na lista da entrada")
    elif pedido.servico not in listas.operacao:
        raise PedidoInvalido(f"o servico {pedido.servico} nao esta na lista de operacao")


def accao(
    sessao_aberta: Sessao,
    pedido: PedidoDeAccao,
    listas: Listas,
    gravar: Gravar,
    correr: Correr,
    agora: Callable[[], datetime] = agora_utc,
    erro=sys.stderr,
    anotar: Callable[[str], None] | None = None,
) -> int:
    """Uma accao de uma sessao aberta. Devolve o codigo de saida.

    **A ordem e o produto**, como na abertura: o `gravar` da linha tem de
    voltar sem erro antes de o `correr` ser chamado. O actor e o `entity_id`
    da linha sao os da sessao aberta; do pedido so vem a accao e o servico,
    ambos de listas fechadas, e de um convite a origem e o prazo.

    A entrada num contentor anota primeiro o servico (`anotar`), para que o
    fim da sessao o reinicie. Sem anotador, ou se a anotacao falhar, nao entra.
    """
    momento = agora()
    try:
        validar_accao(sessao_aberta, pedido, listas, momento)
    except PedidoInvalido as motivo:
        print(f"break-glass: accao recusada: {motivo}", file=erro)
        return SAIDA_PEDIDO_INVALIDO
    if pedido.accao == "contentor":
        try:
            if anotar is None:
                raise PedidoInvalido("sem onde anotar a entrada")
            anotar(pedido.servico)
        except Exception as falha:  # noqa: BLE001 - qualquer falha fecha a porta
            print(
                f"break-glass: accao recusada: a anotacao da entrada falhou "
                f"({type(falha).__name__}); sem ela nao se entra",
                file=erro,
            )
            return SAIDA_SEM_REGISTO
    try:
        gravar(
            ACCAO_DA_SESSAO, sessao_aberta.actor, sessao_aberta.entidade_de(pedido),
            resumo_da_accao(sessao_aberta, pedido),
        )
    except Exception as falha:  # noqa: BLE001 - qualquer falha fecha a porta
        print(
            f"break-glass: accao recusada: a escrita no audit_log falhou "
            f"({type(falha).__name__}); sem a linha a accao nao corre",
            file=erro,
        )
        return SAIDA_SEM_REGISTO
    restante = (sessao_aberta.prazo - agora()).total_seconds()
    return correr(pedido, max(restante, 0.0))


class FimIncompleto(Exception):
    """O fim da sessao nao reiniciou todos os servicos em que ela entrou."""

    codigo = SAIDA_FIM_INCOMPLETO


class RegistoLocalFalhou(FimIncompleto):
    """E o registo local dos que ficaram por reiniciar tambem falhou (KAM-308)."""

    codigo = SAIDA_SEM_REGISTO_LOCAL


#: O registo local: `(sessao, servicos por reiniciar)`. Levanta se nao escreveu.
RegistarLocal = "Callable[[str, list[str]], None]"


def entrada_do_journald(identificador: str, servicos: list[str]) -> bytes:
    """A entrada do registo local de um fim incompleto, no protocolo nativo do
    *journald*: a sessao e os servicos por reiniciar, e mais nada (nem o actor,
    nem a razao, nem o prazo, nem segredo nenhum). Os campos sao de formas
    fechadas, sem fim de linha, e por isso vao no formato simples."""
    # `fullmatch`: o `$` das formas aceita um fim de linha no fim, e uma linha
    # vazia parte a entrada em duas no protocolo nativo.
    if not _SESSAO.fullmatch(identificador or "") or not servicos or not all(
        _SERVICO.fullmatch(servico) for servico in servicos
    ):
        raise PedidoInvalido("a entrada do registo local recusa-se")
    lista = ",".join(servicos)
    campos = (
        ("MESSAGE", f"break-glass: a sessao {identificador} fechou com servicos por reiniciar: {lista}"),
        ("PRIORITY", "3"),
        ("SYSLOG_IDENTIFIER", IDENTIFICADOR_NO_JOURNAL),
        ("KAMBA_BREAKGLASS_SESSAO", identificador),
        ("KAMBA_BREAKGLASS_POR_REINICIAR", lista),
    )
    return "".join(f"{nome}={valor}\n" for nome, valor in campos).encode("ascii")


def enviar_ao_journald(dados: bytes, destino: str = JOURNALD) -> None:
    """Um datagrama para o *socket* do *journald*; levanta `OSError` se falhar."""
    familia = getattr(socket, "AF_UNIX", None)
    if familia is None:
        raise OSError("sem sockets AF_UNIX nesta plataforma")
    with socket.socket(familia, socket.SOCK_DGRAM) as canal:
        canal.settimeout(PRAZO_DO_JOURNALD)
        canal.sendto(dados, destino)


def registar_no_journald(identificador: str, servicos: list[str]) -> None:
    """O `RegistarLocal` do host."""
    enviar_ao_journald(entrada_do_journald(identificador, servicos))


def _registou(registar: RegistarLocal, identificador: str, servicos: list[str], erro) -> bool:
    try:
        registar(identificador, list(servicos))
    except Exception as falha:  # noqa: BLE001 - qualquer falha conta como nao escrito
        _avisar(
            f"break-glass: o registo local dos servicos por reiniciar falhou ({type(falha).__name__})",
            erro,
        )
        return False
    return True


def reiniciar_no_fecho(
    sessao_aberta: Sessao,
    servicos: tuple[str, ...],
    listas: Listas,
    gravar: Gravar,
    reiniciar: Callable[[str], int],
    erro=sys.stderr,
) -> list[str]:
    """Reinicia cada servico em que a sessao entrou (decisao do fundador de
    2026-12-05). Devolve os que ficaram por reiniciar.

    Cada reinicio e uma linha `breakglass.action` com a accao `reiniciar`, o
    actor e a sessao da sessao que fecha, escrita **antes** do reinicio; sem
    a linha, esse servico nao reinicia (falha fechada) e os outros seguem. Nao
    confere o prazo: o fecho por prazo tambem reinicia. So reinicia o que esta
    na lista da entrada, e nunca a base.
    """
    falhados: list[str] = []
    for servico in sorted(set(servicos)):
        if (
            not _SERVICO.match(servico)
            or servico in SERVICOS_SEM_ENTRADA
            or servico not in listas.contentor
        ):
            _avisar(f"break-glass: o servico {servico!r} nao esta na lista da entrada", erro)
            falhados.append(servico)
            continue
        try:
            gravar(
                ACCAO_DA_SESSAO, sessao_aberta.actor, sessao_aberta.entidade,
                resumo_da_accao(sessao_aberta, PedidoDeAccao("reiniciar", servico)),
            )
        except Exception as falha:  # noqa: BLE001 - qualquer falha fecha a porta
            _avisar(
                f"break-glass: o reinicio de {servico} recusou-se: a escrita no audit_log "
                f"falhou ({type(falha).__name__})",
                erro,
            )
            falhados.append(servico)
            continue
        try:
            codigo = reiniciar(servico)
        except Exception as falha:  # noqa: BLE001
            _avisar(f"break-glass: o reinicio de {servico} falhou ({type(falha).__name__})", erro)
            codigo = 1
        if codigo != 0:
            falhados.append(servico)
    return falhados


def fim_da_sessao(
    sessao_aberta: Sessao,
    pasta: str,
    listas: Listas,
    gravar: Gravar,
    reiniciar: Callable[[str], int],
    terminar: Callable[[str], object] | None = None,
    erro=sys.stderr,
    registar: RegistarLocal = registar_no_journald,
) -> None:
    """O fim de uma sessao, antes da linha de fecho: termina o que ela deixou
    dentro de contentores, reinicia os servicos em que entrou e apaga o
    estado. O reinicio corre mesmo que o `terminar` falhe, e o estado sai
    mesmo que o reinicio falhe. Levanta `FimIncompleto` se algum servico
    ficou por reiniciar, depois de o `registar` no host (KAM-308); e
    `RegistoLocalFalhou` se esse registo tambem falhou, mesmo que o
    `terminar` tenha falhado antes."""
    falhados: list[str] = []
    try:
        try:
            (terminar or terminar_na_sessao)(sessao_aberta.sessao)
        finally:
            falhados = reiniciar_no_fecho(
                sessao_aberta, entradas_da_sessao(pasta, sessao_aberta.sessao), listas,
                gravar, reiniciar, erro,
            )
            if falhados and not _registou(registar, sessao_aberta.sessao, falhados, erro):
                raise RegistoLocalFalhou(", ".join(falhados))
    finally:
        retirar_sessao(pasta, sessao_aberta.sessao)
    if falhados:
        raise FimIncompleto(", ".join(falhados))


#: Quanto pode durar o reinicio de um servico no fim da sessao.
SEGUNDOS_DO_REINICIO = 300.0


def _ignorar_sinais() -> None:  # pragma: no cover - exercitado num host
    for nome in ("SIGHUP", "SIGTERM", "SIGINT"):
        numero = getattr(signal, nome, None)
        if numero is not None:
            signal.signal(numero, signal.SIG_IGN)


def fim_do_host(
    pasta: str,
    listas: Listas,
    gravar: Gravar,
    correr_da_sessao: Callable[[Sessao], Correr],
    terminar: Callable[[str], object] | None = None,
    antes: Callable[[], None] = _ignorar_sinais,
    erro=None,
    registar: RegistarLocal = registar_no_journald,
) -> Callable[[Pedido], None]:
    """O `retirar` do host: o `fim_da_sessao`, com o reinicio de cada servico
    pelo mesmo `Correr` da accao `reiniciar`. Antes de tudo, ignora os sinais
    que o fecho do terminal ou um `kill` mandam: o fim e a linha de fecho
    correm ate ao fim."""

    def retirar(pedido: Pedido) -> None:
        antes()
        sessao_aberta = sessao_do_pedido(pedido)
        correr = correr_da_sessao(sessao_aberta)
        fim_da_sessao(
            sessao_aberta, pasta, listas, gravar,
            lambda servico: correr(PedidoDeAccao("reiniciar", servico), SEGUNDOS_DO_REINICIO),
            terminar=terminar, erro=erro or sys.stderr, registar=registar,
        )

    return retirar


def anotador(pasta: str, sessao_aberta: Sessao) -> Callable[[str], None]:
    """O `anotar` da accao no host: no estado da sessao que a chamou."""
    return lambda servico: anotar_entrada(pasta, sessao_aberta.sessao, servico)


def listas_da_configuracao(config: dict[str, str]) -> Listas:
    def lista(chave: str) -> tuple[str, ...]:
        return tuple(s for s in (config.get(chave, "") or "").split(",") if s)

    return Listas(
        operacao=lista("KAMBA_BREAKGLASS_SERVICOS_OPERACAO"),
        contentor=lista("KAMBA_BREAKGLASS_SERVICOS_CONTENTOR"),
    )


# --- Os comandos de cada accao, sobre o Docker do host -------------------------
#
# Funcoes puras: o host corre-as, e os ensaios conferem-lhes a forma. Os
# contentores encontram-se pelas etiquetas que o compose lhes poe, e nunca por
# um nome escrito por quem pede.


def _filtros(projecto: str) -> list[str]:
    return ["--filter", f"label=com.docker.compose.project={projecto}"]


def comando_do_estado(projecto: str) -> list[str]:
    return [
        "docker", "ps", "--all", *_filtros(projecto),
        "--format", '{{.Label "com.docker.compose.service"}}\t{{.Names}}\t{{.Status}}',
    ]


def comando_dos_contentores(projecto: str, servico: str) -> list[str]:
    return [
        "docker", "ps", "--all", *_filtros(projecto),
        "--filter", f"label=com.docker.compose.service={servico}",
        "--format", "{{.Names}}",
    ]


def comando_dos_registos(contentor: str) -> list[str]:
    return ["docker", "logs", "--tail", str(LINHAS_DE_REGISTO), "--timestamps", contentor]


def comando_do_reinicio(contentores: list[str]) -> list[str]:
    return ["docker", "restart", *contentores]


def comando_do_utilizador(contentor: str) -> list[str]:
    return ["docker", "inspect", "--format", "{{.Config.User}}", contentor]


def utilizador_sem_privilegio(utilizador: str) -> str:
    """O utilizador do servico, se nao for root. Recusa o vazio (o da imagem
    e desconhecido aqui), o `root`, o zero em qualquer grafia e o grupo zero."""
    utilizador = (utilizador or "").strip()
    nome, _, grupo = utilizador.partition(":")

    def zero(parte: str) -> bool:
        return parte == "root" or (parte.isdigit() and int(parte) == 0)

    if not nome or zero(nome) or zero(grupo):
        raise PedidoInvalido("o servico corre como root: a entrada recusa-se")
    if any(c.isspace() for c in utilizador):
        raise PedidoInvalido("utilizador do servico ilegivel")
    return utilizador


def comando_da_entrada(contentor: str, utilizador: str, sessao_id: str,
                       terminal: bool, programa: tuple[str, ...] = ("/bin/sh",)) -> list[str]:
    """O `docker exec` da entrada num contentor.

    Como o utilizador sem privilegios do servico, e sem nada acrescido: sem
    `--privileged`, sem montagens, sem redes, sem variaveis alem da marca da
    sessao, que e por onde o fim da sessao encontra o que ela la deixou.
    """
    if not _SESSAO.match(sessao_id or ""):
        raise PedidoInvalido("sem identificador de sessao")
    return [
        "docker", "exec", "-i", *(["-t"] if terminal else []),
        "-u", utilizador_sem_privilegio(utilizador),
        "-e", f"{MARCA}={sessao_id}",
        contentor, *programa,
    ]


def processos_da_sessao(sessao_id: str, raiz: str = "/proc") -> set[int]:
    """Os processos que a sessao lancou dentro de contentores, e os filhos deles.

    Le o `environ` de cada processo do host (como root, ve os dos contentores)
    a procura da marca exacta da sessao, e junta-lhe a descendencia pelo
    `stat`. NAO VERIFICADO num host.
    """
    marca = f"{MARCA}={sessao_id}".encode()
    marcados: set[int] = set()
    pais: dict[int, int] = {}
    for entrada in os.listdir(raiz):
        if not entrada.isdigit():
            continue
        pid = int(entrada)
        try:
            with open(os.path.join(raiz, entrada, "environ"), "rb") as ficheiro:
                if marca in ficheiro.read().split(b"\0"):
                    marcados.add(pid)
        except OSError:
            pass
        try:
            with open(os.path.join(raiz, entrada, "stat"), encoding="ascii") as ficheiro:
                pais[pid] = int(ficheiro.read().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            pass
    mudou = True
    while mudou:
        mudou = False
        for pid, pai in pais.items():
            if pai in marcados and pid not in marcados:
                marcados.add(pid)
                mudou = True
    return marcados


def terminar_na_sessao(sessao_id: str, raiz: str = "/proc", matar=os.kill) -> list[int]:
    """Termina o que a sessao deixou dentro de contentores. Devolve os `pid`."""
    pids = sorted(processos_da_sessao(sessao_id, raiz))
    for pid in pids:
        try:
            matar(pid, SINAL_DE_MORTE)
        except ProcessLookupError:
            pass
    return pids


def _correr_no_docker(config: dict[str, str], sessao_aberta: Sessao,
                      executar=subprocess.run) -> Correr:  # pragma: no cover - host
    """O `Correr` do host. NAO VERIFICADO num host."""
    projecto = config.get("KAMBA_BREAKGLASS_PROJECTO", "")

    def contentores(servico: str, segundos: float) -> list[str]:
        saida = executar(
            comando_dos_contentores(projecto, servico), capture_output=True, text=True,
            timeout=min(segundos, 30), check=True,
        ).stdout
        return sorted(linha for linha in saida.split() if linha)

    def correr(pedido: PedidoDeAccao, segundos: float) -> int:
        try:
            if pedido.accao == "estado":
                return executar(comando_do_estado(projecto), timeout=min(segundos, 60)).returncode
            nomes = contentores(pedido.servico, segundos)
            if not nomes:
                print(f"break-glass: o servico {pedido.servico} nao tem contentor", file=sys.stderr)
                return SAIDA_PEDIDO_INVALIDO
            if pedido.accao == "logs":
                codigo = 0
                for nome in nomes:
                    codigo |= executar(comando_dos_registos(nome), timeout=min(segundos, 120)).returncode
                return codigo
            if pedido.accao == "reiniciar":
                return executar(comando_do_reinicio(nomes), timeout=min(segundos, 300)).returncode
            utilizador = executar(
                comando_do_utilizador(nomes[0]), capture_output=True, text=True,
                timeout=min(segundos, 30), check=True,
            ).stdout
            comando = comando_da_entrada(
                nomes[0], utilizador, sessao_aberta.sessao, terminal=os.isatty(0)
            )
            try:
                return executar(comando, timeout=segundos).returncode
            finally:
                terminar_na_sessao(sessao_aberta.sessao)
        except PedidoInvalido as motivo:
            print(f"break-glass: accao recusada: {motivo}", file=sys.stderr)
            return SAIDA_PEDIDO_INVALIDO
        except subprocess.TimeoutExpired:
            print("break-glass: prazo atingido; accao parada", file=sys.stderr)
            return 124
        except subprocess.CalledProcessError as falha:
            return falha.returncode or 1

    return correr


# --- A consola de pagamentos (KAM-484) ----------------------------------------
#
# Corre toda neste processo, como root. A pessoa vem da sessao; nenhum comando a
# recebe. As regras (duas pessoas, o motivo, a prova) sao da base: aqui so se
# confere a forma, para a mensagem ser legivel.

PROVAS = ("presencial", "documento", "chamada")
#: Como se confirma quem e o dono que perdeu o telemovel (KAM-556). Uma fotografia do bilhete nao serve: estava no telemovel.
PROVAS_DO_DONO = ("presencial", "videochamada")
#: Metade do codigo do dono: doze letras e algarismos sem os que se confundem (60 bits). A base so ve o resumo.
LETRAS_DO_CODIGO = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
#: `perguntar(sql, variaveis)` -> o que a base devolveu; levanta se recusou.
Perguntar = "Callable[[str, dict[str, str]], str]"
#: `valores(nome, ...)` -> os valores do `Secret` da pilha, por essa ordem; levanta se faltar um (KAM-649).
Valores = "Callable[..., list[str]]"

SQL_LER = "SELECT platform.breakglass_ler(:'o_que', :'alvo');\n"
#: Um registo por aprovar ainda nao e uma loja, e a `breakglass_ler` nao o ve (KAM-531).
SQL_LER_DOCUMENTOS = "SELECT platform.revisao_documentos_ler();\n"
SQL_LER_RECUPERACOES = "SELECT platform.dono_recuperacoes_ler();\n"
#: O texto de um contrato nao e de loja nenhuma (KAM-546).
SQL_LER_CONTRATOS = "SELECT platform.contratos_por_publicar();\n"
SQL_PUBLICAR_CONTRATO = ("SELECT platform.contrato_publicar(:'alvo', :'prova', nullif(:'desde', '')::timestamptz, "
                         ":'motivo', :'pessoa', :'ambiente');\n")
SQL_LER_AUTORIZACOES = "SELECT platform.autorizacoes_ler();\n"
SQL_PROPOR_AUTORIZACAO = (
    "SELECT platform.autorizacao_propor(:'fornecedor', :'pais', :'finalidade', :'apd_ref', :'apd_data'::date, "
    "decode(:'sha256', 'hex'), :'contrato', true, true, :'so_neste_pais' = 'sim', :'pessoa');\n")
SQL_CONFIRMAR_AUTORIZACAO = (
    "SELECT platform.autorizacao_confirmar(:'alvo'::uuid, :'apd_ref', decode(:'sha256', 'hex'), :'pessoa');\n")
SQL_RETIRAR_AUTORIZACAO = "SELECT platform.autorizacao_retirar(:'alvo'::uuid, :'motivo', :'pessoa');\n"
#: A mensalidade (KAM-534). As lojas que pagam estao todas numa leitura, e a conta tambem.
SQL_LER_VISITAS = "SELECT platform.visitas_ler();\n"
SQL_DA_VISITA = {
    "registar-visita": "SELECT platform.visita_registar(:'alvo'::uuid, :'dia'::date, :'morada', :'nota', :'pessoa');\n",
    "confirmar-visita": "SELECT platform.visita_confirmar(:'alvo'::uuid, :'nota', :'pessoa');\n",
    "anular-visita": "SELECT platform.visita_anular(:'alvo'::uuid, :'nota', :'pessoa');\n",
}
SQL_LER_MENSALIDADES = (
    "SELECT platform.mensalidades_ler() || jsonb_build_object('declaradas', platform.mensalidade_declaracoes_ler());\n")
#: O que cada loja custou num mes (KAM-081). So le.
SQL_LER_CUSTOS = "SELECT platform.custo_das_lojas_ler(:'mes'::date);\n"
SQL_DA_MENSALIDADE = {
    "aprovar-mes": "SELECT platform.mensalidade_aprovar(:'loja'::uuid, :'alvo'::uuid, :'valor'::bigint, :'motivo', :'pessoa');\n",
    "nao-encontrada": "SELECT platform.mensalidade_nao_encontrada(:'loja'::uuid, :'alvo'::uuid, :'motivo', :'pessoa');\n",
    "avisado": "SELECT platform.mensalidade_avisado(:'loja'::uuid, nullif(:'alvo', '')::uuid, :'motivo', :'pessoa');\n",
    "acordo": "SELECT platform.mensalidade_acrescentar(:'loja'::uuid, NULL, :'valor'::bigint, nullif(:'ate', '')::date, "
              ":'total'::bigint, :'motivo', :'pessoa');\n",
    "modulo": "SELECT platform.mensalidade_acrescentar(:'loja'::uuid, :'modulo', NULL, nullif(:'ate', '')::date, "
              ":'total'::bigint, :'motivo', :'pessoa');\n",
    "acabar-parcela": "SELECT platform.mensalidade_acabar(:'loja'::uuid, :'alvo'::uuid, :'motivo', :'pessoa');\n",
    "plano": "SELECT platform.loja_mudar_plano(:'loja'::uuid, :'plano', :'motivo', :'pessoa');\n",
    "propor-conta": "SELECT platform.mensalidade_conta_propor(:'banco', :'titular', :'iban', :'pessoa');\n",
    "confirmar-conta": "SELECT platform.mensalidade_conta_confirmar(:'alvo'::uuid, :'iban', :'pessoa');\n",
}
#: Kwanzas por dolar, a venda: e a que se compra o dolar. BNI, 2026-10-08 (`docs/tecnica/09` §14.1). Envelhece, e por isso se mostra.
CAMBIO = Decimal("981")
#: O que nao cresce com as lojas, em dolares por mes: infra e ferramentas do Piloto. ESTIMATIVA do `docs/tecnica/09` §14.4.
FIXO_ESTIMADO = (Decimal("470"), Decimal("730"))
#: Um SMS para a Unitel, em centimos. INDICIO: pagina publica do fornecedor, 2026-12-25. As outras redes tem outro preco.
SMS_MINOR = 2800
#: O registo de envio, de onde sai a Meta, apaga-se passados estes dias (`kamba_core.retencao`).
DIAS_DO_REGISTO_DE_ENVIO = 90
#: Cada aviso ao dono, em palavras.
AVISOS_DA_MENSALIDADE = {"pedido": "o pedido", "lembrete": "o lembrete", "aviso": "o ultimo aviso", "paragem": "que o assistente parou"}
#: O que sai para fora, em palavras de quem autoriza: o dominio da `tenant_destinations.purpose`.
FINALIDADES = {
    "alojamento": "alojar a plataforma", "canal": "as mensagens do WhatsApp",
    "classificacao_de_catalogo": "ler o nome e a descricao dos produtos", "classificacao_de_condicoes": "ler as condicoes dos orcamentos",
    "classificacao_de_conteudo": "ler os textos das publicacoes", "conversa": "ler e responder as mensagens dos clientes",
    "copias_de_seguranca": "guardar copias de seguranca", "embeddings": "preparar os textos para a pesquisa",
    "entrega_de_conteudo": "servir imagens e paginas", "facturacao": "emitir facturas",
    "geracao_de_imagem": "gerar imagens", "imagem": "melhorar fotografias", "observabilidade": "guardar registos e medicoes",
    "otp_e_avisos_de_servico": "mandar SMS e emails", "pagamentos": "cobrar pagamentos", "segredos": "guardar chaves",
    "transcricao": "passar audios a texto", "visao": "ler fotografias",
}
#: Sem a primeira nenhum produto novo se aprova, e a loja nao abre. Sem a segunda o assistente so percebe palavras certas.
DE_UMA_LOJA = ("classificacao_de_catalogo", "conversa")
#: As datas dos contratos sao de Luanda, que nao tem hora de verao.
LUANDA = timezone(timedelta(hours=1))
#: Os documentos que se podem pedir outra vez.
TIPOS_DE_DOCUMENTO = ("nif", "alvara", "bi", "banco")
#: Onde se abre um documento. A chave vai no fragmento, que o browser nao manda ao servidor nem deixa num registo.
PAGINA_DO_DOCUMENTO = "/entrar/documento#"
_RESPONDER = "platform.revisao_caso_responder(:'alvo'::uuid, '{}', :'motivo', :'pessoa', :'prova')"
_CASO = "platform.revisao_documentos_decidir(:'alvo'::uuid, '{}', :'motivo', nullif(:'prova', ''), :'pessoa')"
#: O contexto e a decisao na mesma transaccao, e so se confirma se a decisao correu.
_NA_LOJA = "BEGIN;\nSELECT set_config('app.tenant_id', :'loja', true) AS contexto \\gset\nSELECT {};\nCOMMIT;\n"
SQL_DECIDIR = {
    "libertar": _NA_LOJA.format("platform.retido_decidir(:'alvo'::uuid, 'liberta', :'motivo', :'pessoa')"),
    "recusar": _NA_LOJA.format("platform.retido_decidir(:'alvo'::uuid, 'recusa', :'motivo', :'pessoa')"),
    "parar": _NA_LOJA.format("platform.confirmacoes_suspender(nullif(:'alvo', '')::uuid, :'motivo', :'pessoa')"),
    "retomar": _NA_LOJA.format("platform.confirmacoes_levantar(:'alvo'::uuid, :'motivo', :'prova', :'pessoa')"),
    "descartar": _NA_LOJA.format("platform.dlq_descartar_pagamento(:'alvo'::bigint, :'motivo', :'pessoa')"),
    "aprovar-nome": _NA_LOJA.format("platform.revisao_nome_decidir(:'alvo'::uuid, 'aprovar', :'motivo', :'pessoa')"),
    "recusar-nome": _NA_LOJA.format("platform.revisao_nome_decidir(:'alvo'::uuid, 'rejeitar', :'motivo', :'pessoa')"),
    "nao-limitar": _NA_LOJA.format("platform.revisao_limitacao_decidir(:'alvo'::uuid, 'aprovar', :'motivo', :'pessoa')"),
    "limitar": _NA_LOJA.format("platform.revisao_limitacao_decidir(:'alvo'::uuid, 'rejeitar', :'motivo', :'pessoa')"),
    "anomalia-vista": _NA_LOJA.format("platform.anomalia_marcar_vista(:'alvo'::uuid, :'motivo', :'pessoa')"),
    **{comando: _NA_LOJA.format(_RESPONDER.format(resposta)) for comando, resposta in {
        "soltar-numero": "soltar", "manter-numero": "manter", "visto": "visto", "suspender-loja": "suspender",
        "nao-suspender": "nao_suspender", "levantar-suspensao": "levantar",
        "loja-entregou": "loja_entregou", "nao-entregou": "nao_entregou"}.items()},
    "aprovar-caso": _NA_LOJA.format(_CASO.format("aprovar")),
    "recusar-caso": _NA_LOJA.format(_CASO.format("rejeitar")),
    "pedir-documento": _NA_LOJA.format(_CASO.format("pedir_info")),
    # O `prova` leva o SHA-256 da chave, e nunca a chave.
    "abrir": _NA_LOJA.format("platform.revisao_documentos_abrir(:'alvo'::uuid, decode(:'prova', 'hex'), :'pessoa')"),
    "abrir-recuperacao": _NA_LOJA.format("platform.dono_recuperacao_abrir(:'loja'::uuid, :'motivo', :'pessoa')"),
    "confirmar-dono": _NA_LOJA.format(
        "platform.dono_recuperacao_confirmar(:'alvo'::uuid, :'prova', :'motivo', decode(:'metade', 'hex'), :'pessoa')"),
    "parar-recuperacao": _NA_LOJA.format("platform.dono_recuperacao_parar(:'alvo'::uuid, :'motivo', :'pessoa')"),
    "repetir-loja": _NA_LOJA.format("platform.revisao_saga_decidir(:'alvo'::uuid, 'repetir', :'motivo', :'pessoa')"),
    "desfazer-loja": _NA_LOJA.format("platform.revisao_saga_decidir(:'alvo'::uuid, 'desfazer', :'motivo', :'pessoa')"),
}
# --- O convite de um comerciante (KAM-649) -------------------------------------
#
# A ligacao `/entrar?c=...` do `packages/core-ts/src/inscricao/token.ts`, assinada aqui com a chave do `onboarding-web`, que o
# portao le do cluster a cada convite e nunca guarda nem mostra. O convite so abre o formulario: quem se regista prova na mesma o
# telefone, entrega os documentos e passa pela avaliacao.

#: O `DOMINIO_DO_CONVITE` e as `ORIGENS` do `onboarding-web`. Um ensaio confere que ele aceita o que daqui sai.
DOMINIO_DO_CONVITE = b"kamba/onboarding/entrar/v1\x00"
ORIGENS_DO_CONVITE = ("convite", "contabilista", "anuncio")
#: *Proposta*. O maximo e a espera da troca da chave (RB-K07 §3.11): mais do que isso, uma troca matava convites vivos.
DIAS_DO_CONVITE, DIAS_DO_CONVITE_MAXIMO = 7, 30
_INSTANTE = "%Y-%m-%dT%H:%M:%SZ"
_ORIGEM_DAS_PAGINAS = re.compile(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?")


def _pedido_de_convite(partes: list[str], agora: Callable[[], datetime]) -> PedidoDeAccao:
    """Os `dados` sao a origem e o instante em que acaba: e isso que fica escrito, antes de haver ligacao."""
    origem = partes.pop(0) if partes and not partes[0].isdigit() else "convite"
    dias = partes.pop(0) if partes else str(DIAS_DO_CONVITE)
    if partes or origem not in ORIGENS_DO_CONVITE or not re.fullmatch(r"[0-9]{1,2}", dias) \
            or not 1 <= int(dias) <= DIAS_DO_CONVITE_MAXIMO:
        raise PedidoInvalido(f"escreve-se assim: convidar [<origem>] [<dias>]. A origem e uma destas: {', '.join(ORIGENS_DO_CONVITE)}; "
                             f"os dias vao de 1 a {DIAS_DO_CONVITE_MAXIMO}")
    return PedidoDeAccao("convidar", dados=(origem, (agora() + timedelta(days=int(dias))).astimezone(timezone.utc).strftime(_INSTANTE)))


def _b64url(octetos: bytes) -> str:
    return base64.urlsafe_b64encode(octetos).rstrip(b"=").decode("ascii")


def ligacao_do_convite(origem: str, ate: str, chave_em_base64: str, paginas: str) -> str:
    """A ligacao que se manda ao comerciante. Nao leva nada sobre ele."""
    # O `onboarding-web` aceita a chave sem o `=` do fim.
    chave = base64.b64decode(chave_em_base64.rstrip("=") + "=" * (-len(chave_em_base64.rstrip("=")) % 4), validate=True)
    if len(chave) != 32 or not _ORIGEM_DAS_PAGINAS.fullmatch(paginas):
        raise ValueError("a chave ou o endereco das paginas nao servem")
    segundos = int(datetime.strptime(ate, _INSTANTE).replace(tzinfo=timezone.utc).timestamp())
    texto = f"{origem}.{segundos}.{_b64url(secrets.token_bytes(8))}".encode("ascii")
    return f"{paginas}/entrar?c={_b64url(texto)}.{_b64url(hmac.digest(chave, DOMINIO_DO_CONVITE + texto, 'sha256'))}"


#: A lista onde se procura a loja do que se decide.
ONDE_ESTA = {"libertar": "retidos", "recusar": "retidos", "retomar": "paradas", "descartar": "mortos",
             "aprovar-nome": "nomes", "recusar-nome": "nomes",
             "nao-limitar": "limitacoes", "limitar": "limitacoes", "anomalia-vista": "anomalias",
             "soltar-numero": "casos", "manter-numero": "casos", "visto": "casos", "suspender-loja": "casos",
             "nao-suspender": "casos", "levantar-suspensao": "casos", "loja-entregou": "casos", "nao-entregou": "casos",
             "abrir": "documentos", "aprovar-caso": "documentos", "recusar-caso": "documentos",
             "pedir-documento": "documentos", "confirmar-dono": "recuperacoes", "parar-recuperacao": "recuperacoes",
             "repetir-loja": "por-nascer", "desfazer-loja": "por-nascer"}

#: O que se diz de cada desfecho da base.
DESFECHOS = {
    # retido_decidir
    "pago": "libertado: o pedido {numero} esta pago. O cliente e a loja sao avisados.",
    "falta_a_segunda_pessoa":
        "libertado: falta a segunda pessoa da loja confirmar o pedido {numero}. Diga ao dono que escreva a loja, "
        "para o pedido de confirmacao sair.",
    "recusado":
        "recusado: o pedido {numero} volta a esperar pagamento. O dono so e avisado quando escrever a loja; o "
        "cliente, se a conversa dele ainda estiver aberta.",
    "recusado_expirada":
        "recusado: o pedido {numero} ja tinha fechado por prazo, e fica fechado. O cliente nao e avisado; o dono "
        "e-o quando escrever a loja.",
    "sem_confirmador":
        "quem confirmou ja nao pode confirmar pagamentos nesta loja, e nada mudou. So se pode recusar.",
    "fora_do_prazo":
        "o pedido {numero} ja fechou por prazo, e este valor pede duas pessoas da loja. Nada mudou, e so se pode "
        "recusar. Se o dinheiro entrou, a loja devolve-o ou combina um pedido novo.",
    "suspenso":
        "as confirmacoes desta loja, ou de quem confirmou, estao paradas, e nada mudou. So se pode recusar. "
        "`paradas` mostra porque.",
    "nao_retido": "este id nao esta retido, ou ja foi decidido. `retidos` mostra os que estao.",
    # confirmacoes_suspender
    "loja_suspensa":
        "paradas: ninguem confirma pagamentos nesta loja ate se retomar. Os pagamentos abertos ficam por confirmar "
        "e nao expiram. Um registo de segunda pessoa a meio foi cancelado.",
    "pessoa_suspensa":
        "parada: esta pessoa deixa de confirmar. O dono continua, e pode registar outra segunda pessoa.",
    "ja_suspensa": "ja estava parada, e nada mudou. `paradas` mostra quem a parou e porque.",
    "aprovacao_anulada":
        "ja estava parada, e continua. A aprovacao de retomar que havia deixou de contar: voltam a ser precisas duas.",
    "loja_desconhecida": "nao ha nenhuma loja com este id. `lojas <parte do nome>` procura-a.",
    "pessoa_desconhecida": "esta pessoa nao confirma pagamentos nesta loja. `loja <id>` mostra quem confirma.",
    # confirmacoes_levantar
    "levantada":
        "retomadas: volta a poder confirmar-se. Diga ao dono que escreva «ola» a loja, para receber os pagamentos "
        "que esperam por ele.",
    "nao_suspensa":
        "nada mudou: nenhuma paragem em vigor tem este id. O `retomar` pede o id da paragem, e nao o da loja. "
        "`paradas` mostra-o, e se a loja continua parada.",
    # dlq_descartar_pagamento
    "descartada": "descartada: o evento nao sera aplicado.",
    "ja_fechada": "esta entrada ja foi fechada, e nao se fecha outra vez.",
    "desconhecida": "nao ha nenhum payment.* aberto com este id. `mortos` mostra os que estao.",
    # revisao_nome_decidir
    "nome_aprovado": "aprovado: dentro de minutos o dono ja pode por o produto a venda. Le-o no WhatsApp, se a loja tiver os avisos ligados; senao, diga-lho.",
    "nome_recusado": "recusado: o produto continua fora da venda. O dono le-o no WhatsApp, se a loja tiver os avisos ligados; senao, diga-lho.",
    "nome_ja_decidido": "este nome ja foi decidido, e nada mudou.",
    "nome_mudou": "o dono mudou o nome ou o produto entretanto, e nada mudou. `nomes` mostra os que esperam.",
    "nome_desconhecido": "nao ha nenhum nome a espera com este id. `nomes` mostra os que esperam.",
    # revisao_limitacao_decidir
    "limitacao_levantada":
        "levantada: dentro de minutos a loja deixa de estar limitada. O dono le-o no WhatsApp, se os avisos "
        "estiverem ligados, e na pagina «Canal» do painel. Os sinais que ja tinha deixam de contar contra ela.",
    "limitacao_mantida":
        "mantida: a loja continua limitada, sem outro recurso desta. O dono le-o no WhatsApp, se os "
        "avisos estiverem ligados, e na pagina «Canal» do painel.",
    "limitacao_dispensada": "a loja fica como esta, sem limitacao. Estas vendas nao abrem outro caso.",
    "limitacao_decidida":
        "limitada: dentro de minutos a loja deixa de poder por produtos novos a venda. O dono le-o no WhatsApp, se "
        "os avisos estiverem ligados, e na pagina «Canal» do painel.",
    "limitacao_ja_decidida": "isto ja foi decidido, ou foi passado a outra pessoa, e nada mudou.",
    "limitacao_da_mesma_pessoa": "foste tu que limitaste esta loja: o recurso decide-o outra pessoa.",
    "limitacao_desconhecida": "nao ha nada a espera com este id. `limitacoes` mostra as que esperam.",
    # anomalia_marcar_vista
    "anomalia_vista": "vista: deixa de contar para o alerta. O pagamento e a loja ficam como estavam.",
    "anomalia_ja_vista": "outra pessoa ja a marcou, e nada mudou.",
    "anomalia_desconhecida": "nao ha nenhuma anomalia por ver com este id. `anomalias` mostra as que ha.",
    # revisao_caso_responder
    "numero_solto":
        "solto: o numero errado ficou desligado, e o dono pode ligar o certo na pagina. Se o registo dele ainda esta a "
        "meio, recebe um SMS, se estiverem ligados; se a loja ja abriu, diga-lho. Um "
        "teste ja feito com o numero errado repete-se com o certo.",
    "numero_fora_do_passo":
        "nada mudou: este registo nao esta num passo em que se ligue um numero (parou, ou ainda nao chegou la). Abra "
        "um ticket com este id. `manter-numero` tira-o da espera ate la.",
    "caso_mudou":
        "nada mudou: este caso ja nao e o que viu, ha uma mudanca mais recente. Veja outra vez `casos` antes de responder.",
    "caso_por_ver": "nada mudou: veja primeiro `casos`, nesta sessao. So se responde ao que se viu.",
    "numero_mantido_preso":
        "o numero continua preso, e o dono nao o consegue ligar. Continua em `casos`, para se soltar quando se "
        "resolver. O dono nao e avisado: diga-lho.",
    "caso_visto": "visto: deixa de contar para o alerta. A loja fica como estava, e o dono pode repetir o teste.",
    "loja_a_suspender":
        "suspensa: dentro de minutos os clientes deixam de poder comprar. O dono sabe-o por SMS, sem a razao, se os "
        "SMS estiverem ligados; senao, diga-lho. Levanta-a outra pessoa, com `levantar-suspensao`.",
    "conta_aceite": "a loja fica como esta. Outra mudanca da conta ou do NIF abre outro caso.",
    "entrega_aceite":
        "fica dito que a loja entregou: o valor deixa de contar no limite dela. O cliente nao recebe nada; se voltar a queixar-se, fala com "
        "a loja.",
    "entrega_por_provar":
        "fica dito que nao ha prova da entrega: o valor conta ate a loja devolver o dinheiro. Diga ao dono que o devolva no painel.",
    "suspensao_a_levantar":
        "levantada: dentro de minutos a loja volta a vender, e o dono sabe-o por SMS, se estiverem ligados. Se mais "
        "alguma coisa a parar (restricao da Meta, outra suspensao), continua parada: confirme "
        "com `lojas`.",
    "caso_ja_respondido": "este caso ja teve resposta, e nada mudou.",
    "caso_de_outra_especie": "este caso nao se responde com esse comando, e nada mudou. `casos` diz qual e.",
    "caso_da_mesma_pessoa": "foste tu que suspendeste esta loja: quem a levanta e outra pessoa.",
    "caso_desconhecido": "nao ha nenhum caso com este id. `casos` mostra os que ha.",
    # revisao_documentos_abrir
    "documento_aberto":
        "ficou escrito que viu este documento. No endereco do registo da KAMBA, abra {endereco}\n"
        "Serve uma vez, e so nos proximos cinco minutos. Nao o guarde nem o mande a ninguem.",
    "documento_desconhecido":
        "nenhum caso nem pedido a espera tem este documento. `documentos` e `recuperacoes` mostram os que ha.",
    # dono_recuperacao_abrir, dono_recuperacao_confirmar e dono_recuperacao_parar
    "recuperacao_aberta":
        "aberto: nada mudou na loja. `recuperacoes` mostra o id e o bilhete. Duas pessoas tem 24 horas para o confirmar.",
    "recuperacao_ja_aberta": "esta loja ja tem um pedido, e nada mudou. `recuperacoes` mostra-o.",
    "recuperacao_sem_loja": "nada mudou: nao ha nenhuma loja aberta com este id. `lojas <parte do nome>` procura-a.",
    "recuperacao_sem_bilhete":
        "nada mudou: esta loja nao tem o bilhete do dono guardado, e por aqui nao ha com que o comparar. Abra um ticket.",
    "recuperacao_falta_outra":
        "ficou escrito que confirmou o dono. A sua metade do codigo e:\n    {metade}\n"
        "Nao volta a aparecer. De-a so ao dono, agora, e a mais ninguem: nem a quem confirmar a seguir. Falta outra pessoa, "
        "com a chave dela.",
    "recuperacao_confirmada":
        "confirmado por duas pessoas, e o painel fechou-se em todos os aparelhos. A sua metade do codigo e:\n    {metade}\n"
        "Nao volta a aparecer. De-a so ao dono, agora. Ele tem 48 horas para escrever as duas metades e o numero novo em\n"
        "    /entrar/recuperar\nno endereco do registo da KAMBA. Depois de confirmar o numero, espera 72 horas.",
    "recuperacao_mesma_pessoa": "ja confirmou este pedido, e a sua chave nao conta duas vezes. Falta outra pessoa.",
    "recuperacao_bilhete_por_ver":
        "nada mudou: ainda nao viu o bilhete desde que este pedido se abriu. `abrir <documento>` da o endereco, e so conta "
        "depois de a pagina o mostrar.",
    "recuperacao_fechada": "este pedido ja nao espera por isto, e nada mudou. `recuperacoes` mostra em que ponto estao.",
    "recuperacao_desconhecida": "nao ha nenhum pedido com este id. `recuperacoes` mostra os que ha.",
    "recuperacao_parada":
        "parado: as metades do codigo deixaram de servir, e a troca que estava a espera cancelou-se. O dono nao e avisado: "
        "diga-lho.",
    # revisao_documentos_decidir
    "registo_aprovado":
        "aprovado: dentro de minutos o dono sabe-o por SMS e na pagina do registo. A loja so segue com os contratos "
        "aceites.",
    "registo_recusado":
        "recusado: dentro de minutos o dono sabe-o por SMS e na pagina do registo, so com o motivo publico.",
    "registo_documento_pedido": "pedido: dentro de minutos o dono recebe o pedido por SMS, e manda-o na pagina do registo.",
    "registo_ja_decidido": "este caso ja foi decidido, e nada mudou.",
    "registo_desconhecido": "nao ha nenhum caso a espera com este id. `documentos` mostra os que esperam.",
    "registo_pede_outra_pessoa":
        "o dono recorreu de uma decisao em que participou, e nada mudou. O recurso tem de ser visto por outra pessoa.",
    "registo_sem_documento_a_pedir":
        "neste caso nao se pede um documento, e nada mudou: ou e um recurso, ou nao e dos documentos.",
    "registo_incompleto":
        "falta pelo menos um dos quatro documentos, e nada mudou. Peca-o com `pedir-documento`.",
    # revisao_saga_decidir
    "loja_a_repetir":
        "a repetir: dentro de minutos o passo que parou volta a tentar-se tres vezes. Se parar outra vez, volta a "
        "aparecer em `por-nascer`.",
    "loja_a_desfazer":
        "cancelado: dentro de minutos apaga-se a chave, a conta de atendimento e os segredos que se criaram. O dono "
        "nao e avisado: diga-lho. Para abrir a loja, tem de se registar outra vez.",
    "loja_por_nascer_ja_decidida": "isto ja foi decidido, ou a loja ja seguiu, e nada mudou.",
    "loja_por_nascer_desconhecida": "nao ha nenhuma loja parada com este id. `por-nascer` mostra as que estao.",
    # contrato_publicar
    "contrato_publicado":
        "publicado, e ja vale. As lojas que ja vendem continuam a vender; uma loja nova so abre com ele aceite. Nenhum dono "
        "e avisado por mensagem: le-o no painel, se a pagina dos contratos estiver ligada.",
    "contrato_marcado":
        "publicado, e passa a valer na data que escreveu. Ate la vale o anterior, se o houver. Nao se desfaz.",
    "contrato_por_ver": "nada mudou: leia primeiro o texto com `ver-contrato`, nesta sessao. So se publica o que se viu.",
    "contrato_mudou": "nada mudou: instalou-se outro texto depois de o ver, ou a versao que escreveu nao e a que viu. Veja outra vez `ver-contrato`.",
    "contrato_desconhecido": "nada mudou: a versao instalada nao traz nenhum contrato deste tipo. `contratos` mostra os que ha.",
    "contrato_por_propor":
        "nada mudou: a versao instalada ainda nao deixou aqui este texto. O registo do onboarding-lote diz `contratos_por_propor`.",
    "contrato_longe_demais": "nada mudou: so se marca ate 90 dias. Confirme o ano.",
    "contrato_ja_publicado": "este texto ja esta publicado, e nada mudou.",
    "contrato_outro_texto":
        "nada mudou: esta versao ja esta publicada com outro texto. Um texto novo leva um numero de versao novo.",
    "contrato_recua": "nada mudou: ja esta publicada uma versao mais nova deste contrato.",
    "contrato_de_ensaio":
        "nada mudou: e um texto de ensaio (versao 0.x, ou diz que falta o parecer), e em producao nao se publica.",
    "contrato_no_passado": "nada mudou: essa data ja passou. Escreva `ja`, ou um dia a partir de amanha.",
    "contrato_antes_do_anterior":
        "nada mudou: a versao anterior ainda nao comecou a valer nessa data. Escreva um dia depois do dela.",
    # autorizacao_propor, autorizacao_confirmar e autorizacao_retirar
    "autorizacao_proposta":
        "ficou proposta, e nada mudou. Falta outra pessoa, com a chave dela e o mesmo documento: `confirmar-autorizacao`.",
    "autorizacao_em_vigor": "em vigor para todas as lojas, dentro de um minuto. `retirar-autorizacao` tira-a.",
    "autorizacao_retirada":
        "retirada: dentro de um minuto nada mais sai para esse fornecedor com essa finalidade, em pais nenhum. So escapa uma loja "
        "com decisao propria, que manda nela.",
    "autorizacao_fechada_por_outro_pais":
        "ficou registada, mas o fornecedor continua FECHADO: ha outro pais dele sem autorizacao. `autorizacoes` diz qual, e o "
        "guia diz o que fazer.",
    "autorizacao_desistida": "a proposta deixou de esperar. Nunca chegou a valer.",
    "autorizacao_por_ver": "nada mudou: veja primeiro `autorizacoes`, nesta sessao. So se confirma o que se viu.",
    "autorizacao_ja_proposta": "nada mudou: ja ha uma proposta igual a espera. `autorizacoes` mostra-a.",
    "autorizacao_ja_vale": "nada mudou: ja ha uma autorizacao em vigor para isto. Para a trocar, retire-a primeiro.",
    "autorizacao_mesma_pessoa": "foi esta chave que a propos, e nao conta duas vezes. Falta outra pessoa.",
    "autorizacao_nao_bate":
        "nada mudou: a referencia ou o ficheiro nao sao os de quem a propos. Confirmem os dois que tem o mesmo documento.",
    "autorizacao_ja_decidida": "nada mudou: ja nao espera por isto. `autorizacoes` mostra o que ha.",
    "autorizacao_desconhecida": "nao ha nenhuma autorizacao com este id. `autorizacoes` mostra as que ha.",
    "autorizacao_sem_garantias": "nada mudou: sem o fornecedor confirmar as duas garantias, nao se autoriza.",
    "autorizacao_sem_data": "nada mudou: a data do documento falta, ou ainda nao chegou.",
    # mensalidade_aprovar
    "mensalidade_paga":
        "aprovado por duas pessoas: dentro de um minuto o mes fica pago. Se o assistente estava parado, volta sozinho.",
    "mensalidade_falta_outra":
        "ficou escrito que viu o dinheiro. Falta outra pessoa, com a chave dela, ver o mesmo no extracto. O assistente desta loja "
        "nao para enquanto se espera.",
    "mensalidade_mesma_pessoa": "ja aprovou este mes, e a sua chave nao conta duas vezes. Falta outra pessoa.",
    "mensalidade_ja_paga": "este mes ja esta pago, e nada mudou.",
    "mensalidade_valor_nao_bate":
        "nada mudou: o valor que viu no extracto nao e o deste mes. Se a loja transferiu outro valor, fale com ela; nao se aprova uma "
        "parte.",
    "mensalidade_desconhecida": "nao ha nenhum mes por pagar com este id. `mensalidades` mostra-os.",
    # mensalidade_nao_encontrada
    "mensalidade_nao_encontrada":
        "ficou escrito, e o dono le-o na pagina da mensalidade. O prazo volta a contar, e ele recebe o ultimo aviso outra vez antes de "
        "o assistente parar.",
    "mensalidade_sem_declaracao": "nada mudou: o dono nao declarou nenhuma transferencia deste mes, ou ja lhe respondemos.",
    "mensalidade_ja_vista": "nada mudou: ja houve quem visse este dinheiro no extracto. Falem um com o outro antes de responder ao dono.",
    # mensalidade_acrescentar e mensalidade_acabar
    "mensalidade_acordo":
        "fica assim a partir do mes seguinte. O mes aberto nao muda. O dono recebe um SMS com o valor novo; se nao lhe chegar, "
        "`mensalidades` di-lo.",
    "mensalidade_modulo":
        "ligado ja, e pago a partir do mes seguinte. O dono recebe um SMS com o valor novo; se nao lhe chegar, `mensalidades` di-lo.",
    "mensalidade_modulo_fechado": "nada mudou: a venda ja vem na base, e os Servicos ainda nao se vendem.",
    "mensalidade_modulo_sem_preco": "nada mudou: este modulo nao tem preco decidido. Quem o decide e o fundador.",
    "mensalidade_modulo_ja_ligado": "nada mudou: esta loja ja paga este modulo.",
    "mensalidade_so_para_cima": "nada mudou: nenhuma loja paga menos do que a base. O acordo e o que ela paga por cima.",
    "mensalidade_total_nao_bate":
        "nada mudou: com isto, a loja nao passa a pagar o total que escreveu. `mensalidades` mostra a base, os modulos e o acordo.",
    "mensalidade_acaba_cedo": "nada mudou: a data tem de ser depois do primeiro mes em que se paga.",
    "mensalidade_sem_loja": "nada mudou: esta loja nao tem assinatura. `mensalidades` mostra as que tem.",
    "mensalidade_acabada": "acaba no fim do mes aberto. O dono recebe um SMS com o valor novo.",
    "mensalidade_item_desconhecido": "nao ha nenhum acordo nem modulo com este id, ou ja acaba no fim do mes. `mensalidades` mostra-os.",
    # visita_registar, visita_confirmar e visita_anular (KAM-677)
    "visita_registada": "ficou registada, e ainda nao conta. Falta outra pessoa, com a chave dela: `visitas` e `confirmar-visita`.",
    "visita_confirmada":
        "confirmada. Com ela, a loja sobe ao nivel 2 na volta diaria em que tiver as vendas que ele pede. Vale ate duas pessoas a anularem.",
    "visita_desistida": "deixou de esperar. Nunca chegou a contar.",
    "visita_falta_outra": "a visita continua a contar. Falta outra pessoa fazer `anular-visita`, com a chave dela.",
    "visita_anulada":
        "anulada. Se a loja estiver no nivel 2, volta ao 1 em minutos, e as vendas para la voltar contam-se de novo.",
    "visita_ja_ha": "nada mudou: esta loja ja tem uma visita a espera, ou uma que vale. `visitas` mostra-a.",
    "visita_sem_loja": "nada mudou: nao ha nenhuma loja aberta com este id. `lojas` procura-a pelo nome.",
    "visita_sem_data": "nada mudou: o dia da visita falta, ou ainda nao chegou.",
    "visita_mesma_pessoa": "nada mudou: esta chave ja deu o primeiro passo, e nao conta duas vezes. Falta outra pessoa.",
    "visita_ja_decidida": "nada mudou: ja nao espera por isto. `visitas` mostra o que ha.",
    "visita_desconhecida": "nao ha nenhuma visita com este id. `visitas` mostra as que ha.",
    "visita_por_ver": "nada mudou: veja primeiro `visitas`, nesta sessao. So se decide o que se viu, como esta agora.",
    # loja_mudar_plano (KAM-439)
    "plano_mudado":
        "mudado: os limites valem na encomenda seguinte. O nivel de confianca da loja nao muda, e vale o menor dos dois.",
    "plano_mudado_falta_pessoa":
        "mudado: os limites valem na encomenda seguinte, e com o nivel de confianca vale o menor dos dois. FALTA UMA SEGUNDA PESSOA "
        "nesta loja: sem ela, acima de 20 000 Kz nao fecha vendas por transferencia nem em dinheiro. Ligue ao dono, para o numero dele "
        "na lista de contactos da KAMBA: registam-na no painel, em Segunda pessoa.",
    "plano_ja_e_esse": "nada mudou: a loja ja esta nesse plano.",
    "plano_desconhecido": "nada mudou: os planos sao `free` e `vendedor`.",
    "plano_sem_loja": "nada mudou: nao ha nenhuma loja aberta com este id. `lojas` procura-a pelo nome.",
    "plano_de_outro_modulo": "nada mudou: esta loja esta num plano sem atendimento, e daqui nao se sai dele. Abra um ticket.",
    "plano_sem_venda": "nada mudou: esta loja nao tem a venda ligada.",
    "plano_com_mensalidade": "nada mudou: esta loja paga mensalidade, e ficava a pagar sem ter o que paga.",
    # mensalidade_avisado
    "mensalidade_avisado": "ficou escrito que o dono sabe. Os dias ate ao passo seguinte contam-se de agora.",
    "mensalidade_aviso_desconhecido": "nao ha nenhum aviso por entregar com este id, nem loja com assinatura. `mensalidades` mostra-os.",
    # mensalidade_conta_propor e mensalidade_conta_confirmar
    "conta_proposta":
        "ficou proposta, e nada mudou. Outra pessoa, com a chave dela, confirma-a com `confirmar-conta`, e escreve o IBAN inteiro.",
    "conta_confirmada":
        "em uso: os meses que se abrirem a partir de agora mostram esta conta. Os que ja estavam abertos ficam com a anterior.",
    "conta_mesma_pessoa": "foi esta chave que a propos, e nao conta duas vezes. Falta outra pessoa.",
    "conta_nao_bate": "nada mudou: este IBAN nao e o que se propos. Confirmem os dois no documento do banco, e nao um pelo outro.",
    "conta_desconhecida": "nao ha nenhuma conta a espera com este id. `mensalidades` mostra-a.",
    # as tres que pedem duas pessoas, e um caso de risco alto
    "falta_outra_pessoa":
        "a sua aprovacao ficou registada, e nada mudou ainda: falta outra pessoa, com a chave dela. A sua nao "
        "conta duas vezes.",
}
#: Os desfechos em que se fez o que se pediu.
FEITOS = (
    "pago", "falta_a_segunda_pessoa", "recusado", "recusado_expirada", "loja_suspensa", "pessoa_suspensa",
    "ja_suspensa", "aprovacao_anulada", "levantada", "descartada", "nome_aprovado", "nome_recusado",
    "limitacao_levantada", "limitacao_mantida", "limitacao_dispensada", "limitacao_decidida",
    "anomalia_vista", "numero_solto", "numero_mantido_preso", "caso_visto", "loja_a_suspender", "conta_aceite",
    "suspensao_a_levantar", "entrega_aceite", "entrega_por_provar",
    "documento_aberto", "registo_aprovado", "registo_recusado", "registo_documento_pedido",
    "loja_a_repetir", "loja_a_desfazer", "contrato_publicado", "contrato_marcado",
    "recuperacao_aberta", "recuperacao_falta_outra", "recuperacao_confirmada", "recuperacao_parada",
    "autorizacao_proposta", "autorizacao_em_vigor", "autorizacao_fechada_por_outro_pais", "autorizacao_retirada", "autorizacao_desistida",
    "mensalidade_paga", "mensalidade_falta_outra", "mensalidade_acordo", "mensalidade_modulo", "mensalidade_acabada",
    "plano_mudado", "plano_mudado_falta_pessoa",
    "visita_registada", "visita_confirmada", "visita_desistida", "visita_falta_outra", "visita_anulada",
    "mensalidade_avisado", "mensalidade_nao_encontrada", "conta_proposta", "conta_confirmada",
)

#: Cada anomalia, em palavras de quem a le. O que fazer com ela esta em `docs/runbooks/anomalia-de-pagamento.md`.
O_QUE_E_A_ANOMALIA = {
    "cadeia_partida": "o registo deste pagamento foi alterado",
    "elo_desaparecido": "falta uma linha que ontem estava no registo deste pagamento",
    "projeccao_divergente": "o estado da cobranca nao e o que o registo dela da",
    "pagamento_divergente_repetido": "tres ou mais pagamentos com o valor errado, na mesma conta e numa hora",
    "hmac_invalido_em_massa": "dez ou mais avisos de pagamento falsos na conta desta loja, numa hora",
    "pagamento_orfao": "dinheiro recebido que nao fecha nenhuma cobranca",
    "pagamento_duplicado": "segundo pagamento de uma cobranca ja paga",
    "auto_compra": "quem comprou e quem confirma pagamentos nesta loja",
    "desvio_de_confirmacoes_manuais": "uma pessoa confirmou muito mais pagamentos do que as outras, esta semana",
    "cod_sem_pagamento_repetido": "o mesmo cliente deixou tres ou mais entregas por pagar, em 30 dias",
}

#: Cada caso de `casos` (a `v_casos_por_ver` da `0181`): o que aconteceu, o que acontece se se esperar, o que fazer antes de
#: decidir, e cada comando com a consequencia dele (KAM-650).
NA_LISTA = "para o numero dele na lista de contactos da KAMBA"
LIGAR_AO_DONO = (f"ligue ao dono, {NA_LISTA}, e nunca pelo WhatsApp da loja. A consola nao "
                 "mostra o numero")
_DA_CONTA = (
    "nada se suspende sozinho: a loja continua a vender, e quem paga por transferencia manda o dinheiro para a conta nova",
    (LIGAR_AO_DONO,
     "pergunte se mudou a conta ou o NIF da loja, quando, e para que banco. Nao lhe diga o que esta aqui: quem o tem de dizer e ele",
     "peca-lhe os quatro ultimos algarismos do IBAN onde a loja recebe, e do NIF, e compare com os de agora",
     "se ninguem provou que foi o dono: ligue JA. Se passou 1 hora da mudanca e ele nao o confirmou, suspenda. Sem o numero dele na lista, e como se nao atendesse. Se o dono a confirmou com o codigo, tem 1 dia util"),
    (("nao-suspender", "ele disse a conta certa: a loja fica como esta, e a mudanca fica aceite"),
     ("suspender-loja", "ele nao mudou nada, engana-se na conta, ou nao o confirmou a tempo: os clientes deixam de poder comprar dentro de minutos. "
                        "So outra pessoa a levanta")),
)
_SEM_COMANDO = "nenhum comando: "
CASOS = {
    "numero_divergente": ("o dono ligou um numero diferente do que tinha confirmado, e ficou preso",
                          "o dono nao consegue avancar, e a loja nao abre",
                          (LIGAR_AO_DONO, "pergunte-lhe que numero quer na loja, e de quem e o que ligou"),
                          (("soltar-numero", "foi engano: o numero errado desliga-se, e ele volta a poder ligar o certo"),
                           ("manter-numero", "e esse que ele quer, ou nao se sabe de quem e: continua preso, e solta-se depois"))),
    "numero_preso": ("RESPONDIDO: o numero trocado continua preso", "a loja nao abre com este numero", (),
                     (("soltar-numero", "quando se resolver: ele volta a poder ligar o certo"),)),
    "teste_falhado": ("o teste da loja falhou tres vezes",
                      "a loja nao abre. O dono pode repetir o teste sem si", (f"ligue ao dono, {NA_LISTA}, e veja a causa com ele",),
                      (("visto", "fecha este caso, e nao muda a loja"),)),
    "conta_por_confirmar": ("a conta que recebe o dinheiro, ou o NIF dela, mudou, e NAO se provou que foi o dono", *_DA_CONTA),
    "conta_confirmada": ("a conta que recebe o dinheiro mudou, e o dono confirmou-o com um codigo", *_DA_CONTA),
    "loja_suspensa": ("RESPONDIDO: a loja esta suspensa por uma pessoa", "os clientes nao podem comprar", (),
                      (("levantar-suspensao", "a loja volta a vender dentro de minutos. Da-o outra pessoa, e nao quem suspendeu"),)),
    "nao_recebeu": ("um cliente diz que nao recebeu o que encomendou",
                    "com o limite do que esta por entregar ligado, o valor conta nele. Com duas pessoas a dize-lo, a loja so vende a quem paga ao receber",
                    (LIGAR_AO_DONO,
                     "pergunte-lhe quem entregou, quando, a quem, e que prova tem: uma assinatura, uma fotografia, a mensagem do estafeta",
                     "peca-lhe que fale com o cliente. Se o cliente responder a loja que recebeu, este caso sai daqui sozinho"),
                    (("loja-entregou", "ha prova da entrega: o valor deixa de contar, e a loja volta a receber antes se so isto a parava. "
                                       "Nao diz nada ao cliente"),
                     ("nao-entregou", "nao ha prova: o valor continua a contar ate a loja devolver o dinheiro, e nao se desfaz. "
                                      "Diga ao dono que o devolva no painel, nessa encomenda"))),
    "por_aplicar": ("RESPONDIDO ha mais de uma hora, e a resposta ainda nao chegou a loja", "", (),
                    _SEM_COMANDO + "quem trata do servidor ve o registo do onboarding-lote"),
    "continua_parada": ("RESPONDIDO: a suspensao foi levantada, e a loja continua parada, porque ja estava restrita antes", "", (),
                        _SEM_COMANDO + "abra um ticket com este id"),
    "adormecido": ("um caso de um nome que ja mudou, ou de uma loja que ja esta limitada: nao ha nada a responder", "", (),
                   _SEM_COMANDO + "volta a lista dele se for preciso"),
    "outro": ("um caso que esta consola ainda nao sabe tratar", "", (), _SEM_COMANDO + "abra um ticket com este id"),
}
#: As mudancas da conta de uma loja leem-se juntas, e respondem-se juntas.
DA_CONTA = ("conta_por_confirmar", "conta_confirmada")
#: Quantas mudancas se dizem uma a uma.
MUDANCAS_A_VISTA = 8
#: Porque falhou o teste da loja.
CAUSAS_DO_TESTE = {
    "sem_inbound": "a mensagem de teste nao chegou", "sem_resposta": "o assistente nao respondeu",
    "sem_entrega": "a resposta nao chegou ao telefone", "sem_consentimento": "o aviso de consentimento nao foi aceite",
}

#: Os quatro contratos, em palavras de quem os publica (KAM-546).
TIPOS_DE_CONTRATO = {
    "dpa": "o acordo de tratamento de dados", "privacidade": "o aviso de privacidade",
    "subprocessadores": "a lista de subprocessadores", "tos": "os termos de servico",
}

#: O que um pedido da mensalidade leva, por esta ordem.
CAMPOS_DA_MENSALIDADE = ("loja", "alvo", "valor", "modulo", "ate", "total", "motivo", "banco", "titular", "iban", "plano")

#: O dia de um parecer nao e um telefone.
_DIA = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_NOVE_ALGARISMOS = re.compile(r"([0-9][ .-]*){9}")


def _uuid(texto: str) -> str:
    try:
        return str(uuid.UUID(texto))
    except ValueError as erro:
        raise PedidoInvalido("isto nao e um id") from erro


def _numero(texto: str) -> str:
    if not re.fullmatch(r"[0-9]{1,18}", texto):
        raise PedidoInvalido("isto nao e um id")
    return texto


def _pedido_de_contrato(partes: list[str], perguntar_a_pessoa: Callable[[str], str]) -> PedidoDeAccao:
    """`(desde, tipo, fundamento, versao)`: vazio e ja. O que se vai publicar diz-se antes de se escrever."""
    if len(partes) != 3:
        raise PedidoInvalido("escreve-se assim: publicar-contrato <tipo> <versao> <data>")
    tipo, versao, data = partes
    if tipo not in TIPOS_DE_CONTRATO:
        raise PedidoInvalido(f"o contrato e um destes: {', '.join(TIPOS_DE_CONTRATO)}")
    desde = ""
    if data != "ja":
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", data):
            raise PedidoInvalido("a data e `ja`, ou um dia como 2027-01-31")
        try:
            desde = datetime.strptime(data, "%Y-%m-%d").replace(tzinfo=LUANDA).isoformat()
        except ValueError as erro:
            raise PedidoInvalido("esse dia nao existe") from erro
    quando = f"a partir das 00:00 de {data}, hora de Luanda" if desde else "ja"
    fundamento = perguntar_a_pessoa(
        f"{TIPOS_DE_CONTRATO[tipo]}, versao {_limpo(versao)}: vale {quando}, e nao se desfaz.\n"
        "referencia do parecer (em staging, a razao; vazio desiste): ").strip()
    if not 5 <= len(fundamento) <= 120 or _NOVE_ALGARISMOS.search(_DIA.sub("", fundamento)):
        raise PedidoInvalido("a referencia leva 5 a 120 letras, e nem telefone nem IBAN")
    return PedidoDeAccao("publicar-contrato", dados=(desde, tipo, fundamento, versao))


def _documento_da_apd(perguntar_a_pessoa: Callable[[str], str]) -> tuple[str, str]:
    """`(referencia, SHA-256)`, lidos do documento por quem escreve."""
    apd_ref = perguntar_a_pessoa("referencia que esta no documento da APD (vazio desiste): ").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/:-]{4,127}", apd_ref):
        raise PedidoInvalido("a referencia leva 5 a 128 letras, sem espacos nem acentos, como esta no documento")
    sha256 = perguntar_a_pessoa("o que `sha256sum` diz do ficheiro desse documento, no seu computador: ").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise PedidoInvalido("sao 64 letras e algarismos. Sem o documento nao se autoriza")
    return apd_ref, sha256


def _pedido_de_autorizacao(partes: list[str], perguntar_a_pessoa: Callable[[str], str]) -> PedidoDeAccao:
    """`(fornecedor, pais, finalidade, referencia, data, SHA-256, contrato, so neste pais)`."""
    if len(partes) != 3:
        raise PedidoInvalido("escreve-se assim: propor-autorizacao <fornecedor> <pais> <finalidade>")
    fornecedor, pais, finalidade = partes[0].lower(), partes[1].upper(), partes[2].lower()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{1,62}", fornecedor) or not re.fullmatch(r"[A-Z]{2}", pais):
        raise PedidoInvalido("o fornecedor e uma palavra, como `anthropic`, e o pais duas letras, como `US`")
    if finalidade not in FINALIDADES:
        raise PedidoInvalido(f"a finalidade e uma destas: {', '.join(FINALIDADES)}")
    apd_ref, sha256 = _documento_da_apd(
        lambda p: perguntar_a_pessoa(f"{fornecedor} em {pais}, para {FINALIDADES[finalidade]}, em TODAS as lojas. O nome e o "
                                     f"pais sao, a letra, os de gov/subprocessadores.yaml: com outros nada abre.\n{p}"
                                     if p.startswith("referencia") else p))
    data = perguntar_a_pessoa("data do documento da APD (AAAA-MM-DD): ").strip()
    try:
        if not _DIA.fullmatch(data) or datetime.strptime(data, "%Y-%m-%d").date() > datetime.now(LUANDA).date():
            raise ValueError
    except ValueError as erro:
        raise PedidoInvalido("a data e um dia que ja passou, como 2027-01-31") from erro
    contrato = perguntar_a_pessoa("referencia do contrato com o fornecedor: ").strip()
    if not 5 <= len(contrato) <= 120 or _NOVE_ALGARISMOS.search(_DIA.sub("", contrato)):
        raise PedidoInvalido("a referencia do contrato leva 5 a 120 letras, e nem telefone nem IBAN")
    for garantia in ("nao guarda o que lhe mandamos", "nao treina modelos com isso"):
        if perguntar_a_pessoa(f"o fornecedor confirmou por escrito que {garantia} (sim/nao): ").strip().lower() != "sim":
            raise PedidoInvalido(DESFECHOS["autorizacao_sem_garantias"][len("nada mudou: "):-1])
    so_aqui = perguntar_a_pessoa(f"o fornecedor trata estes dados so em {pais}, e em mais nenhum pais (sim/nao): ").strip().lower()
    if so_aqui not in ("sim", "nao"):
        raise PedidoInvalido("responde-se `sim` ou `nao`")
    return PedidoDeAccao("propor-autorizacao", dados=(fornecedor, pais, finalidade, apd_ref, data, sha256, contrato, so_aqui))


def _kwanzas(texto: str) -> str:
    """Kwanzas escritos por uma pessoa, em centimos: `45000`, `45 000` ou `45.000,50`."""
    m = re.fullmatch(r"([0-9]{1,3}(?:[ .][0-9]{3})+|[0-9]{1,9})(?:,([0-9]{2}))?", texto.strip())
    if not m:
        raise PedidoInvalido("o valor escreve-se em kwanzas, como 45000")
    return str(int(re.sub(r"[ .]", "", m[1])) * 100 + int(m[2] or 0))


def _em_kwanzas(minor: int) -> str:
    return f"{minor // 100:,}".replace(",", " ") + (f",{minor % 100:02d}" if minor % 100 else "") + " Kz"


def _iban(texto: str) -> str:
    """Um IBAN de Angola com os algarismos de controlo certos. O erro nao o repete."""
    limpo = re.sub(r"[ .]", "", texto).upper()
    if not re.fullmatch(r"AO[0-9]{23}", limpo) or int(limpo[4:] + "1024" + limpo[2:4]) % 97 != 1:
        raise PedidoInvalido("isto nao e um IBAN de Angola. Leia-o outra vez no documento do banco")
    return limpo


def _pedido_da_visita(accao_: str, partes: list[str], perguntar_a_pessoa: Callable[[str], str]) -> PedidoDeAccao:
    """Os `dados` vao por esta ordem: `(alvo, dia, morada, nota)`. Quem confirma ou anula so leva o alvo e a nota."""
    registar = accao_ == "registar-visita"
    if len(partes) != (2 if registar else 1):
        raise PedidoInvalido(f"escreve-se assim: {ACCOES_DA_CONSOLA[accao_].split('  ')[0]}")
    alvo, dia, morada = _uuid(partes[0]), "", ""

    def ler(pergunta: str, nome: str, maximo: int) -> str:
        texto = perguntar_a_pessoa(pergunta).strip()
        if not 5 <= len(texto) <= maximo or _NOVE_ALGARISMOS.search(texto):
            raise PedidoInvalido(f"{nome} leva 5 a {maximo} letras, e nem telefone nem IBAN. Uma data escreve-se 30/12/2026")
        return texto

    if registar:
        dia = partes[1]
        try:
            if not _DIA.fullmatch(dia) or datetime.strptime(dia, "%Y-%m-%d").date() > datetime.now(LUANDA).date():
                raise ValueError
        except ValueError as erro:
            raise PedidoInvalido("a data e o dia em que foi a loja, como 2027-01-31") from erro
        morada = ler("morada onde encontrou a loja (bairro, rua, referencia): ", "a morada", 200)
    nota = ler({"registar-visita": "o que viu la (sem nomes nem telefones de pessoas): ",
                "confirmar-visita": "o que confirmou, e como: "}.get(accao_, "motivo: "),
               "o motivo" if accao_ == "anular-visita" else "o que escreveu", 300)
    return PedidoDeAccao(accao_, dados=(alvo, dia, morada, nota))


def _pedido_da_mensalidade(accao_: str, partes: list[str], perguntar_a_pessoa: Callable[[str], str]) -> PedidoDeAccao:
    """Os `dados` vao por esta ordem: `(loja, alvo, valor, modulo, ate, total, motivo, banco, titular, iban, plano)`."""
    d = dict.fromkeys(CAMPOS_DA_MENSALIDADE, "")
    menos, mais = {"propor-conta": (0, 0), "acordo": (2, 3), "modulo": (2, 3), "plano": (2, 2)}.get(accao_, (1, 1))
    if not menos <= len(partes) <= mais:
        raise PedidoInvalido(f"escreve-se assim: {ACCOES_DA_CONSOLA[accao_].split('  ')[0]}")
    if accao_ in ("acordo", "modulo"):
        d["loja"] = _uuid(partes[0])
        if accao_ == "acordo":
            d["valor"] = _kwanzas(partes[1])
        elif re.fullmatch(r"[a-z][a-z0-9_]{1,31}", partes[1]):
            d["modulo"] = partes[1]
        else:
            raise PedidoInvalido("o modulo e uma palavra")
        if len(partes) == 3:
            try:
                if not _DIA.fullmatch(partes[2]):
                    raise ValueError
                datetime.strptime(partes[2], "%Y-%m-%d")
            except ValueError as erro:
                raise PedidoInvalido("a data e o primeiro dia em que ja nao se paga, como 2027-01-31") from erro
            d["ate"] = partes[2]
        d["total"] = _kwanzas(perguntar_a_pessoa("com isto, quanto passa a loja a pagar por mes, ao todo, em kwanzas: "))
    elif accao_ == "plano":
        d["loja"], d["plano"] = _uuid(partes[0]), partes[1].lower()
        if d["plano"] not in ("free", "vendedor"):
            raise PedidoInvalido("os planos sao `free` e `vendedor`")
    elif partes:
        d["alvo"] = _uuid(partes[0])
    if accao_ == "propor-conta":
        for campo, pergunta in (("banco", "banco: "), ("titular", "titular, como esta no documento do banco: ")):
            d[campo] = perguntar_a_pessoa(pergunta).strip()
            maximo = 60 if campo == "banco" else 120
            if not 2 <= len(d[campo]) <= maximo or _NOVE_ALGARISMOS.search(d[campo]):
                raise PedidoInvalido(f"o {campo} leva 2 a {maximo} letras")
    if accao_ in ("propor-conta", "confirmar-conta"):
        d["iban"] = _iban(perguntar_a_pessoa("IBAN, lido do documento do banco: "))
    else:
        if accao_ == "aprovar-mes":
            d["valor"] = _kwanzas(perguntar_a_pessoa("quanto entrou na conta da KAMBA, no extracto, em kwanzas: "))
        d["motivo"] = perguntar_a_pessoa({"aprovar-mes": "o que viu no extracto (dia e descricao): ",
                                          "nao-encontrada": "ate que dia leu o extracto, e o que procurou: ",
                                          "avisado": "como falou com o dono, e quando: "}.get(accao_, "motivo: ")).strip()
        if not 5 <= len(d["motivo"]) <= 300 or _NOVE_ALGARISMOS.search(d["motivo"]):
            raise PedidoInvalido("o motivo leva 5 a 300 letras, e nem telefone nem IBAN. Uma data escreve-se 30/12/2026")
    return PedidoDeAccao(accao_, dados=tuple(d.values()))


def _o_que_pedem_os_custos(partes: list[str]) -> tuple[str, str, str]:
    """`(primeiro dia do mes, custo fixo ou vazio, cambio)`. O mes por omissao e o de hoje, em Luanda."""
    este = datetime.now(LUANDA).strftime("%Y-%m")
    mes, fixo, cambio = [*partes, *[este, "", str(CAMBIO)][len(partes):]] if len(partes) <= 3 else ("", "", "")
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", mes) or any(
            not re.fullmatch(r"[1-9][0-9]{0,6}([.,][0-9]{1,3})?", n) for n in (fixo or "1", cambio)):
        raise PedidoInvalido("escreve-se assim: custos 2027-01 600 981, e o cambio sao kwanzas por dolar")
    ha = int(este[:4]) * 12 + int(este[5:]) - int(mes[:4]) * 12 - int(mes[5:])
    if not 0 <= ha <= 12:
        raise PedidoInvalido("so ha custos deste mes e dos doze antes dele")
    return f"{mes}-01", fixo.replace(",", "."), cambio.replace(",", ".")


def pedido_de_pagamentos(
    linha: str, perguntar_a_pessoa: Callable[[str], str], agora: Callable[[], datetime] = agora_utc,
) -> PedidoDeAccao:
    """O pedido de uma linha da consola. Os `dados` vao por esta ordem: `(alvo)` a ler,
    `(loja ou vazio, alvo, motivo, prova)` a decidir."""
    accao_, _, resto = linha.strip().partition(" ")
    partes = resto.split()
    if accao_ not in ACCOES_DA_CONSOLA:
        raise PedidoInvalido("nao conheco este comando. `ajuda` mostra os que ha")
    if accao_ in ("retidos", "paradas", "mortos", "nomes", "limitacoes", "anomalias", "documentos", "por-nascer", "casos",
                  "contratos", "recuperacoes", "autorizacoes", "mensalidades", "visitas"):
        if partes:
            raise PedidoInvalido(f"o comando {accao_} nao leva nada a seguir")
        return PedidoDeAccao(accao_)
    if accao_ == "custos":
        return PedidoDeAccao(accao_, dados=_o_que_pedem_os_custos(partes))
    if accao_ == "convidar":
        return _pedido_de_convite(partes, agora)
    if accao_ == "lojas":
        if not partes:
            raise PedidoInvalido("falta parte do nome da loja")
        return PedidoDeAccao(accao_, dados=(" ".join(partes)[:TECTO_DO_TEXTO],))
    if accao_ == "ver-contrato":
        if len(partes) != 1 or partes[0] not in TIPOS_DE_CONTRATO:
            raise PedidoInvalido(f"escreve-se assim: ver-contrato <tipo>, e o tipo e um destes: {', '.join(TIPOS_DE_CONTRATO)}")
        return PedidoDeAccao(accao_, dados=(partes[0],))
    if accao_ == "publicar-contrato":
        return _pedido_de_contrato(partes, perguntar_a_pessoa)
    if accao_ == "propor-autorizacao":
        return _pedido_de_autorizacao(partes, perguntar_a_pessoa)
    if accao_ in SQL_DA_VISITA:
        return _pedido_da_visita(accao_, partes, perguntar_a_pessoa)
    if accao_ in SQL_DA_MENSALIDADE:
        return _pedido_da_mensalidade(accao_, partes, perguntar_a_pessoa)
    menos, mais = {"parar": (1, 2), "pedir-documento": (2, 2)}.get(accao_, (1, 1))
    if not menos <= len(partes) <= mais:
        raise PedidoInvalido(f"escreve-se assim: {ACCOES_DA_CONSOLA[accao_].split('  ')[0]}")
    if accao_ == "loja":
        return PedidoDeAccao(accao_, dados=(_uuid(partes[0]),))
    if accao_ == "abrir-recuperacao":
        loja, alvo = _uuid(partes[0]), ""
    elif accao_ == "parar":
        loja, alvo = _uuid(partes[0]), _uuid(partes[1]) if len(partes) == 2 else ""
    else:
        loja, alvo = "", (_numero if accao_ == "descartar" else _uuid)(partes[0])
    prova = ""
    if accao_ == "abrir":
        return PedidoDeAccao(accao_, dados=(loja, alvo, "", ""))
    if accao_ == "confirmar-autorizacao":
        return PedidoDeAccao(accao_, dados=(alvo, *_documento_da_apd(perguntar_a_pessoa)))
    if accao_ == "pedir-documento":
        prova = partes[1]
        if prova not in TIPOS_DE_DOCUMENTO:
            raise PedidoInvalido(f"o documento e um destes: {', '.join(TIPOS_DE_DOCUMENTO)}")
    if accao_ == "retomar":
        prova = perguntar_a_pessoa(f"por onde viu que o numero voltou a ser da loja ({', '.join(PROVAS)}): ").strip()
        if prova not in PROVAS:
            raise PedidoInvalido("a prova e uma das tres; o proprio WhatsApp nao serve")
    if accao_ == "confirmar-dono":
        prova = perguntar_a_pessoa(f"como comparou o dono com o bilhete ({', '.join(PROVAS_DO_DONO)}): ").strip()
        if prova not in PROVAS_DO_DONO:
            raise PedidoInvalido("a prova e uma das duas; uma fotografia ou uma chamada so de voz nao servem")
    motivo = perguntar_a_pessoa(
        "o que confirmou: " if accao_ == "confirmar-dono"
        else "se estiver em vigor, as lojas ficam sem este fornecedor, e podem ficar sem assistente ou sem poder por produtos "
             "novos a venda.\nmotivo (vazio desiste): " if accao_ == "retirar-autorizacao" else "motivo: ").strip()
    # O motivo de um nome ou de um recurso fica na `regra` da decisao, que leva 120.
    # O de um registo fica la com o documento que se pede.
    maximo = 120 if ONDE_ESTA.get(accao_) in ("nomes", "limitacoes", "por-nascer", "casos") else 100 if accao_ in ACCOES_DE_DOCUMENTOS else 300
    if not 5 <= len(motivo) <= maximo or _NOVE_ALGARISMOS.search(_DIA.sub("", motivo) if accao_ == "retirar-autorizacao" else motivo):
        raise PedidoInvalido(f"o motivo leva 5 a {maximo} letras, e nem telefone nem IBAN")
    return PedidoDeAccao(accao_, dados=(loja, alvo, motivo, prova))


def _limpo(valor: object) -> str:
    """O nome de uma loja ou um motivo foi alguem que o escreveu: nada dele mexe no terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(valor))


def _idade(segundos: int) -> str:
    horas, minutos = divmod(max(int(segundos), 0) // 60, 60)
    return f"{horas // 24}d{horas % 24:02d}h" if horas >= 24 else f"{horas}h{minutos:02d}m"


def _dia(instante: str) -> str:
    # O Python 3.8 do primeiro servidor so le os segundos com tres ou seis casas, e o PostgreSQL corta os zeros.
    return datetime.fromisoformat(re.sub(r"\.[0-9]+", "", instante)).astimezone(LUANDA).strftime("%Y-%m-%d %H:%M")


def _instrucoes(especie: str, alvo: str) -> list[str]:
    """O que acontece se se esperar, o que fazer antes, e cada comando com a consequencia."""
    _, espera, passos, comandos = CASOS.get(especie, CASOS["outro"])
    if isinstance(comandos, str):
        return [f"    {comandos}"]
    return ([f"    se esperar: {espera}"]
            + (["    antes de decidir:"] + [f"      {n}. {p}" for n, p in enumerate(passos, 1)] if passos else [])
            + ["    depois:"] + [f"      {c} {alvo}\n          {efeito}" for c, efeito in comandos])


def _conta(banco: str, fim: str) -> str:
    """O nome do banco escreveu-o a loja: entre aspas e curto, para nao passar por uma frase desta consola."""
    return f"'{_limpo(banco)[:25]}' ...{_limpo(fim)}"


def _mudanca(m: dict) -> str:
    """Uma mudanca: quando, o que mudou, e quem a confirmou."""
    if m["com_codigo"]:
        que = f"de {_conta(m['banco_antes'], m['antes'])} para " if m["antes"] else "passou a receber em "
        que += _conta(m["banco"], m["depois"])
        que += {True: ", e o titular tambem mudou", False: ", com o mesmo titular", None: ""}[m["titular_mudou"]]
    else:
        que = {"nif": "mudou o NIF da loja", "conta": "mudou a conta"}.get(m["fonte"], "mudou a conta ou o NIF")
    onde = "por SMS" if m["por_sms"] else "no WhatsApp dele"
    quem = (f"confirmou-a o dono, com o codigo {onde}" if m["confirmada"]
            else f"deram o codigo do dono, {onde}"
                 + (", MAS o telefone do dono tinha mudado ha menos de 30 dias" if m["dono_novo"] else ", MAS o telefone do dono tinha mudado ha pouco, ou mudou com ela outra coisa da conta")
            if m["com_codigo"] else "SEM codigo do dono: nao se sabe quem a fez")
    return f"{_dia(m['em'])}  {que}. {quem[0].upper()}{quem[1:]}"


def _das_instrucoes(agora: dict) -> str:
    """O texto livre com que a loja diz aos clientes para onde pagar: pode trazer nomes, e daqui so saem os fins dos numeros (KAM-688)."""
    if agora["fim"]:
        # Com IBAN, a mensagem ao cliente faz-se so dele: perguntar por um texto antigo suspendia uma loja honesta.
        return ", e ha instrucoes escritas a mao, que os clientes NAO recebem enquanto houver IBAN"
    ha = ", e os clientes recebem instrucoes de pagamento escritas a mao"
    fins = agora.get("fins")
    if fins is None:
        return ha + ". Nao se conseguiram ler os numeros: peca ao dono que lhe diga o que la esta escrito"
    if not fins:
        return ha + ", sem numero que se reconheca: peca ao dono que lhe diga o que la esta escrito"
    return (ha + (", com um numero que acaba em " if len(fins) == 1 else ", com numeros que acabam em ")
            + ", ".join(f"...{_limpo(f)}" for f in fins) + ". Peca ao dono os quatro ultimos de cada numero que la pos, e compare")


def _conta_vista(casos: list[dict]) -> str:
    """A conta e o NIF que a pessoa comparou com o dono: se mudarem antes da resposta, ela volta a ver."""
    return json.dumps(next(([c["conta"]["agora"], c["conta"]["nif"]] for c in casos if c.get("conta")), None), sort_keys=True)


def _casos_da_conta(casos: list[dict], suspensa: bool) -> str:
    """Todas as mudancas por ver de uma loja, num so bloco e com um so id."""
    # Por confirmar primeiro: e dele o id, e e ele que a suspensao responde.
    casos = sorted(casos, key=lambda c: (c["especie"] != "conta_por_confirmar", -c["segundos"]))
    principal = casos[0]
    grave = principal["especie"] == "conta_por_confirmar"
    # O que e da loja vem igual em todos os casos dela.
    detalhe = next((c["conta"] for c in casos if c.get("conta")), None)
    a_suspender = detalhe and detalhe["a_suspender"]
    parada = suspensa or bool(a_suspender)
    # A idade e a do principal: a de uma mudanca que o dono ja provou nao conta para a hora de suspender (KAM-664).
    linhas = [f"{principal['id']}  ha {_idade(principal['segundos'])}  loja {principal['loja']} ({_limpo(principal['nome'])})"]
    mudancas = sorted((m for c in casos for m in (c.get("conta") or {}).get("mudancas") or []), key=lambda m: m["em"], reverse=True)
    prazos = [c["prazo"] for c in casos if c.get("prazo")]
    linhas.append("    " + ("URGENTE: " if grave and not parada else "") + CASOS[principal["especie"]][0])
    if len(casos) > 1:
        linhas.append(f"    sao {len(casos)} casos da mesma loja, e respondem-se juntos")
    if mudancas:
        linhas.append(f"    o que mudou ({len(mudancas)}), do mais recente para o mais antigo:")
        # So as confirmadas se cortam: uma por confirmar atras delas ficava aceite sem ninguem a ver.
        confirmadas = [m for m in mudancas if m["confirmada"]]
        cortadas = confirmadas[max(MUDANCAS_A_VISTA - (len(mudancas) - len(confirmadas)), 1):]
        linhas += [f"      {_mudanca(m)}" for m in mudancas if m not in cortadas]
        if cortadas:
            linhas.append(f"      e mais {len(cortadas)}, {'confirmada' if len(cortadas) == 1 else 'todas confirmadas'} pelo dono com um codigo")
        agora = detalhe["agora"]
        linhas.append("    agora: " + ("nao ha conta escrita no painel" if not agora else
                                       (f"recebe em {_conta(agora['banco'], agora['fim'])}" if agora["fim"] else "nao ha IBAN escrito no painel")
                                       + (_das_instrucoes(agora) if agora["instrucoes"] else ""))
                      + (f", com o NIF ...{_limpo(detalhe['nif'])}" if detalhe["nif"] else ""))
        # Cada caso conta desde a primeira mudanca dele: a mais larga e a do mais antigo.
        pagas = max((c["conta"]["pagas"] for c in casos if c.get("conta")), key=lambda p: p["n"])
        por_pagar = detalhe["por_pagar"]
        linhas.append(f"    em jogo: desde a primeira, {pagas['n']} {'encomenda paga' if pagas['n'] == 1 else 'encomendas pagas'} por transferencia ({_em_kwanzas(int(pagas['minor']))}); "
                      f"{por_pagar['n']} por pagar agora ({_em_kwanzas(int(por_pagar['minor']))})")
    else:
        linhas.append(f"    {_limpo(principal['causa'] or '-')[:600]}")
    linhas.append("    ja se verificou: " + (
        "nada prova que foi o dono" if grave else "o codigo do dono, e que o telefone dele nao tinha mudado nos 30 dias antes"))
    if detalhe:
        resposta = detalhe["resposta"]
        linhas.append("    ultima resposta da KAMBA a uma mudanca da conta desta loja: " + ("nenhuma" if not resposta else (
            "levantar a suspensao" if resposta["instancia"] == "recurso" else
            "suspender" if resposta["decisao"] == "rejeitar" else "aceitar a mudanca") + f", em {_dia(resposta['em'])}"))
    if prazos:
        linhas.append(f"    responder ate {_dia(min(prazos))}" + (", mas este ve-se primeiro: pode ser alguem que roubou o WhatsApp da loja"
                                                                     if grave and not parada else ""))
    if parada:
        linhas.append(("    a loja JA ESTA suspensa" if suspensa else f"    JA SE MANDOU suspender esta loja, em {_dia(a_suspender)}, e chega-lhe dentro de minutos")
                      + f". Depois de falar com o dono: nao-suspender {principal['id']}\n"
                      "          as mudancas ficam aceites, e a suspensao levanta-se a parte, com `levantar-suspensao`")
    else:
        linhas += _instrucoes(principal["especie"], principal["id"])
    return "\n".join(linhas)


def _entrega(e: "dict | None") -> list[str]:
    """A encomenda que o cliente diz que nao recebeu, e o que a loja tem por entregar (KAM-676)."""
    if not e:
        return []
    loja = e["loja"] or {}
    limite = f" de {_em_kwanzas(loja['limite'])}" if loja.get("limite") is not None else ", sem limite ligado"
    datas = [f"{nome} {_dia(e[chave])}" for nome, chave in (
        ("paga", "paga_em"), ("dada por entregue", "entregue_em"), ("o cliente disse que nao", "respondeu_em")) if e[chave]]
    devolvida = {"reembolso_pendente": ["    a loja ja disse que devolve o dinheiro, e ainda nao registou que o fez"],
                 "reembolsada": ["    a loja registou que JA DEVOLVEU o dinheiro: responda nao-entregou, e o caso fecha"]}
    return [f"    encomenda {_limpo(e['numero'])}, de {_em_kwanzas(e['minor'])}: {', '.join(datas)}",
            *devolvida.get(e["estado"], []),
            f"    a loja tem {_em_kwanzas(loja.get('preso') or 0)}{limite} por entregar"
            + ("; JA SO VENDE a quem paga ao receber" if loja.get("parada") and loja.get("limite") is not None else "")]


def _mostrar_casos(linhas: list[dict]) -> list[str]:
    """Primeiro as contas que ninguem provou ser o dono a mudar, depois as outras, e no fim os casos que nao sao de contas."""
    suspensas = {l["loja"] for l in linhas if l["especie"] == "loja_suspensa"}
    por_loja: dict[str, list[dict]] = {}
    for l in linhas:
        if l["especie"] in DA_CONTA:
            por_loja.setdefault(l["loja"], []).append(l)
    contas = sorted(por_loja.items(), key=lambda p: (
        p[0] in suspensas, all(c["especie"] != "conta_por_confirmar" for c in p[1]), -max(c["segundos"] for c in p[1])))

    def caso(l: dict) -> str:
        causa = _limpo(l["causa"] or "-")[:600]
        porque = {"teste_falhado": CAUSAS_DO_TESTE.get(causa, causa), "outro": f"{l['tipo']}, {causa}", "loja_suspensa": causa,
                  "por_aplicar": causa, "continua_parada": causa}.get(l["especie"])
        return "\n".join([f"{l['id']}  ha {_idade(l['segundos'])}  loja {l['loja']} ({_limpo(l['nome'])})",
                          *_entrega(l.get("entrega")),
                          f"    {CASOS.get(l['especie'], CASOS['outro'])[0]}{': ' + porque if porque else ''}",
                          *_instrucoes(l["especie"], l["id"])])

    return [_casos_da_conta(c, loja in suspensas) for loja, c in contas] + [caso(l) for l in linhas if l["especie"] not in DA_CONTA]


def _mostrar_mensalidades(tudo: dict) -> list[str]:
    """Primeiro quem deve, depois as outras, e no fim a conta."""
    declaradas = {d["cobranca"]: d for d in tudo["declaradas"]}

    def declarou(cobranca: str) -> str:
        d = declaradas.get(cobranca)
        if d is None:
            return ""
        dito = f"\n        O DONO DIZ QUE TRANSFERIU ha {_idade(d['segundos'])}, com a referencia {_limpo(d['referencia'])}"
        if d["recusou"]:
            return f"{dito}; {d['recusou']} nao a encontrou"
        return (f"{dito}: procure-a no extracto, e escreva `aprovar-mes` ou `nao-encontrada`"
                + ("" if d["segura"] else ". Esta nao segura o assistente"))

    def loja(l: dict) -> str:
        como = {"ativa": "por pagar, dentro do prazo" if l["cobrancas"] else "em dia", "em_atraso": "EM ATRASO", "suspensa": "suspensa, nao se cobra"}[l["estado"]]
        if l["parada"] is not None:
            como = f"ASSISTENTE PARADO ha {_idade(l['parada'])}"
        dito = [f"loja {l['loja']} ({_limpo(l['nome'])})  {como}",
                "    proximo mes: " + (f"{l['proximo']}, {_em_kwanzas(l['proximo_minor'])}" if l["proximo_minor"] is not None
                                       else "SEM PRECO, nao se abre")]
        if l["por_avisar"]:
            dito.append("    o dono ainda nao sabe o valor novo; se o SMS nao sair, diga-lho e escreva `avisado` com o id da loja")
        for i in l["itens"] or []:
            valor = f"acordo de mais {_em_kwanzas(i['valor_minor'])}" if i["tipo"] == "acordo" else f"modulo {i['modulo']}"
            dito.append(f"    parcela {i['id']}  {valor}, desde {i['de']}" + (f", ate {i['ate']}" if i["ate"] else "")
                        + f"  ({i['por']}: {_limpo(i['motivo'])})")
        for c in l["cobrancas"] or []:
            dito.append(f"    POR PAGAR {c['id']}  {_em_kwanzas(c['valor_minor'])}  de {c['inicio']} a {c['fim']}, pedido ha "
                        f"{_idade(c['segundos'])}" + (f"\n        ja aprovou: {', '.join(c['aprovou'])}" if c["aprovou"] else "") + declarou(c["id"]))
            for a in c["avisos"] or []:
                dito.append(f"        aviso {a['id']}  {AVISOS_DA_MENSALIDADE.get(a['passo'], a['passo'])} nao chegou ao dono, ha "
                            f"{_idade(a['segundos'])}: diga-lho, e escreva `avisado` com este id")
        return "\n".join(dito)

    lojas = sorted(tudo["lojas"], key=lambda l: -max([c["segundos"] for c in l["cobrancas"] or []] or [-1]))
    conta = [f"conta {c['id']}  {_limpo(c['banco'])}, {_limpo(c['titular'])}, IBAN que acaba em {c['fim']}\n    "
             + (f"proposta por {c['propos']} ha {_idade(c['segundos'])}; FALTA OUTRA PESSOA" if c["estado"] == "proposta"
                else f"EM USO, proposta por {c['propos']} e confirmada por {c['confirmou']}") for c in tudo["conta"]]
    return ([loja(l) for l in lojas] or ["nenhuma loja com assinatura."]) + (
        conta or ["SEM CONTA para receber: nenhum mes se abre. `propor-conta` comeca."])


def _mostrar_custos(tudo: dict, mes: str, fixo: str, cambio: str) -> list[str]:
    """Loja a loja, a que deixa menos primeiro; e no fim quantas pagam o custo fixo."""
    um_dolar = Decimal(cambio) * 100

    def em_minor(dolares: str) -> int:
        return int((Decimal(dolares) * um_dolar).quantize(Decimal(1), ROUND_HALF_UP))

    def custo(l: dict) -> int:
        return em_minor(l["modelo_usd"]) + em_minor(l["imagens_usd"]) + l["sms"] * SMS_MINOR

    def loja(l: dict) -> str:
        if l["cobrado_minor"] is not None:
            paga = f"cobrou-se {_em_kwanzas(l['cobrado_minor'])}, e pagou {_em_kwanzas(l['pago_minor'])}"
        else:
            paga = "nada se cobrou neste mes" + (f" (em teste ate {l['teste_ate']})" if (l["teste_ate"] or "") > mes else "")
        deixa = l["pago_minor"] - custo(l)
        dito = [f"loja {l['loja']} ({_limpo(l['nome'])})  {paga}",
                f"    custou-nos {_em_kwanzas(custo(l))}: modelo {_em_kwanzas(em_minor(l['modelo_usd']))} ({l['chamadas']} chamadas), "
                f"{l['sms']} SMS {_em_kwanzas(l['sms'] * SMS_MINOR)}, imagens {_em_kwanzas(em_minor(l['imagens_usd']))}",
                f"    deixou {'-' if deixa < 0 else ''}{_em_kwanzas(abs(deixa))} para o custo fixo",
                f"    a parte: Meta {_em_kwanzas(em_minor(l['meta_usd']))}, que contamos ser a loja a pagar na conta dela (por decidir)"
                + (f". {l['meta_sem_preco']} mensagens sem preco conhecido" if l["meta_sem_preco"] else "")]
        if l["sem_preco"]:
            dito.append(f"    ATENCAO: {l['sem_preco']} chamadas sem preco conhecido. O custo verdadeiro e maior")
        if l["sms_incertos"]:
            dito.append(f"    ATENCAO: {l['sms_incertos']} SMS sem resposta do fornecedor. Podem ter saido, e nao estao na conta")
        return "\n".join(dito)

    lojas = sorted(tudo["lojas"], key=lambda l: l["pago_minor"] - custo(l))
    inicio, hoje = date(int(mes[:4]), int(mes[5:7]), 1), datetime.now(LUANDA).date()
    a_meio = inicio == hoje.replace(day=1)
    dito = [f"custos de {mes[:7]}, a {cambio} Kz por dolar" + (": O MES AINDA NAO ACABOU" if a_meio else "")]
    if inicio < hoje - timedelta(days=DIAS_DO_REGISTO_DE_ENVIO):
        dito.append(f"mensagens com mais de {DIAS_DO_REGISTO_DE_ENVIO} dias podem ja ter-se apagado: a Meta deste mes conta por baixo.")
    dito += [loja(l) for l in lojas] or ["nenhuma loja custou nem pagou nada."]
    fixos = [Decimal(fixo)] if fixo else list(FIXO_ESTIMADO)
    dito.append("custo fixo por mes: " + " a ".join(_em_kwanzas(em_minor(str(f))) for f in fixos)
                + ("" if fixo else ". E uma ESTIMATIVA: escreva o verdadeiro, em dolares, a seguir ao mes"))
    if a_meio:
        dito.append("quantas lojas pagam o custo fixo so se diz de um mes que ja acabou: este ainda vai custar mais.")
    elif tudo["base_minor"]:
        cara = max([custo(l) for l in lojas] or [0])
        sobra = tudo["base_minor"] - cara
        dito.append(f"a {_em_kwanzas(tudo['base_minor'])} por loja, e se todas custarem como a mais cara ({_em_kwanzas(cara)}), " + (
            "nenhum numero de lojas paga o custo fixo." if sobra <= 0 else "pagam o custo fixo "
            + " a ".join(str(int((em_minor(str(f)) / Decimal(sobra)).to_integral_value(ROUND_CEILING))) for f in fixos) + " lojas a pagar."))
    dito.append("nao conta pessoas nem impostos (o IVA, se o houver, esta dentro da mensalidade), nem os SMS que nao sao avisos do dia a dia: "
                "codigos de entrada, sancoes, respostas ao registo e mudancas de numero.")
    return dito


def _mostrar_visitas(linhas: list[dict]) -> list[str]:
    ditas = []
    for l in linhas:
        ditas.append(
            f"{l['id']}  {'FALTA OUTRA PESSOA' if l['estado'] == 'registada' else 'VALE'}  loja {l['loja']} ({_limpo(l['nome'])}), "
            + ("sem nivel" if l["nivel"] is None else f"nivel {l['nivel']}")
            + f"\n    visitada a {l['visitada_em']}, em: {_limpo(l['morada'])}\n    viu: {_limpo(l['o_que_viu'])}"
            f"\n    registou {l['registou']} ha {_idade(l['segundos'])}"
            + (f"\n    confirmou {l['confirmou']}: {_limpo(l['confirmada_nota'])}" if l["confirmou"] else "")
            + (f"\n    {l['quer_anular']} QUER ANULA-LA, ha {_idade(l['anular_segundos'])}: {_limpo(l['anular_nota'])}. "
               "Falta outra pessoa: `anular-visita`" if l["quer_anular"] else ""))
    return ditas or ["nenhuma visita. Sem uma confirmada, nenhuma loja chega ao nivel 2"]


def _como_esta_a_visita(l: dict) -> str:
    return f"{l['estado']} {l['quer_anular'] or '-'}"


def _mostrar(o_que: str, linhas: list[dict]) -> list[str]:
    def aprovou(linha: dict) -> str:
        quem = linha.get("aprovou")
        return f"\n    ja aprovou: {', '.join(quem) if isinstance(quem, list) else quem}" if quem else ""

    if o_que == "loja" and linhas:
        [loja] = linhas
        return [
            f"loja {loja['loja']} ({loja['nome']})", "quem confirma:",
            *([f"    {p['id']}  {p['papel']}  {'activa' if p['activa'] else 'inactiva'}"
               f"{'  segunda pessoa' if p['segunda'] else ''}" for p in loja["pessoas"] or []] or ["    ninguem"]),
            "pagamentos por confirmar:",
            *([f"    {c['numero']}  ha {_idade(c['segundos'])}"
               f"{'  ja teve uma primeira confirmacao' if c['primeira'] else ''}"
               for c in loja["por_confirmar"] or []] or ["    nenhum"]),
        ]
    if o_que == "visitas":
        return _mostrar_visitas(linhas)
    if o_que == "autorizacoes":
        valem = {l["finalidade"] for l in linhas if l["estado"] != "proposta" and not l["fechada_por"]}
        faltam = [f for f in DE_UMA_LOJA if f not in valem]
        como = {"proposta": "FALTA OUTRA PESSOA", "em_vigor": "EM VIGOR", "sem_registo": "EM VIGOR, SEM REGISTO"}
        ditas = []
        for l in linhas:
            ditas.append(f"{l['id']}  {como[l['estado']]}  {l['fornecedor']} em {l['pais']}, para "
                         f"{FINALIDADES.get(l['finalidade'], l['finalidade'])}, em todas as lojas\n    APD {_limpo(l['apd_ref'])}"
                         + (f", de {l['apd_data']}; ficheiro {l['sha256']}..." if l["sha256"] else "")
                         + f"; contrato {_limpo(l['contrato'])}\n    o fornecedor confirmou que nao guarda nem treina com o que recebe"
                         + ("; so trata estes dados neste pais" if l["so_neste_pais"] else ""))
            if l["estado"] == "sem_registo":
                ditas.append("    ninguem a registou aqui: foi escrita por outro caminho")
            else:
                ditas.append(f"    propos {l['propos']} ha {_idade(l['segundos'])}"
                             + (f", confirmou {l['confirmou']}" if l["confirmou"] else ""))
            if l["fechada_por"] and l["estado"] != "proposta":
                ditas.append(f"    MAS NADA SAI para este fornecedor: falta autorizacao em {l['fechada_por']}")
        return ditas + [f"nenhum fornecedor com autorizacao para {f} ({FINALIDADES[f]})"
                        + ("; nenhuma loja nova abre sem ela" if f == DE_UMA_LOJA[0] else "") for f in faltam]
    if not linhas:
        return [{"loja": "nenhuma loja com este id.", "lojas": "nenhuma loja com este nome.",
                 "retidos": "nao ha pagamentos retidos.", "paradas": "nada parado.",
                 "mortos": "nenhum payment.* na fila de mortos.", "nomes": "nenhum nome por rever.",
                 "limitacoes": "nenhuma loja a espera.", "anomalias": "nenhuma anomalia por ver.",
                 "casos": "nenhum caso por ver.", "contratos": "nenhum contrato por publicar.",
                 "ver-contrato": "este contrato ja esta publicado, ou nao ha outro texto dele.",
                 "documentos": "nenhum registo a espera de uma pessoa.",
                 "recuperacoes": "nenhum dono a espera de voltar a loja.",
                 "por-nascer": "nenhuma loja parada antes de nascer."}[o_que]]
    if o_que == "lojas":
        return [f"{l['loja']}  {l['estado']}  {l['nome']}" for l in linhas]
    if o_que in ("contratos", "ver-contrato"):
        def contrato(l: dict) -> str:
            return (f"{l['tipo']}  versao {l['versao'] or 'nenhuma'}  {TIPOS_DE_CONTRATO[l['tipo']]}\n"
                    + (f"    sha256 {l['sha256']}\n" if l["sha256"] else "")
                    + (f"    a ultima publicada e a {l['ultima']}, que vale desde {_dia(l['ultima_desde'])}\n" if l["ultima"]
                       else "    ainda nao se publicou nenhuma\n")
                    + f"    ja aceitaram este contrato, e voltam a ter de o aceitar: {l['lojas']} lojas, e {l['registos']} registos "
                      "que ainda nao sao loja (tambem os que desistiram)"
                    + ("\n    TEXTO DE ENSAIO: em producao nao se publica" if l["ensaio"] else "")
                    + (f"\n    {DESFECHOS[l['problema']].replace('nada mudou: ', 'nao se publica: ')}" if l["problema"] else ""))
        return [contrato(l) + (f"\n\n{l['texto']}" if o_que == "ver-contrato" and l["texto"] else "") for l in linhas]
    linhas = sorted(linhas, key=lambda l: -l["segundos"])
    if o_que == "retidos":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  pedido {l['numero']}  {l['metodo']}  "
                f"{l['valor_minor'] // 100},{l['valor_minor'] % 100:02d} {l['moeda']}  {l['razao']}\n"
                f"    loja {l['loja']} ({l['nome']}){aprovou(l)}" for l in linhas]
    if o_que == "paradas":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  parado: {l['pessoa'] or 'a loja toda'}\n"
                f"    loja {l['loja']} ({l['nome']})\n    parou: {l['parou']}{aprovou(l)}" for l in linhas]
    if o_que == "documentos":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  {l['tipo']}{'  RECURSO' if l['recurso'] else ''}"
                f"{'  espera pelo dono' if l['espera_pelo_dono'] else ''}\n"
                f"    negocio «{_limpo(l['nome'])}», categoria {_limpo(l['categoria'])}\n"
                f"    razoes: {_limpo(l['razoes'])}\n"
                f"    aprova-se com {'duas pessoas' if l['duas_pessoas'] else 'uma pessoa'}"
                f"{', e uma ja aprovou' if l['duas_pessoas'] and l['aprovacoes'] else ''}"
                + "".join(f"\n    documento {d['id']}  {d['tipo']}  ha {_idade(d['segundos'])}"
                          f"{'  marcas: ' + ', '.join(d['marcas']) if d['marcas'] else ''}"
                          for d in l["documentos"] or []) for l in linhas]
    if o_que == "recuperacoes":
        def ponto(l: dict) -> str:
            if l["troca"] == "pendente":
                return "o numero novo esta confirmado; " + (
                    "o numero antigo foi avisado, e correm as 72 horas" if l["avisado"]
                    else "falta sair o aviso ao numero antigo, e sem ele as 72 horas nao contam")
            if l["troca"] == "cancelada":
                return "a troca foi cancelada no painel: pare este pedido, e fale com o dono antes de abrir outro"
            if l["troca"] == "feita":
                return "feito: o dono ja entra com o numero novo, e pode abrir outro pedido se for preciso"
            if l["estado"] == "confirmada":
                return "confirmado por duas pessoas; espera que o dono escreva as metades"
            return f"ja confirmou {l['primeira']} ({l['prova']}: {_limpo(l['nota'])}); falta outra pessoa" if l["primeira"] \
                else "por confirmar: faltam duas pessoas"
        return [f"{l['id']}  ha {_idade(l['segundos'])}  loja {l['loja']} ({_limpo(l['nome'])})\n"
                f"    abriu {l['abriu']}: {_limpo(l['motivo'])}\n    {ponto(l)}\n    acaba daqui a {_idade(l['faltam'])}"
                + "".join(f"\n    bilhete {d['id']}  ha {_idade(d['segundos'])}"
                          f"{'  marcas: ' + ', '.join(d['marcas']) if d['marcas'] else ''}"
                          for d in l["documentos"] or []) for l in linhas]
    if o_que == "nomes":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  «{_limpo(l['produto'])}»\n"
                f"    loja {l['loja']} ({_limpo(l['nome'])}), categoria {l['categoria'] or 'por declarar'}\n"
                f"    duvida: {', '.join(l['regras'] or [])}" for l in linhas]
    if o_que == "anomalias":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  gravidade {l['gravidade']}  "
                f"{O_QUE_E_A_ANOMALIA.get(l['tipo'], l['tipo'])}\n"
                f"    loja {l['loja']} ({_limpo(l['nome'])}), vista pela ultima vez ha {_idade(l['ultima'])}"
                + (f"\n    cobranca {l['cobranca']}, pedido {l['numero']}, {l['metodo'] or 'ja nao existe'}"
                   if l["cobranca"] else "")
                + (f", {l['valor_minor'] // 100},{l['valor_minor'] % 100:02d} {l['moeda']}" if l["valor_minor"] is not None else "")
                + (f"\n    pessoa {l['pessoa']}" if l["pessoa"] else "")
                for l in sorted(linhas, key=lambda l: (-l["gravidade"], -l["segundos"]))]
    if o_que == "casos":
        return _mostrar_casos(linhas)
    if o_que == "limitacoes":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  loja {l['loja']} ({_limpo(l['nome'])})\n    "
                + (f"o dono recorreu. Limitada ha {_idade(l['limitada_ha'])}" if l["origem"] == "recurso"
                   else "nao esta limitada: tem vendas pagas que nao deu por entregues")
                + ". Sinais nos ultimos 180 dias: "
                + (", ".join(f"{n} {t}" for t, n in sorted(l["sinais"].items())) or "nenhum") for l in linhas]
    if o_que == "por-nascer":
        return [f"{l['id']}  ha {_idade(l['segundos'])}  parou em {l['passo']}, causa {l['causa']}\n"
                f"    loja {l['loja']} ({_limpo(l['nome'])})" for l in linhas]
    return [f"{l['id']}  ha {_idade(l['segundos'])}  {l['tipo']}  {l['consumidor']}  {l['falha'] or '-'}\n"
            f"    loja {l['loja']} ({l['nome']}){aprovou(l)}" for l in linhas]


def correr_pagamentos(
    sessao_aberta: Sessao, perguntar: Perguntar, saida=None, ler_linha: Callable[[str], str] = input,
    valores: Valores | None = None,
) -> Correr:
    """O `Correr` da consola de pagamentos. **A pessoa e a da sessao**, e de mais lado nenhum."""

    #: A versao de cada caso, e a versao e o resumo de cada contrato, que esta sessao mostrou: e a ela que se responde, e nao a
    #: que a base tem agora (KAM-540, KAM-546).
    vistos: dict[str, str] = {}

    def ler(o_que: str, alvo: str = "") -> list[dict]:
        if o_que == "documentos":
            return json.loads(perguntar(SQL_LER_DOCUMENTOS, {}))
        if o_que == "recuperacoes":
            return json.loads(perguntar(SQL_LER_RECUPERACOES, {}))
        if o_que == "autorizacoes":
            return json.loads(perguntar(SQL_LER_AUTORIZACOES, {}))
        if o_que == "visitas":
            return json.loads(perguntar(SQL_LER_VISITAS, {}))
        if o_que in ("contratos", "ver-contrato"):
            return [l for l in json.loads(perguntar(SQL_LER_CONTRATOS, {})) if alvo in ("", l["tipo"])]
        return json.loads(perguntar(SQL_LER, {"o_que": o_que, "alvo": alvo}))

    def da_mensalidade(pedido: PedidoDeAccao) -> int:
        d = dict(zip(CAMPOS_DA_MENSALIDADE, pedido.dados)) if pedido.dados else {}
        if pedido.accao not in ("acordo", "modulo", "plano", "propor-conta", "confirmar-conta"):
            tudo = json.loads(perguntar(SQL_LER_MENSALIDADES, {}))
            if pedido.accao == "mensalidades":
                for texto in _mostrar_mensalidades(tudo):
                    dizer(texto)
                return 0
            for l in tudo["lojas"]:
                if d["alvo"] == l["loja"] and pedido.accao == "avisado":
                    # O valor novo diz-se da loja, e nao de um mes.
                    d.update(loja=l["loja"], alvo="")
                    break
                ids = [i["id"] for i in l["itens"] or []] if pedido.accao == "acabar-parcela" else [
                    x for c in l["cobrancas"] or []
                    for x in ([c["id"]] if pedido.accao in ("aprovar-mes", "nao-encontrada") else [a["id"] for a in c["avisos"] or []])]
                if d["alvo"] in ids:
                    d["loja"] = l["loja"]
                    break
            else:
                dizer(DESFECHOS[{"aprovar-mes": "mensalidade_desconhecida", "nao-encontrada": "mensalidade_desconhecida",
                                 "avisado": "mensalidade_aviso_desconhecido",
                                 "acabar-parcela": "mensalidade_item_desconhecido"}[pedido.accao]])
                return 1
        if pedido.accao in ("acordo", "modulo"):
            # O total que a pessoa escreveu as cegas confere-o a base. Aqui ve o de antes ao lado, e so entao se grava.
            antes = [l["proximo_minor"] for l in json.loads(perguntar(SQL_LER_MENSALIDADES, {}))["lojas"] if l["loja"] == d["loja"]]
            if antes and antes[0] is not None:
                dizer(f"antes: {_em_kwanzas(antes[0])} por mes\ncom isto: {_em_kwanzas(int(d['total']))} por mes")
                if ler_linha("grava-se (sim/nao): ").strip().lower() != "sim":
                    dizer("nada mudou.")
                    return 1
        sql = SQL_DA_MENSALIDADE[pedido.accao]
        desfecho = perguntar(sql, {**{k: v for k, v in d.items() if f":'{k}'" in sql}, "pessoa": sessao_aberta.pessoa}).strip()
        dizer(DESFECHOS[desfecho])
        return 0 if desfecho in FEITOS else 1

    def dizer(texto: str) -> None:
        for linha in texto.split("\n"):
            print(_limpo(linha), file=saida or sys.stdout, flush=True)

    def convidar(origem: str, ate: str) -> int:
        try:
            if valores is None:
                raise ValueError("esta consola nao fala com o cluster")
            chave, paginas = valores("KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA", "ONBOARDING_ORIGEM")
            ligacao = ligacao_do_convite(origem, ate, chave, paginas.rstrip("/"))
        except _Sinal:
            raise
        except Exception as falha:  # noqa: BLE001 - a mensagem podia trazer a chave; diz-se so a classe
            dizer(f"nao ha convite: nao li do cluster a chave ou o endereco das paginas, ou nao servem ({type(falha).__name__}).")
            return 1
        fim = datetime.strptime(ate, _INSTANTE).replace(tzinfo=timezone.utc).astimezone(LUANDA)
        dizer(f"{ligacao}\nvale ate {fim:%Y-%m-%d %H:%M} de Luanda. Mande-a so ao comerciante: quem a tiver pode usa-la, mais do que "
              "uma vez, e nao se anula. Ficou registado quem a emitiu e ate quando vale.")
        return 0

    def aceitar_as_contas(loja: str, ids: list[str], motivo: str) -> int:
        """Uma resposta por caso, cada uma com o seu rasto. Para na primeira que a base recusar, e diz quantas ficaram."""
        for feitas, um in enumerate(ids):
            desfecho = perguntar(SQL_DECIDIR["nao-suspender"], {
                "loja": loja, "alvo": um, "motivo": motivo, "prova": vistos[um], "pessoa": sessao_aberta.pessoa}).strip()
            if desfecho not in FEITOS:
                dizer((f"{feitas} de {len(ids)} ficaram aceites. Na seguinte, " if feitas else "") + DESFECHOS[desfecho])
                return 1
        dizer((f"{len(ids)} casos aceites: " if len(ids) > 1 else "") + DESFECHOS["conta_aceite"])
        return 0

    def correr(pedido: PedidoDeAccao, _segundos: float) -> int:
        if pedido.accao == "convidar":
            return convidar(*pedido.dados)
        try:
            if pedido.accao == "mensalidades" or pedido.accao in SQL_DA_MENSALIDADE:
                return da_mensalidade(pedido)
            if pedido.accao == "custos":
                mes, fixo, cambio = pedido.dados
                for texto in _mostrar_custos(json.loads(perguntar(SQL_LER_CUSTOS, {"mes": mes})), mes, fixo, cambio):
                    dizer(texto)
                return 0
            if pedido.accao == "publicar-contrato":
                desde, alvo, motivo, versao = pedido.dados
                vista, _, resumo_ = vistos.get(alvo, "").partition(" ")
                if not vista or vista != versao:
                    dizer(DESFECHOS["contrato_mudou" if vista else "contrato_por_ver"])
                    return 1
                desfecho = perguntar(SQL_PUBLICAR_CONTRATO, {
                    "alvo": alvo, "prova": resumo_, "desde": desde, "motivo": motivo,
                    "pessoa": sessao_aberta.pessoa, "ambiente": sessao_aberta.ambiente,
                }).strip()
                dizer(DESFECHOS[desfecho])
                return 0 if desfecho in FEITOS else 1
            if pedido.accao in ("propor-autorizacao", "confirmar-autorizacao", "retirar-autorizacao"):
                if pedido.accao == "propor-autorizacao":
                    sql, nomes = SQL_PROPOR_AUTORIZACAO, ("fornecedor", "pais", "finalidade", "apd_ref", "apd_data", "sha256", "contrato",
                                                          "so_neste_pais")
                elif pedido.accao == "confirmar-autorizacao":
                    sql, nomes = SQL_CONFIRMAR_AUTORIZACAO, ("alvo", "apd_ref", "sha256")
                    if pedido.dados[0] not in vistos:
                        dizer(DESFECHOS["autorizacao_por_ver"])
                        return 1
                else:
                    sql, nomes = SQL_RETIRAR_AUTORIZACAO, ("loja", "alvo", "motivo", "prova")
                desfecho = perguntar(sql, {**dict(zip(nomes, pedido.dados)), "pessoa": sessao_aberta.pessoa}).strip()
                dizer(DESFECHOS[desfecho])
                return 0 if desfecho in FEITOS else 1
            if pedido.accao in SQL_DA_VISITA:
                d = dict(zip(("alvo", "dia", "morada", "nota"), pedido.dados))
                sql = SQL_DA_VISITA[pedido.accao]
                if pedido.accao != "registar-visita":
                    agora_ = [l for l in ler("visitas") if str(l["id"]) == d["alvo"]]
                    if agora_ and vistos.get(d["alvo"]) != _como_esta_a_visita(agora_[0]):
                        dizer(DESFECHOS["visita_por_ver"])
                        return 1
                desfecho = perguntar(sql, {**{k: v for k, v in d.items() if f":'{k}'" in sql}, "pessoa": sessao_aberta.pessoa}).strip()
                dizer(DESFECHOS[desfecho])
                return 0 if desfecho in FEITOS else 1
            if pedido.accao not in SQL_DECIDIR:
                linhas = ler(pedido.accao, *pedido.dados)
                for texto in _mostrar(pedido.accao, linhas):
                    dizer(texto)
                if pedido.accao == "casos":
                    vistos.update({str(l["id"]): l["versao"] for l in linhas})
                    for loja in {l["loja"] for l in linhas if l["especie"] in DA_CONTA}:
                        vistos[f"conta {loja}"] = _conta_vista([l for l in linhas if l["loja"] == loja])
                if pedido.accao == "visitas":
                    vistos.update({str(l["id"]): _como_esta_a_visita(l) for l in linhas})
                if pedido.accao == "autorizacoes":
                    vistos.update({str(l["id"]): "" for l in linhas})
                if pedido.accao == "ver-contrato":
                    vistos.update({l["tipo"]: f"{l['versao']} {l['sha256']}" for l in linhas if l["texto"]})
                return 0
            loja, alvo, motivo, prova = pedido.dados
            numero, endereco, metade = "-", "", ""
            if pedido.accao == "abrir":
                chave = secrets.token_urlsafe(32)
                prova = hashlib.sha256(chave.encode()).hexdigest()
                endereco = PAGINA_DO_DOCUMENTO + chave
            if pedido.accao == "confirmar-dono":
                letras = "".join(secrets.choice(LETRAS_DO_CODIGO) for _ in range(12))
                metade = "-".join((letras[:4], letras[4:8], letras[8:]))
            if pedido.accao in ONDE_ESTA:
                linhas_: list[dict] = []
                def procurar(lista: str) -> list:
                    linhas_[:] = ler(lista)
                    return [l for l in linhas_ if alvo in (
                        [str(d["id"]) for d in l["documentos"] or []] if pedido.accao == "abrir" else (str(l["id"]),))]
                # O bilhete de quem perdeu o telemovel esta na outra lista.
                achadas = procurar(ONDE_ESTA[pedido.accao]) or (procurar("recuperacoes") if pedido.accao == "abrir" else [])
                if not achadas:
                    dizer(DESFECHOS[{"retidos": "nao_retido", "paradas": "nao_suspensa",
                                     "mortos": "desconhecida", "nomes": "nome_desconhecido",
                                     "limitacoes": "limitacao_desconhecida",
                                     "anomalias": "anomalia_desconhecida",
                                     "por-nascer": "loja_por_nascer_desconhecida",
                                     "casos": "caso_desconhecido",
                                     "recuperacoes": "recuperacao_desconhecida",
                                     "documentos": "documento_desconhecido" if pedido.accao == "abrir"
                                     else "registo_desconhecido"}[ONDE_ESTA[pedido.accao]]])
                    return 1
                loja, numero = achadas[0]["loja"], achadas[0].get("numero", "-")
                if ONDE_ESTA[pedido.accao] == "casos":
                    if alvo not in vistos:
                        dizer(DESFECHOS["caso_por_ver"])
                        return 1
                    prova = vistos[alvo]
                    if pedido.accao == "nao-suspender" and achadas[0]["especie"] in DA_CONTA:
                        # As mudancas da mesma loja leram-se juntas. Uma que a sessao nao viu recusa a resposta a todas.
                        juntas = [l for l in linhas_ if l["loja"] == loja and l["especie"] in DA_CONTA]
                        if (any(vistos.get(str(l["id"])) != l["versao"] for l in juntas)
                                or vistos.get(f"conta {loja}") != _conta_vista(juntas)):
                            dizer(DESFECHOS["caso_mudou"])
                            return 1
                        return aceitar_as_contas(loja, [str(l["id"]) for l in juntas], motivo)
            desfecho = perguntar(SQL_DECIDIR[pedido.accao], {
                "loja": loja, "alvo": alvo, "motivo": motivo, "prova": prova, "pessoa": sessao_aberta.pessoa,
                **({"metade": hashlib.sha256(metade.replace("-", "").encode()).hexdigest()} if metade else {}),
            }).strip()
        except _Sinal:
            raise
        except Exception as falha:  # noqa: BLE001 - a base recusou, ou nao respondeu
            detalhe = (getattr(falha, "stderr", "") or "").strip().splitlines()
            dizer(f"a base recusou, ou nao respondeu ({type(falha).__name__}). "
                  f"Veja com uma listagem se ficou feito. {detalhe[0] if detalhe else ''}")
            if metade:
                # So a base sabe se guardou o resumo, e a metade nao volta a aparecer.
                dizer("Se `recuperacoes` mostrar que confirmou, a sua metade perdeu-se: pare o pedido e abra outro.")
            return 1
        dizer(DESFECHOS[desfecho].format(numero=numero, endereco=endereco, metade=metade))
        return 0 if desfecho in FEITOS else 1

    return correr


def consola_de_pagamentos(
    sessao_aberta: Sessao, gravar: Gravar, perguntar: Perguntar,
    ler_linha: Callable[[str], str] = input, saida=None, erro=None,
    agora: Callable[[], datetime] = agora_utc, valores: Valores | None = None,
) -> int:
    """A sessao de pagamentos, em vez da *shell*: um comando por linha, cada um com a sua
    linha `breakglass.action` antes. Devolve o codigo do ultimo."""
    saida, erro = saida or sys.stdout, erro or sys.stderr
    print(f"{sessao_aberta.perfil}: e {sessao_aberta.pessoa}. `ajuda` mostra os comandos, `sair` fecha.", file=saida, flush=True)
    correr = correr_pagamentos(sessao_aberta, perguntar, saida, ler_linha, valores)
    codigo = 0
    while agora() < sessao_aberta.prazo:
        try:
            linha = ler_linha(f"{sessao_aberta.perfil}> ").strip()
            if linha in ("", "sair", "ajuda"):
                if linha == "sair":
                    return codigo
                if linha:
                    print("\n".join(ACCOES_DA_CONSOLA[a] for a in ACCOES_DO_PERFIL[sessao_aberta.perfil]), file=saida, flush=True)
                continue
            pedido = pedido_de_pagamentos(linha, ler_linha, agora)
        except EOFError:
            return codigo
        except (PedidoInvalido, UnicodeError) as motivo:
            print(f"recusado: {_limpo(motivo)}. Nada mudou.", file=erro, flush=True)
            codigo = SAIDA_PEDIDO_INVALIDO
            continue
        codigo = accao(sessao_aberta, pedido, Listas(), gravar, correr, agora, erro)
        if codigo in (SAIDA_SEM_REGISTO, SAIDA_PEDIDO_INVALIDO):
            print("nada mudou.", file=erro, flush=True)
    print("break-glass: prazo atingido; sessao fechada", file=erro)
    return 124


# --- O host -------------------------------------------------------------------


def gravar_por_ligacao(ligar: Callable[[], object]) -> Gravar:
    """Um `Gravar` sobre uma ligacao DB-API do `kamba_breakglass`.

    Uma ligacao por linha, e o `commit` antes de voltar: a linha esta escrita
    quando a funcao volta, e nao quando alguem mais tarde fizer `commit`.
    """

    def gravar(accao_: str, actor: str, entidade: str, payload: bytes) -> None:
        conexao = ligar()
        try:
            cursor = conexao.cursor()
            cursor.execute(SQL_REGISTAR, (accao_, actor, entidade, payload))
            conexao.commit()
        finally:
            conexao.close()

    return gravar


#: Dentro do Pod da base, no k3s: o `kubectl exec` nao passa variaveis, e a palavra-passe nao pode
#: ir nos argumentos. Vai na primeira linha da entrada, e o resto e o SQL.
_COM_A_SENHA = 'IFS= read -r PGPASSWORD && export PGPASSWORD && exec "$@"'


@dataclasses.dataclass(frozen=True)
class Base:
    """Onde se corre o `psql`: o contentor da base no Docker do host, ou o Pod dela no k3s (KAM-484)."""

    contentor: str
    base: str
    senha: str = dataclasses.field(repr=False)
    #: O *namespace* do k3s. Vazio e o Docker, e o `contentor` e o nome dele; com ele, e o do *deployment*.
    espaco: str = ""

    def comando(self, variaveis: dict[str, str]) -> list[str]:
        psql = [
            "psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-h", "127.0.0.1",
            "-U", PAPEL, "-d", self.base,
        ]
        for nome, valor in variaveis.items():
            if "\x00" in valor:
                raise PedidoInvalido("argumentos da escrita recusados")
            psql += ["-v", f"{nome}={valor}"]
        if self.espaco:
            return ["/usr/local/bin/k3s", "kubectl", "-n", self.espaco, "exec", "-i",
                    f"deployment/{self.contentor}", "--", "sh", "-c", _COM_A_SENHA, "sh", *psql]
        return ["docker", "exec", "-i", "-e", "PGPASSWORD", self.contentor, *psql]

    def correr(self, sql: str, variaveis: dict[str, str], executar=subprocess.run) -> str:
        """O que o `psql` escreveu. O `ON_ERROR_STOP` e o `check` sao os dois que fazem de uma
        recusa da base uma excepcao aqui: sem o primeiro o `psql` sai com 0 depois de um erro, e
        sem o segundo um codigo diferente de 0 nao levanta."""
        return executar(
            self.comando(variaveis),
            input=f"{self.senha}\n{sql}" if self.espaco else sql,
            text=True, encoding="utf-8",
            env=dict(os.environ) if self.espaco else dict(os.environ, PGPASSWORD=self.senha),
            capture_output=True, timeout=30, check=True,
        ).stdout

    def valores(self, *nomes: str, executar=subprocess.run) -> list[str]:
        """Valores do `Secret` da pilha, pela ordem pedida, sem os escrever em lado nenhum. Um que falte levanta."""
        modelo = '{{"\\n"}}'.join(f'{{{{index .data "{nome}" | base64decode}}}}' for nome in nomes)
        lidos = executar(
            ["/usr/local/bin/k3s", "kubectl", "-n", self.espaco, "get", "secret", f"{self.espaco}-valores", "-o", f"go-template={modelo}"],
            text=True, encoding="utf-8", capture_output=True, timeout=30, check=True,
        ).stdout.split("\n")
        if len(lidos) != len(nomes) or not all(lidos):
            raise ValueError("falta um valor no Secret da pilha")
        return lidos


def variaveis_da_linha(accao_: str, actor: str, entidade: str, payload: bytes) -> dict[str, str]:
    """As variaveis do `SQL_DO_PSQL`, conferidas."""
    if (
        accao_ not in ACCOES
        or not actor
        or len(actor) > TECTO_DO_TEXTO
        or not entidade
        or len(entidade) > TECTO_DO_TEXTO
        or not _HEX.match(payload.hex())
    ):
        raise PedidoInvalido("argumentos da escrita recusados")
    return {"accao": accao_, "actor": actor, "host": entidade, "resumo": payload.hex()}


def gravar_pelo_psql(base: Base, executar=subprocess.run) -> Gravar:
    """O `Gravar` do host: o `psql` de junto da base."""

    def gravar(accao_: str, actor: str, entidade: str, payload: bytes) -> None:
        base.correr(SQL_DO_PSQL, variaveis_da_linha(accao_, actor, entidade, payload), executar)

    return gravar


def _ler_ficheiro(caminho: str) -> str:  # pragma: no cover - host
    with open(caminho, encoding="utf-8") as ficheiro:
        return ficheiro.read(LEITURA_MAXIMA)


def _ler_env(caminho: str) -> dict[str, str]:  # pragma: no cover - host
    valores: dict[str, str] = {}
    for linha in _ler_ficheiro(caminho).splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            chave, valor = linha.split("=", 1)
            valores[chave.strip()] = valor.strip()
    return valores


def _ambiente_do_host() -> str:  # pragma: no cover - host
    for linha in _ler_ficheiro(FICHEIRO_DO_AMBIENTE).splitlines():
        if linha.startswith("KAMBA_ENV="):
            return linha.split("=", 1)[1].strip()
    return ""


def base_do_host(config: dict[str, str]) -> Base:
    return Base(
        contentor=config.get("KAMBA_BREAKGLASS_CONTENTOR", ""),
        base=config.get("KAMBA_DB_NAME", ""),
        senha=config.get("KAMBA_SECRET_DB_BREAKGLASS_PASSWORD", ""),
        espaco=config.get("KAMBA_BREAKGLASS_ESPACO", ""),
    )


def _abridor_de_shell(identificador: str, terminal: str) -> AbrirShell:  # pragma: no cover - host
    """A shell da conta, num *scope* do systemd que se para no fim.

    O *scope* e o que mata o que a sessao lancou e deixou a correr (um
    `nohup`, um `setsid`), e o `RuntimeMaxSec` e um segundo limite ao prazo,
    do lado do systemd. O nome do *scope* leva o identificador da sessao: e
    por ele que uma accao chamada de dentro encontra a sessao. NAO VERIFICADO
    num host.
    """
    unidade = f"kamba-breakglass-{identificador}"

    def abrir(segundos: float) -> int:
        try:
            return subprocess.run(
                [
                    "systemd-run", "--scope", "--quiet", "--collect", "--unit", unidade,
                    "-p", f"RuntimeMaxSec={max(int(segundos), 1)}",
                    "--uid", CONTA, "--gid", CONTA,
                    "/usr/bin/env", "-i", f"HOME=/home/{CONTA}", f"USER={CONTA}",
                    f"LOGNAME={CONTA}", f"TERM={terminal}",
                    "PATH=/usr/local/bin:/usr/bin:/bin", "/bin/bash", "-l",
                ],
                cwd=f"/home/{CONTA}",
                timeout=segundos,
            ).returncode
        except subprocess.TimeoutExpired:
            print("break-glass: prazo atingido; sessao fechada", file=sys.stderr)
            return 124
        finally:
            subprocess.run(
                ["systemctl", "stop", f"{unidade}.scope"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
            )

    return abrir


def _principal_da_sessao() -> int:  # pragma: no cover - host
    signal.signal(signal.SIGHUP, _ao_sinal)
    signal.signal(signal.SIGTERM, _ao_sinal)
    try:
        de_um_login(_ler_ficheiro("/proc/self/cgroup"))
        with open(os.environ.get("SSH_USER_AUTH", ""), encoding="utf-8") as ficheiro:
            actor = impressao_digital(ficheiro.read(LEITURA_MAXIMA))
        perfil, pessoa = perfil_da_chave(_ler_ficheiro(PERFIS), actor)
        prazo, razao = ler_comando(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        config = _ler_env(CONFIGURACAO)
    except (OSError, PedidoInvalido) as motivo:
        print(f"break-glass recusado: {motivo}", file=sys.stderr)
        return SAIDA_PEDIDO_INVALIDO
    identificador = nova_sessao()
    pedido = Pedido(
        actor=actor,
        ambiente=_ambiente_do_host(),
        host=socket.gethostname(),
        razao=razao,
        prazo=prazo,
        sessao=identificador,
        perfil=perfil,
        pessoa=pessoa,
    )
    if perfil in PERFIS_DA_CONSOLA:
        return _sessao_de_pagamentos(pedido, base_do_host(config))

    def publicar(p: Pedido) -> None:
        publicar_sessao(ESTADO_DAS_SESSOES, sessao_do_pedido(p))

    gravar = gravar_pelo_psql(base_do_host(config))
    retirar = fim_do_host(
        ESTADO_DAS_SESSOES, listas_da_configuracao(config), gravar,
        lambda sessao_aberta: _correr_no_docker(config, sessao_aberta),
    )

    terminal = os.environ.get("TERM", "dumb")
    return sessao(
        pedido, gravar, _abridor_de_shell(identificador, terminal),
        publicar=publicar, retirar=retirar,
    )


def _sessao_de_pagamentos(pedido: Pedido, base: Base) -> int:  # pragma: no cover - host
    """A consola, sem *scope*: nada corre fora deste processo, e nao ha estado para outra accao ler."""
    gravar = gravar_pelo_psql(base)

    def consola(segundos: float) -> int:
        # Quem deixa a sessao parada num `input` sai no prazo, pelo mesmo caminho de um `SIGHUP`.
        signal.signal(signal.SIGALRM, _ao_sinal)
        signal.setitimer(signal.ITIMER_REAL, max(segundos, 1.0))
        try:
            return consola_de_pagamentos(
                sessao_do_pedido(pedido), gravar, lambda sql, variaveis: base.correr(sql, variaveis),
                valores=base.valores if base.espaco else None)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)

    return sessao(pedido, gravar, consola, retirar=lambda _pedido: _ignorar_sinais())


def accao_de_dentro(argumentos: list[str], cgroup: str, pasta: str) -> tuple[PedidoDeAccao, Sessao]:
    """O pedido e a sessao de uma accao chamada de dentro da *shell*: a sessao
    vem do *scope* em que o processo corre e do estado que o portao publicou,
    nunca dos argumentos."""
    if len(argumentos) not in (1, 2):
        raise PedidoInvalido("uma accao e, no maximo, um servico")
    pedido = PedidoDeAccao(accao=argumentos[0], servico=(argumentos[1:] or [""])[0])
    return pedido, ler_sessao(pasta, sessao_do_cgroup(cgroup))


def _principal_da_accao(argumentos: list[str]) -> int:  # pragma: no cover - host
    signal.signal(signal.SIGHUP, _ao_sinal)
    signal.signal(signal.SIGTERM, _ao_sinal)
    try:
        pedido, sessao_aberta = accao_de_dentro(
            argumentos, _ler_ficheiro("/proc/self/cgroup"), ESTADO_DAS_SESSOES,
        )
        config = _ler_env(CONFIGURACAO)
    except (OSError, PedidoInvalido) as motivo:
        print(f"break-glass: accao recusada: {motivo}", file=sys.stderr)
        return SAIDA_PEDIDO_INVALIDO
    try:
        return accao(
            sessao_aberta, pedido, listas_da_configuracao(config), gravar_pelo_psql(base_do_host(config)),
            _correr_no_docker(config, sessao_aberta),
            anotar=anotador(ESTADO_DAS_SESSOES, sessao_aberta),
        )
    except _Sinal:
        terminar_na_sessao(sessao_aberta.sessao)
        return 129


def principal(argumentos: list[str]) -> int:  # pragma: no cover - host
    if os.geteuid() != 0:
        # Fase de entrada. Pela *shell* de login (`<programa> -c
        # <ForceCommand>`) nao se le nada do que veio: so o `exec` do `sessao`.
        # Dentro da sessao, uma accao passa ao `sudo` tal como veio; e o
        # `sudoers` da conta que so autoriza as da lista, sem argumentos
        # variaveis, e o ramo de root que as confere outra vez.
        if argumentos and argumentos[0] in ACCOES_DA_SESSAO:
            os.execv(SUDO, [SUDO, "-n", PROGRAMA, *argumentos])
        os.execv(SUDO, [SUDO, "-n", PROGRAMA, "sessao"])
    if argumentos == ["sessao"]:
        return _principal_da_sessao()
    if argumentos and argumentos[0] in ACCOES_DA_SESSAO:
        return _principal_da_accao(argumentos)
    print("break-glass recusado: chamada inesperada", file=sys.stderr)
    return SAIDA_PEDIDO_INVALIDO


if __name__ == "__main__":  # pragma: no cover
    sys.exit(principal(sys.argv[1:]))
