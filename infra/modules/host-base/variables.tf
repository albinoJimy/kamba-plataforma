# infra/modules/host-base — o que todo o host da KAMBA tem ao fim do primeiro
# arranque, seja qual for o fornecedor.
#
# O criterio 2 do KAM-075 nomeia quatro coisas: «Docker, utilizador nao-root,
# WireGuard e disco NVMe». Sao estas quatro, e nada mais — o Compose de producao
# e o KAM-076, o TLS e o *edge* sao o KAM-077, e a observabilidade e o KAM-080.
#
# NAO SABE QUE FORNECEDOR EXISTE: produz um documento cloud-init como texto, e
# quem o entrega ao host e o modulo de fornecedor.

terraform {
  required_version = "1.10.6"
}

variable "ambiente" {
  description = "`staging` ou `prod`, de `env.yaml`."
  type        = string
}

variable "utilizador" {
  description = <<-EOT
    O utilizador nao-root que corre os servicos. Nao e o utilizador de
    administracao: ninguem entra por SSH com este (`docs/tecnica/08` §5, linha
    «Acesso humano»: «Sem SSH por palavra-passe», admin so por VPN WireGuard).
  EOT
  type        = string
  default     = "kamba"

  validation {
    condition     = var.utilizador != "root"
    error_message = "o criterio 2 do KAM-075 pede um utilizador nao-root."
  }
}

variable "chaves_ssh_de_administracao" {
  description = <<-EOT
    Chaves PUBLICAS de SSH dos administradores. Publicas: nenhuma chave privada
    passa por aqui, nem por `env.yaml`, nem pelo estado — o gate 9 varre a
    arvore e o DoD do ticket exige «sem segredos em codigo, estado de IaC ou
    logs».

    Vazia por omissao, e a lista vazia e o estado correcto hoje: nao ha host,
    nao ha administrador com acesso, e inventar uma chave aqui era pior do que
    nao ter nenhuma.
  EOT
  type        = list(string)
  default     = []
}

variable "ponto_de_montagem_nvme" {
  description = <<-EOT
    Onde o disco NVMe e montado. `/var/lib/kamba` porque e o que tem de estar no
    disco rapido: o volume do Postgres e o WAL (doc 09 §8.2 conta o restauro em
    minutos sobre este disco).
  EOT
  type        = string
  default     = "/var/lib/kamba"
}

variable "etiqueta_do_disco_nvme" {
  description = <<-EOT
    Etiqueta do sistema de ficheiros, usada em vez do nome do dispositivo.
    O nome (`/dev/nvme0n1`, `/dev/vdb`, `/dev/sdb`) e do FORNECEDOR, e usa-lo
    aqui era trazer o fornecedor para dentro de um modulo que nao o conhece —
    exactamente o que o criterio 6 proibe. A etiqueta sobrevive a troca.
  EOT
  type        = string
  default     = "kamba-dados"
}

variable "porta_wireguard" {
  description = <<-EOT
    Porta UDP do WireGuard. 51820 e a porta por omissao do WireGuard.

    *Proposta*: o `docs/tecnica/09` §3.2 regra 5 diz «sem portas publicas alem
    de 443» e o KAM-077 exige um *scan* externo onde «so 443 e a porta UDP do
    WireGuard» estejam abertas — nenhum dos dois fixa o numero. Quem o fixa para
    valer e o KAM-077, que e quem faz o *scan*.
  EOT
  type        = number
  default     = 51820
}

variable "referencia_do_segredo_wireguard" {
  description = <<-EOT
    A REFERENCIA do segredo, nunca o valor. A forma e
    `<projecto_de_segredos>/<ID_EM_MAIUSCULAS>`, e o `ID` e o do inventario do
    KAM-010 — aqui, `vpn_wireguard_admin` (`ops/secrets-inventory.yaml`).

    O `tools/env_lint` verifica que o projecto desta referencia e o do ambiente
    do modulo de raiz que a passou. Uma referencia de `prod` escrita em
    `staging` faz o gate 2 falhar: e o controlo do criterio 5.
  EOT
  type        = string
}

# --- KAM-259: o acesso de excepcao auditado ----------------------------------

variable "chaves_ssh_de_breakglass" {
  description = <<-EOT
    Chaves PUBLICAS de quem pode pedir o acesso de excepcao pela conta
    `breakglass`, cada uma com o seu perfil. Cada sessao dessas chaves passa
    pelo portao, que escreve `breakglass.open` no `audit_log` antes de abrir a
    *shell* (KAM-259), e cada accao dela escreve `breakglass.action` antes de
    correr (KAM-263).

    Os perfis (decisao do fundador de 2026-11-27, bloco do KAM-262):
      operacao  o estado dos servicos, os registos e o reinicio de um servico;
      revisao   so a entrada num contentor, e so em `staging` (o A5 do revisor
                do KAM-074). Uma chave de revisao na lista de `prod` recusa-se
                aqui, antes de renderizar, e o portao tambem nao lhe abre
                sessao;
      pagamentos  so as decisoes de pagamento, em `staging` e em `prod`, numa
                consola do portao e sem *shell* (KAM-484, decisao do fundador de
                2026-12-25). Leva tambem a `pessoa`, um codigo e nunca um nome
                verdadeiro: e ele que conta quando a decisao pede duas pessoas.
                **Duas chaves da mesma pessoa levam o mesmo codigo.**
                Decide tambem os nomes;
      nomes     so aprovar ou recusar o nome de um produto que ficou por
                rever, na mesma consola e com a `pessoa` (KAM-503);
      documentos so ver os documentos de um registo e decidir o caso dele,
                na mesma consola e com a `pessoa` (KAM-531). Nao decide
                pagamentos nem nomes, e a de pagamentos nao abre documentos:
                quem faz as duas coisas leva duas chaves.

    Vazia por omissao, como a de administracao: nao ha host. As chaves ficam
    num ficheiro de root (`/etc/ssh/kamba-breakglass/authorized_keys`), e nao
    na casa da conta; o perfil fica noutro (`/etc/kamba/breakglass-perfis`). A
    correspondencia entre uma chave e uma pessoa vive fora do repositorio; no
    `audit_log` o actor e a impressao digital da chave.
  EOT
  type = list(object({
    chave  = string
    perfil = string
    pessoa = optional(string, "")
  }))
  default = []

  validation {
    condition     = alltrue([for c in var.chaves_ssh_de_breakglass : contains(["operacao", "revisao", "pagamentos", "nomes", "documentos"], c.perfil)])
    error_message = "cada chave de break-glass tem o perfil operacao, revisao, pagamentos, nomes ou documentos (KAM-263, KAM-484, KAM-503, KAM-531)."
  }

  validation {
    condition     = var.ambiente != "prod" || alltrue([for c in var.chaves_ssh_de_breakglass : c.perfil != "revisao"])
    error_message = "o perfil de revisao so existe em staging: a lista de prod nao o aceita (KAM-263)."
  }

  validation {
    condition = alltrue([for c in var.chaves_ssh_de_breakglass :
    contains(["pagamentos", "nomes", "documentos"], c.perfil) ? can(regex("^[a-z][a-z0-9-]{1,31}$", c.pessoa)) : c.pessoa == ""])
    error_message = "uma chave de pagamentos, de nomes ou de documentos leva a pessoa, um codigo em minusculas; as outras nao a levam (KAM-484)."
  }

  validation {
    condition     = length(distinct([for c in var.chaves_ssh_de_breakglass : try(split(" ", c.chave)[1], c.chave)])) == length(var.chaves_ssh_de_breakglass)
    error_message = "cada chave de break-glass aparece uma so vez: com dois perfis, ou duas pessoas, o portao recusa-a (KAM-484)."
  }

  validation {
    condition     = alltrue([for c in var.chaves_ssh_de_breakglass : can(regex("^[a-z0-9@.-]+ [A-Za-z0-9+/=]+( [^\\n]*)?$", c.chave))])
    error_message = "cada chave e uma linha `<tipo> <base64> [comentario]`."
  }
}

variable "servicos_de_operacao" {
  description = <<-EOT
    Os servicos do compose cujos registos o perfil de operacao le e que ele
    reinicia (KAM-263). Lista fechada: a accao recusa qualquer outro.

    Decisao do fundador de 2026-12-05 (bloco do KAM-263): os servicos da
    propria KAMBA. Ficam de fora os de terceiros
    (proxies, fila, painel de conversas, proxy de LLM, metricas), cujos
    registos o lint dos logs nao cobre e pedem a verificacao da area 12, e a
    base.
  EOT
  type = list(string)
  default = [
    "gwy",
    "worker-canal-entrada",
    "worker-canal-agr-shim",
    "worker-canal-publicador",
    "worker-canal-consumidor",
    "worker-canal-ponte-idx",
    "worker-canal-ponte-agr",
    "agr",
    "idx",
    "com",
    "onboarding-web",
    "onboarding-lote",
    "onboarding-provisionamento",
    "offboarding-dados",
  ]

  validation {
    condition     = alltrue([for s in var.servicos_de_operacao : can(regex("^[a-z0-9][a-z0-9-]{0,62}$", s))])
    error_message = "cada servico e um nome do compose, em minusculas, sem espacos."
  }
}

variable "servicos_de_contentor" {
  description = <<-EOT
    Os servicos em cujo contentor o perfil de revisao entra (KAM-263), como o
    utilizador sem privilegios do servico. So vale em `staging`: o modulo
    passa uma lista vazia em `prod`. Nunca a base (`docs/tecnica/08` §3.3,
    regra 5, e o A3 do pacote do revisor): a validacao recusa-a, e o portao
    tambem.

    Decisao do fundador de 2026-12-05 (bloco do KAM-263): os quatro servicos
    de aplicacao que o ensaio E6 do revisor exercita. No fim de uma sessao de
    revisao, o portao reinicia cada um em que ela entrou.
  EOT
  type    = list(string)
  default = ["gwy", "agr", "com", "idx"]

  validation {
    condition     = alltrue([for s in var.servicos_de_contentor : can(regex("^[a-z0-9][a-z0-9-]{0,62}$", s))])
    error_message = "cada servico e um nome do compose, em minusculas, sem espacos."
  }

  validation {
    condition     = !contains(var.servicos_de_contentor, "postgres")
    error_message = "a entrada num contentor nunca inclui a base (KAM-263)."
  }
}

variable "referencia_do_segredo_breakglass" {
  description = <<-EOT
    A REFERENCIA da palavra-passe do papel `kamba_breakglass`, nunca o valor,
    na forma `<projecto_de_segredos>/DB_BREAKGLASS_PASSWORD` (o `id` e
    `db_breakglass_password` no inventario do KAM-010). O `tools/env_lint`
    verifica o projecto, como no WireGuard.
  EOT
  type        = string
}

variable "contentor_da_base" {
  description = <<-EOT
    O contentor do PostgreSQL onde o auxiliar do portao corre o `psql`. Por
    omissao, o nome que o Compose da ao servico `postgres` do projecto
    `kamba-<ambiente>` (`infra/compose/docker-compose.<ambiente>.yml`).
  EOT
  type        = string
  default     = null
}

variable "base_da_plataforma" {
  description = "A base da plataforma (a omissao do `POSTGRES_DB` do compose)."
  type        = string
  default     = "kamba_platform"
}
