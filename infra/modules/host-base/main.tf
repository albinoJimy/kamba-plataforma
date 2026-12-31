# infra/modules/host-base — produz o documento cloud-init. Nada mais.
#
# Nao ha `resource` nem `provider` aqui, e nao e por falta de maturidade: e a
# regra do criterio 6 (ver `../README.md`). Este modulo devolve TEXTO; quem o
# entrega a um host e o modulo de fornecedor, que e o unico que sabe como.

locals {
  # KAM-263: as accoes da sessao, uma a uma, para o `sudoers`. O perfil de
  # revisao nao existe em `prod`, e com ele a entrada num contentor.
  programa_breakglass   = "/usr/local/sbin/kamba-breakglass"
  servicos_de_contentor = var.ambiente == "staging" ? var.servicos_de_contentor : []
  comandos_de_accao = concat(
    ["${local.programa_breakglass} estado"],
    [for s in var.servicos_de_operacao : "${local.programa_breakglass} logs ${s}"],
    [for s in var.servicos_de_operacao : "${local.programa_breakglass} reiniciar ${s}"],
    [for s in local.servicos_de_contentor : "${local.programa_breakglass} contentor ${s}"],
  )

  # KAM-342: a configuracao de cada ambiente nos projectos Doppler e o
  # *slug* do Doppler (`stg`, `prd`), confirmado pelo fundador a 2026-12-11; e a
  # tabela `CONFIGURACAO_DO_DOPPLER` do `kamba_core.secrets` e do `core-ts`. Um
  # ambiente fora dela falha no `plan`, em vez de pedir uma configuracao que nao existe.
  configuracao_do_cofre = { dev = "dev", staging = "stg", prod = "prd" }[var.ambiente]

  cloud_init = templatefile("${path.module}/cloud-init.yaml.tftpl", {
    ambiente                        = var.ambiente
    utilizador                      = var.utilizador
    chaves_ssh_de_administracao     = var.chaves_ssh_de_administracao
    ponto_de_montagem_nvme          = var.ponto_de_montagem_nvme
    etiqueta_do_disco_nvme          = var.etiqueta_do_disco_nvme
    porta_wireguard                 = var.porta_wireguard
    referencia_do_segredo_wireguard = var.referencia_do_segredo_wireguard
    configuracao_do_cofre           = local.configuracao_do_cofre
    # KAM-259: o acesso de excepcao auditado.
    chaves_ssh_de_breakglass         = var.chaves_ssh_de_breakglass
    referencia_do_segredo_breakglass = var.referencia_do_segredo_breakglass
    programa_breakglass_b64          = filebase64("${path.module}/kamba_breakglass.py")
    espaco_da_base                   = "kamba-${var.ambiente}" # KAM-613: a base corre no k3s, e nao no Docker.
    contentor_da_base                = "postgres"
    base_da_plataforma               = var.base_da_plataforma
    # KAM-263: as accoes por perfil de chave.
    projecto_do_compose   = "kamba-${var.ambiente}"
    servicos_de_operacao  = var.servicos_de_operacao
    servicos_de_contentor = local.servicos_de_contentor
    comandos_de_accao     = local.comandos_de_accao
  })
}
