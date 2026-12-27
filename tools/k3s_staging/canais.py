"""A rota que liga o numero de uma loja, pedida pelo `onboarding-web` ao `gwy-canais` em `staging` (KAM-443, KAM-515).

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. De dentro do Pod do `onboarding-web`,
com o `LigadorPorHttp` e o ambiente dele:

1. um resultado do Embedded Signup que nao e v4 passa a credencial, chega a base e volta com 400;
2. um de v4 da 503, porque o `gwy-canais` nao tem ainda com que falar com a Meta, e o `code` nao sai;
3. sem a credencial da 401;
4. as duas portas do `gwy`, que recebe a Internet, e a borda (`proxy-tls`) dao 404, sem se lhes mostrar a credencial.

**Nada fica escrito**: a contagem das tentativas da loja de ensaio tem de ser a mesma no fim. Com a app da Meta ligada, o
passo 2 deixa de dar 503 e a medicao reprova: revê-se nessa altura, com a troca verdadeira.

`python -m k3s_staging --root .. canais --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

#: No `onboarding-web`, com o ligador do servico. Sai so com estados HTTP e desfechos: nem a credencial nem o corpo.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const { tenant, traco } = JSON.parse(texto);
const { LigadorPorHttp } = await import(process.cwd() + '/services/onboarding-web/src/ligador.ts');
const base = process.env.ONBOARDING_GWY_INTERNO_URL ?? '';
const credencial = process.env.KAMBA_SECRET_GWY_CANAIS_TOKEN ?? '';
const corpo = (session_info) => ({ tenant_id: tenant, code: 'medicao-' + traco, waba_id: 'medicao-' + traco,
  phone_number_id: 'medicao-' + traco, session_info });
const V4 = { sessionInfoVersion: '3', extras: { featureType: 'whatsapp_business_app_onboarding' } };
const pedir = async (quem, com, info) => {
  let estado = 0;
  try {
    const ligador = new LigadorPorHttp(quem, async () => com, async (url, o) => {
      const r = await fetch(url, { ...o, signal: AbortSignal.timeout(15000) });
      estado = r.status;
      return r;
    });
    const { desfecho } = await ligador.ligar(corpo(info));
    return { estado, desfecho };
  } catch (e) {
    return { estado, desfecho: (e && e.name) || 'Error' };
  }
};
process.stdout.write(JSON.stringify({
  nao_v4: await pedir(base, credencial, { sessionInfoVersion: '2' }),
  v4: await pedir(base, credencial, V4),
  sem_credencial: await pedir(base, '', V4),
  // Sem a credencial a serio: o processo do webhook nao a tem, e o Caddy escreve os cabecalhos no registo.
  // Uma rota aberta dava 401, e nao 404.
  webhook: await pedir('http://gwy:3000', 'medicao-sem-valor', V4),
  webhook_interna: await pedir('http://gwy:3010', 'medicao-sem-valor', V4),
  borda: await pedir('http://proxy-tls:8443', 'medicao-sem-valor', V4),
}) + '\n');
"""

MEDICAO = r'''
def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def tentativas():
    return um("/*q:tentativas*/ SELECT count(*) FROM platform.channel_onboarding WHERE tenant_id = '%s';" % TENANT)


def medir_os_canais():
    antes = tentativas()
    feito = no_pod("onboarding-web", NODE_DOS_CANAIS, json.dumps({"tenant": TENANT, "traco": TRACO}))
    try:
        lidos = json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o onboarding-web nao fez os pedidos (codigo %d)" % feito.returncode)
    for rotulo, passo, estado in (("nao_v4", "o pedido chega ao gwy-canais e a base", 400), ("v4", "sem a Meta, o code nao sai", 503),
                                  ("sem_credencial", "sem a credencial", 401), ("webhook", "o processo do webhook nao tem a rota", 404),
                                  ("webhook_interna", "nem na porta interna dele", 404), ("borda", "a borda nao tem a rota", 404)):
        visto = lidos.get(rotulo) or {}
        exigir(passo, visto.get("estado") == estado, "a resposta nao e a esperada", esperado=estado, visto=visto.get("estado"),
               desfecho=visto.get("desfecho"))
    depois = tentativas()
    exigir("nada fica escrito", depois == antes, "a loja de ensaio ficou com uma tentativa nova", antes=antes, depois=depois)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("canais: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_canais()\n")
    partes = f"NODE_DOS_CANAIS = {ascii(NODE)}\n" + MEDICAO
    return texto.replace(conversa.ANCORA, partes + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
