"""Trocar um segredo gerado em `staging`, no proprio no (KAM-577).

    python -m k3s_staging --root .. trocar --ambiente staging --ssh root@<no> --chave F --nome N --passo P

Corre no no, como o `segredos` (KAM-294), e pela mesma razao: nenhum valor sai de la. Imprime nomes, contagens e
tempos. O procedimento de cada segredo esta no `docs/runbooks/RB-K07-rotacao-de-segredos.md`.

O **tipo** sai do que os servicos leem, e nao de uma lista escrita a mao:

| Tipo | O que e | Passos |
|---|---|---|
| `anel` | o servico le tambem a `<NOME>_ANTERIOR` | `preparar`, `promover`, `passar`, `retirar` |
| `papel` | a senha de um papel do PostgreSQL | `trocar` |
| `fila` | a senha do Valkey | `trocar` |
| `reinicio` | tudo o resto que o no gera | `trocar` |

**Num anel ninguem deixa de ler.** O `preparar` poe a chave nova no lugar da anterior: todos a sabem abrir antes de
alguem escrever com ela. Promover logo, que e a ordem intuitiva, tinha uma janela: o Pod ja trocado escrevia com uma
chave que o Pod por trocar nao abria. O `voltar` desfaz o `promover`, e serve ate ao `retirar`.

**Nada se apaga.** A chave que sai fica no Secret das trocas, com o nome `RETIRADA.<nome>.<hora>`, que nenhum servico
monta: uma copia da base feita antes da passagem so se abre com ela. Apaga-la e um acto a parte (RB-K07).

O estado de uma troca grava-se antes de qualquer outra escrita, com o valor velho e o novo: um passo que caia a meio
repete-se, e acaba no mesmo sitio.
"""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Mapping
from pathlib import Path

from env_dev import gerar as env_dev

from . import fonte, valores

SUFIXO = "_ANTERIOR"
PASSOS_DO_ANEL = ("preparar", "promover", "passar", "voltar", "retirar", "abandonar")
PASSOS = ("estado", *PASSOS_DO_ANEL, "trocar")

#: As chaves que um comando passa, e o servico onde corre: o `passar_chaves.ts`, ou no `gwy-canais` o `passar_tokens.ts`.
PASSAR = {
    "KAMBA_SECRET_KEK_CONTACT_DEK": "onboarding-lote",
    "KAMBA_SECRET_KEK_CONTACTO_DONO": "onboarding-lote",
    "KAMBA_SECRET_KEK_TELEFONE_DO_CASO": "onboarding-web",
    "KAMBA_SECRET_KEK_DADOS_DO_CASO": "onboarding-web",
    "KAMBA_SECRET_PEPPER_CONTACT_HMAC": "onboarding-web",
    "KAMBA_SECRET_PEPPER_ONBOARDING_IDENT": "onboarding-web",
    "KAMBA_SECRET_KEK_TOKEN_CLIENTE": "gwy-canais",
}

#: O que so uma pessoa confirma antes de retirar a chave antiga. Sem entrada aqui nem no `PASSAR`, nao se retira.
CONFIRMAR = {
    "KAMBA_SECRET_KEK_DOCUMENTOS_DA_LOJA": "ja sairam, pelo prazo de guarda, os documentos recebidos antes do `promover`",
    "KAMBA_SECRET_CHAVE_DA_LIGACAO_DE_DESCARGA": "passaram 24 horas do `promover`: e o que dura uma ligacao de descarga",
    "KAMBA_SECRET_SEGREDO_INTENTS": "passaram 24 horas do `promover`: nenhum carrinho por confirmar e mais velho",
    "KAMBA_SECRET_SEGREDO_ONBOARDING_ASSINATURA":
        "passaram 30 dias do `promover`, ou aceita-se que os convites mais velhos deixem de abrir",
    "KAMBA_SECRET_META_APP_SECRET":
        "o segredo novo ja esta na aplicacao da Meta e passaram 7 dias: e ate quando ela volta a entregar um aviso falhado",
    "KAMBA_SECRET_SMS_AGREGADOR_CREDENCIAL": "saiu um SMS com a credencial nova, e o fornecedor ja revogou a antiga",
    "KAMBA_SECRET_PEPPER_SMS_DESTINO": "passaram 24 horas do `promover`: os limites de SMS contam por dia",
}

#: O que nao se troca por aqui, e onde se le como se faz.
RECUSADOS = {
    "KAMBA_SECRET_STORAGE_SSE_KEK":
        "o servidor dos ficheiros le uma so, e com outra os que ja la estao deixam de abrir: copia-se para um servidor "
        "novo (RB-K07 §3.8)",
}

#: O que falta fazer depois, que nao e do no.
DEPOIS = {
    "KAMBA_SECRET_CHATWOOT_PLATFORM_TOKEN": "corra o `atendimento`: e ele que da o token novo ao Chatwoot",
    "KAMBA_LOJA_PROXYPAY_WEBHOOK": "corra o `db/loja_staging.py conta-proxypay` e ponha o valor novo no portal",
    "KAMBA_SECRET_META_VERIFY_TOKEN": "ponha o valor novo na aplicacao da Meta: so se usa quando ela volta a validar o endereco",
}

#: Os papeis que o `db/bootstrap.py` cria, pelo nome da senha. O do Chatwoot e o administrador tem nome na configuracao.
_SENHA_DE_PAPEL = re.compile(r"KAMBA_SECRET_(?:DB_)([A-Z_]+)_PASSWORD")


def _papel(nome: str, configuracao: valores.Configuracao) -> str | None:
    if nome == "CHATWOOT_DB_PASSWORD":
        return configuracao.valores["CHATWOOT_DB_USER"]
    if nome == "POSTGRES_PASSWORD":
        return configuracao.valores["POSTGRES_USER"]
    achado = _SENHA_DE_PAPEL.fullmatch(nome)
    return f"kamba_{achado[1].lower()}" if achado else None


def classificar(nome: str, classificacao: valores.Classificacao, servicos: Mapping[str, fonte.Servico]) -> dict:
    """O que se faz a este segredo, e a quem se reinicia. Levanta com a razao se nao se troca por aqui."""
    from .aplicar import Recusado

    if nome in RECUSADOS:
        raise Recusado(f"trocar: `{nome}`: {RECUSADOS[nome]}")
    tipo, forma = classificacao.base.get(nome, ("", ""))
    if tipo == "gerado":
        pass
    elif tipo == "terceiro" and nome + SUFIXO in classificacao.anteriores:
        forma = "do_ambiente"
    elif tipo in ("terceiro", "cifrado"):
        raise Recusado(f"trocar: `{nome}` vem de fora: troca-se no fornecedor e no Doppler, e entra pelo `segredos --so`")
    else:
        raise Recusado(f"trocar: `{nome}` nao e um segredo do no")
    le = {
        n: sorted({nome, nome + SUFIXO} & set(valores.molde(s, classificacao)[1]))
        for n, s in servicos.items() if s.com_lancador
    }
    leem = [n for n, nomes in le.items() if nomes]
    papel = _papel(nome, classificacao.configuracao)
    if nome + SUFIXO in classificacao.anteriores:
        como = "anel"
    elif papel is not None:
        como = "papel"
        # O servidor so le a senha do administrador quando cria a base: reinicia-lo parava tudo para nada.
        leem = [n for n in leem if n != "postgres"]
    elif nome == "KAMBA_SECRET_QUEUE_PASSWORD":
        como = "fila"
        leem = [n for n in leem if n != "queue"]
    else:
        como = "reinicio"
    return {"tipo": como, "forma": forma, "papel": papel, "servicos": sorted(leem), "le": {n: le[n] for n in sorted(leem)}}


CORPO = r'''
import hashlib, hmac, time

NOME, PASSO, TIPO = ESPEC["nome"], ESPEC["passo"], ESPEC["tipo"]
ESPACO = ESPEC["espaco"]["metadata"]["name"]
FORMA = re.compile(r"^[A-Za-z0-9_.:+/=-]{8,}$")


def sair(codigo, mensagem):
    print("trocar: " + mensagem, file=sys.stderr)
    sys.exit(codigo)


def dizer(mensagem):
    print("trocar: " + mensagem)
    sys.stdout.flush()


#: A versao com que cada Secret se leu. Se outro comando la escreveu entretanto, o servidor recusa a escrita: sem isto, duas
#: trocas ao mesmo tempo apagavam a chave uma da outra.
LIDAS = {ESPEC["segredo"]: versao_lida}
AS_DUAS = (NOME, NOME + "_ANTERIOR")
if not actuais.get(NOME):
    sair(2, "`%s` nao esta no Secret: corra antes o `segredos`" % NOME)
lido = kubectl("-n", ESPACO, "get", "secret", ESPEC["trocas"], "--ignore-not-found", "-o", "json")
if lido.returncode != 0:
    sair(1, "o Secret das trocas nao se leu")
trocas = {}
if not lido.stdout.strip() and PASSO != "estado":
    # Vazio, e so se ainda nao existir: a escrita seguinte ja tem uma versao com que se comparar.
    if kubectl("-n", ESPACO, "create", "secret", "generic", ESPEC["trocas"]).returncode != 0:
        sair(1, "o Secret das trocas nao se criou; repita o mesmo passo")
    lido = kubectl("-n", ESPACO, "get", "secret", ESPEC["trocas"], "-o", "json")
    if lido.returncode != 0:
        sair(1, "o Secret das trocas nao se leu; repita o mesmo passo")
if lido.stdout.strip():
    objecto = json.loads(lido.stdout)
    LIDAS[ESPEC["trocas"]] = objecto["metadata"]["resourceVersion"]
    for chave, valor in (objecto.get("data") or {}).items():
        trocas[chave] = base64.b64decode(valor).decode()


def escrever(nome, dados):
    objecto = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
               "metadata": {"name": nome, "namespace": ESPACO, "resourceVersion": LIDAS[nome]},
               "data": {n: base64.b64encode(v.encode()).decode() for n, v in dados.items()}}
    # O mesmo dono do `segredos`: com outro, a escrita seguinte dele era recusada por conflito.
    escrito = kubectl("apply", "--server-side", "--field-manager", "kamba-staging", "-o", "jsonpath={.metadata.resourceVersion}",
                      "-f", "-", entrada=json.dumps(objecto))
    if escrito.returncode != 0:
        sair(1, "o Secret `%s` nao se escreveu, ou mudou entretanto por outro comando. Veja o `estado`, e repita o mesmo "
                "passo se a troca ainda la estiver" % nome)
    LIDAS[nome] = escrito.stdout.strip()


def mudar_os_numeros(mudar):
    if mudar_os_nomes(ESPACO, ESPEC["nomes_cm"], mudar) is None:
        sair(1, "a versao dos valores nao se escreveu; repita o mesmo passo")


#: O numero que este passo deu a chave.
DADO = None


def gravar(estado, actual, anterior):
    """O registo primeiro, com os dois valores; so depois o que os servicos leem."""
    if NOME + "_VERSAO" not in trocas:
        lida = kubectl("-n", ESPACO, "get", "configmap", ESPEC["nomes_cm"], "--ignore-not-found", "-o", "json")
        if lida.returncode != 0:
            sair(1, "a versao dos valores nao se leu; repita o mesmo passo")
        numeros = ler_as_versoes((json.loads(lida.stdout).get("data") or {}) if lida.stdout.strip() else {}, actuais)[1]
        trocas[NOME + "_VERSAO"] = json.dumps({n: numeros.get(n) for n in AS_DUAS})
    trocas[NOME + "_PASSO"] = estado
    trocas[NOME + "_NOVA"], trocas[NOME + "_VELHA"] = NOVA, VELHA
    trocas.pop(NOME + "_ANTERIOR", None)
    if anterior:
        trocas[NOME + "_ANTERIOR"] = anterior
    escrever(ESPEC["trocas"], trocas)
    # Antes do valor: se o passo cair a meio, a instalacao seguinte reinicia quem le estas chaves.

    def subir(dados):
        global DADO
        novos = subir_as_versoes(dados, AS_DUAS, actuais)
        DADO = int(novos["versao"])
        return dict(dados, **novos)

    mudar_os_numeros(subir)
    if actuais[NOME] != actual:
        actuais[NOME] = actual
        escrever(ESPEC["segredo"], actuais)


def assentar():
    """KAM-610: quem le a chave ja arrancou com ela. O numero volta ao que era, e a instalacao seguinte nao os reinicia.

    Se outro comando mexeu entretanto nos valores ou neste numero, fica o novo: os Pods podem ter arrancado antes dele."""
    guardados = json.loads(trocas.pop(NOME + "_VERSAO", "{}"))
    lido = kubectl("-n", ESPACO, "get", "secret", ESPEC["segredo"], "-o", "json")
    if not guardados or lido.returncode != 0 or json.loads(lido.stdout)["metadata"]["resourceVersion"] != LIDAS[ESPEC["segredo"]]:
        return

    def repor(dados):
        versao, numeros = ler_as_versoes(dados, actuais)
        for nome, numero in guardados.items():
            if numeros.get(nome) == DADO:
                numeros.pop(nome)
                if numero is not None:
                    numeros[nome] = numero
        return dict(dados, versao=str(versao), versoes=json.dumps({"de": versao, "chaves": numeros}, sort_keys=True))

    mudar_os_numeros(repor)


def fechar(sai):
    """A troca acabou: a chave que sai guarda-se a parte, onde nenhum servico a monta."""
    assentar()
    trocas["RETIRADA.%s.%s" % (NOME, time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()))] = sai
    for fim in ("_PASSO", "_NOVA", "_VELHA", "_ANTERIOR", "_PROMOVIDA"):
        trocas.pop(NOME + fim, None)
    escrever(ESPEC["trocas"], trocas)


def lancar(servico):
    if kubectl("-n", ESPACO, "rollout", "restart", "deployment/" + servico).returncode != 0:
        sair(1, "o `%s` nao se reiniciou; repita o mesmo passo" % servico)


def esperar(servico):
    if kubectl("-n", ESPACO, "rollout", "status", "deployment/" + servico, "--timeout=600s", tempo=630).returncode != 0:
        sair(1, "o `%s` nao ficou pronto em 10 minutos. O que se escreveu ficou; veja o registo dele, e %s" % (
            servico, "corra o `voltar`" if TIPO == "anel" and trocas.get(NOME + "_PASSO") == "a_promover" else "repita o mesmo passo"))


def reiniciar(juntos):
    """`juntos` quando ha corte, para ele ser curto; um a um quando nao ha, para o no nao se afogar."""
    inicio = time.time()
    if juntos:
        for s in ESPEC["servicos"]:
            lancar(s)
    for s in ESPEC["servicos"]:
        if not juntos:
            lancar(s)
        esperar(s)
    dizer("%d servicos trocados em %d s: %s" % (len(ESPEC["servicos"]), time.time() - inicio, ", ".join(ESPEC["servicos"]) or "nenhum"))


def marcar(feito):
    assentar()
    trocas[NOME + "_PASSO"] = feito
    escrever(ESPEC["trocas"], trocas)


def conferir(actual, anterior):
    """Cada processo arrancou mesmo com estas chaves, e os que tinham as outras ja acabaram.

    Um servico instalado antes deste comando nao monta a `_ANTERIOR`, e reinicia sem se queixar."""
    for _ in range(60):
        a_sair = kubectl("-n", ESPACO, "get", "pods", "-o", "jsonpath={.items[?(@.metadata.deletionTimestamp)].metadata.name}")
        if a_sair.returncode == 0 and not a_sair.stdout.strip():
            break
        time.sleep(5)
    else:
        sair(1, "ha Pods antigos que nao acabam; repita o mesmo passo")
    # O ambiente com que o processo arrancou, e nao o ficheiro, que o no renova sozinho. O valor vai pela entrada.
    prova = r"""[ "$(tr '\0' '\n' < /proc/1/environ | sed -n "s/^$1=\(.\)/\1/p" | cksum)" = "$(cksum)" ]"""
    for servico, nomes in ESPEC["le"].items():
        for nome, valor in ((NOME, actual), (NOME + "_ANTERIOR", anterior)):
            if nome in nomes and kubectl("-n", ESPACO, "exec", "-i", "deployment/" + servico, "-c", servico, "--", "/bin/sh", "-c",
                                         prova, "sh", nome, entrada=valor + "\n" if valor else "", tempo=60).returncode != 0:
                sair(1, "o `%s` nao arrancou com a `%s` que se lhe deu. Repita o mesmo passo; se voltar a falhar, a versao "
                        "instalada e anterior a este comando: instale primeiro" % (servico, nome))


def nova():
    if ESPEC["forma"] == "do_ambiente":
        valor = os.environ.get(NOME, "").strip()
        if not valor:
            sair(2, "`%s` vem de fora: ponha o valor novo no Doppler e corra com `--doppler`" % NOME)
        return valor
    if ESPEC["forma"] == "versionada":
        # O nome da versao vai gravado ao lado do que ela cifra: nunca se repete.
        return "stg" + time.strftime("%Y%m%d%H%M%S", time.gmtime()) + ":" + b64(32)
    return GERAR[ESPEC["forma"]]()


def no_servico(servico, comando, entrada=None, tempo=600):
    return kubectl("-n", ESPACO, "exec", "-i", "deployment/" + servico, "-c", servico, "--",
                   *(ESPEC["lancador"] + comando), entrada=entrada, tempo=tempo)


def versao_da_chave(valor):
    """`<kid>:<base64>`. Sem `kid`, e a de antes do KAM-205, e os tokens dela dizem `actual`."""
    return valor.partition(":")[0] if ":" in valor else "actual"


def versao_do_token(valor):
    """O `kid` que o token cifrado leva a frente: um octeto de formato, um de comprimento, e ele."""
    try:
        dados = base64.b64decode(valor, validate=True)
        return dados[2:2 + dados[1]].decode() if dados[0] == 1 else None
    except (ValueError, IndexError):
        return None


def passar(contar):
    """0 quando nada depende da chave antiga."""
    if ESPEC["passar_em"] == "gwy-canais":
        # Os tokens de WhatsApp (KAM-619): uns no cofre, que se passam de la, e os do servidor, que so o `segredos` cifra.
        nomes = [n for n in ESPEC["cifrados"] if actuais.get(n)]
        atras = [n for n in nomes if versao_do_token(actuais[n]) != versao_da_chave(actuais[NOME])]
        if atras:
            dizer("no servidor, por cifrar com a chave em uso: %s. Corra o `segredos --so` de cada um" % ", ".join(atras))
        pedido = ["node", "services/gwy/src/passar_tokens.ts", "--no-servidor", ",".join(nomes)]
        return contagem(no_servico("gwy-canais", pedido + (["--contar"] if contar else []), tempo=1800)) or (3 if atras else 0)
    comando = ["node", "services/onboarding-web/src/passar_chaves.ts"]
    lojas = None
    if ESPEC["passar_em"] != "onboarding-lote":
        lidas = no_servico("onboarding-lote", comando + ["--lojas"])
        if lidas.returncode != 0:
            sair(1, "a lista das lojas nao se leu")
        lojas = lidas.stdout
    pedido = ["--chave", NOME[len("KAMBA_SECRET_"):].lower()] + (["--contar"] if contar else [])
    if ESPEC["largar"] and not contar:
        pedido.append("--largar-telefones")
    return contagem(no_servico(ESPEC["passar_em"], comando + pedido, lojas, 1800))


def contagem(feito):
    try:
        r = {}
        for linha in feito.stdout.splitlines():
            nome, _, quantas = str(json.loads(linha).get("outcome")).rpartition("_")
            if quantas.isdigit():
                r[nome] = int(quantas)
        dizer("vistas %d, passadas %d, ilegiveis %d, por passar %d" % (r["vistas"], r["passadas"], r["ilegiveis"], r["por_passar"]))
    except (AttributeError, ValueError, KeyError):
        sair(1, "a passagem nao deu contagem (codigo %d); o motivo esta no registo do `%s`" % (feito.returncode, ESPEC["passar_em"]))
    return feito.returncode


estado = trocas.get(NOME + "_PASSO", "")
NOVA, VELHA = trocas.get(NOME + "_NOVA", ""), trocas.get(NOME + "_VELHA", "")
if PASSO == "estado":
    for chave in sorted(k[:-len("_PASSO")] for k in trocas if k.endswith("_PASSO")):
        dizer("%s: %s" % (chave, trocas[chave + "_PASSO"]))
    dizer("%s: %s; %d chaves retiradas guardadas" % (NOME, estado or "sem troca a meio; a ultima acabou em %s" % (
        max((k.rpartition(".")[2] for k in trocas if k.startswith("RETIRADA.%s." % NOME)), default="nunca")), sum(k.startswith("RETIRADA.") for k in trocas)))
    sys.exit(0)
a_meio = sorted(k[:-len("_PASSO")] for k in trocas
                if k.endswith("_PASSO") and trocas[k] != "promovida" and k != NOME + "_PASSO")
if a_meio:
    sair(2, "ha outra troca a meio: %s. Um segredo de cada vez" % ", ".join(a_meio))


def exigir(*estados):
    if estado not in estados:
        sair(2, "`%s` nao se faz agora: a troca de `%s` esta em `%s`" % (PASSO, NOME, estado or "nenhuma"))


def comecar(registo):
    """O valor novo gera-se uma vez: um passo repetido usa o que ja esta gravado."""
    global NOVA, VELHA
    if not estado:
        NOVA, VELHA = nova(), actuais[NOME]
        if NOVA == VELHA:
            sair(2, "o valor novo e igual ao que esta em uso")
        if not FORMA.match(NOVA):
            sair(2, "o valor novo tem uma forma que os servicos nao leem")
    trocas[NOME + "_PASSO"] = registo
    trocas[NOME + "_NOVA"], trocas[NOME + "_VELHA"] = NOVA, VELHA


if PASSO == "preparar":
    exigir("", "a_preparar", "preparada")
    comecar("a_preparar")
    gravar("a_preparar", VELHA, NOVA)
    reiniciar(False)
    conferir(VELHA, NOVA)
    marcar("preparada")
    dizer("todos sabem abrir com a chave nova, e ninguem a usa ainda. A seguir: `promover`")
elif PASSO == "promover":
    exigir("preparada", "a_promover", "a_voltar", "promovida")
    trocas[NOME + "_PROMOVIDA"] = "sim"
    gravar("a_promover", NOVA, VELHA)
    reiniciar(False)
    conferir(NOVA, VELHA)
    marcar("promovida")
    dizer("a chave nova esta em uso, e a antiga ainda abre. A seguir: %s" % ("`passar`" if ESPEC["passar_em"] else "`retirar`, depois de confirmar que " + ESPEC["confirmar"]))
elif PASSO == "voltar":
    exigir("promovida", "a_promover", "a_voltar", "preparada")
    gravar("a_voltar", VELHA, NOVA)
    reiniciar(False)
    conferir(VELHA, NOVA)
    marcar("preparada")
    dizer("a chave antiga voltou a ser a usada, e a nova continua a abrir")
elif PASSO == "passar":
    exigir("promovida")
    if not ESPEC["passar_em"]:
        sair(2, "nada do que esta guardado se passa com este comando")
    if passar(False) != 0:
        sair(3, "ficou alguma coisa na chave antiga: ela nao se retira")
    dizer("nada depende da chave antiga. A seguir: `retirar`")
elif PASSO == "retirar":
    exigir("promovida", "a_retirar")
    if estado == "a_retirar":
        pass  # A prova fez-se antes de a comecar a tirar: falta reiniciar o resto.
    elif ESPEC["passar_em"]:
        if passar(True) != 0:
            sair(3, "ainda ha o que passar: corra o `passar`")
    elif not ESPEC["confirmado"]:
        sair(2, "confirme antes que %s; depois repita com `--confirmado`" % (ESPEC["confirmar"] or "nada depende da antiga"))
    gravar("a_retirar", NOVA, "")
    reiniciar(False)
    conferir(NOVA, "")
    fechar(VELHA)
    dizer("a chave antiga saiu dos servicos, e ficou guardada")
elif PASSO == "abandonar":
    exigir("a_preparar", "preparada", "a_abandonar")
    # Depois de um `voltar` a nova ja cifrou alguma coisa: so sai se a passagem disser que nada depende dela. Antes de um
    # `promover` ninguem a usou, e contar prendia a troca ao que ja nao abria antes dela (KAM-618).
    # Um `preparar` repetido depois do `voltar` muda o estado, e nao o que a nova ja cifrou (KAM-619).
    usada = estado != "a_abandonar" and trocas.get(NOME + "_PROMOVIDA")
    if usada and ESPEC["passar_em"] and passar(True) != 0:
        sair(3, "ha dados cifrados com a chave nova: corra o `promover` e leve a troca ate ao fim")
    if usada and not ESPEC["passar_em"] and not ESPEC["confirmado"]:
        sair(2, "a chave nova ja esteve em uso, e o que se fez com ela deixa de abrir. Corra antes o `promover` e leve a "
                "troca ate ao fim; se tem a certeza de que nada disso faz falta, repita com `--confirmado`")
    gravar("a_abandonar", VELHA, "")
    reiniciar(False)
    conferir(VELHA, "")
    fechar(NOVA)
    dizer("a chave nova saiu, e ficou guardada")
elif TIPO == "reinicio":
    exigir("", "a_trocar")
    comecar("a_trocar")
    gravar("a_trocar", NOVA, "")
    reiniciar(True)
    fechar(VELHA)
elif TIPO == "papel":
    exigir("", "a_trocar")
    comecar("a_trocar")
    gravar("a_trocar", NOVA, "")

    def entrar(senha):
        # Pelo endereco do Pod: de dentro, o `localhost` entra sem senha. A senha vai pela entrada, e nao no comando.
        texto = 'IFS= read -r PGPASSWORD; export PGPASSWORD; exec psql -h "$(hostname -i)" -U "$1" -d "$2" -X -At -c "SELECT 1"'
        return kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "-c", "postgres", "--", "sh", "-c", texto, "sh",
                       ESPEC["papel"], ESPEC["base"], entrada=senha + "\n", tempo=60)

    # O verificador SCRAM (RFC 5802), como no `db/bootstrap.py`: a senha em claro nao chega ao servidor.
    sal = secrets.token_bytes(16)
    salgada = hashlib.pbkdf2_hmac("sha256", NOVA.encode("ascii"), sal, 4096)
    guardada = hashlib.sha256(hmac.new(salgada, b"Client Key", hashlib.sha256).digest()).digest()
    do_servidor = hmac.new(salgada, b"Server Key", hashlib.sha256).digest()
    verificador = "SCRAM-SHA-256$4096:%s$%s:%s" % tuple(base64.b64encode(x).decode() for x in (sal, guardada, do_servidor))
    sql = ("SET log_statement = 'none'; SET log_min_duration_statement = -1; SET log_min_error_statement = 'panic';\n"
           "ALTER ROLE \"%s\" PASSWORD '%s';\n" % (ESPEC["papel"], verificador))
    if kubectl("-n", ESPACO, "exec", "-i", "deployment/postgres", "-c", "postgres", "--", "psql", "-U", ESPEC["admin"],
               "-d", ESPEC["base"], "-X", "-q", "-v", "ON_ERROR_STOP=1", entrada=sql, tempo=60).returncode != 0:
        sair(1, "a senha do papel nao mudou na base; repita o mesmo passo antes de reiniciar o que quer que seja")
    reiniciar(True)
    # A `kamba_litellm` nao entra nesta base, e a recusa vem depois da senha: prova a senha na mesma.
    entrada_nova = entrar(NOVA)
    if entrada_nova.returncode != 0 and "permission denied for database" not in entrada_nova.stderr:
        sair(1, "a senha nova nao entra; repita o mesmo passo")
    recusa = entrar(VELHA)
    if recusa.returncode == 0 or "password authentication failed" not in recusa.stderr:
        sair(1, "a senha antiga nao foi recusada; repita o mesmo passo")
    fechar(VELHA)
    dizer("a senha nova entra, e a antiga foi recusada")
elif TIPO == "fila":
    exigir("", "a_trocar")
    comecar("a_trocar")

    def fila(*pedidos):
        # O comando vai pela entrada, para a senha nao ficar na lista de processos. Mais de uma: a que entrar serve.
        for senha in (NOVA, VELHA):
            feito = kubectl("-n", ESPACO, "exec", "-i", "deployment/queue", "-c", "queue", "--", "sh", "-c",
                            'unset REDISCLI_AUTH; exec "${KAMBA_QUEUE_CLI:-valkey-cli}"',
                            entrada="".join(p + "\n" for p in ("AUTH " + senha,) + pedidos), tempo=60)
            linhas = feito.stdout.split("\n")
            if feito.returncode == 0 and linhas and linhas[0].strip() == "OK":
                return [x.strip() for x in linhas[1:] if x.strip()]
        sair(1, "a fila nao aceitou nenhuma das duas senhas; repita o mesmo passo")

    # O registo antes da fila: sem ele, repetir gerava outra senha e deixava esta la dentro, a valer.
    escrever(ESPEC["trocas"], trocas)
    # As duas valem ao mesmo tempo, e por isso nao ha corte. So em memoria: um arranque da fila le a do Secret.
    if fila("ACL SETUSER default >" + NOVA) != ["OK"]:
        sair(1, "a fila nao aceitou a senha nova; nada mudou nos servicos")
    gravar("a_trocar", NOVA, "")
    reiniciar(False)
    # A sonda da fila le a senha do ficheiro montado, que o no renova em um ou dois minutos.
    for _ in range(60):
        sonda = no_servico("queue", ["/bin/sh", "-c", '[ "$(cksum < /run/kamba/valores/%s)" = "$(cksum)" ]' % NOME], NOVA, 60)
        if sonda.returncode == 0:
            break
        time.sleep(5)
    else:
        sair(1, "o ficheiro da senha nao se renovou na fila em 5 minutos; as duas senhas valem. Repita o mesmo passo")
    # Num passo repetido pode ja ter saido, e tirar outra vez era um erro da fila.
    if fila("AUTH " + VELHA) == ["OK"] and fila("ACL SETUSER default <" + VELHA) != ["OK"]:
        sair(1, "a senha antiga nao saiu da fila; as duas valem. Repita o mesmo passo")
    if not any(x.startswith("WRONGPASS") for x in fila("AUTH " + VELHA)):
        sair(1, "a senha antiga nao foi recusada; repita o mesmo passo")
    fechar(VELHA)
    dizer("a senha antiga foi recusada pela fila")
if ESPEC["depois"] and PASSO in ("trocar", "promover"):
    dizer("falta: " + ESPEC["depois"])
'''


def guiao_da_troca(raiz: Path, classificacao: valores.Classificacao, servicos: Mapping[str, fonte.Servico], nome: str, passo: str,
          kubectl: list[str], confirmado: bool = False, largar: bool = False) -> str:
    from . import aplicar, gerar

    como = classificar(nome, classificacao, servicos)
    if passo != "estado" and (passo in PASSOS_DO_ANEL) != (como["tipo"] == "anel"):
        serve = ", ".join(PASSOS_DO_ANEL) if como["tipo"] == "anel" else "trocar"
        raise aplicar.Recusado(f"trocar: `{nome}` e do tipo `{como['tipo']}`: os passos sao {serve}")
    c = classificacao.configuracao
    especificacao = {
        "ambiente": "staging", "kubectl": kubectl, "segredo": valores.SEGREDO, "nomes_cm": valores.NOMES,
        "trocas": c.ambiente.segredo_das_trocas, "espaco": gerar.espaco(), "openssl": list(env_dev.OPENSSL_DO_GRPC),
        "lancador": list(fonte.LANCADOR), "nome": nome, "passo": passo, "admin": c.valores["POSTGRES_USER"],
        "base": c.valores["CHATWOOT_DB" if nome == "CHATWOOT_DB_PASSWORD" else "KAMBA_DB_NAME"],
        "passar_em": PASSAR.get(nome, ""), "confirmar": CONFIRMAR.get(nome, ""), "confirmado": confirmado, "largar": largar,
        "cifrados": sorted(c.cifrados) if nome == "KAMBA_SECRET_KEK_TOKEN_CLIENTE" else [],
        "depois": DEPOIS.get(nome, ""), **como,
    }
    codificada = base64.b64encode(json.dumps(especificacao).encode()).decode()
    # A cabeca do guiao do `segredos`: as recusas de ambiente, a leitura do Secret e os geradores sao os mesmos.
    cabeca, corte, _ = valores.GUIAO.partition("def do_no(como):")
    if not corte:
        raise aplicar.Recusado("trocar: o guiao do `segredos` mudou de forma")
    return cabeca.replace("@ESPEC@", codificada) + CORPO


def comando(raiz: Path, opcoes, transporte: list[str] | None = None) -> int:
    from . import aplicar

    aplicar.exigir_staging(opcoes.ambiente, {})
    servicos = fonte.ler(raiz)
    classificacao = valores.Classificacao(raiz, servicos, valores.Configuracao(raiz))
    texto = guiao_da_troca(raiz, classificacao, servicos, opcoes.nome, opcoes.passo, ["k3s", "kubectl"], opcoes.confirmado,
                  opcoes.largar_telefones)
    if transporte is None:
        transporte = valores.transporte_ssh(opcoes.ssh, opcoes.chave, opcoes.doppler)
    # Abaixo do prazo da reserva: passado dele, uma instalacao podia comecar a meio. Um passo cortado repete-se.
    return valores.correr_no_no(transporte, texto, tempo=2600, em_directo=True)


def argumentos(analisador) -> None:
    analisador.add_argument("--ambiente", required=True)
    analisador.add_argument("--ssh", required=True, help="o destino do ssh; nao se versiona")
    analisador.add_argument("--chave", type=Path, required=True)
    analisador.add_argument("--nome", required=True, help="KAMBA_SECRET_...")
    analisador.add_argument("--passo", required=True, choices=PASSOS)
    analisador.add_argument("--confirmado", action="store_true", help="o que o `retirar` pede para confirmar esta confirmado")
    analisador.add_argument("--largar-telefones", action="store_true", help="so na `pepper_contact_hmac` (RB-K07 §3.5)")
    analisador.add_argument("--doppler", action="store_true", help="um valor de fora chega ao no por `doppler run --`")


__all__ = ["classificar", "guiao", "comando", "argumentos"]
