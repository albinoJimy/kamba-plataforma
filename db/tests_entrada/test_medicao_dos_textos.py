"""O guiao da medicao dos textos da compra (`tools/k3s_staging/textos_da_compra.py`) contra a base, com o COM de producao.

O ensaio com um no falso (`tools/k3s_staging/tests/test_textos_da_compra.py`) nao prova o SQL, e duas medicoes do KAM-400
pararam em `staging` por isso. Aqui a tabela dos pontos prende-se e solta-se numa ligacao verdadeira, o COM desiste da
leitura no prazo dele, e e ele que diz se a cobranca venceu. O que se finge e o mesmo que na medicao do pagamento, com os
textos do AGR. A parte do lembrete mede-se em `test_medicao_do_carrinho_guardado.py`, pelas mesmas funcoes.
"""

from __future__ import annotations

import json
import types
import uuid

import ligacao
from tests_entrada import test_medicao_do_pagamento as do_pagamento
from tests_entrada.test_entrada import esperar_por

# Os caminhos do `tools/` e do AGR poe-os o modulo de cima.
from k3s_staging import carrinho_guardado, pagamento, textos_da_compra  # noqa: E402
from kamba_agr.eventos import handlers  # noqa: E402
from kamba_agr.validador.normalizacao import kz_display  # noqa: E402
from kamba_agr.verticais.vendedor.textos import TEXTOS_DA_CONSULTA, TEXTOS_DO_LEVANTAMENTO  # noqa: E402

COLEGA = {"falar_com_humano": "Falar com um colega"}


class TestMedicaoDosTextos(do_pagamento.MedicaoNaBase):
    @classmethod
    def lancar_com(cls, segredos: dict[str, str]):
        return super().lancar_com({"COM_PONTOS_DE_LEVANTAMENTO": "1", **segredos})

    def nova_loja(self) -> None:
        super().nova_loja()
        self.no_com("/internal/save-pickup-point", id=None, versao=0, nome="Maianga", endereco="Rua da Samba, 12, Maianga",
                    contacto_publico="", horario=["00:00-24:00"] * 7, preparacao_min=30, activo=True)
        self.espaco = self.no_no(pagamento.MEDICAO + carrinho_guardado.MEDICAO + textos_da_compra.MEDICAO)
        # Sem a flag do KAM-401: com ela, o que passa do prazo mede-se em `test_medicao_do_numerario.py`.
        ligadas = self.espaco["flag_do_pod"]
        self.espaco.update(kubectl=self.kubectl, no_com=self.no_com, flags_dos_pods=lambda _: [""],
                           flag_do_pod=lambda onde, nome: "" if nome == "KAMBA_NUMERARIO" else ligadas(onde, nome))
        self.espaco["ESPEC"].update(admin="u", base="b")
        self.cliente = self.espaco["Cliente"]()

    def kubectl(self, *_, entrada: str = "", **__):
        """O `psql` que prende a tabela, noutra ligacao; soltar e o servidor a fecha-la."""
        ligacao_a_parte = ligacao.ligar("admin")
        try:
            ligacao_a_parte.autocommit = True
            cursor = ligacao_a_parte.cursor()
            for instrucao in filter(str.strip, entrada.split(";")):
                cursor.execute(instrucao)
        except Exception:  # noqa: BLE001 - fechada pelo `soltar`, como o `psql` do Pod
            return types.SimpleNamespace(stdout="", returncode=3)
        finally:
            ligacao_a_parte.close()
        return types.SimpleNamespace(stdout="", returncode=0)

    def esperar(self, condicao, segundos: int = 0):
        if segundos != 20:
            return super().esperar(condicao, segundos)
        return esperar_por(condicao, segundos, 0.05)

    # ------------------------------------------------------------- o AGR, fingido

    def falar(self, texto: str, opcoes: dict[str, str]) -> None:
        self.cursor.execute(
            "INSERT INTO platform.agent_replies (tenant_id, chave, contact_id, conversation_id, canal, texto, botoes, criado_at) "
            "SELECT tenant_id, %s, contact_id, id, 'whatsapp', %s, %s::jsonb, clock_timestamp() FROM platform.conversations "
            " WHERE tenant_id = %s",
            (uuid.uuid4().hex, texto, json.dumps([{"id": i, "titulo": t} for i, t in opcoes.items()]), self.tenant))

    def propor(self) -> None:
        self.corpo = self.corpo or self.confirmacao()
        rascunho = {k: self.corpo[k] for k in ("contact_id", "draft_id", "draft_version", "linhas", "entrega_modo")}
        codigo, resposta = self.chamar("propose-cart", {**rascunho, "com_meios": True, "com_ponto": True})
        self.assertEqual(codigo, 200, resposta)
        valor = resposta["valor"]
        self.meios, onde = valor["meios"], valor["levantamento"]
        if onde.get("motivo"):
            self.assertEqual(onde["motivo"], "prazo")
            return self.falar(TEXTOS_DO_LEVANTAMENTO["ponto_por_ler"], {"cart:abrir:c1": "Ver o carrinho", **COLEGA})
        self.corpo["levantamento_ponto_id"] = onde["id"]
        return self.falar(f"O seu pedido.\nLevantar em: {onde['nome']}", {"confirm:c1": "Confirmar"})

    def vencida(self) -> bool:
        """O que o COM diz da cobranca, pela leitura do AGR (`encomendas_abertas.py`)."""
        _, resposta = self.chamar("list-orders", {"contact_id": self.contacto, "nao_concluidas": True, "limite": 5})
        [linha] = resposta["valor"]["itens"]
        return linha.get("cobrancaVencida") is True

    def cobrar(self, meio: str) -> None:
        super().cobrar(meio)
        # So uma encomenda por pagar pode ter o prazo passado: em producao e o evento da cobranca que a poe assim.
        codigo, resposta = self.chamar("transition", {
            "order_id": self.encomenda["orderId"], "para": "aguarda_pagamento", "causa": "cobranca",
            "expected_version": self.encomenda["version"]}, actor="sistema")
        self.assertEqual(codigo, 200, resposta)
        if meio == "numerario_loja":
            self.por_sair[-1] += f"\nPedido: {self.numero()}"
        self.ditas = self.por_sair[-1]

    def registar(self, meio: str) -> None:
        self.encomenda = self.criar({**self.corpo, "meio_pagamento": meio})
        self.total = int(self.corpo["total_esperado_minor"])
        self.falar("Pedido registado.", {})
        self.cobrar(meio)

    def receber(self, mensagem: dict) -> None:
        if mensagem["type"] == "text":
            dito = mensagem["text"]["body"]
            if "paguei" in dito:
                return super().receber(mensagem)
            if "encomenda" not in dito:
                return self.propor()
            if self.vencida():
                return self.falar(TEXTOS_DA_CONSULTA["prazo_passou"], COLEGA)
            return self.falar(f"Pedido {self.numero()}", {f"pagar:{self.numero()}": "Ver como pagar", **COLEGA})
        toque = mensagem["interactive"]
        prefixo, meio, *_ = [*toque[toque["type"]]["id"].split(":"), ""]
        if prefixo == "cart":
            return self.propor()
        if prefixo == "confirm" and len(self.meios) > 1:
            return self.falar("Como quer pagar?", {f"meio:{m}:c1": m for m in self.meios})
        if prefixo == "confirm":
            return self.registar(self.meios[0])
        if prefixo == "meio":
            return self.registar(meio)
        if self.vencida():
            return self.falar(TEXTOS_DA_CONSULTA["prazo_passou"], COLEGA)
        return self.falar(self.ditas, {})

    def sql(self, texto: str) -> list[list[str]]:
        for instrucao in filter(str.strip, texto.split(";")):
            self.cursor.execute(instrucao.replace("%", "%%"))
        if self.cursor.description is None:
            return []
        linhas = [["" if v is None else str(v) for v in x] for x in self.cursor.fetchall()]
        if "q:confirmar" in texto and linhas and linhas[0][0] == "confirma":
            self.por_evento(handlers.TEXTO_DO_PAGO_EM_NUMERARIO.format(numero_publico=self.numero(), valor=kz_display(self.total)))
        return linhas

    # ------------------------------------------------------------------- ensaios

    def medido(self, *passos: str) -> None:
        self.assertTrue(all(self.passos.values()), self.passos)
        self.assertLessEqual(set(passos), set(self.passos))

    def test_com_os_pontos_presos_o_carrinho_volta_e_o_prazo_passado_diz_se(self) -> None:
        self.corpo = None
        self.espaco["com_o_prazo_passado"](self.cliente, self.espaco["ver_o_carrinho"](self.cliente))
        self.medido("sem ler os pontos", "os pontos soltos", "Ver o carrinho", "por pagar", "o prazo passado", "o botao antigo")
        self.cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'medicao-471-%'")
        self.assertEqual(self.cursor.fetchone()[0], 0)

    def test_em_numerario_a_hora_da_cobranca_nao_fecha_nada_e_o_dono_confirma(self) -> None:
        self.corpo = None
        self.espaco["gravar_numerario"](True)
        self.espaco["em_numerario"](self.cliente)
        self.medido("o prazo em numerario", "numerario por pagar", "ver como pagar em numerario", "pago em numerario")
        self.cursor.execute("SELECT metodo, estado, valid_until < now() FROM platform.payment_charges WHERE tenant_id = %s", (self.tenant,))
        self.assertEqual([tuple(x) for x in self.cursor.fetchall()], [("cod", "paga", True)])
