# ADR-L018 — O antivírus e o leitor de PDF dos documentos das lojas: duas excepções de licença

| Campo | Valor |
|---|---|
| Estado | Aceite |
| Data | 2026-12-27 |
| Ticket | KAM-531 — O dono de uma loja nova entrega os documentos e a loja é avaliada |
| Âmbito | Local (ver [`README.md`](README.md)): os serviços `antivirus` e `conversor` de [`../../infra/compose/docker-compose.staging.yml`](../../infra/compose/docker-compose.staging.yml), e desde o KAM-591 também no de produção, sem nada que os use; as linhas deles em [`../../ci/supply-chain/licencas.yaml`](../../ci/supply-chain/licencas.yaml), [`../../ci/supply-chain/imagens.yaml`](../../ci/supply-chain/imagens.yaml) e [`../../ci/waivers.yaml`](../../ci/waivers.yaml). Não muda a política de licenças nem o que um *gate* corre |
| Decisores | **O fundador, a 2026-12-27**: «Sim, as duas» à pergunta «Aceitas duas excepções de licença, para o antivírus e para o leitor de PDF?» |
| ADRs canónicos aplicáveis | ADR-008 (nada sai do país), ADR-019 (uma pessoa vê as excepções) |
| Documentos aplicáveis | [`../evidencia/KAM-531.md`](../evidencia/KAM-531.md), [`../../ci/licenses.yaml`](../../ci/licenses.yaml), KAM-067 (a cadeia de abastecimento), KAM-087 (o KYC) |
| Substitui | — |

## Contexto

O dono de uma loja nova envia quatro documentos, por fotografia ou PDF. São ficheiros feitos por estranhos, e antes de alguém os
abrir têm de passar por um antivírus e virar imagens. As duas peças que o fazem dentro da nossa infra-estrutura param no *gate* 11:

- o **ClamAV** é GPL-2.0, que a política nega por prefixo e só admite como serviço separado, com a leitura escrita;
- o **pypdfium2** é BSD-3-Clause e Apache-2.0, as duas permitidas, mas o pacote declara-o em texto livre
  («BSD-3-Clause, Apache-2.0, dependency licenses»), e o *gate* não classifica o que não é uma expressão SPDX.

## Decisão

1. **O ClamAV entra como serviço à parte**, na imagem do projecto, fixada por *digest*. Recebe o ficheiro por TCP e responde
   «limpo» ou o nome do que encontrou. Não se liga ao nosso código, não se altera e não se distribui.
2. **O pypdfium2 entra no `conversor`**, um processo sem rede de saída, sem segredos e sem base. Cada ficheiro abre-se num processo
   próprio, com limites de memória e de tempo, que acaba no fim.
3. **Sem antivírus nenhum documento entra.** O dono lê que pode tentar mais tarde.

## Alternativas consideradas e mortas

- **Um antivírus por API de fora.** Mandava documentos de identidade para fora do país (ADR-008).
- **Sem antivírus.** Quem decide abre o documento no computador dele. O conversor já só lhe mostra uma imagem feita por nós, mas o
  original fica guardado e pode ser pedido.
- **PyMuPDF ou Ghostscript para os PDF.** São AGPL-3.0, que a política nega.
- **pdf.js no processo Node.** Obrigava a abrir ficheiros de estranhos no processo que tem as chaves e a ligação à base.

## Consequências

- **A dispensa do pypdfium2 caduca de 30 em 30 dias**, como todas. Acabar com a renovação pede uma forma de classificar um pacote pelo
  nome em `ci/licenses.yaml`. Isso muda um *gate*, e fica como proposta para o fundador.
- **O ClamAV ocupa 1,03 GiB parado** (medido). Não cabe no tecto de uma máquina de 32 GiB com o resto do conjunto: a conta está no KAM-591, e o tamanho dela é do fundador.
- As assinaturas descarregam-se de `database.clamav.net` pelo `proxy-saida`. O pedido não leva dados nossos. O
  primeiro arranque usa as que a imagem traz, e não depende da rede. Uma lista parada há mais de uma semana dá alerta.
- O projecto ClamAV traz código do UnRAR, com licença restrita. A imagem usa-se como vem; redistribuí-la pedia outra leitura
  (a confirmar por parecer).
- **Reverte-se** desligando a `KAMBA_DOCUMENTOS_DA_LOJA` e tirando os dois serviços do compose.

## Aprovação

| Papel | Nome | Data |
|---|---|---|
| Fundador | — (decisão de 2026-12-27, em cartão, «Sim, as duas») | 2026-12-27 |

## Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 1.0 | Dezembro 2026 | Primeira versão, com o KAM-531 | Equipa KAMBÁ (redigido por agente) |
| 1.1 | Dezembro 2026 | KAM-531: o primeiro arranque usa as assinaturas da imagem, depois do incidente de 2026-12-28 | Equipa KAMBÁ (redigido por agente) |
