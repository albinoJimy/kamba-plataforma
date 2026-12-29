"""O painel do atendimento em producao: preparar o Chatwoot, e dar ou tirar o acesso a uma pessoa (KAM-590).

    python -m release --root .. prod atendimento --kubeconfig F --contexto C
    python -m release --root .. prod dar-acesso --kubeconfig F --contexto C --tenant <uuid> --nome <nome> --email <email>
    python -m release --root .. prod tirar-acesso --kubeconfig F --contexto C --tenant <uuid> --email <email>

**`atendimento`**, uma vez, depois do primeiro `prod instalar` e antes de ligar a primeira loja. Um Chatwoot novo nao
serve ninguem: nao conhece o *token* com que a KAMBA lhe cria as contas (o `atendimento.ts ligar` da 401), e manda
quem abre o painel para uma pagina que cria o primeiro administrador. Essa pagina a borda nao a encaminha, e ainda bem:
quem la chegasse primeiro ficava com tudo. O comando regista o *token* do cofre e fecha essa pagina. Repetir nao muda
nada; depois de trocar o *token*, regista o novo.

**`dar-acesso`** cria a pessoa na conta da loja, sempre como `agent`: um administrador da conta chega a rede interna
pelos *webhooks* dela (KAM-333) e pode desligar o assistente. Da um endereco para ela escolher a palavra-passe, que
serve uma vez e dura 6 horas. **Quem tiver esse endereco entra por ela**: da-se a propria, por um canal so dela. Repetir
da outro endereco e o anterior deixa de servir; a palavra-passe que ja la estava continua ate alguem o usar.

**`tirar-acesso`** retira-a da loja, e apaga-a do Chatwoot se nao estiver noutra. As sessoes abertas dela acabam.

O codigo Ruby corre dentro do contentor do `chatwoot`, com o ambiente dele. O que ele precisa vai pela entrada, e nao na
linha de comandos; uma falha diz so o nome dela.
"""

from __future__ import annotations

import base64
import json
import re

from k3s_staging import aplicar, fonte
from k3s_staging.ambiente import PROD

PLATAFORMA = "KAMBA_SECRET_" + "CHATWOOT_PLATFORM_TOKEN"
APP = "kamba-prod"
_TENANT = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,190}")

PREPARAR = """
d = JSON.parse(STDIN.read)
app = PlatformApp.find_or_create_by!(name: d["nome"])
t = app.access_token || app.create_access_token!
estado = app.previously_new_record? ? "criada" : (t.token == d["token"] ? "mantida" : "actualizada")
t.update!(token: d["token"]) unless t.token == d["token"]
chave = ::Redis::Alfred::CHATWOOT_INSTALLATION_ONBOARDING
aberta = ::Redis::Alfred.get(chave).present?
::Redis::Alfred.delete(chave) if aberta
puts JSON.generate({ platform_app: estado, instalacao: aberta ? "fechada" : "ja_fechada" })
"""

#: A conta de uma loja tem o nome que o `ProvisionadorDoChatwoot` lhe da. Duas com o mesmo nome recusam.
_CONTA = """
d = JSON.parse(STDIN.read)
def fim(r) = (puts(JSON.generate(r)); exit)
contas = Account.where(name: "kamba-#{d["tenant"]}").to_a
fim({ erro: contas.empty? ? "loja_por_ligar" : "duas_contas" }) if contas.size != 1
conta = contas.first
pessoa = User.from_email(d["email"])
na_conta = pessoa && AccountUser.find_by(account: conta, user: pessoa)
fim({ erro: "nao_e_de_uma_pessoa" }) if d["email"].downcase.end_with?("@handoff.invalid")
"""

DAR = _CONTA + """
fim({ erro: "ja_e_administrador" }) if na_conta&.administrator?
estado = na_conta ? "ja_tinha" : "dado"
ActiveRecord::Base.transaction do
  unless pessoa
    senha = "Aa1-" + SecureRandom.urlsafe_base64(24)
    pessoa = User.new(name: d["nome"], email: d["email"], password: senha, password_confirmation: senha)
    pessoa.skip_confirmation!
    pessoa.save!
  end
  AccountUser.create!(account: conta, user: pessoa, role: :agent) unless na_conta
  conta.inboxes.each { |i| InboxMember.find_or_create_by!(inbox: i, user: pessoa) }
end
base = ENV.fetch("FRONTEND_URL").chomp("/")
fim({ acesso: estado, endereco: "#{base}/app/auth/password/edit?reset_password_token=#{pessoa.send(:set_reset_password_token)}" })
"""

TIRAR = _CONTA + """
fim({ acesso: "nao_tinha" }) unless na_conta
fim({ erro: "ja_e_administrador" }) if na_conta.administrator?
InboxMember.where(user: pessoa, inbox: conta.inboxes).destroy_all
na_conta.destroy!
pessoa.update!(tokens: {})
sobra = AccountUser.exists?(user_id: pessoa.id)
pessoa.destroy! unless sobra
fim({ acesso: "tirado", pessoa: sobra ? "noutra_loja" : "apagada" })
"""

ERROS = {
    "loja_por_ligar": "a loja nao tem conta no Chatwoot: corra antes o `atendimento.ts ligar` (docs/runbooks/atendimento-de-uma-loja.md)",
    "duas_contas": "ha mais do que uma conta com o nome desta loja: veja-se no Chatwoot antes de repetir",
    "nao_e_de_uma_pessoa": "esse endereco e do utilizador da KAMBA, e nao de uma pessoa",
    "ja_e_administrador": "essa pessoa e administradora da conta, e este comando so trata de quem atende",
}


def no_chatwoot(cluster: aplicar.Cluster, ruby: str, dados: dict) -> dict:
    """Corre no contentor do `chatwoot`. O que ele escreve pode levar um endereco de entrada: nunca se mostra."""
    feito = cluster.correr("exec", "-i", "deployment/chatwoot", "-c", "chatwoot", "--", *fonte.LANCADOR,
                           "bundle", "exec", "rails", "runner", ruby, entrada=json.dumps(dados), tempo=300)
    for linha in reversed(feito.stdout.strip().splitlines()):
        try:
            r = json.loads(linha)
        except ValueError:
            continue
        if isinstance(r, dict) and feito.returncode == 0:
            if "erro" in r:
                raise aplicar.Recusado(ERROS.get(r["erro"], "o Chatwoot recusou"))
            return r
        break
    classe = re.search(r"\b(?:[A-Z][A-Za-z]+::)*[A-Z][A-Za-z]*(?:Error|Invalid|NotFound)\b", feito.stderr)
    raise aplicar.Falhou(f"o Chatwoot nao fez o pedido ({classe[0] if classe else f'codigo {feito.returncode}'})")


def preparar(cluster: aplicar.Cluster) -> int:
    lido = cluster.exigir("get", "secret", PROD.segredo, "-o", f"jsonpath={{.data.{PLATAFORMA}}}").strip()
    token = base64.b64decode(lido).decode() if lido else ""
    if not token:
        raise aplicar.Recusado(f"o cluster nao tem o {PLATAFORMA}: corra antes o `k3s_staging valores-de-prod`")
    r = no_chatwoot(cluster, PREPARAR, {"nome": APP, "token": token})
    print(f"atendimento: token da plataforma {r['platform_app']}; pagina de instalacao {r['instalacao']}")
    return 0


def _pessoa(opcoes) -> dict[str, str]:
    if not _TENANT.fullmatch(opcoes.tenant):
        raise aplicar.Recusado("--tenant nao e o identificador de uma loja")
    if not _EMAIL.fullmatch(opcoes.email):
        raise aplicar.Recusado("--email nao e um endereco")
    return {"tenant": opcoes.tenant, "email": opcoes.email}


def dar(cluster: aplicar.Cluster, opcoes) -> int:
    pessoa = _pessoa(opcoes)
    if not opcoes.nome.strip():
        raise aplicar.Recusado("--nome vazio")
    r = no_chatwoot(cluster, DAR, {**pessoa, "nome": opcoes.nome.strip()})
    print(f"atendimento: acesso {r['acesso']}. O endereco serve uma vez, dura 6 horas, e so a propria o pode ter:")
    print(r["endereco"])
    return 0


def tirar(cluster: aplicar.Cluster, opcoes) -> int:
    r = no_chatwoot(cluster, TIRAR, _pessoa(opcoes))
    print(f"atendimento: acesso {r['acesso']}" + (f", pessoa {r['pessoa']}" if "pessoa" in r else ""))
    return 0
