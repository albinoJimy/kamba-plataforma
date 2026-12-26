"""O que esperava pelo dono anterior passa para o dono novo (KAM-497).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a mensagem que o
`alembic history` imprime.

## O que faltava

A troca do dono muda o papel do contacto, e so a volta seguinte do lote tirava o anterior da
`payment_confirmers`: ate la a base aceitava a confirmacao dele. E a primeira de duas aprovacoes que ele
tivesse dado continuava a contar: a segunda pessoa fechava o pagamento com ela, que num roubo e a do
ladrao, e a do dono novo era recusada por ja haver uma.

## O que muda

* **`definir_dono`**: tira o anterior de quem confirma, na transaccao da troca. O novo entra pelo lote
  passadas as 24 horas de sempre (`0127`).
* **`primeira_anulada`**: a primeira aprovacao deixa de contar se o papel de quem a deu mudou depois dela.
  Vale nos dois sentidos: quem volta a ser dono da outra.

* **A primeira e do dono** (`manual_confirmar`, `numerario_receber`, `pagamento_manual_receber` e
  `retido_decidir`). Anulada a do anterior, a segunda pessoa ficava com o lugar dela: o dono novo ouvia que
  faltava outra pessoa, e com um terceiro o pagamento fechava-se sem dono nenhum. E a
  `retido_decidir` deixa de libertar o que confirmou quem mudou de papel ou foi parado depois disso.
* **`manual_confirmar`**: a recusa de quem esta na `payment_confirmers` e ja nao pode confirmar fica escrita e
  nao devolve a cobranca a por pagar. A de quem nunca la esteve continua a devolver.
* **Os prazos**: o dono novo tem as 24 horas dele antes de o silencio contar. A cobranca nao expira ate
  48 horas depois da troca, e as 23 horas para responder contam do fim da espera. Uma primeira que
  ja nao conta tambem nao segura o silencio.

**A tranca.** A troca pede a exclusiva da `0139`, antes da do tenant para nao se cruzar com quem confirma: uma
confirmacao do anterior entra inteira antes, ou ja o encontra de fora. A hora da troca e a do relogio, depois
de a ter; com a do inicio da transaccao, a que entrou entretanto parecia posterior e contava.

A `retido_decidir` pede a dela **antes** de ler quem confirma: pedia-a depois de trancar a linha da
`payment_confirmers`, e as duas esperavam uma pela outra.

Os pagamentos que ja estavam a espera nao se tocam: e o AGR que passa a le-los pelo dono vigente.

## O `downgrade`

Repoe os dois corpos. O anterior que saiu da `payment_confirmers` fica de fora, que e o que o lote da
`0127` tambem fazia. **A primeira aprovacao que ele deu volta a contar**: antes de descer, ver se ha lojas que
trocaram de dono com pagamentos a espera da segunda pessoa.
"""

from __future__ import annotations

from alembic import op

revision = "0141"
down_revision = "0140"
branch_labels = None
depends_on = None
# So muda corpos de funcoes: a versao anterior da aplicacao chama-as da mesma forma, e os motivos que devolvem ja os conhece.
fase = "expand"

DEFINIR = "platform.definir_dono(uuid, text, boolean)"
ANULADA = "platform.primeira_anulada(uuid, timestamptz)"

ANTES_DO_TENANT = "PERFORM 1 FROM platform.tenants t WHERE t.id = v_tenant FOR UPDATE;"
A_TRANCA = """PERFORM pg_advisory_xact_lock(hashtextextended('confirmacoes' || ':' || v_tenant::text, 0));
          """
O_ANTERIOR = "UPDATE platform.contacts SET papel = 'cliente', papel_mudou_at = now()"
DE_FORA = "UPDATE platform.contacts SET papel = 'cliente', papel_mudou_at = clock_timestamp()"
DEIXA_DE_CONFIRMAR = """UPDATE platform.payment_confirmers SET papel = 'funcionario', pode_segunda_aprovacao = false, ativo = false
             WHERE tenant_id = v_tenant AND contact_id = v_anterior;
            """

QUEM_PAROU = "WHERE s.contact_id = p_contact_id AND s.criado_at >= p_dada_at)"
OU_MUDOU_DE_PAPEL = """
              OR EXISTS (SELECT 1 FROM platform.contacts k
                          WHERE k.contact_id = p_contact_id AND k.papel_mudou_at >= p_dada_at)"""

MANUAL_CONFIRMAR = "platform.manual_confirmar(uuid, uuid, text, bigint)"
NUMERARIO_RECEBER = "platform.numerario_receber(uuid, uuid, text, bigint)"
PAGAMENTO_RECEBER = "platform.pagamento_manual_receber(uuid, uuid, text, bigint)"
RETIDO_DECIDIR = "platform.retido_decidir(uuid, text, text, text)"
EM_CONVERSA = "platform.cobranca_manual_em_conversa(uuid)"
POR_RESPONDER = "platform.confirmacao_manual_por_responder(uuid)"
EXPIRAR = "platform.manual_expirar_confirmacao(uuid, integer)"

FALTA_A_SEGUNDA = "v_decisao := 'exige_segunda';"
SO_O_DONO = """IF v_conf.papel <> 'dono' THEN
                v_decisao := 'rejeita'; v_motivo := 'sem_confirmador';
              ELSE
                v_decisao := 'exige_segunda';
              END IF;"""
DEVOLVE_A_COBRANCA = "p_tipo_evento => 'confirmacao_manual_rejeitada',"
SO_A_DE_UM_ESTRANHO = """p_tipo_evento => CASE WHEN v_motivo = 'sem_confirmador' AND v_conf.contact_id IS NOT NULL
                  THEN 'confirmacao_manual_registada' ELSE 'confirmacao_manual_rejeitada' END,"""

A_RONDA_DO_RETIDO = "-- A primeira aprovacao da ronda, como a le a pagamento_manual_receber."
A_TRANCA_PRIMEIRO = """PERFORM platform.confirmacoes_suspensas_trancar(NULL);
            """
O_VALOR_DO_RETIDO = "OR v_retida.valor_bate IS NOT TRUE"
JA_NAO_CONTA = """OR platform.primeira_anulada(v_retida.actor_contact_id, v_retida.criado_at)
               """
O_PRAZO_DO_RETIDO = "IF v_expirada AND v_decisao = 'exige_segunda' THEN"
SEM_DONO = """IF v_decisao = 'exige_segunda' AND v_conf.papel <> 'dono' THEN
              RETURN 'sem_confirmador';
            END IF;
            """

LOJA_PARADA = "OR platform.confirmacoes_suspensas(NULL)"
OU_DONO_NOVO = """
              OR EXISTS (
            SELECT 1 FROM platform.payment_charges c JOIN platform.contacts k ON k.tenant_id = c.tenant_id
             WHERE c.id = p_charge_id AND k.papel = 'dono'
               AND k.papel_mudou_at > now() - interval '48 hours'
               AND c.criado_at < k.papel_mudou_at + interval '24 hours')"""
DESDE_QUE_SE_LEVANTOU = "(SELECT max(s.levantado_at) FROM platform.payment_confirmation_suspensions s))"
E_DESDE_QUE_PODE = """(SELECT max(s.levantado_at) FROM platform.payment_confirmation_suspensions s),
                     (SELECT max(k.papel_mudou_at) + interval '24 hours' FROM platform.contacts k WHERE k.papel = 'dono'))"""
JA_RESPONDEU = "AND m.decisao IN ('exige_segunda', 'retem')"
E_AINDA_CONTA = " AND NOT platform.primeira_anulada(m.actor_contact_id, m.criado_at)"
A_PARADA_NAO_EXPIRA = "OR platform.confirmacoes_suspensas(NULL) THEN"
NEM_A_DO_DONO_NOVO = """OR platform.confirmacoes_suspensas(NULL)
             OR EXISTS (SELECT 1 FROM platform.contacts k
                         WHERE k.papel = 'dono'
                           AND k.papel_mudou_at > now() - make_interval(hours => 24 + p_janela_horas)) THEN"""


def upgrade() -> None:
    _trocar(DEFINIR, ANTES_DO_TENANT, f"{A_TRANCA}{ANTES_DO_TENANT}")
    _trocar(DEFINIR, O_ANTERIOR, f"{DEIXA_DE_CONFIRMAR}{DE_FORA}")
    _trocar(ANULADA, QUEM_PAROU, f"{QUEM_PAROU}{OU_MUDOU_DE_PAPEL}")
    for funcao in (MANUAL_CONFIRMAR, NUMERARIO_RECEBER, PAGAMENTO_RECEBER):
        _trocar(funcao, FALTA_A_SEGUNDA, SO_O_DONO)
    _trocar(MANUAL_CONFIRMAR, DEVOLVE_A_COBRANCA, SO_A_DE_UM_ESTRANHO)
    _trocar(RETIDO_DECIDIR, A_RONDA_DO_RETIDO, f"{A_TRANCA_PRIMEIRO}{A_RONDA_DO_RETIDO}")
    _trocar(RETIDO_DECIDIR, O_VALOR_DO_RETIDO, f"{JA_NAO_CONTA}{O_VALOR_DO_RETIDO}")
    _trocar(RETIDO_DECIDIR, O_PRAZO_DO_RETIDO, f"{SEM_DONO}{O_PRAZO_DO_RETIDO}")
    _trocar(EM_CONVERSA, LOJA_PARADA, f"{LOJA_PARADA}{OU_DONO_NOVO}")
    _trocar(POR_RESPONDER, DESDE_QUE_SE_LEVANTOU, E_DESDE_QUE_PODE)
    _trocar(POR_RESPONDER, JA_RESPONDEU, f"{JA_RESPONDEU}{E_AINDA_CONTA}")
    _trocar(EXPIRAR, A_PARADA_NAO_EXPIRA, NEM_A_DO_DONO_NOVO)


def downgrade() -> None:
    _trocar(EXPIRAR, NEM_A_DO_DONO_NOVO, A_PARADA_NAO_EXPIRA)
    _trocar(POR_RESPONDER, f"{JA_RESPONDEU}{E_AINDA_CONTA}", JA_RESPONDEU)
    _trocar(POR_RESPONDER, E_DESDE_QUE_PODE, DESDE_QUE_SE_LEVANTOU)
    _trocar(EM_CONVERSA, f"{LOJA_PARADA}{OU_DONO_NOVO}", LOJA_PARADA)
    _trocar(RETIDO_DECIDIR, f"{SEM_DONO}{O_PRAZO_DO_RETIDO}", O_PRAZO_DO_RETIDO)
    _trocar(RETIDO_DECIDIR, f"{JA_NAO_CONTA}{O_VALOR_DO_RETIDO}", O_VALOR_DO_RETIDO)
    _trocar(RETIDO_DECIDIR, f"{A_TRANCA_PRIMEIRO}{A_RONDA_DO_RETIDO}", A_RONDA_DO_RETIDO)
    _trocar(MANUAL_CONFIRMAR, SO_A_DE_UM_ESTRANHO, DEVOLVE_A_COBRANCA)
    for funcao in (PAGAMENTO_RECEBER, NUMERARIO_RECEBER, MANUAL_CONFIRMAR):
        _trocar(funcao, SO_O_DONO, FALTA_A_SEGUNDA)
    _trocar(ANULADA, f"{QUEM_PAROU}{OU_MUDOU_DE_PAPEL}", QUEM_PAROU)
    _trocar(DEFINIR, f"{DEIXA_DE_CONFIRMAR}{DE_FORA}", O_ANTERIOR)
    _trocar(DEFINIR, f"{A_TRANCA}{ANTES_DO_TENANT}", ANTES_DO_TENANT)


def _trocar(funcao: str, antes: str, depois: str) -> None:
    """A da `0129`: troca uma linha no corpo que a base tem, e falha se nao a encontrar uma so vez."""
    op.execute(
        f"""
        DO $troca$
        DECLARE
          v_corpo text := pg_get_functiondef('{funcao}'::regprocedure);
          v_antes text := $a${antes}$a$;
        BEGIN
          IF (length(v_corpo) - length(replace(v_corpo, v_antes, ''))) <> length(v_antes) THEN
            RAISE EXCEPTION 'a {funcao} nao tem uma, e uma so, linha para trocar';
          END IF;
          EXECUTE replace(v_corpo, v_antes, $d${depois}$d$);
        END $troca$
        """
    )
