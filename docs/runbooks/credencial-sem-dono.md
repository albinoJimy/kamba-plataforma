# Runbook — há uma credencial no cofre que nenhuma loja usa

**Esboço** (KAM-514). A volta e os alertas têm ensaio; o procedimento **não foi ensaiado em `staging`**, e nenhum
passo está ratificado.

**Não leva número RB-K**, pela razão do [`orcamento-de-erro.md`](orcamento-de-erro.md): a série
`RB-K01`–`RB-K10` é a lista fechada do [`docs/tecnica/09`](../tecnica/09_Topologia_Operacao_Escala.md)
§13.

| Campo | Valor |
|---|---|
| Cenário | Uma loja ligou o número, o *token* ou o PIN ficou no cofre, e a ligação falhou antes de a base o escrever |
| Severidade | P3 (*proposta*): nenhuma loja pára |
| Quem age | Operação |
| Alertas que apontam para aqui | `cofre_sem_dono_por_tratar` (P3), há mais de 24 h; `cofre_sem_dono_por_medir` (P3), ninguém conta há 13 h (*proposta*, os dois) |
| Estado | **Esboço** |

## 1. Ver quais são

O registo e as métricas só dão contagens. Os nomes estão na base, e lêem-se com o administrador dela:

```sql
SELECT nome, visto_desde, visto_at FROM platform.cofre_sem_dono
 WHERE revogado_at IS NULL AND visto_desde <= now() - interval '24 hours' ORDER BY visto_desde;
```

Não olhes para os mais novos: podem ser de uma loja que se está a ligar agora.

O `visto_desde` é a primeira vez que a volta o viu sem dono, e não a data em que nasceu: o cofre não a diz. A do registo de
alterações do projecto `kamba-meta-tokens`, no painel do Doppler, é a verdadeira. Compara-a com as tentativas dessa hora:

```sql
SELECT id, tenant_id, fase, criado_at FROM platform.channel_onboarding ORDER BY criado_at DESC LIMIT 20;
```

## 2. O que fazer com eles

**Apagar a nossa cópia não invalida o *token* na Meta.** Quem o tiver continua a poder usá-lo, e nós perdemos o único
exemplar com que o podíamos revogar. Por isso a ordem é esta:

1. Descobrir a loja pela hora (§1). O valor está cifrado com uma chave que depende dela, e sem a loja não se abre.
2. Se ela voltou a ligar-se, o *token* antigo pode ainda servir na Meta. Se não voltou, o dono pode tirar o acesso da
   aplicação nas definições da conta dele. NÃO VERIFICADO: se isso invalida o *token* deste fluxo, e quanto tempo ele dura.
3. Perguntar outra vez à base, porque a lista pode ter seis horas. Com os 32 caracteres do fim do nome, tem de dar zero:

   ```sql
   SELECT (SELECT count(*) FROM platform.tenant_channels WHERE token_ref ILIKE '%<os 32>')
        + (SELECT count(*) FROM platform.channel_onboarding
            WHERE pin_ref ILIKE '%<os 32>' OR recursos_criados::text ILIKE '%<os 32>%') AS apontam;
   ```

4. Só depois apagar a cópia, no painel do Doppler, uma de cada vez e com o nome exacto. A volta seguinte deixa de a contar.

Um `META_PIN_2FA` sem dono não dá acesso a nada sozinho. Se a loja ficou sem PIN conhecido, guarda-o até ela se ligar.

O Doppler deixa voltar atrás numa alteração pelo registo dele, durante o tempo que o plano da conta der (NÃO VERIFICADO
para a nossa).

## 3. São mais de cinco

Quase de certeza não são restos. Antes de apagar seja o que for, confirma que a base é a deste ambiente e que ninguém repôs
uma cópia antiga: as lojas ligadas depois da cópia aparecem aqui todas, e estão vivas.

## 4. Ninguém está a contar

O registo do `onboarding-lote` diz porquê, com `outcome` `cofre_sem_dono_falhou`:

| `error_code` | O que quer dizer |
|---|---|
| `sem_token_de_leitura` | uma loja já tentou ligar o número, e este processo não tem a chave de leitura do projecto. Segue o §5 do [`offboarding.md`](offboarding.md), **pela ordem de lá**: pôr a chave antes de copiar os *tokens* corta as respostas das lojas ligadas |
| `cofre_incompleto` | falta no cofre o *token* de uma loja ligada. **Vê primeiro essa loja**: pode não estar a responder |
| `base_sem_referencias` | há lojas ligadas e nenhuma referência na base |
| `sem_papel_de_lote` | a ligação não é a do `kamba_batch` |
| outro | o cofre ou a base não responderam; a volta repete-se de 6 em 6 horas |

## 5. Apagar sozinho

Está desligado em todos os ambientes. Em `staging` pede `KAMBA_COFRE_SEM_DONO=revogar` e o *token* de escrita do projecto no
`onboarding-lote`; apaga até cinco por volta, e nenhum se forem mais. Em `prod` o processo recusa-se, e ligá-lo é decisão do
fundador. Antes de lha pedir, resolve o ponto 2: hoje, apagar tira-nos o meio de revogar na Meta.
