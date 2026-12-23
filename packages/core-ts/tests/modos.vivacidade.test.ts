/**
 * A invariante I2 do cliente (KAM-346, E1): **nenhum modo que não seja `bot` é um
 * beco sem saída para o cliente.**
 *
 * Todo o modo não-bot (`dono`, `humano`, `pausada`) tem de chegar a `bot` por
 * transições que o cliente consegue provocar sozinho ou que o tempo provoca por
 * ele: um prazo, o cliente a escrever, ou um gesto do cliente **de que ele foi
 * instruído** no modo de onde parte. Uma transição que só um terceiro dispara (o
 * dono, o agente do Chatwoot, o AGR) não conta: sem prazo, o cliente pode esperar
 * por ela para sempre — o «humano para sempre» que o staging mostrou.
 *
 * **A propriedade é gerada sobre a `TABELA`**, e não escrita modo a modo: o que
 * este ficheiro declara à mão é a natureza de cada **gatilho** (quem o dispara) e
 * onde o cliente recebe a instrução de cada gesto. Um gatilho novo sem
 * classificação parte o primeiro teste; uma célula da tabela que corte o
 * caminho de um modo até `bot` parte o segundo, nomeando o modo.
 */

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { SILENCIO_DO_DONO } from "../src/definicoes/index.ts";
import {
  GATILHOS,
  type Gatilho,
  MODOS,
  type Modo,
  SEM_HUMANO_MS,
  SILENCIO_DO_DONO_MS,
  TABELA,
} from "../src/modos/index.ts";

type Quem = "prazo" | "cliente" | "terceiro";

/** Quem dispara cada gatilho. Fechado sobre `GATILHOS`: ver o primeiro teste. */
const QUEM_DISPARA: Readonly<Record<Gatilho, Quem>> = {
  echo_do_dono: "terceiro",
  // O gesto natural: escrever. Não pede instrução nenhuma.
  cliente_escreveu: "cliente",
  comando_bot: "terceiro",
  handoff_pedido: "cliente",
  // O `resolved` do Chatwoot: um agente, sem prazo.
  handoff_resolvido: "terceiro",
  opt_out: "cliente",
  // O *job* do KAM-327 sobre as passagens abertas.
  sem_humano_24h: "prazo",
  cliente_reactivou: "cliente",
  // O AGR, quando a passagem degrada ou o cliente abusa.
  pausa_do_assistente: "terceiro",
  // A volta das 24 h do lote (KAM-353, D1). A célula tem a condição `pausa_sem_parar`, que é
  // parcial: a I2 não a conta como saída, e a pausada sai pelo «Continuar» como antes.
  prazo_da_pausa: "prazo",
};

/**
 * Os gestos do cliente que precisam de instrução, e os modos em que ela lhe chega.
 *
 * - `cliente_reactivou`: em `pausada` o `ConsentGate` reenvia o aviso com o botão
 *   «Continuar» a cada mensagem (`consentimentoPelaMaquina`, `modos/ligacao.ts`).
 * - `handoff_pedido`: o botão «Falar com um colega» do assistente em `bot`, e o
 *   «Falar com a loja» do mesmo aviso em `pausada`.
 *
 * O `cliente_escreveu` não está aqui: escrever não se ensina.
 */
const INSTRUIDO_EM: Readonly<Partial<Record<Gatilho, readonly Modo[]>>> = {
  cliente_reactivou: ["pausada"],
  handoff_pedido: ["bot", "pausada"],
};

type Tabela = typeof TABELA;

/**
 * As condições que só abrem a célula para uma parte das conversas do modo. A do
 * silêncio do dono não está aqui: o prazo expira sempre. A da degradação está
 * (KAM-333, 2A): a pausada do «PARAR» e a do abuso não passam por ela. A
 * `pausa_sem_parar` também (KAM-343, decisão 10 em proposta): a do «PARAR» fica.
 */
const CONDICOES_PARCIAIS: ReadonlySet<string> = new Set(["pausa_por_degradacao", "pausa_sem_parar"]);

function util(de: Modo, gatilho: Gatilho, condicao?: string): boolean {
  if (condicao !== undefined && CONDICOES_PARCIAIS.has(condicao)) return false;
  const quem = QUEM_DISPARA[gatilho];
  if (quem === "prazo") return true;
  if (quem === "terceiro") return false;
  if (gatilho === "cliente_escreveu") return true;
  return (INSTRUIDO_EM[gatilho] ?? []).includes(de);
}

/** Os modos não-bot de onde `bot` não se alcança só por transições úteis ao cliente. */
function modosSemSaida(tabela: Tabela): Modo[] {
  const chegaABot = new Set<Modo>(["bot"]);
  let mudou = true;
  while (mudou) {
    mudou = false;
    for (const de of MODOS) {
      if (chegaABot.has(de)) continue;
      for (const gatilho of GATILHOS) {
        const celula = tabela[de][gatilho];
        if (celula.rejeitada || celula.para === null || !util(de, gatilho, celula.condicao)) continue;
        if (chegaABot.has(celula.para)) {
          chegaABot.add(de);
          mudou = true;
          break;
        }
      }
    }
  }
  return MODOS.filter((m) => !chegaABot.has(m));
}

describe("I2 — todo o modo não-bot tem saída para o cliente (KAM-346)", () => {
  it("cada condição da TABELA é conhecida: total (prazo) ou parcial", () => {
    // Uma condição nova cai aqui antes de a I2 a contar como saída por engano.
    const conhecidas = new Set(["silencio_do_dono", ...CONDICOES_PARCIAIS]);
    for (const de of MODOS) {
      for (const gatilho of GATILHOS) {
        const c = TABELA[de][gatilho].condicao;
        if (c !== undefined) assert.ok(conhecidas.has(c), `${de}.${gatilho}: ${c}`);
      }
    }
  });

  it("KAM-425: o maior silêncio que uma loja pode escolher acaba dentro da janela de 24 h da Meta", () => {
    // O prazo da célula `dono + cliente_escreveu` é da loja: o tecto dele é o que mantém a saída.
    assert.ok(SILENCIO_DO_DONO.maximo * 60_000 < SEM_HUMANO_MS);
    assert.equal(SILENCIO_DO_DONO.omissao * 60_000, SILENCIO_DO_DONO_MS);
  });

  it("cada gatilho tem quem o dispara, e só os da lista", () => {
    assert.deepEqual(Object.keys(QUEM_DISPARA).sort(), [...GATILHOS].sort());
    for (const gatilho of Object.keys(INSTRUIDO_EM) as Gatilho[]) {
      assert.equal(QUEM_DISPARA[gatilho], "cliente", gatilho);
    }
  });

  it("nenhum modo da TABELA fica sem caminho até bot", () => {
    assert.deepEqual(modosSemSaida(TABELA), []);
  });

  it("a propriedade morde: sem o «Continuar», a pausada e o humano ficam presos", () => {
    // O canário do próprio ensaio: uma propriedade que nunca falha não mede nada.
    const semReactivar = {
      ...TABELA,
      pausada: {
        ...TABELA.pausada,
        cliente_reactivou: { para: null, rejeitada: true, fonte: "invariante" as const },
      },
    };
    assert.deepEqual(modosSemSaida(semReactivar), ["humano", "pausada"]);
  });

  it("a propriedade morde: um modo que só um terceiro desfaz não conta como saída", () => {
    const soPeloAgente = {
      ...TABELA,
      humano: {
        ...TABELA.humano,
        sem_humano_24h: { para: null, rejeitada: true, fonte: "invariante" as const },
      },
    };
    assert.deepEqual(modosSemSaida(soPeloAgente), ["humano"]);
  });
});
