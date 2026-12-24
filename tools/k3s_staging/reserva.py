"""A reserva de `staging`: ou se mede, ou se instala, nunca as duas coisas (KAM-468).

Um ConfigMap, `kamba-reserva` em `kamba-staging`, com um dono e um prazo. Pedem-no os dois lados: cada medicao, pelo
`cli.py`, e o `puxar`, antes da primeira escrita de uma instalacao. Quem chega segundo nao comeca.

**Porque nao ha corrida.** Ler e depois escrever, em dois passos, deixava passar os dois. A primeira reserva e um
`create`, que o cluster recusa se o objecto ja existe; as outras sao um `patch` com o `resourceVersion` que se leu, que o
cluster recusa se alguem escreveu entretanto. Nao se apaga: libertar esvazia o dono, e o objecto fica.

**O relogio e o do no.** Este ficheiro corre la, pelo `ssh`, e o Pod do `puxar` corre no mesmo no: os dois prazos leem-se
na mesma hora, seja qual for a do PC de quem mede.

**O que nao bloqueia:** uma reserva caducada, ilegivel, com a hora no futuro ou com um prazo acima do maximo. Na duvida,
instala-se: uma medicao repete-se, e uma `main` que nunca chega a `staging` nao se ve.

**Uma correccao urgente** instala-se com `reserva urgente --quem ... --motivo ...`: tira a reserva a quem mede, segura-a
para a instalacao, e deixa escrito quem foi, quando e porque. A medicao interrompida da por isso no fim, e reprova.

A jornada G2 corre dentro da instalacao pela funcao, e nao pelo `cli.py`: nao pede reserva nem espera por ela.

So biblioteca padrao: o texto deste ficheiro vai inteiro ao no.
"""

from __future__ import annotations

import datetime as _dt
import json
import secrets
import subprocess
from collections.abc import Callable

NOME = "kamba-reserva"
ESPACO = "kamba-staging"
#: O registo do `puxar` (`tools/release/puxar.py`): com `em_curso`, ha uma instalacao a meio.
REGISTO = "kamba-release"
EM_CURSO = "em_curso"

MEDICAO, INSTALACAO, URGENTE = "medicao", "instalacao", "urgente"
#: O prazo de cada tipo, em minutos: o que se da e o maximo que se aceita ler. *Propostas*.
#: A medicao mais demorada tem 40 min de tecto (`passagem_falhada`); a instalacao tem as duas horas do `Job` do `puxar`;
#: a urgente cobre a publicacao da correccao (4 min) e o `CronJob` (ate 5), com folga.
PRAZOS = {MEDICAO: 45, INSTALACAO: 120, URGENTE: 30}
MAXIMOS = {MEDICAO: 60, INSTALACAO: 120, URGENTE: 30}
#: Quanto a hora de inicio pode ir a frente do relogio de quem le.
FOLGA_S = 120
#: O que uma instalacao pode tomar: o que ja era dela. O `CronJob` nunca corre dois (`concurrencyPolicy: Forbid`),
#: por isso uma reserva de instalacao que ele encontre e de uma que morreu.
DA_INSTALACAO = (INSTALACAO, URGENTE)

Kubectl = Callable[..., subprocess.CompletedProcess]


def _agora() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _texto(momento: _dt.datetime) -> str:
    return momento.strftime("%Y-%m-%dT%H:%M:%SZ")


def _momento(texto: str) -> _dt.datetime:
    return _dt.datetime.strptime(texto, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)


def activa(dados: dict, agora: _dt.datetime) -> bool:
    """Bloqueia? So se tiver dono, tipo conhecido, inicio que ja passou e um prazo por acabar, dentro do maximo."""
    try:
        desde, ate = _momento(dados["desde"]), _momento(dados["ate"])
        maximo = _dt.timedelta(minutes=MAXIMOS[dados["tipo"]])
    except (KeyError, ValueError, TypeError):
        return False
    return bool(dados.get("id")) and desde <= agora + _dt.timedelta(seconds=FOLGA_S) and agora < ate <= desde + maximo


def descrever(dados: dict) -> str:
    return f"{dados.get('tipo')} de {dados.get('quem')} ({dados.get('motivo')}), ate {dados.get('ate')}"


def _ler(kubectl: Kubectl, nome: str) -> tuple[dict, str | None]:
    """O `data` e o `resourceVersion` do ConfigMap; `({}, None)` se nao existe."""
    lido = kubectl("get", "configmap", nome, "--ignore-not-found", "-o", "json")
    if lido.returncode != 0:
        raise OSError(f"kubectl get configmap/{nome} saiu com {lido.returncode}")
    if not lido.stdout.strip():
        return {}, None
    objecto = json.loads(lido.stdout)
    return objecto.get("data") or {}, objecto["metadata"]["resourceVersion"]


def ler(kubectl: Kubectl) -> dict:
    return _ler(kubectl, NOME)[0]


def _escrever(kubectl: Kubectl, dados: dict, versao: str | None) -> bool:
    """`False` se alguem escreveu primeiro; `OSError` se o cluster recusou por outra razao."""
    if versao is None:
        feito = kubectl("create", "-f", "-", entrada=json.dumps({
            "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": NOME, "namespace": ESPACO}, "data": dados,
        }))
        outro_primeiro = "AlreadyExists"
    else:
        feito = kubectl("patch", "configmap", NOME, "--type", "merge", "-p",
                        json.dumps({"metadata": {"resourceVersion": versao}, "data": dados}))
        outro_primeiro = "Conflict"
    if feito.returncode == 0:
        return True
    if outro_primeiro in (feito.stderr or ""):
        return False
    raise OSError(f"a reserva nao se escreveu: o kubectl saiu com {feito.returncode}")


def tomar(kubectl: Kubectl, tipo: str, quem: str, motivo: str, agora: _dt.datetime | None = None,
          minutos: int | None = None) -> tuple[str | None, dict]:
    """`(id, dados)` se ficou reservado; `(None, dados de quem a tem)` se nao."""
    agora = agora or _agora()
    minutos = PRAZOS[tipo] if minutos is None else minutos
    if not 0 < minutos <= MAXIMOS[tipo]:
        raise ValueError(f"o prazo de uma reserva de {tipo} vai de 1 a {MAXIMOS[tipo]} minutos")
    actual, versao = _ler(kubectl, NOME)
    tomavel = {MEDICAO: (), INSTALACAO: DA_INSTALACAO, URGENTE: (MEDICAO, URGENTE)}[tipo]
    if activa(actual, agora) and actual["tipo"] not in tomavel:
        return None, actual
    dados = {"id": secrets.token_hex(8), "tipo": tipo, "quem": quem, "motivo": motivo, "desde": _texto(agora),
             "ate": _texto(agora + _dt.timedelta(minutes=minutos))}
    if tipo == URGENTE:
        # Ficam depois de a reserva acabar: um `patch` seguinte nao lhes toca.
        dados |= {"urgente_quem": quem, "urgente_motivo": motivo, "urgente_hora": _texto(agora),
                  "urgente_por_cima_de": descrever(actual) if activa(actual, agora) else "nada"}
    if _escrever(kubectl, dados, versao):
        return dados["id"], dados
    return None, _ler(kubectl, NOME)[0]


def renovar(kubectl: Kubectl, dono: str, agora: _dt.datetime | None = None, minutos: int | None = None) -> bool:
    """Um prazo novo a contar de agora. `False` se ja nao e de quem pede, ou se caducou."""
    agora = agora or _agora()
    actual, versao = _ler(kubectl, NOME)
    if actual.get("id") != dono or not activa(actual, agora):
        return False
    minutos = PRAZOS[actual["tipo"]] if minutos is None else minutos
    if not 0 < minutos <= MAXIMOS[actual["tipo"]]:
        raise ValueError(f"o prazo de uma reserva de {actual['tipo']} vai de 1 a {MAXIMOS[actual['tipo']]} minutos")
    novo = {"desde": _texto(agora), "ate": _texto(agora + _dt.timedelta(minutes=minutos))}
    return _escrever(kubectl, novo, versao)


def libertar(kubectl: Kubectl, dono: str, agora: _dt.datetime | None = None) -> bool:
    """So o dono liberta. `False` se a reserva ja nao era dele ou tinha caducado: o que mediu nao serve."""
    agora = agora or _agora()
    actual, versao = _ler(kubectl, NOME)
    if actual.get("id") != dono:
        return False
    return _escrever(kubectl, {"id": "", "ate": _texto(agora)}, versao) and activa(actual, agora)


def reservar_medicao(kubectl: Kubectl, quem: str, motivo: str, minutos: int | None = None,
                     agora: _dt.datetime | None = None) -> dict:
    """Reserva para medir, se nao houver uma instalacao a meio. Devolve `{"ok", "id", "porque", "commit"}`."""
    dono, dados = tomar(kubectl, MEDICAO, quem, motivo, agora, minutos)
    if dono is None:
        return {"ok": False, "porque": f"staging esta ocupado: {descrever(dados)}"}
    try:
        registo = _ler(kubectl, REGISTO)[0]
    except OSError:
        libertar(kubectl, dono, agora)
        raise
    # Depois de reservar, e nao antes: um `puxar` antigo, que nao le a reserva, ve-se por aqui.
    if registo.get("staging") == EM_CURSO:
        libertar(kubectl, dono, agora)
        return {"ok": False, "porque": f"ha uma instalacao a meio, do commit {registo.get('commit', '?')[:12]}"}
    return {"ok": True, "id": dono, "ate": dados["ate"], "commit": registo.get("commit", ""),
            "staging": registo.get("staging", "")}


def no_no(espec: dict, correr=subprocess.run) -> dict:
    """O que corre no no: um pedido, uma resposta em JSON."""

    def kubectl(*args: str, entrada: str | None = None) -> subprocess.CompletedProcess:
        # Sem entrada, `/dev/null`: a deste processo e o proprio guiao.
        dada = {"input": entrada} if entrada is not None else {"stdin": subprocess.DEVNULL}
        return correr([*espec["kubectl"], "-n", ESPACO, *args], capture_output=True, text=True, encoding="utf-8",
                      errors="replace", timeout=60, **dada)

    accao = espec["accao"]
    if accao == "ver":
        dados = ler(kubectl)
        registo = _ler(kubectl, REGISTO)[0]
        return {"ok": True, "activa": activa(dados, _agora()), "reserva": dados,
                "instalado": {c: registo.get(c, "") for c in ("commit", "staging", "hora")}}
    if accao == "tomar":
        return reservar_medicao(kubectl, espec["quem"], espec["motivo"], espec.get("minutos"))
    if accao == "renovar":
        return {"ok": renovar(kubectl, espec["id"], minutos=espec.get("minutos"))}
    if accao == "libertar":
        ainda = libertar(kubectl, espec["id"])
        return {"ok": ainda, "commit": _ler(kubectl, REGISTO)[0].get("commit", "")}
    if accao == "urgente":
        dono, dados = tomar(kubectl, URGENTE, espec["quem"], espec["motivo"])
        return {"ok": dono is not None, "reserva": dados}
    raise ValueError(f"accao desconhecida: {accao}")

