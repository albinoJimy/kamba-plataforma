"""O atendimento da loja de `staging` no Chatwoot, no no (KAM-333).

    python -m k3s_staging --root .. atendimento --ambiente staging --ssh root@<no> --chave <ficheiro>

Corre no no, como o `segredos` (KAM-294), e pela mesma razao: nenhum *token* passa por esta maquina. Depois
do `segredos` (que gera o `secret` do bot) e do `aplicar` (o Chatwoot e o `onboarding-lote` a correr). O guiao:

1. recusa um pedido e um cluster que nao digam `staging` (o preludio do `segredos`): nunca em `prod`;
2. **a platform app**: no Chatwoot em execucao, pelo `rails runner`, a app `kamba-staging` com o *token* do
   Secret (`KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN`), que o `segredos` gerou e o Chatwoot nao conhecia. Uma
   segunda corrida nao muda nada;
3. **a conta da loja**: no `onboarding-lote` em execucao, o servico de *provisioning* onde vive o *token* da
   Platform API (`docs/tecnica/08` §3.6), o `ProvisionadorDoChatwoot` cria conta, utilizador, *inbox* e
   *agent bot*, com o *callback* para o `worker-canal-hnd` pela rede interna;
4. os dois *tokens* e o `secret` do bot vao para o Secret **antes** da linha de `handoff_accounts`, a ordem
   do `ensureAccount`: uma linha sem *tokens* atras fazia todas as passagens falharem sem dizer porque. O
   `secret` e o que o Chatwoot gerou (ele ignora o que se lhe manda, KAM-333); com a conta ja criada,
   le-se outra vez pela API da conta e escreve-se se mudou;
5. sobe a versao dos valores, para o `aplicar` seguinte trocar os Pods que leem os *tokens*.

Diz so o que aconteceu e o `account_id`. Codigo de saida: 0 feito, 1 um passo falhou, 2 recusa.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from . import aplicar, fonte, gerar, valores

#: O tenant da loja de ensaio (`db/loja_staging.py`, `TENANT`); o `test_valores` confere-o.
TENANT = "00000000-0000-4000-8000-000000276001"
#: O sufixo das chaves por tenant, como o `nomeDaVariavel` do cofre o escreve.
SUFIXO = TENANT.replace("-", "_")
PLATAFORMA = "KAMBA_SECRET_" + "CHATWOOT_PLATFORM_TOKEN"
BOT = f"KAMBA_SECRET_CHATWOOT_BOT_TOKEN__{SUFIXO}"
UTILIZADOR = f"KAMBA_SECRET_CHATWOOT_USER_TOKEN__{SUFIXO}"
SECRET_DO_BOT = f"KAMBA_SECRET_CHATWOOT_BOT_SECRET__{SUFIXO}"
#: O nome da platform app no Chatwoot. Nao e segredo.
APP = "kamba-staging"
#: O *callback* do bot: o `worker-canal-hnd` do compose, na rede interna.
SAIDA = f"http://worker-canal-hnd:3026/hnd/callback/{TENANT}"
PROVISIONAMENTO = ("onboarding-lote", "/app/services/onboarding-web")

#: No Chatwoot, com o ambiente dele. Entrada `{nome, token}`; saida, so `{platform_app}`.
RUBY = """
d = JSON.parse(STDIN.read)
app = PlatformApp.find_or_create_by!(name: d["nome"])
t = app.access_token || app.create_access_token!
estado = app.previously_new_record? ? "criada" : (t.token == d["token"] ? "mantida" : "actualizada")
t.update!(token: d["token"]) unless t.token == d["token"]
puts JSON.generate({ platform_app: estado })
"""

#: No `onboarding-lote`, com o ambiente dele (o *token* da Platform API e o `kamba_app`). Pela entrada, o passo;
#: pela saida, a conta e os *tokens* (`criar`) ou so o desfecho (`guardar`), ou `{erro}` com o nome do erro.
NODE = """
let r;
try {
  const h = await import('@kamba/core-ts/hnd');
  const { comTenant } = await import('@kamba/core-ts/tenant_guard');
  const pg = (await import('pg')).default;
  let texto = '';
  for await (const pedaco of process.stdin) texto += pedaco;
  const e = JSON.parse(texto);
  const bd = new pg.Client({ connectionString: process.env.KAMBA_LOTE_APP_DB_URL });
  await bd.connect();
  try {
    const lida = await comTenant(bd, e.tenant, () => bd.query(h.SQL_CONTA, [e.tenant, h.PROVEDORES[0]]));
    if (e.passo === 'criar') {
      if (lida.rows.length > 0) {
        if (!e.utilizador) {
          r = { erro: 'ContaSemTokens' };
        } else {
          const k = lida.rows[0];
          const segredo = await new h.ProvisionadorDoChatwoot({
            base: process.env.KAMBA_CHATWOOT_URL,
            tokenDaPlataforma: '',
            urlDeSaida: e.saida,
            palavraPasseDoUtilizador: async () => '',
          }).lerSegredoDoBot({ accountId: Number(k.account_id), botId: Number(k.bot_id) }, e.utilizador);
          r = { origem: 'existia', conta: k.account_id, segredo };
        }
      } else {
        const { randomBytes } = await import('node:crypto');
        const c = await new h.ProvisionadorDoChatwoot({
          base: process.env.KAMBA_CHATWOOT_URL,
          tokenDaPlataforma: process.env.KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN,
          urlDeSaida: e.saida,
          // So para o Chatwoot aceitar o utilizador (maiuscula e digito): nunca se usa, entra-se pelo token.
          palavraPasseDoUtilizador: async () => 'Aa1-' + randomBytes(24).toString('base64url'),
        }).criarConta(e.tenant);
        r = { origem: 'criada', conta: c.conta, bot: c.tokenDoBot, utilizador: c.tokenDoUtilizador, segredo: c.segredoDoBot };
      }
    } else {
      const k = e.conta;
      const g = await comTenant(bd, e.tenant, () => bd.query(h.SQL_GUARDAR_CONTA, [e.tenant, h.PROVEDORES[0],
        k.accountId, k.inboxId, k.botId, k.providerUserId, 'chatwoot_bot_token/' + e.tenant,
        'chatwoot_user_token/' + e.tenant]));
      r = { origem: g.rows.length > 0 ? 'guardada' : 'existia' };
    }
  } finally {
    await bd.end();
  }
} catch (x) {
  r = { erro: (x && x.name) || 'Error' };
  process.exitCode = 1;
}
process.stdout.write(JSON.stringify(r));
"""

CORPO = r'''
# O `sh -c` do servico, o do `cifrar` (KAM-296): a pasta em argumento, o codigo em `$0`.
NA_PASTA = 'cd "$1" && shift && exec node --input-type=module -e "$0" "$@"'
espaco_nome = ESPEC["espaco"]["metadata"]["name"]
plataforma = actuais.get(ESPEC["plataforma"], "")
if not plataforma:
    sair(1, "o Secret nao tem o token da plataforma: corra antes o `segredos`")


def no_servico(servico, comando, entrada):
    feito = kubectl("-n", espaco_nome, "exec", "-i", "deployment/" + servico, "-c", servico, "--",
                    *(ESPEC["lancador"] + comando), entrada=json.dumps(entrada), tempo=300)
    r = {}
    for linha in reversed(feito.stdout.strip().splitlines()):
        try:
            r = json.loads(linha)
            break
        except ValueError:
            continue
    r = r if isinstance(r, dict) else {}
    if feito.returncode != 0 or "erro" in r:
        erro = r.get("erro")
        if not isinstance(erro, str) or not re.match(r"^[A-Za-z]{1,40}$", erro):
            erro = "codigo %d" % feito.returncode
        sair(1, "o `%s` falhou (%s)" % (servico, erro))
    return r


app = no_servico("chatwoot", ["bundle", "exec", "rails", "runner", ESPEC["ruby"]],
                 {"nome": ESPEC["app"], "token": plataforma})
if app.get("platform_app") not in ("criada", "mantida", "actualizada"):
    sair(1, "a platform app nao ficou")
print("atendimento: platform app %s" % app["platform_app"])

servico, pasta = ESPEC["provisionamento"]
correr = ["/bin/sh", "-c", NA_PASTA, ESPEC["node"], pasta]
utilizador = actuais.get(ESPEC["utilizador"], "") if actuais.get(ESPEC["bot"]) else ""
conta = no_servico(servico, correr, {"passo": "criar", "tenant": ESPEC["tenant"], "saida": ESPEC["saida"],
                                     "utilizador": utilizador})


def subir_versao():
    lida = kubectl("-n", espaco_nome, "get", "configmap", ESPEC["nomes_cm"], "-o", "jsonpath={.data.versao}")
    nova = int(lida.stdout.strip() or "0") + 1
    if kubectl("-n", espaco_nome, "patch", "configmap", ESPEC["nomes_cm"], "--type", "merge",
               "-p", json.dumps({"data": {"versao": str(nova)}})).returncode != 0:
        sair(1, "a versao dos valores nao subiu: o `aplicar` nao troca os Pods")
    return nova


def escrever(chaves, falha):
    parcial = {"apiVersion": "v1", "kind": "Secret",
               "metadata": {"name": ESPEC["segredo"], "namespace": espaco_nome},
               "data": {n: base64.b64encode(v.encode()).decode() for n, v in chaves.items()}}
    if kubectl("apply", "--server-side", "--force-conflicts", "--field-manager", "kamba-atendimento", "-f", "-",
               entrada=json.dumps(parcial)).returncode != 0:
        sair(1, falha)


if conta.get("origem") == "existia":
    if not conta.get("segredo"):
        sair(1, "o Chatwoot nao devolveu o secret do bot")
    if conta["segredo"] == actuais.get(ESPEC["secret"], ""):
        print("atendimento: a conta %s ja existia, com os tokens e o secret do bot no Secret" % conta.get("conta"))
        sys.exit(0)
    escrever({ESPEC["secret"]: conta["segredo"]}, "o secret do bot nao se escreveu no Secret")
    print("atendimento: a conta %s ja existia; o secret do bot mudou no Secret, versao %d"
          % (conta.get("conta"), subir_versao()))
    print("atendimento: seguinte: o `aplicar`, que troca o worker-canal-hnd e o agr")
    sys.exit(0)
if conta.get("origem") != "criada" or not all(conta.get(k) for k in ("bot", "utilizador", "segredo")):
    sair(1, "a conta nao se criou")

# Os tokens no Secret, por um gestor de campos proprio: o `segredos` nao os apaga. Com `--force-conflicts`
# porque o `segredos` ja e dono das duas chaves (escreve-as vazias, por preencher), e sem ele o
# `apply` recusava (medido em staging a 2026-12-11). A corrida seguinte do `segredos` le o valor e
# escreve o mesmo, e um valor igual nao e conflito.
escrever({ESPEC["bot"]: conta["bot"], ESPEC["utilizador"]: conta["utilizador"], ESPEC["secret"]: conta["segredo"]},
         "os tokens nao se escreveram no Secret; a conta %s ficou orfa no Chatwoot" % conta["conta"].get("accountId"))
versao = subir_versao()

guardada = no_servico(servico, correr, {"passo": "guardar", "tenant": ESPEC["tenant"], "conta": conta["conta"]})
print("atendimento: conta %s criada; tokens no Secret, versao %d; linha %s"
      % (conta["conta"].get("accountId"), versao, guardada.get("origem")))
print("atendimento: seguinte: o `aplicar`, que troca o worker-canal-hnd e o agr")
'''


def guiao(ambiente: str, kubectl: list[str]) -> str:
    # O preludio do `segredos`: as duas travas e o Secret lido, no no.
    preludio = valores.GUIAO[: valores.GUIAO.index("\n\ndef b64(")].replace('"segredos: "', '"atendimento: "')
    especificacao = {
        "ambiente": ambiente,
        "kubectl": kubectl,
        "segredo": valores.SEGREDO,
        "nomes_cm": valores.NOMES,
        "espaco": gerar.espaco(),
        "lancador": list(fonte.LANCADOR),
        "plataforma": PLATAFORMA, "bot": BOT, "utilizador": UTILIZADOR, "secret": SECRET_DO_BOT,
        "tenant": TENANT, "app": APP, "saida": SAIDA, "provisionamento": list(PROVISIONAMENTO),
        "ruby": RUBY, "node": NODE,
    }
    codificada = base64.b64encode(json.dumps(especificacao).encode()).decode()
    return preludio.replace("@ESPEC@", codificada) + "\n" + CORPO


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    aplicar.exigir_staging(opcoes.ambiente, {})
    if transporte is None:
        transporte = valores.transporte_ssh(opcoes.ssh, opcoes.chave)
    return valores.correr_no_no(transporte, guiao(opcoes.ambiente, ["k3s", "kubectl"]))


def argumentos(analisador) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
