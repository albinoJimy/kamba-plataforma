"""O numero de um pedido novo deixa de poder ser lido como parte de um cartao (KAM-491).

A primeira linha e **sem acentos**, pela razao das revisoes anteriores: e a
mensagem que o `alembic history` imprime.

A loja confirma um pagamento com «numero do pedido, valor», e a guarda de entrada do AGR troca
por uma marca treze a dezanove algarismos seguidos que passam no Luhn. O `08065272` com
«24000» perdia-se assim, sempre. A guarda nao muda: muda a forma dos numeros novos.

* **Letra na 4.a e na 5.a posicao.** Sobram no maximo tres algarismos de cada lado, que com um
  telefone de nove somam doze. A da 4.a impede tambem que o numero comece um IBAN (duas letras e
  dois algarismos), que a guarda procura a parte. A da 5.a, com a regra seguinte, e folga.
* **Nunca tres algarismos seguidos.** Com o indicativo («244 923…») o telefone tem doze, e tres
  ja faziam um cartao: 3 em cada mil. A guarda so junta grupos de tres ou mais algarismos.
* **Pelo menos um algarismo.** Um numero so de letras parece uma palavra, e o AGR nao o
  reconhece a meio de uma frase em minusculas (`numero_do_pedido`). Com duas posicoes presas a
  letras passava de 5% para 10,6% dos pedidos; assim deixa de acontecer.

Sorteia-se o numero inteiro, como na `0030`, e repete-se ate ter a forma. Nao enviesa: todos os
que tem a forma saem com a mesma probabilidade. Sao 22^2 x ((32^3 - 10^3)^2 - 22^6), cerca de 434
mil milhoes, e passam 39% dos sorteios.

Os numeros ja dados **nao mudam**, e por isso nao ha `CHECK` novo: recusava-os. O
`CREATE OR REPLACE` conserva o dono e os `GRANT` da `0096`.
"""

from __future__ import annotations

from alembic import op

revision = "0138"
down_revision = "0137"
branch_labels = None
depends_on = None
# So muda o corpo da omissao de uma coluna: a versao anterior aceita os numeros novos.
fase = "expand"

#: O alfabeto de Crockford, o da `0030`.
ALFABETO = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
#: Letra na 4.a e na 5.a posicao. Pela negativa, para nao depender da ordenacao da base.
DUAS_LETRAS = "^...[^0-9][^0-9]"
#: Tres algarismos seguidos, que a guarda junta a um telefone.
TRES_ALGARISMOS = "[0-9][0-9][0-9]"


def upgrade() -> None:
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.order_numero_publico() RETURNS text
        LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
          v_bits  bigint;
          v_saida text;
          v_i     integer;
        BEGIN
          LOOP
            v_saida := '';
            v_bits := ('x' || substr(translate(gen_random_uuid()::text, '-', ''),
                                     1, 10))::bit(40)::bigint;
            FOR v_i IN 0..7 LOOP
              v_saida := substr('{ALFABETO}',
                                1 + ((v_bits >> (5 * v_i)) & 31)::integer, 1)
                         || v_saida;
            END LOOP;
            EXIT WHEN v_saida ~ '{DUAS_LETRAS}'
                  AND v_saida !~ '{TRES_ALGARISMOS}'
                  AND v_saida ~ '[0-9]';
          END LOOP;
          RETURN v_saida;
        END $$
        """
    )
    op.execute(
        "COMMENT ON FUNCTION platform.order_numero_publico() IS "
        "'Gera um numero publico de oito caracteres em base32 de Crockford "
        "(criterio 5 do KAM-044), com letra na 4.a e na 5.a posicao, pelo menos um algarismo "
        "e nunca tres seguidos (KAM-491). Nao repete em caso de colisao: quem insere e "
        "que sabe se vale a pena, e a unicidade e do indice por tenant.'"
    )


def downgrade() -> None:
    # O corpo e o comentario da `0030`, tal como la estao.
    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION platform.order_numero_publico() RETURNS text
        LANGUAGE plpgsql VOLATILE AS $$
        DECLARE
          v_bits  bigint;
          v_saida text := '';
          v_i     integer;
        BEGIN
          v_bits := ('x' || substr(translate(gen_random_uuid()::text, '-', ''),
                                   1, 10))::bit(40)::bigint;
          FOR v_i IN 0..7 LOOP
            v_saida := substr('{ALFABETO}',
                              1 + ((v_bits >> (5 * v_i)) & 31)::integer, 1)
                       || v_saida;
          END LOOP;
          RETURN v_saida;
        END $$
        """
    )
    op.execute(
        "COMMENT ON FUNCTION platform.order_numero_publico() IS "
        "'Gera um numero publico de oito caracteres em base32 de Crockford "
        "(criterio 5 do KAM-044). Nao repete em caso de colisao: quem insere e "
        "que sabe se vale a pena, e a unicidade e do indice por tenant.'"
    )
