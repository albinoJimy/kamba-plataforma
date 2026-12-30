"""A correccao do telefone que um cliente pede, em `staging` (KAM-576, criterio 12).

Ferramenta de medicao, nao gate: reusa o guiao do G2, e limpa os contactos sinteticos no fim. Demora cerca de tres minutos,
fora de instalacoes. Nao cria encomendas. O comando corre como o ponto 5 do runbook manda, no Pod da entrada e pelo lancador.

1. um cliente ficticio pede uma pessoa, e a conversa abre-se no Chatwoot;
2. dois numeros diferentes recusam-se, e nao fica pedido aberto;
3. o comando corrige: o pedido fecha, com uma so linha no registo, e as contas antigas saem;
4. quem escreve do numero novo e ela, na conversa que ja tinha; quem escreve do antigo e outra pessoa.

**O que nao mede**: a Meta recusa um numero ficticio, e por isso nao se ve a resposta do colega a chegar ao numero novo.
Ficam no `audit_log`, que nao se apaga, os identificadores e o nome curto `medicao-576`.

`python -m k3s_staging --root .. corrigir-telefone --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, stock, valores

MEDICAO = r'''
def corrigir(chatwoot, linhas):
    """Como quem opera: o numero pelo teclado, nunca nos argumentos. Devolve `(codigo, desfecho ou erro)`, sem o resto."""
    feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/worker-canal-entrada", "-c", "worker-canal-entrada", "--",
                    *(ESPEC["lancador"] + ["node", "services/worker-canal/src/corrigir_telefone.ts", "--loja", TENANT,
                                           "--conversa", chatwoot, "--por", "medicao-576"]),
                    entrada="".join(l + "\n" for l in linhas), tempo=60)
    visto = re.findall(r'"(?:error_code|outcome)"\s*:\s*"([A-Za-z_0-9]+)"', feito.stdout + feito.stderr)
    return feito.returncode, [v for v in visto if v != "correccao_recusada"][-1:]


def pedidos_de(cliente):
    """`[estado, linhas no registo]` de cada pedido de correccao."""
    return sql("/*q:correccao*/ SELECT d.estado, (SELECT count(*) FROM platform.audit_log a WHERE a.tenant_id = d.tenant_id "
               "AND a.action = 'privacy.dsar_rectificado' AND a.entity_id = d.contact_id::text) "
               "FROM platform.dsar_requests d WHERE d.contact_id = '%s' AND d.tipo = 'rectificacao';" % cliente.contacto)


def medir_a_correccao():
    ela = Cliente()
    ela.consentir("Ola, tem carregadores?")
    passagem = pedir_humano(ela)
    chatwoot = um("/*q:no_chatwoot*/ SELECT external_id FROM platform.handoffs WHERE handoff_id = '%s';" % passagem)
    # A mesma pessoa, com o numero e a conta novos; e quem fica com o numero e a conta antigos.
    nova, velha = Cliente(), Cliente()
    velha.numero, velha.bsuid = ela.numero, ela.bsuid
    certo = "+" + nova.numero

    visto = corrigir(chatwoot, [certo, certo[:-1] + ("0" if certo[-1] != "0" else "1")])
    exigir("dois numeros diferentes recusam-se", visto == (1, ["numeros_diferentes"]) and pedidos_de(ela) == [] and ela._novo() == ela.contacto,
           "nao recusou, ou mudou alguma coisa", visto=visto, pedidos=pedidos_de(ela))

    visto = corrigir(chatwoot, [certo, certo])
    exigir("o comando corrige", visto == (0, ["telefone_corrigido"]), "nao corrigiu", visto=visto)
    exigir("o pedido fecha, com uma linha no registo", pedidos_de(ela) == [["concluido", "1"]], "ficou aberto, ou sem registo",
           pedidos=pedidos_de(ela))
    exigir("a conta antiga ja nao abre a ficha", velha._novo() is None, "ainda abre")

    nova.escrever("Ola, ja estou no numero novo")
    exigir("o numero novo e ela", nova.contacto == ela.contacto, "nasceu outro contacto", ela=ela.contacto, novo=nova.contacto)
    velha.escrever("Ola, este numero agora e meu")
    exigir("o numero antigo e outra pessoa", velha.contacto != ela.contacto, "o numero antigo ainda abre a ficha dela", contact_id=velha.contacto)
    velha.exigir_saida("o aviso do consentimento a quem ficou com o numero antigo")
    # No fim, quando ja se tratou tudo o que as duas escreveram.
    conversas = sql("/*q:conversas*/ SELECT mode FROM platform.conversations WHERE contact_id = '%s';" % ela.contacto)
    exigir("continua na conversa que tinha", conversas == [["humano"]], "abriu-se outra, ou saiu do colega", conversas=conversas)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("corrigir-telefone: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_a_correccao()\n")
    return texto.replace(conversa.ANCORA, stock.MEDICAO + MEDICAO + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
