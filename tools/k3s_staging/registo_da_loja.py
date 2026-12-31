"""O registo de uma loja nova em `staging` (KAM-531, 538, 545, 551, 552, 595, 615 e 616): os documentos, a decisao e o que o dono fica a saber.

Ferramenta de medicao, nao gate: reusa o guiao do G2, sem abrir conversa nenhuma. Quatro registos ficticios, pela pagina
verdadeira do Pod do `onboarding-web`, com documentos desenhados aqui:

1. o **certo** passa a leitura, aceita os contratos e aprova-se sozinho;
2. o **duvidoso** traz o cartao do NIF com outro numero, e vai a uma pessoa;
3. o **ilegivel** pede outra fotografia; antes, um ficheiro com o `EICAR` pára no antivirus verdadeiro;
4. o **recusado** tem uma categoria que a KAMBA nao aceita: recusa-se sozinho e o dono recorre.

Se a loja do **certo** nascer sozinha, o que pede o atendimento configurado (KAM-448), le-se tambem por onde ela recebe: a conta
vazia que o lote lhe da, a faixa do painel que diz que a loja nao recebe, e a faixa a sair quando o dono liga o dinheiro.
Le-se tambem a faixa que diz que falta o ponto de levantamento, e o dono, com o numero da loja, escreve a conta bancaria e
confirma-a com o codigo do SMS. A seguir muda de numero duas vezes, uma ao fim das 72 horas, que se recuam, e outra com o
codigo do numero antigo: so o ultimo numero entra, e os avisos por SMS vao atras dele: um
pedido a espera, escrito a mao, da um SMS para esse numero, e a seguir cancela-se. **A loja nao abre a serio:** para isso
e preciso um numero na Meta. Durante essa parte a fase `activo` e o guia do numero escrevem-se a mao, e voltam atras logo a
seguir. O contacto do dono, que so nasce quando a loja abre, escreve-se tambem a mao, e fica: e de uma loja que a seguir se
desfaz.

**Nao sai SMS pago nenhum.** Os telefones sao inventados e estao fora da lista autorizada, e a medicao pára se nao estiverem:
o que se mede e o aviso escrito e aceite pelo fornecedor falso, nunca a chegada. O codigo tira-se do resumo guardado, dentro
do Pod.

**O que se escreve a mao, e a saida di-lo com `fase_escrita_a_mao`:** `aguarda_es` (se a loja nao nascer sozinha),
`activo`, `abandonado` e `cancelado`. Prova-se o que o dono le e recebe nessas fases, e nao como se la chega.

**`--com-pessoa`** espera pelas decisoes na consola (`docs/runbooks/registo-por-decidir.md`): cinco comandos, de duas pessoas
com chave de `documentos`. Sem ele ficam por medir a decisao, o `pedir_info` e o `recurso_decidido`, e a saida di-lo.

**Antes:** o KAM-444 instalado e os quatro contratos em vigor (`docs/runbooks/publicar-contratos.md`). Sem eles pára antes de
criar registos.

**O que fica em `staging`.** Os registos `Medicao KAM-531 ...` ficam `cancelado`, `abandonado` ou `rejeitado`: a base nao deixa
apagar um aceite nem uma decisao. A limpeza do lote apaga os documentos ao fim do prazo de guarda, e o que a loja aprovada
tiver criado desfaz-se sozinho. Uma corrida morta a meio fecha-se correndo a medicao outra vez.

`python -m k3s_staging --root .. registo-da-loja --ambiente staging --ssh <destino> --chave <chave> [--com-pessoa]`.
"""

from __future__ import annotations

from pathlib import Path

from . import aplicar, conversa, jornada, valores

TEMPO_S, TEMPO_COM_PESSOA_S = 2400, 9000

#: No `onboarding-web`: fala com a pagina como o navegador do dono. O que sai daqui fica no guiao, e nunca se imprime.
NODE = r"""
import { createHash, createHmac, randomBytes } from 'node:crypto';
let texto = '';
for await (const pedaco of process.stdin) texto += pedaco;
const p = JSON.parse(texto);
const { DEFAULT_PORT } = await import(process.cwd() + '/services/onboarding-web/src/meta.ts');
const base = 'http://127.0.0.1:' + (process.env.PORT || DEFAULT_PORT);
const chave = (nome) => Buffer.from(process.env[nome] ?? '', 'base64');
const pedir = async (metodo, caminho, corpo, extra = {}) => {
  const r = await fetch(base + caminho, { method: metodo, body: corpo, signal: AbortSignal.timeout(150_000),
    headers: { 'x-forwarded-for': p.rede + ', ' + p.rede, ...extra } });
  const lido = await r.text();
  let json = null;
  try { json = JSON.parse(lido); } catch {}
  return { estado: r.status, json, texto: lido, cookie: (r.headers.get('set-cookie') ?? '').split(';')[0] };
};
const JSON_ = { 'content-type': 'application/json' };
// O que o navegador faz antes de enviar: o tempo minimo de preenchimento e a prova de trabalho.
const comProva = async (caminho, destino, corpo) => {
  const pagina = await pedir('GET', caminho);
  const visto = /data-desafio="([^"]+)" data-dificuldade="(\d+)"/.exec(pagina.texto);
  if (visto === null) return { estado: pagina.estado, json: null };
  await new Promise((r) => setTimeout(r, 3_100));
  const prefixo = createHash('sha256').update('kamba/onboarding/pow-prova/v1\0' + visto[1] + '\0');
  let n = 0;
  while (Math.clz32(prefixo.copy().update(String(n)).digest().readUInt32BE()) < Number(visto[2])) n += 1;
  return pedir('POST', destino, JSON.stringify(corpo({ desafio: visto[1], solucao: String(n), honeypot: '' })), JSON_);
};
let saida;
if (p.op === 'autorizado') {
  const lista = (process.env.KAMBA_SECRET_SMS_DESTINOS_AUTORIZADOS ?? '').split(/[\s,;]+/).map((n) => n.replace(/\D/g, '').slice(-9));
  saida = { autorizado: p.telefones.some((t) => lista.includes(t.slice(-9))) };
} else if (p.op === 'voltar') {
  saida = await comProva('/entrar/voltar', '/api/voltar', (prova) => ({ nif: p.nif, ...prova }));
} else if (p.op === 'registar') {
  const corpo = Buffer.from('convite.' + (Math.floor(Date.now() / 1000) + 3600) + '.' + randomBytes(8).toString('base64url'));
  const assinatura = createHmac('sha256', chave('KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA'))
    .update('kamba/onboarding/entrar/v1\0').update(corpo).digest('base64url');
  const token = corpo.toString('base64url') + '.' + assinatura;
  saida = await comProva('/entrar?c=' + token, '/api/registo', (prova) => ({ token, nome_negocio: p.nome, categoria: p.categoria, nif: p.nif,
    telefone: p.telefone, chave: randomBytes(12).toString('hex'), ...prova }));
} else if (p.op === 'codigo') {
  let codigo = null;
  for (let n = 0; n < 1e6 && codigo === null; n += 1) {
    const c = String(n).padStart(6, '0');
    if (createHmac('sha256', chave('KAMBA_SECRET_PEPPER_ONBOARDING_IDENT')).update('kamba/onboarding/otp/v1\0' + p.registo + '\0' + c)
      .digest('hex') === p.guardado) codigo = c;
  }
  saida = { codigo };
} else {
  const corpo = p.ficheiro === undefined ? (p.corpo === undefined ? undefined : JSON.stringify(p.corpo)) : Buffer.from(p.ficheiro, 'base64');
  saida = await pedir(p.metodo, p.caminho, corpo,
    { cookie: p.cookie, ...(p.chave === undefined ? {} : { 'idempotency-key': p.chave }),
      ...(corpo === undefined ? {} : p.ficheiro === undefined ? JSON_ : { 'content-type': 'application/octet-stream' }) });
}
// Da faixa so sai se la esta e se fala do dinheiro: a pagina leva o nome da loja.
if (p.faixa === true) {
  const faixa = /<p class="aviso" data-receber="sem_meio">(.*?)<\/p>/s.exec(saida.texto ?? '');
  saida.faixa = faixa !== null;
  saida.dinheiro = faixa !== null && faixa[1].includes('href="/painel/definicoes"');
}
// So o que se conta: a faixa do ponto, e o pedido de codigo que a pagina da conta mostra.
if (p.marcas === true) {
  const texto = saida.texto ?? '';
  saida.semPonto = texto.includes('data-vender="sem_ponto"');
  saida.porSms = texto.includes('data-codigo="sms"');
  saida.pedido = /name="pedido" value="([0-9a-f-]{36})"/.exec(texto)?.[1] ?? null;
}
// Se a pagina traz cada um destes pedacos: a pergunta vai, e a pagina nao vem.
if (p.contem !== undefined) saida.contem = p.contem.map((pedaco) => (saida.texto ?? '').includes(pedaco));
delete saida.texto;
process.stdout.write('\n' + JSON.stringify(saida) + '\n');
"""

#: No `onboarding-lote`: uma volta dos SMS ao dono, so para a loja dada e ao meio-dia de amanha. Diz a qual dos numeros dados foi
#: cada SMS, pela posicao na lista: nenhum numero sai daqui. A loja nao se procura na lista do lote, porque nao esta aberta.
NODE_DO_AVISO = r"""
import pg from 'pg';
const { lerConfiguracao, opcoesDoConjunto, smsAoDono } = await import(process.cwd() + '/src/lote/processo.ts');
const { MetricasDoSms, voltaDoSmsAoDono } = await import('@kamba/core-ts/avisos');
const { destinoCorresponde } = await import('@kamba/core-ts/sms');
const { tenant, numeros } = JSON.parse(process.env.KAMBA_ENSAIO);
const config = lerConfiguracao(process.env);
const app = new pg.Pool(opcoesDoConjunto(config.urlDaApp, 'app'));
const foram = [], ditos = [];
try {
  const o = await smsAoDono({ lote: app, app, ambiente: config.ambiente, env: process.env, metricas: new MetricasDoSms(),
    log: { error: (c) => ditos.push(c.outcome) } });
  let volta = null;
  if (o !== null) {
    const sms = { nome: o.sms.nome, send: (destino, ...resto) => {
      foram.push(numeros.findIndex((n) => destinoCorresponde(destino.hmac, n, [o.pepper])));
      return o.sms.send(destino, ...resto);
    } };
    const agora = new Date(new Date(Date.now() + 86400000).toISOString().slice(0, 10) + 'T11:00:00.000Z');
    volta = await voltaDoSmsAoDono({ ...o, sms, lote: { query: async () => ({ rows: [{ tenant_id: tenant }] }) }, agora: () => agora });
  }
  console.log(JSON.stringify({ ligado: o !== null, foram, volta, ditos }));
} finally {
  await app.end();
}
"""

MEDICAO = r'''
import base64, re

LOJA_DA_MEDICAO = "Medicao KAM-531"
TIPOS = ("nif", "alvara", "bi", "banco")
PAGINAS_COM_A_FAIXA = ("/painel/canal", "/painel/encomendas")
#: O lote passa de minuto a minuto; cinco voltas (*proposta*).
ESPERA_DO_LOTE = 300
#: Por cada comando pedido a uma pessoa (*proposta*).
ESPERA_DA_PESSOA = 1500
#: Tres voltas do lote para a loja nascer sozinha (*proposta*).
ESPERA_DA_SAGA = 180
#: O mesmo telefone so recebe outro codigo um minuto depois do anterior.
ESPERA_DO_CODIGO = 120
EICAR = b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-" + b"ANTIVIRUS-TEST-FILE!$H+H*"


def exigir(rotulo, ok, motivo, **visto):
    emitir(rotulo, ok, **visto)
    if not ok:
        raise Falhou("'%s': %s" % (rotulo, motivo))


def folha(linhas, semente, anexo=b""):
    """Um PDF com texto, sem biblioteca nenhuma: o no so tem o Python dele. A `semente` faz de cada um um ficheiro diferente."""
    corpo = b"BT /F 14 Tf 60 780 Td " + b"".join(b"(%s) Tj 0 -60 Td " % x.encode("ascii") for x in linhas) + b"ET"
    fluxo = b"<</Length %d>>stream\n%s\nendstream endobj\n"
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F 5 0 R>>>>>>endobj\n"
            b"4 0 obj" + fluxo % (len(corpo), corpo)
            + b"5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj\n6 0 obj<</Title(%d)>>endobj\n" % semente
            + (b"7 0 obj" + fluxo % (len(anexo), anexo) if anexo else b"")
            + b"trailer<</Root 1 0 R/Info 6 0 R/Size 8>>\n%%EOF\n")


def iban_ficticio():
    conta = "099969898121028950316"  # O banco 0999 e inventado; estes algarismos leem-se com 0,95 de confianca, e a regra pede 0,90
    numero = int("".join(str(int(c, 36)) for c in conta + "AO00"))
    return " ".join(re.findall(".{1,4}", "AO%02d%s" % (98 - numero % 97, conta)))


class Registo:
    """O dono de uma loja ficticia, no navegador dele."""

    def __init__(self, rotulo, categoria):
        semente = secrets.randbelow(10 ** 6)
        self.semente, self.rotulo, self.categoria, self.cookie, self.id = semente, rotulo, categoria, "", ""
        self.nome = "%s %s %s" % (LOJA_DA_MEDICAO, rotulo, TRACO)
        self.nif, self.telefone = "5000%06d" % semente, "+244900%06d" % semente
        self.rede = "10.%d.%d.7" % (secrets.randbelow(250), secrets.randbelow(250))

    def no_web(self, **pedido):
        feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-web", "-c", "onboarding-web", "--",
                        *(ESPEC["lancador"] + ["/bin/sh", "-c", NA_PASTA, NODE_DO_REGISTO]),
                        entrada=json.dumps(dict(pedido, rede=self.rede)), tempo=200)
        try:
            return json.loads(feito.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Falhou("o onboarding-web nao respondeu ao '%s' (codigo %d)" % (pedido["op"], feito.returncode))

    def pedir(self, metodo, caminho, **corpo):
        feito = self.no_web(op="pedir", metodo=metodo, caminho=caminho, cookie=self.cookie, **corpo)
        if feito["estado"] != 200 or feito["json"] is None:
            raise Falhou("a pagina respondeu %s a %s" % (feito["estado"], caminho))
        return feito

    def codigo(self):
        """O do SMS, tirado do resumo guardado: nao ha telefone que o receba."""
        por_usar = lambda: um("/*q:codigo_do_registo*/ SELECT codigo_hmac FROM platform.onboarding_otp WHERE onboarding_id = '%s' "
                              "AND usado_at IS NULL;" % self.id)
        certo = self.no_web(op="codigo", registo=self.id, guardado=esperar(por_usar, 30))["codigo"]
        if certo is None:
            raise Falhou("o codigo do '%s' nao se achou" % self.rotulo)
        return certo

    def registar(self):
        feito = self.no_web(op="registar", nome=self.nome, categoria=self.categoria, nif=self.nif, telefone=self.telefone)
        if feito["estado"] != 200 or not (feito["json"] or {}).get("referencia"):
            raise Falhou("o registo '%s' nao entrou (%s, %s)" % (self.rotulo, feito["estado"], (feito["json"] or {}).get("erro")))
        self.id = um("/*q:registo_da_medicao*/ SELECT id FROM platform.onboarding_case WHERE nome_negocio = '%s';" % self.nome)
        r = self.pedir("POST", "/api/otp/verificar", corpo={"referencia": feito["json"]["referencia"], "codigo": self.codigo()})
        exigir("registo aberto: " + self.rotulo, r["json"].get("veredicto") == "acertou" and bool(r["cookie"]), "o codigo nao serviu",
               onboarding_id=self.id)
        self.cookie = r["cookie"]
        return self

    def voltar(self):
        """A sessao do registo acaba com a troca de numero: volta-se com o NIF, e o codigo vai para o numero novo."""
        self.passa_a_hora()
        feito = self.no_web(op="voltar", nif=self.nif)
        if feito["estado"] != 200:
            raise Falhou("a pagina de voltar respondeu %s" % feito["estado"])
        feito = self.no_web(op="pedir", metodo="POST", caminho="/api/voltar/codigo", corpo={"referencia": feito["json"]["referencia"], "codigo": self.codigo()})
        exigir("volta com o NIF e o numero novo", feito["json"] == {"certo": True} and bool(feito["cookie"]), "nao deu sessao", estado=feito["estado"])
        self.cookie = feito["cookie"]

    def papel(self, tipo, vez=0, **trocas):
        dono = "RITA MANUEL DOS SANTOS"
        campos = {
            "nif": {"NIF": self.nif, "NOME": dono},
            "alvara": {"FIRMA": "LOJA DA RITA", "TITULAR": dono, "NIF": self.nif, "ACTIVIDADE": "COMERCIO GERAL", "VALIDADE": "31/12/2099"},
            "bi": {"NOME": dono, "BILHETE DE IDENTIDADE": "004512876LA041"},
            "banco": {"TITULAR": dono, "IBAN": iban_ficticio()},
        }[tipo]
        linhas = ["%s: %s" % par for par in dict(campos, **trocas).items()]
        return folha(linhas, self.semente * 100 + vez * 10 + TIPOS.index(tipo))

    def enviar(self, tipo, ficheiro):
        return self.pedir("POST", "/api/documentos/" + tipo, ficheiro=base64.b64encode(ficheiro).decode())["json"]

    def estado(self):
        return self.pedir("GET", "/api/documentos")["json"]

    def ate(self, etapa, segundos=ESPERA_DO_LOTE):
        esperar(lambda: self.estado()["etapa"] == etapa, segundos)
        visto = self.estado()
        exigir("%s: a pagina diz %s" % (self.rotulo, etapa), visto["etapa"] == etapa, "diz outra coisa", visto=visto["etapa"],
               marcas=self.marcas())
        return visto

    def marcas(self):
        return um("/*q:marcas_do_registo*/ SELECT coalesce(string_agg(doc_tipo || ':' || resultado || ':' || flags::text, ' ' ORDER BY criado_at), '') "
                  "FROM platform.kyc_check WHERE onboarding_id = '%s';" % self.id)

    def fase(self):
        return um("/*q:fase_do_registo*/ SELECT fase FROM platform.onboarding_case WHERE id = '%s';" % self.id)

    def avisos(self):
        return [l[0] for l in sql("/*q:avisos_do_registo*/ SELECT aviso FROM platform.onboarding_aviso WHERE onboarding_id = '%s' "
                                  "AND enviado_at IS NOT NULL ORDER BY criado_at;" % self.id)]

    def avisado(self, aviso):
        esperar(lambda: aviso in self.avisos(), ESPERA_DO_LOTE)
        exigir("%s: aviso %s, pelo fornecedor falso" % (self.rotulo, aviso), self.avisos().count(aviso) == 1, "nao saiu, ou saiu repetido",
               avisos=self.avisos())

    def caso(self):
        return um("/*q:caso_do_registo*/ SELECT id FROM platform.review_case WHERE onboarding_id = '%s' ORDER BY fila_at DESC LIMIT 1;" % self.id)

    def razao(self):
        """O que a consola mostra a quem decide: so codigos."""
        return um("/*q:razao_do_caso*/ SELECT motivo_interno FROM platform.review_case WHERE id = '%s';" % self.caso())

    def por_a_fase(self, fase):
        sql("/*q:por_a_fase*/ UPDATE platform.onboarding_case SET fase = '%s' WHERE id = '%s';" % (fase, self.id))
        emitir("%s: fase %s" % (self.rotulo, fase), True, fase_escrita_a_mao=True)

    def entrar_no_painel(self):
        """Pela porta do painel, com o telefone do registo. A pagina responde o mesmo quer mande o codigo quer nao: pede-se outra vez."""
        def vivo():
            return um("/*q:codigo_vivo*/ SELECT codigo_hmac FROM platform.onboarding_otp WHERE onboarding_id = '%s' AND usado_at IS NULL "
                      "AND expira_at > now();" % self.id)
        self.passa_a_hora()
        fim = time.monotonic() + ESPERA_DO_CODIGO
        while True:
            referencia = self.pedir("POST", "/painel/codigo", corpo={"telefone": self.telefone})["json"]["referencia"]
            if esperar(vivo, 25) or time.monotonic() >= fim:
                break
        r = self.pedir("POST", "/painel/verificar", corpo={"referencia": referencia, "codigo": self.codigo()})
        exigir("%s: o painel abre" % self.rotulo, bool(r["cookie"]), "nao deu sessao")
        return r["cookie"]

    def passa_a_hora(self):
        """Tres codigos por hora para cada telefone, e um por minuto. So os telefones deste dono, que sao inventados."""
        sql("/*q:passa_a_hora*/ DELETE FROM platform.onboarding_contador WHERE chave IN (SELECT 'otp:envios:' || encode(phone_hmac, 'hex') "
            "FROM platform.onboarding_case WHERE id = '%s' UNION SELECT 'otp:envios:' || t.telefone_hmac FROM platform.owner_phone_changes t "
            "JOIN platform.onboarding_case c ON c.tenant_id = t.tenant_id WHERE c.id = '%s');" % (self.id, self.id))

    def codigo_de(self, linha):
        """O codigo de um SMS, tirado do `(a que se prende, o resumo)` que a base guarda."""
        certo = self.no_web(op="codigo", registo=linha[0], guardado=linha[1])["codigo"]
        if certo is None:
            raise Falhou("o codigo do '%s' nao se achou" % self.rotulo)
        return certo

    def faixa(self, painel, caminho):
        """`(ve a faixa, ela fala do dinheiro)`."""
        r = self.no_web(op="pedir", metodo="GET", caminho=caminho, cookie=painel, faixa=True)
        if r["estado"] != 200:
            raise Falhou("o painel respondeu %s a %s" % (r["estado"], caminho))
        return r["faixa"], r["dinheiro"]

    def passos(self):
        """Onde o nascimento da loja esta: o passo, o estado e o codigo do erro, que e um nome nosso."""
        return um("/*q:passos_da_loja_nova*/ SELECT coalesce(string_agg(concat_ws(':', step, status, error_code), ' ' ORDER BY step), '') "
                  "FROM platform.provisioning_step WHERE onboarding_id = '%s';" % self.id)

    def conta(self):
        """A conta manual da loja: o estado, e se ja traz algum dado. Nunca o dado."""
        return sql("/*q:conta_da_loja_nova*/ SELECT a.estado, (a.banco IS NOT NULL OR a.titular IS NOT NULL OR a.iban IS NOT NULL OR "
                   "coalesce(btrim(a.manual_instrucoes), '') <> '')::text FROM platform.payment_accounts a JOIN platform.onboarding_case c "
                   "ON c.tenant_id = a.tenant_id WHERE c.id = '%s' AND a.provider = 'manual';" % self.id)


def por_onde_recebe(dono):
    """KAM-595: a loja que nasceu sozinha traz a conta vazia, o painel avisa que nao recebe, e o dinheiro ligado cala o aviso."""
    conta = esperar(dono.conta, ESPERA_DO_LOTE)
    exigir("a loja nasceu com a conta para receber, vazia", conta == [["ativo", "false"]], "nao nasceu assim", conta=conta)
    painel = dono.entrar_no_painel()
    for pagina in PAGINAS_COM_A_FAIXA:
        visto = dono.faixa(painel, pagina)
        exigir("a faixa em " + pagina, visto == (True, True), "nao aparece, ou nao diz que pode ligar o dinheiro", faixa_e_dinheiro=visto)
    r = dono.no_web(op="pedir", metodo="PATCH", caminho="/painel/definicoes/pagamento.numerario_loja", cookie=painel,
                    corpo={"valor": True, "versao": 0}, chave="medicao-%s" % secrets.token_hex(8))
    exigir("o dono liga o dinheiro na loja", r["estado"] == 200, "o painel recusou", estado=r["estado"])
    for pagina in PAGINAS_COM_A_FAIXA:
        exigir("com o dinheiro ligado, sem faixa em " + pagina, dono.faixa(painel, pagina) == (False, False), "a faixa ficou")
        r = dono.no_web(op="pedir", metodo="GET", caminho=pagina, cookie=painel, marcas=True)
        exigir("falta o ponto de levantamento, em " + pagina, r["semPonto"], "a pagina nao o diz")  # KAM-615
    try:
        conta_por_sms(dono, painel)
        mudar_de_numero(dono, painel)
    finally:
        with a_repor():
            sql("/*q:sem_o_guia*/ DELETE FROM platform.onboarding_guia WHERE onboarding_id = '%s';" % dono.id)
            dono.por_a_fase("aguarda_es")


def conta_por_sms(dono, painel):
    """KAM-616: com o numero da loja, o dono escreve a conta e confirma-a com o codigo do SMS. O certo muda-a, o errado nao."""
    def pagina():
        r = dono.no_web(op="pedir", metodo="GET", caminho="/painel/conta-bancaria", cookie=painel, marcas=True)
        if r["estado"] != 200:
            raise Falhou("a pagina da conta respondeu %s" % r["estado"])
        return r

    def escrever(caminho, **corpo):
        return dono.no_web(op="pedir", metodo="POST", caminho="/painel/conta-bancaria" + caminho, cookie=painel, corpo=corpo)

    # A loja aberta e o numero conferido com a Meta, so durante esta parte.
    dono.por_a_fase("activo")
    sql("/*q:numero_conferido*/ INSERT INTO platform.onboarding_guia (onboarding_id, tenant_id, estado, numero_confirmado) "
        "SELECT id, tenant_id, 'pronto', true FROM platform.onboarding_case WHERE id = '%s';" % dono.id)
    # O contacto do dono nasce do `tenant.provisioned`, que so sai quando a loja abre: sem ele ninguem confirma a conta.
    sql("/*q:contacto_do_dono*/ INSERT INTO platform.contacts (tenant_id, papel) SELECT c.tenant_id, 'dono' FROM platform.onboarding_case c "
        "WHERE c.id = '%s' AND NOT EXISTS (SELECT 1 FROM platform.contacts k WHERE k.tenant_id = c.tenant_id AND k.papel = 'dono');" % dono.id)
    dono.passa_a_hora()
    exigir("a pagina da conta oferece o SMS", pagina()["porSms"], "manda para o WhatsApp")
    r = escrever("", banco="Banco de Ensaio", titular="Rita Manuel dos Santos", iban=iban_ficticio())
    exigir("a conta fica a espera do codigo", r["estado"] == 200 and not (r["json"] or {}).get("codigo"), "recusou, ou deu o codigo na resposta",
           estado=r["estado"], erro=(r["json"] or {}).get("erro"))
    pedido = pagina()["pedido"]
    [[guardado, numero]] = sql(
        "/*q:codigo_da_conta*/ SELECT r.sms_hmac, left(encode(c.phone_hmac, 'hex'), 16) FROM platform.payment_account_changes r "
        "JOIN platform.onboarding_case c ON c.tenant_id = r.tenant_id WHERE c.id = '%s' AND r.id = '%s';" % (dono.id, pedido))
    certo = dono.codigo_de(("conta:%s:%s" % (dono.id, numero), guardado))
    r = escrever("/confirmar", pedido=pedido, codigo="%06d" % ((int(certo) + 1) % 10 ** 6))
    exigir("um codigo errado nao muda a conta", (r["estado"], r["json"].get("erro")) == (409, "errado") and dono.conta() == [["ativo", "false"]],
           "mudou-a, ou disse outra coisa", estado=r["estado"])
    r = escrever("/confirmar", pedido=pedido, codigo=certo)
    exigir("o codigo certo muda a conta", r["estado"] == 200 and dono.conta() == [["ativo", "true"]], "nao mudou",
           estado=r["estado"], erro=(r["json"] or {}).get("erro"))


def sms_de_um_pedido(dono, numeros):
    """KAM-552: um pedido a espera do dono, com a janela fechada, da um SMS. Devolve o que o lote disse, e o estado do aviso.
    O pedido escreve-se a mao, como o aviso guardado: esta loja nao tem catalogo nem clientes."""
    loja = um("/*q:loja_do_registo*/ SELECT tenant_id FROM platform.onboarding_case WHERE id = '%s';" % dono.id)
    pedido = um("/*q:pedido_a_espera*/ WITH c AS (INSERT INTO platform.contacts (tenant_id) VALUES ('%s') RETURNING tenant_id, contact_id), "
                "o AS (INSERT INTO platform.orders_mirror (tenant_id, contact_id, intent_key, total_minor, lines_snapshot) "
                "SELECT tenant_id, contact_id, gen_random_uuid(), 100, '[]'::jsonb FROM c RETURNING tenant_id, id) "
                "INSERT INTO platform.held_notices (tenant_id, consumer, event_id, destinatario, tipo, order_id, estado, motivo) "
                "SELECT tenant_id, 'agr', gen_random_uuid(), 'dono', 'order.created', id, 'guardado', 'janela_fechada' FROM o "
                "RETURNING order_id;" % loja)
    try:
        feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/onboarding-lote", "-c", "onboarding-lote", "--",
                        *(ESPEC["lancador"] + ["/bin/sh", "-c", 'cd services/onboarding-web && KAMBA_ENSAIO="$1" exec node --input-type=module -e "$0"',
                                               NODE_DO_AVISO, json.dumps({"tenant": loja, "numeros": numeros})]), entrada="", tempo=90)
        try:
            lido = json.loads(feito.stdout.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise Falhou("o Pod do lote nao respondeu (codigo %d)" % feito.returncode)
        estados = [l[0] for l in sql("/*q:sms_do_pedido*/ SELECT estado FROM platform.owner_notices WHERE tenant_id = '%s' AND canal = 'sms' "
                                     "AND gatilho = 'avisos_por_dar';" % loja)]
        return lido, estados
    finally:
        with a_repor():
            sql("/*q:sem_o_pedido*/ BEGIN; DELETE FROM platform.held_notices WHERE tenant_id = '%(l)s' AND order_id = '%(p)s'; "
                "WITH o AS (UPDATE platform.orders_mirror SET estado = 'cancelada', version = version + 1 WHERE id = '%(p)s' RETURNING *) "
                "INSERT INTO platform.order_state_log (tenant_id, order_id, de, para, version, causa, actor_kind) "
                "SELECT tenant_id, id, 'criada', 'cancelada', version, 'cliente_cancela', 'sistema' FROM o; COMMIT;" % {"l": loja, "p": pedido})


def mudar_de_numero(dono, painel):
    """KAM-545, 551 e 552: o dono muda de numero, e so o ultimo entra e recebe os avisos por SMS."""
    def pedir(sessao, metodo, caminho, corpo=None, contem=()):
        extra = {} if corpo is None else {"corpo": corpo}
        return dono.no_web(op="pedir", metodo=metodo, caminho=caminho, cookie=sessao, contem=list(contem), **extra)

    def da_troca(sessao, telefone, **mais):
        """Pede o codigo da troca para um numero e escreve-o. `mais` vai com os dois pedidos."""
        dono.passa_a_hora()
        r = pedir(sessao, "POST", "/painel/telefone", dict(mais, telefone=telefone))
        exigir("a troca manda o codigo", r["estado"] == 200, "recusou", estado=r["estado"], erro=(r["json"] or {}).get("erro"))
        [linha] = sql("/*q:codigo_da_troca*/ SELECT t.desafio_chave, t.desafio_hmac FROM platform.owner_phone_changes t JOIN platform.onboarding_case c "
                      "ON c.tenant_id = t.tenant_id WHERE c.id = '%s' AND t.estado IN ('pedida', 'pendente');" % dono.id)
        r = pedir(sessao, "POST", "/painel/telefone/verificar", dict(mais, telefone=telefone, codigo=dono.codigo_de(linha)))
        return (r["json"] or {}).get("estado")

    def no_registo(desfecho):
        """Quantas vezes o painel escreveu este desfecho desde que a medicao comecou, em todos os Pods. O registo nao diz a loja."""
        return sum(kubectl("-n", ESPACO, "logs", pod, "-c", "onboarding-web", "--since=%ds" % (int(time.monotonic() - INICIO) + 60),
                           tempo=60).stdout.count(desfecho) for pod in pods_de("onboarding-web"))

    antigo, do_meio, novo = dono.telefone, "+244901%06d" % dono.semente, "+244902%06d" % dono.semente
    exigir("os numeros novos estao fora da lista autorizada", dono.no_web(op="autorizado", telefones=[do_meio, novo])["autorizado"] is False,
           "um SMS custava dinheiro")
    # Os avisos por SMS, ligados no numero de agora.
    dono.passa_a_hora()
    r = pedir(painel, "POST", "/painel/avisos", {"telefone": antigo})
    exigir("os avisos por SMS mandam o codigo", r["estado"] == 200, "recusou", estado=r["estado"])
    [linha] = sql("/*q:codigo_dos_avisos*/ SELECT 'sms:' || o.tenant_id, encode(o.confirmacao_hash, 'hex') FROM platform.owner_contacts o "
                  "JOIN platform.onboarding_case c ON c.tenant_id = o.tenant_id WHERE c.id = '%s' AND o.canal = 'sms';" % dono.id)
    r = pedir(painel, "POST", "/painel/avisos/confirmar", {"codigo": dono.codigo_de(linha)})
    exigir("os avisos por SMS ligam-se", r["estado"] == 200, "recusou", estado=r["estado"])

    # A primeira troca espera as 72 horas, que se recuam, e so se conclui com o numero certo.
    avisados, passados = no_registo("painel_troca_aviso_enviado"), no_registo("painel_sms_passado")
    exigir("a troca espera", da_troca(painel, do_meio) == "pendente", "nao ficou a espera")
    exigir("o numero antigo foi avisado", no_registo("painel_troca_aviso_enviado") > avisados, "o registo nao o diz")
    outra = dono.entrar_no_painel()
    r = pedir(outra, "GET", "/painel/produtos", contem=['data-troca="pendente"'])
    exigir("noutra sessao, ve-se a troca em Produtos", r["contem"] == [True], "a pagina nao a mostra", estado=r["estado"])
    r = pedir(painel, "POST", "/painel/telefone/concluir", {"telefone": do_meio})
    exigir("antes das 72 horas nao se conclui", (r["estado"], r["json"].get("erro")) == (409, "cedo"), "concluiu, ou disse outra coisa", estado=r["estado"])
    sql("/*q:passam_as_72_horas*/ UPDATE platform.owner_phone_changes SET prazo = now() - interval '1 second' WHERE estado = 'pendente' "
        "AND tenant_id = (SELECT tenant_id FROM platform.onboarding_case WHERE id = '%s');" % dono.id)
    r = pedir(painel, "POST", "/painel/telefone/concluir", {"telefone": antigo})
    exigir("com outro numero nao se conclui", (r["estado"], r["json"].get("erro")) == (409, "novo"), "concluiu, ou disse outra coisa", estado=r["estado"])
    r = pedir(painel, "POST", "/painel/telefone/concluir", {"telefone": do_meio})
    exigir("com o numero novo, conclui-se", (r["json"] or {}).get("estado") == "feita", "nao mudou", estado=r["estado"])
    exigir("as sessoes de antes acabaram", [pedir(s, "GET", "/painel/telefone")["estado"] for s in (painel, outra)] == [401, 401], "uma ainda vale")

    # A segunda: quem ainda tem o numero antigo nao espera. So agora, porque o contacto escrito a mao nao tem numero para comparar.
    dono.telefone = do_meio
    painel = dono.entrar_no_painel()
    exigir("a segunda troca espera", da_troca(painel, novo) == "pendente", "nao ficou a espera")
    exigir("com o codigo do antigo, muda logo", da_troca(painel, do_meio, numero="antigo", novo=novo) == "feita", "nao mudou")

    # So o ultimo numero entra. Os de antes ouvem a mesma resposta, e nao sai codigo nenhum.
    for rotulo, numero in (("o primeiro numero", antigo), ("o do meio", do_meio)):
        dono.passa_a_hora()
        r = pedir("", "POST", "/painel/codigo", {"telefone": numero})
        time.sleep(SOSSEGO)
        vivos = um("/*q:codigos_vivos*/ SELECT count(*) FROM platform.onboarding_otp WHERE onboarding_id = '%s' AND usado_at IS NULL "
                   "AND expira_at > now();" % dono.id)
        exigir(rotulo + " ja nao entra", r["estado"] == 200 and list(r["json"]) == ["referencia"] and vivos == "0", "saiu um codigo, ou a resposta e outra",
               estado=r["estado"], codigos=vivos)
    dono.telefone = novo
    painel = dono.entrar_no_painel()
    r = pedir(painel, "GET", "/painel/avisos", contem=["Os avisos por SMS est\u00e3o ligados.", novo[-3:]])
    exigir("os avisos por SMS foram atras do numero", r["contem"] == [True, True] and no_registo("painel_sms_passado") >= passados + 2,
           "a pagina ou o registo nao o dizem", visto=r["contem"])
    lido, estados = sms_de_um_pedido(dono, [antigo, do_meio, novo])
    exigir("o SMS de um pedido a espera vai para o numero novo", lido["foram"] == [2] and estados == ["entregue"],
           "nao saiu um so, ou foi para outro (0 e o primeiro numero, 1 o do meio)", escrito_a_mao=True, lote=lido, sms=estados)
    r = pedir(painel, "GET", "/painel/conta-bancaria", contem=['data-codigo="sms"'])
    exigir("com outro numero, a conta ja nao se confirma por SMS", (r["estado"], r["contem"]) == (200, [False]), "a pagina ainda o oferece", estado=r["estado"])
    sem_numero = um("/*q:trocas_do_codigo_anterior*/ SELECT count(*) FROM platform.owner_phone_changes t WHERE t.estado = 'feita' AND t.telefone_enc IS NULL "
                   # Numa segunda troca, a primeira perde o numero de proposito: so conta a ultima de cada loja.
                   "AND NOT EXISTS (SELECT 1 FROM platform.owner_phone_changes d WHERE d.tenant_id = t.tenant_id AND d.estado = 'feita' "
                   "AND d.decidido_at > t.decidido_at);")
    emitir("trocas feitas pelo codigo anterior", True, trocas=int(sem_numero))
    dono.voltar()


def fechar_os_ficticios():
    """Fecha o que tem o nome da medicao, tambem o de uma corrida morta. Um caso sem decisao de ninguem apaga-se; o outro acaba."""
    casos = "(SELECT id FROM platform.onboarding_case WHERE nome_negocio LIKE '%s %%')" % LOJA_DA_MEDICAO
    sql("/*q:fechar_os_ficticios*/ BEGIN; "
        "DELETE FROM platform.onboarding_guia WHERE onboarding_id IN %(c)s; "
        "UPDATE platform.onboarding_case SET fase = 'cancelado' WHERE id IN %(c)s AND fase NOT IN ('cancelado', 'abandonado', 'rejeitado'); "
        "DELETE FROM platform.review_case r WHERE r.onboarding_id IN %(c)s "
        "AND NOT EXISTS (SELECT 1 FROM platform.review_decision_log l WHERE l.case_id = r.id); "
        "UPDATE platform.review_case SET estado = CASE estado WHEN 'recurso_aberto' THEN 'decidido_final' ELSE 'decidido' END "
        "WHERE onboarding_id IN %(c)s AND estado IN ('aberto', 'em_analise', 'escalado', 'recurso_aberto'); COMMIT;" % {"c": casos})


def por_acabar():
    """O que a limpeza ainda espera do lote: avisos por dar e passos da loja aprovada por desfazer.
    Conta tambem o aviso que o lote ainda nao escreveu: sem isso, a limpeza acabava antes de ele nascer. As condicoes sao as do lote."""
    return [int(n) for n in sql(
        "/*q:por_acabar*/ WITH c AS (SELECT id, tenant_id, fase, fase_at FROM platform.onboarding_case WHERE nome_negocio LIKE '%s %%') "
        "SELECT (SELECT count(*) FROM platform.onboarding_aviso a JOIN c ON c.id = a.onboarding_id WHERE a.enviado_at IS NULL "
        "AND a.aviso = 'cancelado') + (SELECT count(*) FROM c WHERE c.fase = 'cancelado' AND c.fase_at > now() - interval '7 days' "
        "AND EXISTS (SELECT 1 FROM platform.kyc_check k WHERE k.onboarding_id = c.id) "
        "AND NOT EXISTS (SELECT 1 FROM platform.onboarding_aviso a WHERE a.onboarding_id = c.id AND a.aviso = 'cancelado')), (SELECT count(*) FROM platform.provisioning_step p JOIN c ON c.id = p.onboarding_id "
        "AND c.tenant_id = p.tenant_id WHERE p.status <> 'compensado');" % LOJA_DA_MEDICAO)[0]]


def antes_de_comecar(donos):
    flags = {n: flag_do_registo(s, n) for s, n in (("onboarding-web", "KAMBA_DOCUMENTOS_DA_LOJA"), ("onboarding-lote", "KAMBA_DOCUMENTOS_DA_LOJA"),
                                                    ("onboarding-web", "KAMBA_CONTRATOS_DA_LOJA"))}
    exigir("as flags", set(flags.values()) == {"ligada"}, "falta uma: nao se criou registo nenhum", flags=flags)
    textos = um("/*q:contratos_em_vigor*/ SELECT count(DISTINCT tipo) FROM platform.contract_document WHERE vigente_desde <= now();")
    exigir("os quatro contratos em vigor", textos == "4", "publique-os antes: nao se criou registo nenhum", em_vigor=textos)
    autorizado = donos[0].no_web(op="autorizado", telefones=[d.telefone for d in donos])["autorizado"]
    exigir("nenhum telefone da lista autorizada", autorizado is False, "um SMS custava dinheiro: nao se criou registo nenhum")


def flag_do_registo(servico, nome):
    feito = no_pod(servico, "process.stdout.write('\\n' + (process.env['%s'] ?? ''))" % nome, "")
    return (feito.stdout.splitlines() or [""])[-1]


def aceitar_os_contratos(dono):
    por_aceitar = [c["tipo"] for c in dono.pedir("GET", "/api/contratos")["json"]["contratos"] if c["estado"] != "aceite"]
    recibos = {t: dono.pedir("GET", "/api/contratos/texto/" + t)["json"]["recibo"] for t in por_aceitar}
    # O telefone acabou de receber o codigo do registo: a pagina manda esperar, e espera-se.
    enviado = esperar(lambda: dono.pedir("POST", "/api/contratos/codigo", corpo={})["json"]["enviado"], 180)
    exigir("o codigo dos contratos", bool(enviado), "a pagina nao o mandou")
    r = dono.pedir("POST", "/api/contratos/aceite", corpo={"codigo": dono.codigo(), "poderes": True, "recibos": recibos})["json"]
    exigir("os contratos aceites", r.get("aceite") is True, "a pagina recusou", razao=r.get("motivo"), contratos=len(recibos))


def pela_pessoa(quem, comando, feito):
    print("\n>>> %s, na consola dos documentos:  %s\n" % (quem, comando), flush=True)
    exigir("decidido na consola: " + comando.split()[0], bool(esperar(feito, ESPERA_DA_PESSOA)), "ninguem decidiu a tempo")


def decisoes(dono):
    return int(um("/*q:decisoes*/ SELECT count(*) FROM platform.review_decision_log l JOIN platform.review_case r ON r.id = l.case_id "
                  "WHERE r.onboarding_id = '%s';" % dono.id))


def com_as_pessoas(duvidoso, recusado):
    caso = duvidoso.caso()
    pela_pessoa("A primeira pessoa", "pedir-documento %s nif" % caso, lambda: duvidoso.estado()["documentos"]["nif"] == "pedido")
    duvidoso.avisado("pedir_info")
    exigir("o dono manda outro cartao", duvidoso.enviar("nif", duvidoso.papel("nif", 1)).get("legivel") is True, "nao se leu")
    duvidoso.ate("pessoa")
    pela_pessoa("A primeira pessoa, e depois a segunda", "aprovar-caso %s" % caso, lambda: duvidoso.estado()["etapa"] == "contratos")
    duvidoso.avisado("falta_aceitar")
    caso, antes = recusado.caso(), decisoes(recusado)
    pela_pessoa("A primeira pessoa", "recusar-caso %s" % caso,
                lambda: decisoes(recusado) > antes and recusado.estado()["etapa"] == "recusado")
    exigir("recusado por uma pessoa, ainda recorre", recusado.pedir("POST", "/api/recurso-do-registo", corpo={})["json"].get("aberto") is True,
           "o recurso nao abriu")
    recusado.ate("recurso", 60)
    pela_pessoa("A segunda pessoa", "recusar-caso %s" % recusado.caso(), lambda: recusado.estado()["recurso"] == "mantido")
    recusado.avisado("recurso_decidido")


def medir_o_registo():
    certo, duvidoso = Registo("certo", "moda"), Registo("duvidoso", "moda")
    ilegivel, recusado = Registo("ilegivel", "moda"), Registo("recusado", "bebidas alcoolicas")
    antes_de_comecar([certo, duvidoso, ilegivel, recusado])
    fechar_os_ficticios()
    try:
        ilegivel.registar()
        r = ilegivel.enviar("bi", folha(["NOME: RITA"], ilegivel.semente, EICAR))
        exigir("o antivirus recusa o EICAR", (r["aceite"], r.get("motivo")) == (False, "antivirus"), "deixou-o entrar", visto=r.get("motivo"))
        r = ilegivel.enviar("bi", folha([], ilegivel.semente + 1))
        exigir("o que nao se le pede-se outra vez", r["aceite"] and r["legivel"] is False and r["estado"]["documentos"]["bi"] == "repetir",
               "nao pediu", legivel=r.get("legivel"))
        exigir("sem aviso por isso", ilegivel.avisos() == [], "saiu um aviso", avisos=ilegivel.avisos())

        recusado.registar()
        visto = recusado.ate("recusado")
        exigir("recusado: pode recorrer", (visto["motivo"], visto["podeRecorrer"]) == ("categoria_nao_permitida", True), "nao pode", razao=visto["motivo"])
        recusado.avisado("rejeitado")
        exigir("recusado: o recurso abre", recusado.pedir("POST", "/api/recurso-do-registo", corpo={})["json"].get("aberto") is True, "nao abriu")
        # Ninguem viu documentos nenhuns: enquanto uma pessoa ve a categoria, a pagina pede-os.
        recusado.ate("documentos", 60)
        exigir("recusado: uma pessoa ve a categoria", recusado.caso() != "", "nao abriu caso")

        duvidoso.registar()
        for tipo in TIPOS:
            r = duvidoso.enviar(tipo, duvidoso.papel(tipo, **({"NIF": "5999999999"} if tipo == "nif" else {})))
            exigir("duvidoso: le-se o " + tipo, r["aceite"] and r["legivel"] is True, "nao se leu", razao=r.get("motivo"))
        duvidoso.ate("pessoa")
        exigir("duvidoso: a razao e o NIF", "nif_divergente" in duvidoso.razao(), "e outra", visto=duvidoso.razao())

        certo.registar()
        for tipo in TIPOS:
            r = certo.enviar(tipo, certo.papel(tipo))
            exigir("certo: le-se o " + tipo, r["aceite"] and r["legivel"] is True, "nao se leu", razao=r.get("motivo"))
        certo.ate("contratos")
        certo.avisado("falta_aceitar")
        aceitar_os_contratos(certo)
        esperar(lambda: certo.fase() in ("aprovado", "provisionando", "aguarda_es"), ESPERA_DO_LOTE)
        aprovou = um("/*q:tenant_approved*/ SELECT count(*) FROM platform.events_outbox o JOIN platform.onboarding_case c ON c.tenant_id = o.tenant_id "
                     "WHERE c.id = '%s' AND o.tipo = 'tenant.approved';" % certo.id)
        exigir("aprovou-se sozinho, uma vez", aprovou == "1" and certo.caso() == "", "nao se aprovou", fase=certo.fase(), eventos=aprovou)
        certo.avisado("aprovado")
        if COM_PESSOA:
            com_as_pessoas(duvidoso, recusado)

        # Com o cofre das lojas configurado, a loja nasce sozinha; sem ele fica aprovada, e a fase poe-se aqui.
        nasceu = bool(esperar(lambda: certo.fase() == "aguarda_es", ESPERA_DA_SAGA))
        if not nasceu and certo.fase() != "aprovado":
            # Ja esta a nascer: por-lhe a fase a mao estragava o que o lote tem a meio.
            nasceu = bool(esperar(lambda: certo.fase() == "aguarda_es", ESPERA_DO_LOTE))
            exigir("a loja acaba de nascer", nasceu, "ficou a meio", fase=certo.fase(), passos=certo.passos())
        if not nasceu:
            certo.por_a_fase("aguarda_es")
        certo.ate("ligar", 60)
        certo.avisado("ligar_numero")
        if nasceu:
            por_onde_recebe(certo)
        certo.por_a_fase("cancelado")
        certo.ate("cancelado", 60)
        certo.avisado("cancelado")
        ilegivel.por_a_fase("abandonado")
        ilegivel.ate("parado", 60)
        ilegivel.avisado("abandonado")
        emitir("por medir aqui", True, falta=(["a chegada de um SMS a um telefone", "a espera de vez", "a loja aberta e a suspensa"]
               + ([] if nasceu else ["a loja que nasce sozinha, a conta para receber, as faixas do painel, o SMS da conta e a troca de numero (KAM-545, 551, 552, 595, 615 e 616)"])
               + ([] if COM_PESSOA else ["a decisao de uma pessoa", "o aviso pedir_info", "o aviso recurso_decidido"])))
    finally:
        with a_repor():
            fechar_os_ficticios()
            esperar(lambda: por_acabar() == [0, 0], 2 * ESPERA_DO_LOTE)
            avisos, passos = por_acabar()
            emitir("a limpeza", avisos == passos == 0, avisos_por_dar=avisos, passos_por_desfazer=passos)
            if avisos or passos:
                raise Falhou("a limpeza nao acabou: veja o registo do onboarding-lote antes de repetir")
            # A loja desfeita deixa de ter por onde receber.
            vivas = um("/*q:contas_dos_ficticios*/ SELECT count(*) FROM platform.payment_accounts a JOIN platform.onboarding_case c "
                       "ON c.tenant_id = a.tenant_id WHERE c.nome_negocio LIKE '%s %%' AND a.estado <> 'revogado';" % LOJA_DA_MEDICAO)
            exigir("a conta da loja desfeita revogou-se", vivas == "0", "ficou uma conta viva", vivas=vivas)
'''


def guiao(ambiente: str, kubectl: list[str], configuracao: dict[str, str], *, com_pessoa: bool = False) -> str:
    texto = jornada.guiao(ambiente, kubectl, configuracao)
    if texto.count(conversa.LACO_DO_G2) != 1 or texto.count(conversa.ANCORA) != 1:
        raise aplicar.Recusado("registo-da-loja: o guiao do G2 mudou; reveja LACO_DO_G2 e ANCORA na `conversa`")
    texto = texto.replace(conversa.LACO_DO_G2, "    medir_o_registo()\n")
    pecas = f"NODE_DO_REGISTO = {ascii(NODE)}\nNODE_DO_AVISO = {ascii(NODE_DO_AVISO)}\nCOM_PESSOA = {com_pessoa}\n{MEDICAO}"
    return texto.replace(conversa.ANCORA, pecas + "\n\n" + conversa.ANCORA)


def argumentos(analisador) -> None:
    jornada.argumentos(analisador)
    analisador.add_argument("--com-pessoa", action="store_true",
                            help="espera pelas decisoes de duas pessoas na consola dos documentos, cinco comandos")


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    """No no pelo `ssh`, como o G2 (`jornada.comando`). Em directo, porque ha comandos a pedir a uma pessoa."""
    aplicar.exigir_staging(opcoes.ambiente, {})
    configuracao = valores.Configuracao(raiz).valores
    transporte = transporte or valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    texto = guiao(opcoes.ambiente, ["k3s", "kubectl"], configuracao, com_pessoa=opcoes.com_pessoa)
    return valores.correr_no_no(transporte, texto, tempo=TEMPO_COM_PESSOA_S if opcoes.com_pessoa else TEMPO_S, em_directo=True)
