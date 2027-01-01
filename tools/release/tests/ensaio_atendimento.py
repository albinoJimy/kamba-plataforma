"""O painel do atendimento de producao, com o Chatwoot verdadeiro (KAM-590).

    python -m release.tests.ensaio_atendimento        # a partir de tools/

Levanta numa rede Docker propria a base, a fila, o Chatwoot do compose de `prod` (com o mesmo ambiente fechado: sem
escrita, sem capacidades) e a borda gerada para o k3s de `prod`, e pede tudo pela borda, com o `X-Forwarded-For` que o
Traefik poe. Mede:

- que num Chatwoot novo ninguem entra, e a API de plataforma nao aceita o *token* da KAMBA;
- o `prod atendimento`, duas vezes: o *token* passa a servir, e a pagina de instalacao fecha;
- o `prod dar-acesso`: o endereco deixa escolher a palavra-passe uma so vez, e a pessoa entra, le a conversa da loja
  dela e nao le a de outra; nao e administradora;
- o `prod tirar-acesso`: a sessao aberta acaba, e a pessoa sai do Chatwoot;
- o nome da conta com o da loja e sem ele (KAM-647): a primeira loja tem-no, e a outra e das que nasceram antes;
- o limite de tentativas de entrada: conta por quem pede, e um `X-Forwarded-For` de quem pede nao o contorna.

Sai 0 com tudo verdadeiro, 1 com alguma coisa falsa, 2 sem Docker. Nao escreve enderecos de entrada nem *tokens*.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from release import atendimento, prod

RAIZ = Path(__file__).resolve().parents[3]
COMPOSE = (RAIZ / "infra/compose/docker-compose.prod.yml").read_text(encoding="utf-8")
BORDA = RAIZ / "infra/k3s/prod/Caddyfile"
LOJA, OUTRA = "00000000-0000-4000-8000-000000590001", "00000000-0000-4000-8000-000000590002"
EMAIL = "ana@exemplo.invalid"
#: Um endereco publico de documentacao, o de quem pede; e o do Traefik, que e privado.
QUEM_PEDE, TRAEFIK = "198.51.100.7", "10.42.0.9"

SEMENTE = """
d = JSON.parse(STDIN.read)
r = d["lojas"].each_with_index.map do |t, n|
  a = Account.create!(name: n.zero? ? "Boutique da Ana · kamba-#{t}" : "kamba-#{t}")
  i = Inbox.create!(account: a, name: "WhatsApp", channel: Channel::Api.create!(account: a))
  c = ContactInboxWithContactBuilder.new(inbox: i, contact_attributes: { name: "Cliente" }).perform
  v = Conversation.create!(account: a, inbox: i, contact: c.contact, contact_inbox: c, status: :open)
  v.messages.create!(account: a, inbox: i, message_type: :incoming, content: "Bom dia", sender: c.contact)
  [a.id, v.display_id]
end
puts JSON.generate(r)
"""


def docker(*args: str, entrada: str | None = None, verificar: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["docker", *args], input=entrada, capture_output=True, text=True, encoding="utf-8")
    if verificar and r.returncode != 0:
        raise RuntimeError(f"docker {args[0]}: {r.stderr.strip()[-300:]}")
    return r


def imagem(servico: str) -> str:
    achado = re.search(rf"(?ms)^  {servico}:\n.*?^    image: (?:\$\{{\w+:-)?([^\s}}]+@sha256:[0-9a-f]{{64}})", COMPOSE)
    if achado is None:
        raise SystemExit(f"ensaio_atendimento: o {servico} do compose de prod nao tem imagem com digest")
    return achado[1]


class Pilha:
    """Faz de cluster para o `atendimento.py`: o `exec` e no contentor, e o Secret tem o *token*."""

    def __init__(self) -> None:
        self.s = secrets.token_hex(3)
        self.token = secrets.token_urlsafe(24)
        senha = secrets.token_hex(12)
        ambiente = {
            "RAILS_ENV": "production", "INSTALLATION_ENV": "docker", "DISABLE_ENTERPRISE": "true",
            "ENABLE_ACCOUNT_SIGNUP": "false", "POSTGRES_HOST": "postgres", "POSTGRES_DATABASE": "kamba_chatwoot",
            "POSTGRES_USERNAME": "postgres", "POSTGRES_PASSWORD": senha, "REDIS_URL": "redis://queue:6379/1",
            "SECRET_KEY_BASE": secrets.token_hex(32), "FRONTEND_URL": "https://painel.invalid",
            "SAFE_FETCH_ALLOW_PRIVATE_NETWORK": "true", "DEFAULT_LOCALE": "pt",
        }
        self.ambiente = [x for n, v in ambiente.items() for x in ("-e", f"{n}={v}")]
        self.nomes = [self.nome(x) for x in ("postgres", "queue", "chatwoot", "borda")]
        self.senha = senha

    def nome(self, servico: str) -> str:
        return f"kam590-{servico}-{self.s}"

    def levantar(self) -> None:
        rede = ("--network", f"kam590-{self.s}")
        docker("network", "create", f"kam590-{self.s}")
        docker("run", "-d", "--name", self.nome("postgres"), *rede, "--network-alias", "postgres",
               "-e", f"POSTGRES_PASSWORD={self.senha}", imagem("postgres"))
        docker("run", "-d", "--name", self.nome("queue"), *rede, "--network-alias", "queue", imagem("queue"))
        for _ in range(60):
            if docker("exec", self.nome("postgres"), "pg_isready", "-h", "127.0.0.1", verificar=False).returncode == 0:
                break
            time.sleep(1)
        docker("run", "--rm", *rede, *self.ambiente, imagem("chatwoot"), "bundle", "exec", "rails", "db:chatwoot_prepare")
        bloco = re.search(r"(?ms)^  chatwoot:\n.*?^  \S", COMPOSE)[0]
        pastas = [x for p in re.findall(r"(?m)^      - (/(?:app/)?tmp:\S+|/app/\w+:size\S+)$", bloco) for x in ("--tmpfs", p)]
        docker("run", "-d", "--name", self.nome("chatwoot"), *rede, "--network-alias", "chatwoot", "--user", "1001:1001",
               "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", *pastas, *self.ambiente,
               imagem("chatwoot"), "bundle", "exec", "rails", "server", "-b", "0.0.0.0", "-p", "3000")
        docker("run", "-d", "--name", self.nome("borda"), *rede, "-p", "127.0.0.1::8443",
               "-v", f"{BORDA}:/etc/caddy/Caddyfile:ro", imagem("proxy-tls"))
        self.porta = int(docker("port", self.nome("borda"), "8443/tcp").stdout.split()[0].rsplit(":", 1)[1])
        for _ in range(120):
            with contextlib.suppress(OSError):
                if self.pedir("GET", "/manifest.json")[0] == 200:
                    return
            time.sleep(1)
        raise RuntimeError("o Chatwoot nao respondeu pela borda")

    def deitar(self) -> None:
        for nome in self.nomes:
            docker("rm", "-f", "-v", nome, verificar=False)
        docker("network", "rm", f"kam590-{self.s}", verificar=False)

    def pedir(self, verbo: str, caminho: str, corpo: dict | None = None, sessao: dict | None = None,
              de: str = QUEM_PEDE, **mais: str) -> tuple[int, dict, dict]:
        """Um pedido pela borda, com o `X-Forwarded-For` que o Traefik escreve."""
        pedido = urllib.request.Request(
            f"http://127.0.0.1:{self.porta}{caminho}", method=verbo,
            data=json.dumps(corpo).encode() if corpo is not None else None,
            headers={"Content-Type": "application/json", "X-Forwarded-For": f"{de}, {TRAEFIK}", **(sessao or {}), **mais})

        class SemSeguir(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *_args):
                return None

        try:
            r = urllib.request.build_opener(urllib.request.ProxyHandler({}), SemSeguir).open(pedido, timeout=60)
        except urllib.error.HTTPError as erro:
            r = erro
        texto = r.read().decode("utf-8", "replace")
        try:
            lido = json.loads(texto)
        except ValueError:
            lido = {}
        return r.status, {n.lower(): x for n, x in r.headers.items()}, lido if isinstance(lido, dict) else {}

    def rails(self, ruby: str, dados: dict) -> object:
        r = docker("exec", "-i", self.nome("chatwoot"), "bundle", "exec", "rails", "runner", ruby, entrada=json.dumps(dados))
        return json.loads(r.stdout.strip().splitlines()[-1])

    def plataforma(self) -> int:
        """O que o `atendimento.ts ligar` pede primeiro, por dentro da rede: a API de plataforma com o nosso *token*."""
        r = docker("exec", "-i", self.nome("chatwoot"), "ruby", "-rnet/http", "-e",
                   'puts Net::HTTP.post(URI("http://127.0.0.1:3000/platform/api/v1/accounts"), %q({"name":"ensaio"}), '
                   '"api_access_token" => STDIN.read, "Content-Type" => "application/json").code', entrada=self.token)
        return int(r.stdout)

    # O que o `atendimento.py` chama de um cluster.
    def correr(self, *args: str, entrada: str | None = None, tempo: float = 0) -> subprocess.CompletedProcess:
        comando = args[args.index("--") + 3:]  # sem o lancador: aqui o ambiente ja vem no contentor
        return docker("exec", "-i", self.nome("chatwoot"), *comando, entrada=entrada, verificar=False)

    def exigir(self, *args: str, **_opcoes) -> str:
        assert args[:2] == ("get", "secret") and atendimento.PLATAFORMA in args[-1]
        return base64.b64encode(self.token.encode()).decode()


def mandar(pilha: Pilha, accao: str, *args: str) -> tuple[int, str]:
    """O comando `prod <accao>` inteiro, com as opcoes dele, menos a abertura do cluster."""
    analisador = argparse.ArgumentParser()
    prod.argumentos(analisador)
    opcoes = analisador.parse_args([accao, "--kubeconfig", "x", "--contexto", "x", *args])
    original, prod.abrir = prod.abrir, lambda *_: pilha
    saida = io.StringIO()
    try:
        with contextlib.redirect_stdout(saida), contextlib.redirect_stderr(saida):
            codigo = prod.comando(RAIZ, opcoes)
    finally:
        prod.abrir = original
    return codigo, saida.getvalue()


#: Quem gere a outra loja, e quem gere a instalacao: o comando nao lhes toca.
GESTORES = """
d = JSON.parse(STDIN.read)
faz = ->(classe, email) { u = classe.new(name: "G", email: email, password: "Aa1!xxxxxxxx"); u.skip_confirmation!; u.save!; u }
AccountUser.create!(account: Account.find_by!(name: "kamba-#{d["loja"]}"), user: faz.(User, "gestor@exemplo.invalid"), role: :administrator)
faz.(SuperAdmin, "raiz@exemplo.invalid")
puts "{}"
"""


def correr(pilha: Pilha) -> dict[str, object]:
    v: dict[str, object] = {}
    estado, cabecalhos, _ = pilha.pedir("GET", "/app/login")
    v["um Chatwoot novo manda para a pagina de instalacao"] = (
        estado == 302 and cabecalhos.get("location", "").endswith("/installation/onboarding"))
    v["a borda nao a encaminha"] = pilha.pedir("GET", "/installation/onboarding")[0] == 404
    v["o token da KAMBA ainda nao serve"] = pilha.plataforma() == 401
    um, dois = mandar(pilha, "atendimento"), mandar(pilha, "atendimento")
    v["prod atendimento"] = um == (0, "atendimento: token da plataforma criada; pagina de instalacao fechada\n")
    v["e repeti-lo nao muda nada"] = dois == (0, "atendimento: token da plataforma mantida; pagina de instalacao ja_fechada\n")
    v["o token da KAMBA serve"] = pilha.plataforma() == 200
    v["a pagina de entrada abre"] = pilha.pedir("GET", "/app/login")[0] == 200

    (conta, conversa), (alheia, _) = pilha.rails(SEMENTE, {"lojas": [LOJA, OUTRA]})
    pessoa = ("--tenant", LOJA, "--email", EMAIL)
    v["uma loja por ligar recusa"] = mandar(pilha, "dar-acesso", "--tenant", LOJA[:-1] + "9", "--email", EMAIL,
                                             "--nome", "Ana")[0] == 1
    codigo, texto = mandar(pilha, "dar-acesso", *pessoa, "--nome", "Ana")
    v["prod dar-acesso"] = codigo == 0
    velho = urllib.parse.parse_qs(urllib.parse.urlsplit(texto.split()[-1]).query)["reset_password_token"][0]
    codigo, texto = mandar(pilha, "dar-acesso", *pessoa, "--nome", "Ana")
    endereco = urllib.parse.urlsplit(texto.split()[-1])
    v["a pagina do endereco abre"] = pilha.pedir("GET", f"{endereco.path}?{endereco.query}")[0] == 200
    novo = urllib.parse.parse_qs(endereco.query)["reset_password_token"][0]
    senha = "Aa1!" + secrets.token_urlsafe(12)

    def escolher(bilhete: str) -> int:
        return pilha.pedir("PUT", "/auth/password", {"reset_password_token": bilhete, "password": senha,
                                                     "password_confirmation": senha})[0]

    v["o endereco anterior deixa de servir"] = escolher(velho) == 422
    v["o endereco serve"] = escolher(novo) == 200
    v["e so uma vez"] = escolher(novo) == 422
    estado, cabecalhos, _ = pilha.pedir("POST", "/auth/sign_in", {"email": EMAIL, "password": senha})
    sessao = {n: cabecalhos.get(n, "") for n in ("access-token", "client", "uid", "token-type")}
    v["a pessoa entra"] = estado == 200
    estado, _, perfil = pilha.pedir("GET", "/api/v1/profile", sessao=sessao)
    v["so na loja dela, e sem ser administradora"] = [(c["id"], c["role"]) for c in perfil.get("accounts", [])] == [(conta, "agent")]
    v["le a conversa da loja dela"] = pilha.pedir("GET", f"/api/v1/accounts/{conta}/conversations/{conversa}", sessao=sessao)[0] == 200
    v["nao le a de outra loja"] = pilha.pedir("GET", f"/api/v1/accounts/{alheia}/conversations", sessao=sessao)[0] == 401
    v["nao cria webhooks"] = pilha.pedir("POST", f"/api/v1/accounts/{conta}/webhooks",
                                         {"webhook": {"url": "http://queue:6379"}}, sessao)[0] == 401
    v["ninguem se regista sozinho"] = pilha.pedir("POST", "/api/v1/accounts", {
        "account_name": "x", "email": "x@exemplo.invalid", "user_full_name": "x", "password": senha})[0] in (403, 404)
    # A mesma pessoa em duas lojas, e as recusas, com o Ruby verdadeiro.
    noutra = ("--tenant", OUTRA, "--email", EMAIL)
    codigo, texto = mandar(pilha, "dar-acesso", *noutra, "--nome", "Ana")
    v["quem ja atende noutra loja junta-se sem endereco"] = codigo == 0 and "acesso dado" in texto and "http" not in texto
    v["e a palavra-passe dela continua"] = pilha.pedir("GET", f"/api/v1/accounts/{alheia}/conversations", sessao=sessao)[0] == 200
    codigo, texto = mandar(pilha, "dar-acesso", *noutra, "--nome", "Ana", "--abre-todas-as-lojas")
    pendente = texto.strip().rsplit("=", 1)[-1]
    v["o endereco para todas as lojas pede-se por escrito"] = codigo == 0 and "http" in texto
    v["prod acessos"] = mandar(pilha, "acessos", "--tenant", LOJA) == (0, f"atendimento: 1 pessoa(s)\n  Ana <{EMAIL}>\n")
    v["tirar de uma loja deixa a outra"] = mandar(pilha, "tirar-acesso", *noutra) == (
        0, "atendimento: acesso tirado; continua noutra loja\n")
    v["e mata o endereco por usar"] = escolher(pendente) == 422
    v["e as sessoes"] = pilha.pedir("GET", "/api/v1/profile", sessao=sessao)[0] == 401
    pilha.rails(GESTORES, {"loja": OUTRA})
    for quem in ("gestor", "raiz"):
        for accao, mais in (("dar-acesso", ("--nome", "G", "--abre-todas-as-lojas")), ("tirar-acesso", ())):
            codigo, texto = mandar(pilha, accao, "--tenant", LOJA, "--email", f"{quem}@exemplo.invalid", *mais)
            v[f"{accao} recusa: {quem}"] = codigo == 1 and "administradora" in texto and "http" not in texto
    codigo, texto = mandar(pilha, "tirar-acesso", "--tenant", LOJA, "--email", "anna@exemplo.invalid")
    v["um email enganado recusa"] = codigo == 1 and "prod acessos" in texto
    codigo, texto = mandar(pilha, "tirar-acesso", "--tenant", LOJA, "--email", f"kamba-{LOJA}@handoff.invalid")
    v["o utilizador da KAMBA recusa"] = codigo == 1

    estado, cabecalhos, _ = pilha.pedir("POST", "/auth/sign_in", {"email": EMAIL, "password": senha}, de="203.0.113.9")
    sessao = {n: cabecalhos.get(n, "") for n in ("access-token", "client", "uid", "token-type")}
    v["a pessoa volta a entrar na primeira"] = estado == 200 and pilha.pedir("GET", "/api/v1/profile", sessao=sessao)[0] == 200
    v["prod tirar-acesso"] = mandar(pilha, "tirar-acesso", *pessoa) == (0, "atendimento: acesso tirado; pessoa apagada do Chatwoot\n")
    v["a sessao aberta acabou"] = pilha.pedir("GET", "/api/v1/profile", sessao=sessao)[0] == 401

    def errar(de: str, **mais: str) -> int:
        return pilha.pedir("POST", "/auth/sign_in", {"email": f"{secrets.token_hex(4)}@exemplo.invalid", "password": "x"},
                           de=de, **mais)[0]

    ensaios = [errar("203.0.113.5") for _ in range(6)]
    v["cinco tentativas, e a sexta trava"] = ensaios == [401] * 5 + [429]
    # O Traefik poe o endereco verdadeiro no fim, e o que quem pede inventou fica antes dele.
    v["inventar outro endereco nao destrava"] = errar("192.0.2.77, 203.0.113.5") == 429
    # O Rack le o `Forwarded` antes do outro: a borda tira-o.
    v["nem pelo Forwarded"] = errar("203.0.113.5", Forwarded="for=198.51.100.44") == 429
    v["outra pessoa entra a mesma"] = errar("203.0.113.6") == 401
    return v


def main() -> int:
    if docker("version", verificar=False).returncode != 0:
        print("ensaio_atendimento: sem Docker", file=sys.stderr)
        return 2
    pilha = Pilha()
    try:
        pilha.levantar()
        v = correr(pilha)
    finally:
        pilha.deitar()
    for nome, certo in v.items():
        print(f"ensaio_atendimento: {'sim' if certo is True else 'NAO'}  {nome}")
    print(f"ensaio_atendimento: {sum(x is True for x in v.values())} de {len(v)}")
    return 0 if all(x is True for x in v.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
