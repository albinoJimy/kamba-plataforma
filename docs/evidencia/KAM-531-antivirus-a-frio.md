# Evidência — KAM-531 (o antivírus arranca à primeira)

| Campo | Valor |
|---|---|
| Ticket | [KAM-531](../../specs/tickets/KAM-531.md) |
| Ambiente | Um contentor na nuvem, com o Docker e um k3s 1.37.2 descartável. **Falta `staging`** |
| Data | 2026-12-28 |
| O que **não** é | Uma medição com a ClamAV a responder. O `database.clamav.net` não se alcança deste contentor |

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
- O volume monta-se noutra pasta. O que lá faltar copia-se da imagem, e as assinaturas novas pedem-se um minuto depois.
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

- A descarga das assinaturas novas pelo `proxy-saida`: NÃO VERIFICADO até `staging`.
- O arranque com o nó de `staging` carregado.

## 7. Revisão

Própria, sem revisor independente: a correcção é do mesmo ticket, que já teve a dele, e a instalação estava parada à espera.

## 8. Controlo de versões

| Versão | Data | Alteração | Autor |
|---|---|---|---|
| 0.1 | 2026-12-28 | Primeira versão | Equipa KAMBÁ (redigido por agente) |
