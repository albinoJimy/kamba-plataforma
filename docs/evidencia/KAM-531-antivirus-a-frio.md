# Evidência — KAM-531 (o antivírus arranca à primeira)

| Campo | Valor |
|---|---|
| Ticket | [KAM-531](../../specs/tickets/KAM-531.md) |
| Ambiente | Um contentor na nuvem, com o Docker e um k3s 1.37.2 descartável. O §7 é de `staging` |
| Data | 2026-12-28 |
| O que **não** é | Uma medição do §8 em `staging`: o arranque encurtado só se mediu no contentor |

## 1. O incidente

```text
INCIDENTE:  `staging`, 2026-12-28, 11:23 UTC. A instalação da `main` em 5a40a785d (lotes 27 a 30)
            reverteu: o Pod do `antivirus` não ficou pronto nos 120 s
PORTÃO:     `tests_integracao.test_antivirus_a_frio`, no gate 5: o manifesto de `staging`, num volume
            vazio, do `root`, e sem rede
MORDE:      com o manifesto antigo, «chown: /var/lib/clamav: Operation not permitted», e sai com 1
LIGADO EM:  o PR do lote que trouxer este ramo. É um ensaio novo numa suite que já corre
```

## 2. As duas causas

1. **O programa de arranque da imagem morre.** O manifesto corria o `/init` dela, que faz `chown` à pasta das assinaturas. Sem capacidades isso é recusado, e ele sai antes do nosso
   `arranque.sh`. **CONFIRMADO** no k3s descartável, com a mesma mensagem e o mesmo `CrashLoopBackOff` que se leram no nó.
2. **O volume tapava as assinaturas que a imagem traz.** Sem a primeira causa, o arranque ficava à espera de descarregar 112 MB, e dez minutos parado se a descarga falhasse. **CONFIRMADO**: com o
   `/init` fora e o resto como estava, sem rede não fica pronto.

Nenhuma se via com o Docker: um volume novo herda dele o conteúdo e o dono da pasta da imagem. Foi assim que se mediram os 14 s da [primeira evidência](KAM-531.md).

## 3. O que muda

- O contentor corre o nosso `arranque.sh`, sem passar pelo `/init`.
- O volume monta-se noutra pasta. O que lá faltar copia-se da imagem, e as assinaturas novas pedem-se depois de ele responder (§8).
- Uma descarga falhada repete-se ao fim de uma hora, e não de doze.
- A sonda de arranque pergunta de 3 em 3 s, só até à primeira resposta. A espera da instalação e o que ela confere ficam iguais.

## 4. Medido

| Onde | Rede | Antes | Depois |
|---|---|---|---|
| Docker, com a identidade, os limites e as montagens do manifesto | sem rede | sai com 1 em menos de 1 s | pronto em **16 s** |
| k3s, com o manifesto tal como sai | a ClamAV não responde | `CrashLoopBackOff` aos 30 s | pronto em cerca de **17 s**, duas vezes em duas |

A imagem já estava no nó. Os 65 s que levou a descarregar em `staging` somam-se só na primeira vez. O pico de memória do Pod foi 1,04 GiB, contra o limite de 1,5.

## 5. A regra de segurança não muda

- **Nada entra por ver.** Com a porta fechada, o documento não se aceita nem se guarda, e o dono lê que tente mais tarde. O mesmo `onboarding-lote` volta a receber quando o antivírus abre
  (`test_o_que_ataca_nao_entra_e_nao_para_os_outros`). O documento **não fica à espera**: o dono envia-o outra vez.
- **Pronto quer dizer que procura.** A sonda só responde com as assinaturas carregadas, e o ensaio manda o ficheiro EICAR e exige que ele o ache.
- **As assinaturas da imagem têm a data dela**, hoje 2026-12-13. Procura-se com essas até chegarem as novas. Com mais de uma semana toca o `antivirus_assinaturas_antigas`, que já existia: vai tocar
  na primeira instalação se a descarga não chegar. Sem resposta há 15 minutos toca o `antivirus_sem_resposta`.

## 6. Por medir

- Porque é que a carga gasta tanto mais processador no nó do que no contentor (§8.1).
- O pico de memória de `staging` durante uma recarga. No contentor foi 1 190 MiB, contra o limite de 1 536.

## 7. Em `staging`, a 2026-12-28 (lido no nó pela sessão que instalou)

| O quê | Resultado |
|---|---|
| A primeira instalação | Pronto à primeira, sem reinícios, em **130 s**: 20 a preparar o Pod, 22 a criar o contentor, 3 a copiar as assinaturas, 79 a carregá-las e 6 até à sonda |
| As assinaturas novas pelo `proxy-saida` | **CONFIRMADO**: a versão 28224 chegou às 12:46:15 UTC |
| O `clamd` passa a usá-las sozinho | **CONFIRMADO**: às 12:53:46 respondia com a 28210, e às 12:56:56 com a 28224 |
| Memória | 1 252 MiB antes e depois da recarga, sem reinícios. O limite é 1 536 |

## 8. Porque levou 79 s, e o que se encurta

O carregamento gasta cerca de 10 s de processador. Demorou porque **o pedido de CPU é também o peso do Pod quando o nó está cheio**, e o antivírus pedia 100m. A descarga começava um minuto depois
do arranque, com ele ainda a carregar, e partilhava o mesmo processador (12:45:59 a 12:46:16).

| Num contentor de 4 núcleos, com 12 vizinhos ocupados | Pronto em |
|---|---|
| Pedido de 100m, como estava | 52 s |
| Pedido de 500m | 14 s |
| Pedido de 1000m | 13 s |
| Pedido de 500m, e a descarga só depois de o `clamd` responder | **11 s** |

- O antivírus passa a pedir **500m** (*proposta*). O limite continua em 1 CPU. Os pedidos de `staging` somam 3,5 CPU num nó de 8.
- A descarga começa quando o `clamd` responde, e não a uma hora marcada.
- **A espera de 120 s da instalação, o que ela confere e a sonda ficam iguais.** Em `staging` ganha-se só na parte dos 79 s: os 42 s de preparar o Pod e criar o contentor continuam. O total deve ficar
  perto de um minuto (INDÍCIO, por medir). **Na única medição não ficou, e ela está contaminada: ver o §8.1.**

### 8.1 Medido em `staging`, a 2026-12-29: a previsão não se confirmou, e a medição está contaminada

Com o lote 41 (`d59bb6fd1`) o antivírus levou **184 s** do arranque do contentor até pronto, e **260 s** desde a criação do Pod (11:08:11, 11:09:27 e 11:12:31 UTC). A carga do nó era 44 em 8 processadores.
Os 130 s do §7 são de outra hora, com outra carga, e não se comparam com estes.

**Esta medição está contaminada, e não serve de arranque normal** (correcção de 2026-12-29). Durante o arranque corria no nó uma pesquisa ao disco inteiro, que uma leitura nossa deixou presa às 11:05:32 UTC, e às 11:21:18
começou outra. Gastavam cerca de 41% de um processador e liam o disco sem parar, até às 11:47, quando se pararam e a pressão do disco do nó desceu de 15,4 para 1 a 3 (`some avg10`). Quanto isso atrasou o antivírus:
**NÃO VERIFICADO**. O tempo normal, e a previsão de um minuto, ficam por medir no próximo arranque dele, com o nó calmo.

| O que se leu às 11:28, desde o arranque do contentor | Valor |
|---|---|
| Processador gasto | 187 s, 58 deles do sistema |
| Tempo travado pelo limite de 1 CPU | 45 s |
| Tempo à espera do disco | 13 s |

- **À espera do disco, o antivírus passou 13 s em 19 minutos.** A pesquisa também lhe disputava o processador, e isso estes números não separam.
- **O antivírus gastou muito mais processador no nó do que no contentor** (INDÍCIO). No contentor, um arranque gastou 11 a 14 s ao todo, com o nó livre ou cheio, e cada sonda 0,04 s. Os 187 s juntam o arranque, a descarga das 11:12 e o que veio
  depois: não se sabe quanto é de cada um, nem porquê.
- **O ensaio só reproduzia a disputa pelo processador.** Se foi por isso que prometeu de mais, não se sabe.

**A instalação não reverteu por folga.** O `aplicar` lança os 31 serviços juntos e espera por um de cada vez, 120 s por réplica. O antivírus é o 23.º, e a espera dele só começa com os 22 anteriores prontos. Com esses prontos
cedo, 260 s reverteriam. O Pod só reinicia quando mudam o manifesto, os ficheiros dele ou o lançador, e não a cada release: **um lote que lhe mexa instala-se com o nó calmo**.

**Não se mexe mais por agora.** Subir outra vez o pedido tirava processador aos serviços da venda, para um arranque que é raro. Enquanto ele não responde nenhum documento entra, e o dono lê que tente mais tarde.
Dar-lhe uma espera maior na instalação muda o gate 17, e é decisão do fundador.

## 9. Revisão

Própria, sem revisor independente: a correcção é do mesmo ticket, que já teve a dele, e a instalação estava parada à espera.

## 10. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | 2026-12-28 | Primeira versão | Equipa KAMBÁ (redigido por agente) |
| 0.2 | 2026-12-28 | O que se leu em `staging`, e o arranque mais curto com o nó cheio | Equipa KAMBÁ (redigido por agente) |
| 0.3 | 2026-12-29 | O arranque medido em `staging`: a previsão falhou, e o risco na instalação | Equipa KAMBÁ (redigido por agente) |
| 0.4 | 2026-12-29 | A medição do §8.1 está contaminada por uma pesquisa ao disco: o tempo normal fica por medir | Equipa KAMBÁ (redigido por agente) |
