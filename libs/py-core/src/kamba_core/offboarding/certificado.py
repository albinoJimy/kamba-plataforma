"""A fase `certificado` do off-boarding (KAM-098, criterio 8).

O certificado de eliminacao, no D30, depois da purga: o que saiu (por tabela,
com as linhas, lido do `purge_log` da execucao) e o que ficou (por classe ou
tabela, **com o fundamento**), o prazo de expiracao das copias de seguranca, o
`sha256` do documento e a assinatura.

## O que o certificado nao afirma

**Nao afirma que as copias de seguranca foram apagadas**, porque nao foram: as
copias nao se reescrevem, expiram pelo ciclo do repositorio (35 dias, o
`retencao_dias` do `infra/backup/cobertura.yaml`, KAM-079), e o que as protege
depois de um restauro e a reaplicacao da purga. O certificado diz a data ate a
qual uma copia ainda pode ter os dados, e mais nada. O prazo entra por
argumento, sem omissao: um numero escrito aqui era uma segunda leitora do
ciclo, e um ensaio confronta o que se passa com o do ficheiro.

## O que fica fora da base tambem se declara

O `purge_log` so conhece esta base. O que vive fora dela e nao tem caminho de
eliminacao nesta versao — os *traces*, as *caches* e os fornecedores de LLM e
STT — vai na lista do que ficou, **com o fundamento**, e nunca calado (achado 6
da revisao adversarial). Os objectos do STO (KAM-210), a conta do Chatwoot e os
trabalhos da fila (KAM-332) tem caminho, e as suas unidades no `purge_log`: saem
da lista quando ha uma linha `ok` delas, e vao para as apagadas por escopo. E o
canal do titular sai depois da entrega: o certificado di-lo.

## Cada classe da politica de retencao esta no certificado, ou diz-se porque nao esta

KAM-098: a purga so escreve no `purge_log` as tabelas da classe `relacao`. As outras classes tem o prazo delas, e o
que la houver desta loja fica ate esse prazo: vao na lista do que ficou, com o prazo lido da politica
(`FUNDAMENTO_DAS_CLASSES`). `CLASSES_DITAS_DE_OUTRA_FORMA` diz as que o certificado ja declara por outro caminho. Um
ensaio obriga cada classe da politica a estar num dos dois.

## Quem entrega nao e este processo

KAM-098: o documento assinado fica no `resultado` da fase (`documento`), que nao leva dados pessoais, com a fase
`em_curso`. O dono recebe-o por email ou descarrega-o no painel, e o processo de lote escreve por onde em `entrega`
(`packages/core-ts/src/offboarding/saida.ts`). A volta seguinte apaga o contacto do dono e conclui a fase.

## A assinatura e HMAC, e diz-se

O bloco diz «assinado digitalmente». Nao ha assinatura assimetrica nesta
plataforma (o `keyring` do KAM-072 e HMAC-SHA256, por versao de chave): o
certificado leva `alg = HMAC-SHA256` e o `kid`, e verifica-o quem tem a chave —
a KAMBA, perante uma auditoria ou a APD. Um titular nao o verifica sozinho, e
isso e uma leitura que diverge da letra: fica escrita no bloco, e nao se marca
como cumprida.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any, Final

from .. import tenant_guard
from ..direitos.exportacao import documento, resumo
from ..retencao import politica, purge_log
from .purga import UNIDADE_DO_STO, UNIDADE_DO_STO_FORA_DA_FORMA, UNIDADES_EXTERNAS
from .contrato import FaseForaDeOrdem, auditar, exigir_pedido_vivo, ler_fases, marcar

#: As unidades do STO no `purge_log`: as duas contam no escopo `sto` (a dos fora
#: da forma canonica e do KAM-304).
UNIDADES_DO_STO: Final = (UNIDADE_DO_STO, UNIDADE_DO_STO_FORA_DA_FORMA)

#: O escopo de cada unidade de fora da base no `purge_log`. A conta do Chatwoot e
#: os trabalhos da fila sao do KAM-332, e escreve-os o processo de lote.
ESCOPO_DA_UNIDADE: Final = {
    **{u: "sto" for u in UNIDADES_DO_STO},
    UNIDADES_EXTERNAS[0]: "chatwoot",
    UNIDADES_EXTERNAS[1]: "fila",
}

#: A versao do formato do certificado, em SemVer. 1.1.0 (KAM-210): os objectos
#: do STO apagados, no escopo `sto` das `apagadas`. 1.2.0 (KAM-332): tambem os
#: escopos `chatwoot` e `fila`. 1.3.0 (KAM-098): as classes que ficam pelo prazo
#: delas, e o que fica sem dados de pessoas.
VERSAO_DO_CERTIFICADO: Final = "1.3.0"

ALGORITMO: Final = "HMAC-SHA256"

#: Os fundamentos do que fica, por tabela sem caminho. Cada um e o que o
#: titular le, e por isso e prosa e nao codigo.
FUNDAMENTO_FISCAL: Final = (
    "registo fiscal: fica pelo prazo do Codigo Geral Tributario, que esta NAO VERIFICADO "
    "(sem fiscal_retention_years definido, nada fiscal se apaga)"
)
FUNDAMENTO_SEM_CAMINHO: Final = (
    "sem caminho de eliminacao automatica nesta versao da plataforma; fica ate ser apagado "
    "por um caminho que o registe"
)
FUNDAMENTO_REFERENCIADA: Final = (
    "referenciada pelos registos fiscais, que ficam; sai com eles"
)
#: KAM-233 (decisao do fundador de 2026-11-22, Q3b = A): o caso fica pelo prazo
#: das provas que lhe apontam. Nao e retencao nova: e a FK que a purga nao fura.
FUNDAMENTO_CASO_DE_ONBOARDING: Final = (
    "o caso de onboarding: o kyc_check, o screening_decision e o review_case apontam-lhe "
    "sem cascata, e ficam; o caso sai com eles, pelo prazo das provas"
)
CASO_DE_ONBOARDING: Final = "platform.onboarding_case"
FUNDAMENTO_BRANQUEAMENTO: Final = (
    "identificacao e prevencao de fraude: a lei de prevencao do branqueamento de capitais "
    "pode exigir que se guardem durante anos; ficam ate um parecer juridico dizer o prazo"
)
#: KAM-397: a purga limpa-a em vez de a apagar, e um `ok` dela nao conta como apagada.
PONTOS_DE_LEVANTAMENTO: Final = "platform.pickup_points"
FUNDAMENTO_PONTO_LIMPO: Final = (
    "referenciada pelas encomendas, que ficam pelo prazo fiscal: o endereco e o contacto ja foram "
    "apagados, e resta o nome do ponto e o horario"
)
#: Ficam as linhas, e saiu delas o que era da pessoa (`cofre.py`).
FUNDAMENTO_DAS_LIMPAS: Final[Mapping[str, str]] = {
    PONTOS_DE_LEVANTAMENTO: FUNDAMENTO_PONTO_LIMPO,
    "platform.contacts": (
        "referenciada pelas encomendas, que ficam pelo prazo fiscal: o telefone, o nome e a morada ja foram apagados, "
        "e resta um numero interno por cliente"
    ),
    "platform.contact_deks": "a chave que abria os dados de cada cliente foi destruida: resta a data em que isso se fez",
}
FUNDAMENTO_CANAL_DO_TITULAR: Final = (
    "o contacto por onde este certificado chega ao titular; apaga-se logo a seguir a entrega"
)

#: O que vive fora da base, com o fundamento de ficar. O `sto` e o `chatwoot` saem
#: da lista quando uma unidade deles tem `ok` (KAM-210, KAM-332); os outros tres,
#: quando o credor deles lhes der caminho.
ESCOPOS_SEM_CAMINHO: Final[tuple[tuple[str, str], ...]] = (
    ("sto", "objectos no armazenamento (fotos, midia recebida, pacotes de exportacao): "
            "expiram pelo prazo de retencao de cada objecto, sem eliminacao antecipada nesta versao"),
    ("chatwoot", "conversas espelhadas no atendimento: sem caminho de eliminacao nesta versao"),
    ("traces", "registos tecnicos: expiram pelo prazo de retencao deles, sem eliminacao antecipada"),
    ("caches", "memoria de processos: expira pelo prazo de cada uma"),
    ("fornecedores_llm_stt", "pedido de eliminacao aos fornecedores ainda nao enviado nesta versao"),
)

#: O que fica nas classes com prazo proprio. `{prazo}` e o da politica.
FUNDAMENTO_DAS_CLASSES: Final[Mapping[str, str]] = {
    "conversas": "registos tecnicos do assistente e das mensagens recebidas: apagam-se {prazo} depois da mensagem",
    "events_outbox": "avisos entre os nossos servicos: apagam-se {prazo} depois de enviados",
    "events_log": "registo dos acontecimentos da loja, por identificadores: apaga-se ao fim de {prazo}, mes a mes; o que ficar fora de um mes criado fica ate se tirar a mao",
    "events_consumed": "registo de avisos ja tratados, por identificadores: apaga-se ao fim de {prazo}, menos o dos pedidos a servicos de fora, que ainda nao tem prazo",
    "events_dlq": "avisos que falharam: apagam-se {prazo} depois de resolvidos",
    "entrada_em_quarentena": "mensagens que chegaram sem loja a que as entregar: apagam-se ao fim de {prazo}",
    "llm_call_log": "registo de consumo do assistente, sem o texto: apaga-se ao fim de {prazo}, mes a mes; o que ficar fora de um mes criado fica ate se tirar a mao",
    "idempotencia_do_painel": "repeticao de pedidos do painel: apaga-se ao fim de {prazo}",
    "lg_checkpoints": "memoria de trabalho do assistente: apaga-se {prazo} depois da ultima mensagem",
    "registo_de_conformidade": (
        "provas do que se fez e de quem o autorizou (auditoria, consentimentos, contratos aceites, decisoes de "
        "revisao, as visitas da KAMBA a loja com a morada, e este apagamento): nao se apagam automaticamente; o prazo esta por confirmar por parecer"
    ),
}

#: As classes que nao vao na lista por ali, com a razao.
CLASSES_DITAS_DE_OUTRA_FORMA: Final[Mapping[str, str]] = {
    "relacao": "tabela a tabela, pelo purge_log desta purga",
    "moradas_de_entrega": "sai com os contactos, pelo cofre, com a sua linha no purge_log",
    "audio": "a midia sai com as conversas e com o armazenamento (escopo sto)",
    "logs_tecnicos": "escopo traces",
    "chatwoot": "escopo chatwoot",
    "backup_wal": "copias_de_seguranca",
    "backup_diario": "copias_de_seguranca",
    "assistant_queries": "ainda nao ha tabela",
    "assistant_query_texto": "ainda nao ha tabela",
    "contadores_do_registo": "sem ligacao a loja",
}

FUNDAMENTO_SEM_PESSOAS: Final = (
    "produtos, zonas, planos, consumo e custos da loja: nao guardam dados de pessoas, e os registos fiscais apontam-lhes"
)

#: As tabelas que ficam por serem referenciadas pelo que e fiscal.
REFERENCIADAS_PELO_FISCAL: Final = frozenset({"platform.tenants", "platform.payment_accounts"})

#: Quem entrega o certificado ao titular pelo canal disponivel. Devolve se entregou.
EntregarAoTitular = Callable[[str, bytes], bool]
AbrirLigacao = Callable[[], Any]

#: As linhas de **todas** as execucoes da purga deste encerramento (achado 7). A
#: contagem e a das linhas, ou a dos objectos na unidade do STO (as duas nunca
#: juntas: cada unidade conta uma coisa).
SQL_REGISTOS_DA_EXECUCAO: Final = """
  SELECT tabela, resultado, motivo, linhas + objectos
    FROM platform.purge_log
   WHERE execucao_id = ANY(%s::uuid[]) AND tenant_id = %s::uuid
   ORDER BY tabela, resultado
"""

#: O canal do titular sai depois da entrega, com a sua linha no `purge_log`.
#: O que sai so depois da entrega: por onde se fala ao dono, e quem ele e.
TABELAS_DO_TITULAR: Final[Mapping[str, str]] = {
    "platform.owner_contacts": "DELETE FROM platform.owner_contacts WHERE tenant_id = %s",
    "platform.owner_phone_changes": "DELETE FROM platform.owner_phone_changes WHERE tenant_id = %s",
}


def _em_batch(abrir: AbrirLigacao, job: str, trabalho: Callable[[Any], Any]) -> Any:
    ligacao = abrir()
    try:
        with tenant_guard.tx_batch(ligacao, job) as cursor:
            return trabalho(cursor)
    finally:
        ligacao.close()


def _por_extenso(prazo: politica.Prazo) -> str:
    for n, um, muitos in ((prazo.horas, "hora", "horas"), (prazo.dias, "dia", "dias"), (prazo.meses, "mes", "meses")):
        if n:
            return f"{n} {um if n == 1 else muitos}"
    raise AssertionError("um prazo tem uma unidade")


def _classes_que_ficam() -> list[dict[str, str]]:
    return [
        {"classe": c.nome,
         "fundamento": FUNDAMENTO_DAS_CLASSES[c.nome].format(prazo=_por_extenso(c.prazo) if c.prazo else "")}
        for c in politica.POLITICA if c.nome in FUNDAMENTO_DAS_CLASSES
    ]


def entrega_pelo_titular(_tenant_id: str, _corpo: bytes) -> bool:
    """Este processo nao entrega: o documento fica guardado, a espera de o dono o receber. Ver a nota do modulo."""
    return False


def montar(
    tenant_id: str,
    emitido_at: datetime,
    registos: list[tuple[str, str, str | None, int]],
    *,
    copias_expiram_em_dias: int,
    anos_fiscais: int | None,
) -> dict[str, Any]:
    """O documento, sem a assinatura. Puro."""
    if type(copias_expiram_em_dias) is not int or copias_expiram_em_dias < 1:
        raise ValueError("o ciclo das copias e um numero de dias positivo")
    apagadas: dict[str, int] = {}
    retidas: dict[str, str] = {}
    objectos: dict[str, int] = {}
    for tabela, resultado, _motivo, linhas in registos:
        escopo = ESCOPO_DA_UNIDADE.get(tabela)
        if resultado == "ok" and escopo is not None:
            objectos[escopo] = objectos.get(escopo, 0) + int(linhas)
        elif resultado == "ok" and tabela in FUNDAMENTO_DAS_LIMPAS:
            if linhas:
                retidas[tabela] = FUNDAMENTO_DAS_LIMPAS[tabela]
        elif resultado == "ok":
            apagadas[tabela] = apagadas.get(tabela, 0) + int(linhas)
    for tabela, resultado, motivo, _linhas in registos:
        # Uma tabela que saiu numa execucao nao fica retida por outra.
        if resultado == "ok" or tabela in apagadas or retidas.get(tabela) == FUNDAMENTO_DAS_LIMPAS.get(tabela, ""):
            continue
        if tabela in ESCOPO_DA_UNIDADE:
            # O que vive fora da base declara-se pelo escopo, abaixo, e nao como tabela.
            continue
        if motivo == purge_log.MOTIVO_BRANQUEAMENTO_SEM_PARECER:
            retidas[tabela] = FUNDAMENTO_BRANQUEAMENTO
        elif tabela == CASO_DE_ONBOARDING:
            retidas[tabela] = FUNDAMENTO_CASO_DE_ONBOARDING
        elif tabela in TABELAS_DO_TITULAR:
            retidas[tabela] = FUNDAMENTO_CANAL_DO_TITULAR
        elif tabela in REFERENCIADAS_PELO_FISCAL:
            retidas[tabela] = FUNDAMENTO_REFERENCIADA
        else:
            retidas[tabela] = FUNDAMENTO_SEM_CAMINHO
    fiscais = [c for c in politica.POLITICA if c.fiscal]
    return {
        "versao": VERSAO_DO_CERTIFICADO,
        "tenant_id": tenant_id,
        "emitido_at": emitido_at.isoformat(),
        "apagadas": [
            *({"tabela": t, "linhas": n} for t, n in sorted(apagadas.items())),
            *({"escopo": e, "objectos": n} for e, n in sorted(objectos.items())),
        ],
        "retidas": [
            *({"classe": c.nome, "fundamento": FUNDAMENTO_FISCAL} for c in fiscais),
            *_classes_que_ficam(),
            *({"tabela": t, "fundamento": f} for t, f in sorted(retidas.items())),
            *({"escopo": e, "fundamento": f} for e, f in ESCOPOS_SEM_CAMINHO if e not in objectos),
            {"escopo": "registos_sem_pessoas", "fundamento": FUNDAMENTO_SEM_PESSOAS},
        ],
        "prazo_fiscal": {"fiscal_retention_years": anos_fiscais, "estado": "NAO VERIFICADO"},
        "copias_de_seguranca": {
            "apagamento_afirmado": False,
            "podem_conter_dados_ate": (emitido_at + timedelta(days=copias_expiram_em_dias)).isoformat(),
            "nota": (
                "as copias de seguranca nao se reescrevem: expiram pelo ciclo, e a purga "
                "volta a correr depois de qualquer restauro. A data conta para o que esta em `apagadas`: o que esta em "
                "`retidas` fica tambem nas copias, e o contacto do dono fica nelas mais {n} dias depois da entrega"
            ).format(n=copias_expiram_em_dias
            ),
        },
    }


def assinar(doc: dict[str, Any], chave: bytes, kid: str) -> dict[str, Any]:
    """O documento com o `sha256` e a assinatura sobre os bytes canonicos dele."""
    if len(chave) < 32:
        raise ValueError("a chave do certificado tem pelo menos 32 bytes")
    corpo = documento(doc)
    return {
        **doc,
        "sha256": resumo(corpo),
        "assinatura": {"alg": ALGORITMO, "kid": kid,
                       "valor": hmac.new(chave, corpo, hashlib.sha256).hexdigest()},
    }


def verificar_certificado(certificado: dict[str, Any], chave: bytes) -> bool:
    """Se o certificado nao foi mexido desde que foi assinado."""
    doc = {k: v for k, v in certificado.items() if k not in ("sha256", "assinatura")}
    corpo = documento(doc)
    valor = hmac.new(chave, corpo, hashlib.sha256).hexdigest()
    return (
        certificado.get("sha256") == resumo(corpo)
        and certificado.get("assinatura", {}).get("alg") == ALGORITMO
        and hmac.compare_digest(str(certificado["assinatura"].get("valor", "")), valor)
    )


def emitir_certificado(
    abrir_batch: AbrirLigacao,
    tenant_id: str,
    agora: datetime,
    *,
    chave: bytes,
    kid: str,
    copias_expiram_em_dias: int,
    entregar: EntregarAoTitular,
    anos_fiscais: int | None = None,
) -> dict[str, Any]:
    """Emite, entrega e conclui a fase `certificado`. Repetir devolve o que ja foi emitido.

    So depois da purga concluida: uma purga suspensa por disputa nao tem
    certificado, porque nao acabou. Sem entrega, a fase fica `em_curso` com o
    documento, e as chamadas seguintes entregam **esse** (a data de emissao e a
    da primeira) e nao escrevem nada. A `entrega` que o processo de lote escreveu
    conta como entregue.
    """
    tenant_id = tenant_guard.normalizar_tenant(tenant_id)

    def ler(cursor: Any) -> tuple[dict[str, Any], list[tuple[str, str, str | None, int]]]:
        fases = ler_fases(cursor, tenant_id)
        exigir_pedido_vivo(fases, "certificado")
        purga = fases["purga"]
        if purga.estado != "concluida":
            raise FaseForaDeOrdem("a fase certificado nao pode correr: a purga nao foi concluida")
        execucoes = list(purga.resultado.get("execucoes") or [purga.resultado["execucao_id"]])
        cursor.execute(SQL_REGISTOS_DA_EXECUCAO, (execucoes, tenant_id))
        return dict(fases["certificado"].resultado), [tuple(r) for r in cursor.fetchall()]

    anterior, registos = _em_batch(abrir_batch, "offboarding_certificado", ler)
    if anterior.get("entregue"):
        return anterior
    guardado = anterior.get("documento")
    if guardado is None:
        emitido_at = datetime.fromisoformat(anterior["emitido_at"]) if "emitido_at" in anterior else agora
        certificado = assinar(
            montar(tenant_id, emitido_at, registos,
                   copias_expiram_em_dias=copias_expiram_em_dias, anos_fiscais=anos_fiscais),
            chave, kid,
        )
    else:
        certificado = guardado
    corpo = json.dumps(certificado, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8")
    entregue = "entrega" in anterior or bool(entregar(tenant_id, corpo))
    if guardado is not None and not entregue:
        return {**anterior, "certificado": certificado}

    def gravar(cursor: Any) -> dict[str, Any]:
        # Lido outra vez, com trinco: a entrega ou outra corrida podem ter escrito entretanto.
        actual = dict(ler_fases(cursor, tenant_id)["certificado"].resultado)
        if actual.get("entregue") or (not entregue and "documento" in actual):
            return actual
        doc = actual.get("documento", certificado)
        resultado = {
            **actual,
            "documento": doc,
            "sha256": doc["sha256"],
            "kid": doc["assinatura"]["kid"],
            "versao": doc["versao"],
            "emitido_at": doc["emitido_at"],
            "entregue": entregue,
        }
        if entregue:
            # O canal do titular ja serviu: sai agora, com a sua linha no `purge_log`.
            execucao = str(uuid.uuid4())
            for tabela, sql in TABELAS_DO_TITULAR.items():
                cursor.execute(sql, (tenant_id,))
                purge_log.escrever(cursor, purge_log.Registo(
                    execucao, "relacao", tabela, tenant_id,
                    purge_log.MODO_EFECTIVA, purge_log.RESULTADO_OK, None, max(cursor.rowcount, 0), 0,
                    None, politica.VERSAO_DA_POLITICA, agora,
                ))
        marcar(cursor, tenant_id, "certificado", "concluida" if entregue else "em_curso", resultado)
        auditar(cursor, tenant_id, "certificado", f"{resultado['sha256']}:{entregue}")
        return resultado

    resultado = _em_batch(abrir_batch, "offboarding_certificado", gravar)
    return {**resultado, "certificado": resultado["documento"]}


__all__ = [
    "ALGORITMO",
    "VERSAO_DO_CERTIFICADO",
    "assinar",
    "entrega_pelo_titular",
    "emitir_certificado",
    "montar",
    "verificar_certificado",
]
