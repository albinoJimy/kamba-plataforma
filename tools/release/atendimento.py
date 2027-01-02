"""O painel do atendimento em producao: preparar o Chatwoot, e dar ou tirar o acesso a uma pessoa (KAM-590).

    python -m release --root .. prod atendimento --kubeconfig F --contexto C
    python -m release --root .. prod dar-acesso --kubeconfig F --contexto C --tenant <uuid> --nome <nome> --email <email>
    python -m release --root .. prod tirar-acesso --kubeconfig F --contexto C --tenant <uuid> --email <email>
    python -m release --root .. prod acessos --kubeconfig F --contexto C --tenant <uuid>

**`atendimento`**, uma vez, depois do primeiro `prod instalar` e antes de ligar a primeira loja. Um Chatwoot novo nao
serve ninguem: nao conhece o *token* com que a KAMBA lhe cria as contas (o `atendimento.ts ligar` da 401), e manda
quem abre o painel para uma pagina que cria o primeiro administrador. Essa pagina a borda nao a encaminha, e ainda bem:
quem la chegasse primeiro ficava com tudo. O comando regista o *token* do cofre e fecha essa pagina. Repetir nao muda
nada; depois de trocar o *token*, regista o novo.

**`dar-acesso`** junta a pessoa a conta da loja, sempre como `agent`. Um administrador da conta criava *webhooks*, que a
rede interna aceita (KAM-333), e podia desligar o assistente. **Um `agent` ainda la faz pedidos, mas so de leitura**: o
Chatwoot vai buscar uma imagem ao endereco que lhe derem. Da um endereco para a pessoa escolher a palavra-passe, que
serve uma vez e dura 6 horas. **Quem o tiver entra por ela**: da-se so a propria. Repetir da outro e mata o anterior.

**A palavra-passe e da pessoa, e nao da loja.** Quem ja atende noutra entra com a que tem, e o comando nao da endereco:
abria tambem as outras a quem o recebesse. Se ela a esqueceu, `--abre-todas-as-lojas` di-lo por escrito.

**`tirar-acesso`** retira-a da loja, e apaga-a do Chatwoot se nao estiver noutra. As sessoes e o endereco por usar
acabam. **`acessos`** diz quem atende uma loja.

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

#: A conta de uma loja acaba na marca que o `nomeDaConta` (`packages/core-ts/src/hnd/chatwoot.ts`) lhe da. Duas com o mesmo nome recusam.
_CONTA = """
d = JSON.parse(STDIN.read)
def fim(r) = (puts(JSON.generate(r)); exit)
marca = "kamba-#{d["tenant"]}"
contas = Account.where("name = ? OR name LIKE ?", marca, "% · #{marca}").to_a
fim({ erro: contas.empty? ? "loja_por_ligar" : "duas_contas" }) if contas.size != 1
conta = contas.first
"""

_PESSOA = _CONTA + """
fim({ erro: "nao_e_de_uma_pessoa" }) if d["email"].downcase.end_with?("@handoff.invalid")
pessoa = User.from_email(d["email"])
# Um administrador, desta conta ou de outra, ou da instalacao inteira, nao e de quem atende: nem se lhe mexe.
if pessoa && (pessoa.type == "SuperAdmin" || AccountUser.where(user_id: pessoa.id).any?(&:administrator?))
  fim({ erro: "e_administrador" })
end
na_conta = pessoa && AccountUser.find_by(account: conta, user: pessoa)
"""

DAR = _PESSOA + """
estado = na_conta ? "ja_tinha" : "dado"
noutra = pessoa && AccountUser.where(user_id: pessoa.id).where.not(account_id: conta.id).exists?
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
fim({ acesso: estado }) if noutra && !d["todas"]
base = ENV.fetch("FRONTEND_URL").chomp("/")
fim({ acesso: estado, endereco: "#{base}/app/auth/password/edit?reset_password_token=#{pessoa.send(:set_reset_password_token)}" })
"""

TIRAR = _PESSOA + """
fim({ erro: "nao_tinha" }) unless na_conta
InboxMember.where(user: pessoa, inbox: conta.inboxes).destroy_all
na_conta.destroy!
pessoa.update!(tokens: {}, reset_password_token: nil, reset_password_sent_at: nil)
sobra = AccountUser.exists?(user_id: pessoa.id)
pessoa.destroy! unless sobra
fim({ pessoa: sobra ? "noutra_loja" : "apagada" })
"""

ACESSOS = _CONTA + """
gente = AccountUser.where(account: conta).includes(:user).map(&:user).reject { |u| u.email.end_with?("@handoff.invalid") }
fim({ pessoas: gente.map { |u| [u.name, u.email] }.sort })
"""

ERROS = {
    "loja_por_ligar": "a loja nao tem conta no Chatwoot: corra antes o `atendimento.ts ligar` (docs/runbooks/atendimento-de-uma-loja.md)",
    "duas_contas": "ha mais do que uma conta com o nome desta loja: veja-se no Chatwoot antes de repetir",
    "nao_e_de_uma_pessoa": "esse endereco e do utilizador da KAMBA, e nao de uma pessoa",
    "e_administrador": "essa pessoa e administradora no Chatwoot, desta conta ou de outra: este comando so trata de quem atende",
    "nao_tinha": "essa pessoa nao tem acesso a esta loja; o `prod acessos` diz quem tem",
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


def _loja(opcoes) -> dict[str, object]:
    if not _TENANT.fullmatch(opcoes.tenant):
        raise aplicar.Recusado("--tenant nao e o identificador de uma loja")
    return {"tenant": opcoes.tenant}


def _pessoa(opcoes) -> dict[str, object]:
    if not _EMAIL.fullmatch(opcoes.email):
        raise aplicar.Recusado("--email nao e um endereco")
    return {**_loja(opcoes), "email": opcoes.email}


def dar(cluster: aplicar.Cluster, opcoes) -> int:
    pessoa = _pessoa(opcoes)
    if not opcoes.nome.strip():
        raise aplicar.Recusado("--nome vazio")
    r = no_chatwoot(cluster, DAR, {**pessoa, "nome": opcoes.nome.strip(), "todas": opcoes.abre_todas_as_lojas})
    if "endereco" not in r:
        print(f"atendimento: acesso {r['acesso']}. Ja atende noutra loja, e entra com a palavra-passe que tem")
        return 0
    print(f"atendimento: acesso {r['acesso']}. O endereco serve uma vez, dura 6 horas, e so a propria o pode ter:")
    print(r["endereco"])
    return 0


def tirar(cluster: aplicar.Cluster, opcoes) -> int:
    r = no_chatwoot(cluster, TIRAR, _pessoa(opcoes))
    print(f"atendimento: acesso tirado; {'continua noutra loja' if r['pessoa'] == 'noutra_loja' else 'pessoa apagada do Chatwoot'}")
    return 0


def acessos(cluster: aplicar.Cluster, opcoes) -> int:
    r = no_chatwoot(cluster, ACESSOS, _loja(opcoes))
    print(f"atendimento: {len(r['pessoas'])} pessoa(s)")
    for nome, email in r["pessoas"]:
        print(f"  {nome} <{email}>")
    return 0


#: As accoes do `prod` que vivem aqui.
ACCOES = {"atendimento": lambda cluster, _opcoes: preparar(cluster), "dar-acesso": dar, "tirar-acesso": tirar, "acessos": acessos}


def argumentos(analisador, accao: str) -> None:
    if accao != "atendimento":
        analisador.add_argument("--tenant", required=True, help="o identificador da loja")
    if accao in ("dar-acesso", "tirar-acesso"):
        analisador.add_argument("--email", required=True)
    if accao == "dar-acesso":
        analisador.add_argument("--nome", required=True)
        analisador.add_argument("--abre-todas-as-lojas", action="store_true",
                                help="da um endereco a quem ja atende noutra loja: abre-as todas")
