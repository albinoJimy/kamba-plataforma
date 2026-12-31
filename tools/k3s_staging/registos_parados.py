"""Os recursos sem loja e os registos que o dono largou, em `staging` (KAM-537, pontos a e b).

Ferramenta de medicao, nao gate: usa o guiao da `loja-no-primeiro-passo`, com os mesmos registos ficticios. Corre no Pod do
`onboarding-lote`, com o codigo instalado e as chaves que ele ja tem:

1. o lote instalado diz que procura os recursos sem loja, e quando leu cada lista inteira pela ultima vez;
2. compara-se agora, com o LiteLLM, o Chatwoot e os dois projectos do Doppler **verdadeiros**: as quatro listas leem-se inteiras;
3. cria-se uma chave de modelo e um segredo sem loja: contam os dois, e apagam-se logo;
4. o lote faz nascer uma loja ficticia. Com a data recuada 15 dias e o aviso dado ha tres, o registo fecha, e o lote apaga a
   chave, a conta e os segredos dela;
5. outros registos ficticios: com 13 dias nenhum fecha, com 12 sai o aviso, e quem espera vez na Meta nunca fecha.

**Limites.** O fecho corre so sobre os registos desta medicao, pelos ids: nenhum registo verdadeiro muda, e a
`KAMBA_ABANDONO_DOS_REGISTOS` fica desligada. Os dias e o aviso dado escrevem-se a mao, porque ninguem espera duas semanas; o
SMS nao sai. Uma conta do Chatwoot sem loja nao se cria: conta-se no ensaio, em `packages/core-ts/tests_bd/orfaos.bd.test.ts`.

**O que sai para o relatorio.** Contagens e codigos. Nem o id de uma loja verdadeira, nem um nome, nem um segredo.

`python -m k3s_staging --root .. registos-parados --ambiente staging --ssh <destino> --chave <chave>`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, loja_no_primeiro_passo, valores

#: No `onboarding-lote`. Um pedido de cada vez: `metricas`, `comparar` (com uma loja inventada), `onde` (o que uma loja tem la fora) ou `fechar`.
NODE = r"""
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const pedido = JSON.parse(texto);
const raiz = process.cwd();
const fonte = (c) => import(raiz + c);
const dizer = (o) => process.stdout.write('\n' + JSON.stringify(o) + '\n');
if (pedido.fazer === 'metricas') {
  const r = await fetch('http://127.0.0.1:' + process.env.LOTE_PORT + '/metrics');
  const linhas = (await r.text()).split('\n').filter((l) => l.startsWith('recursos_orfaos'));
  dizer(Object.fromEntries(linhas.map((l) => [l.slice(0, l.lastIndexOf(' ')), Number(l.slice(l.lastIndexOf(' ') + 1))])));
  process.exit(0);
}
const { opcoesDoConjunto } = await fonte('/services/onboarding-web/src/lote/processo.ts');
const { createRequire } = await import('node:module');
const pg = createRequire(raiz + '/services/onboarding-web/src/lote.ts')('pg');
const lote = new pg.Pool({ ...opcoesDoConjunto(process.env.KAMBA_LOTE_DB_URL ?? '', 'lote'), application_name: 'medicao-kam-537', max: 2 });
try {
  if (pedido.fazer === 'fechar') {
    const { abandonarParados } = await fonte('/services/onboarding-web/src/lote/documentos/abandono.ts');
    if (!Array.isArray(pedido.so) || pedido.so.length === 0) throw new Error('sem ids');
    dizer(await abandonarParados(lote, { so: pedido.so }));
  } else {
    const { portasDoProvisionamento } = await fonte('/services/onboarding-web/src/lote/provisionamento.ts');
    const { procurarOrfaos, refDaChaveDoTenant } = await fonte('/packages/core-ts/src/provisioning/index.ts');
    const { EnvSecretProvider, cofreDeEscritaDoAtendimento } = await fonte('/packages/core-ts/src/secrets/index.ts');
    const base = new EnvSecretProvider({ ambiente: 'staging' });
    const atendimento = await cofreDeEscritaDoAtendimento({ base, env: process.env });
    const portas = await portasDoProvisionamento({ base, env: process.env, atendimento, log: { info() {}, warn() {} } });
    if (typeof portas === 'string') throw new Error(portas);
    if (pedido.fazer === 'onde') {
      const { rows } = await lote.query("SELECT account_id::int AS conta FROM platform.handoff_accounts WHERE provedor = 'chatwoot'");
      const visto = {};
      for (const [r, ler] of Object.entries(portas.fontesDosOrfaos)) visto[r] = (await ler(rows.map((l) => l.conta))).filter((x) => x.tenantId === pedido.loja).length;
      dizer(visto);
    } else {
    const contar = async () => Object.fromEntries(Object.entries(await procurarOrfaos({ sql: lote, fontes: portas.fontesDosOrfaos }))
      .map(([r, v]) => [r, 'falha' in v ? v.falha : v.orfaos.length]));
    const saida = { antes: await contar() };
    const loja = pedido.inventada;
    try {
      const { randomBytes } = await import('node:crypto');
      const valor = 'sk-' + randomBytes(24).toString('hex');
      await portas.cofreDeChaves.gravar(refDaChaveDoTenant(loja), valor);
      await portas.chaveDeLlm.criar({ alias: 'tenant-' + loja, orcamento: 0.01, valor });
      saida.com_a_inventada = await contar();
    } finally {
      const feitos = await Promise.allSettled([portas.chaveDeLlm.revogarDoTenant(loja), portas.cofreDeChaves.apagar(refDaChaveDoTenant(loja))]);
      saida.apagadas = feitos.every((f) => f.status === 'fulfilled');
    }
    saida.depois = await contar();
    dizer(saida);
    }
  }
} catch (e) {
  dizer({ erro: String(e?.motivo ?? e?.code ?? e?.name ?? 'Error') });
} finally {
  await lote.end();
}
"""

MEDICAO = r'''
RECURSOS = ("chave_llm", "conta_atendimento", "segredo_llm", "segredo_atendimento")


def no_lote(**pedido):
    feito = no_pod("onboarding-lote", NODE_DOS_PARADOS, json.dumps(pedido))
    try:
        return json.loads(feito.stdout.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise Falhou("o onboarding-lote nao respondeu ao pedido '%s' (codigo %d)" % (pedido["fazer"], feito.returncode))


def recuar(onboarding, dias, aviso_ha=None):
    """O registo parado ha `dias`, e o aviso dado ha `aviso_ha`. A base nao deixa escrever a hora da fase: so sem os *triggers*."""
    aviso = "" if aviso_ha is None else (
        "INSERT INTO platform.onboarding_aviso (onboarding_id, tenant_id, aviso, criado_at, enviado_at) SELECT id, tenant_id, 'vai_fechar', "
        "now() - interval '%d days', now() - interval '%d days' FROM platform.onboarding_case WHERE id = '%s';" % (aviso_ha, aviso_ha, onboarding))
    sql("/*q:recuar*/ BEGIN; SET LOCAL session_replication_role = replica; UPDATE platform.onboarding_case "
        "SET fase_at = now() - interval '%d days' WHERE id = '%s' AND nome_negocio LIKE '%s %%'; %s COMMIT;" % (dias, onboarding, LOJA_DA_MEDICAO, aviso))


def parado(rotulo, fase, dias, aviso_ha=None):
    """Um registo sem loja, sem documentos e sem nada criado. Uma categoria permitida: outra abria um caso, e a vez passava a ser nossa."""
    marca = "medicao-537-%s-%s" % (rotulo, TRACO)
    onboarding = um("""/*q:parado*/ INSERT INTO platform.onboarding_case (fase, origem, nome_negocio, categoria_declarada, nif_enc, nif_hmac, phone_enc, phone_hmac)
        VALUES ('%(f)s', 'convite', '%(loja)s %(r)s', 'moda', decode(md5('%(m)s'), 'hex'), sha256('%(m)s'), decode(md5('%(m)s'), 'hex'), sha256('t%(m)s'))
        RETURNING id;""" % {"f": fase, "loja": LOJA_DA_MEDICAO, "r": rotulo, "m": marca})
    recuar(onboarding, dias, aviso_ha)
    return onboarding


def fase_de(onboarding):
    return um("/*q:fase_de*/ SELECT fase FROM platform.onboarding_case WHERE id = '%s';" % onboarding)


def apagar_os_avisos():
    sql("/*q:apagar_os_avisos*/ DELETE FROM platform.onboarding_aviso WHERE onboarding_id IN "
        "(SELECT id FROM platform.onboarding_case WHERE nome_negocio LIKE '%s %%');" % LOJA_DA_MEDICAO)


def medir_os_recursos():
    visto = no_lote(fazer="metricas")
    lidos = [visto.get('recursos_orfaos_lido_timestamp_seconds{recurso="%s"}' % r, 0) for r in RECURSOS]
    emitir("o lote instalado ja leu as quatro listas", visto.get("recursos_orfaos_ligado") == 1 and min(lidos) > 0, visto=visto)
    inventada = str(uuid.uuid4())
    # Dito antes de criar: se o Pod morrer a meio, e por aqui que se acham a chave e o segredo que ficaram.
    emitir("a loja inventada", True, tenant_id=inventada)
    visto = no_lote(fazer="comparar", inventada=inventada)
    exigir("a comparacao correu", "erro" not in visto, "parou a meio", visto=visto)
    antes, com, depois = visto["antes"], visto["com_a_inventada"], visto["depois"]
    exigir("as quatro listas leem-se inteiras", all(isinstance(antes[r], int) for r in RECURSOS), "uma lista nao se leu", visto=antes)
    exigir("a chave e o segredo sem loja contam", all(com[r] == antes[r] + (1 if r in ("chave_llm", "segredo_llm") else 0) for r in RECURSOS),
           "a contagem nao subiu so nesses dois", antes=antes, com=com)
    exigir("e apagados deixam de contar", visto["apagadas"] and depois == antes, "sobrou alguma coisa", depois=depois)


def medir_o_abandono():
    nascida = registo("largada", "provisionando", "falhado", 1, "-1 hour")
    feitos = "chave_llm=concluido conta_atendimento=concluido entitlements=concluido tenant_e_caso=concluido"
    inteira = ["aguarda_es", "onboarding", "t", "t", feitos]
    esperar(lambda: como_esta(nascida) == inteira, ESPERA_DA_SAGA)
    exigir("o lote fez nascer a loja ficticia", como_esta(nascida) == inteira, "nao nasceu", visto=como_esta(nascida))
    loja = um("/*q:loja_da_nascida*/ SELECT tenant_id FROM platform.onboarding_case WHERE id = '%s';" % nascida)
    visto = no_lote(fazer="onde", loja=loja)
    exigir("e la fora ve-se a chave, a conta e os segredos dela", set(visto) == set(RECURSOS) and min(visto.values()) > 0, "falta algum", visto=visto)
    recuar(nascida, 15, 3)
    # Nunca em `kyc_pendente`: ai a conta recomeca no dia em que se publicam os contratos, e esse dia nao e desta medicao.
    fecham = [nascida, parado("sem telefone", "otp_pendente", 15), parado("a meio", "aguarda_catalogo", 15, 3)]
    ficam = {parado("treze", "aguarda_es", 13, 2): "aguarda_es", parado("treze sem telefone", "otp_pendente", 13): "otp_pendente",
             parado("na fila", "lista_espera", 60, 30): "lista_espera", parado("sem aviso entregue", "aguarda_es", 60): "aguarda_es"}
    visto = no_lote(fazer="fechar", so=fecham + list(ficam))
    apagar_os_avisos()
    exigir("fecham os de 15 dias avisados, e o de 60 leva o aviso", visto == {"avisados": 1, "abandonados": 3, "falhados": 0}, "outra conta", visto=visto)
    fases = [fase_de(x) for x in fecham] + [fase_de(x) for x in ficam]
    exigir("os outros ficam onde estavam", fases == ["abandonado"] * 3 + list(ficam.values()), "um mudou de fase", fases=fases)
    esperar(lambda: set(como_esta(nascida)[4].split(" ")) == {p.split("=")[0] + "=compensado" for p in feitos.split(" ")}, ESPERA_DA_SAGA)
    visto = como_esta(nascida)
    exigir("o lote apagou o que tinha criado", visto[2:4] == ["f", "f"] and visto[4].count("=compensado") == 4, "falta desfazer", visto=visto)
    # O Chatwoot apaga a conta por uma tarefa dele, depois de responder.
    esperar(lambda: max(no_lote(fazer="onde", loja=loja).values()) == 0, ESPERA_DO_LOTE)
    visto = no_lote(fazer="onde", loja=loja)
    exigir("e la fora ja nao ha nada dela", visto == dict.fromkeys(RECURSOS, 0), "sobrou alguma coisa", visto=visto)


def medir_os_parados():
    fechar_os_ficticios()
    try:
        medir_os_recursos()
        medir_o_abandono()
    finally:
        with a_repor():
            fechar_os_ficticios()
            esperar(lambda: por_desfazer() == "0", ESPERA_DA_SAGA)
            restam = por_desfazer()
            apagar_os_avisos()
            emitir("a limpeza", restam == "0", passos_por_desfazer=restam)
            if restam != "0":
                raise Falhou("o lote ainda nao apagou a loja ficticia: volta a tentar sozinho, e ve-se em `saga_lojas_paradas`")
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str]) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("registos-parados: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_os_parados()\n")
    nosso = f"import uuid\nNODE_DOS_PARADOS = {ascii(NODE)}\n" + loja_no_primeiro_passo.MEDICAO + MEDICAO
    return texto.replace(conversa.ANCORA, nosso + "\n\n" + conversa.ANCORA)


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`)."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao), tempo=jornada.TEMPO_DO_GUIAO)
