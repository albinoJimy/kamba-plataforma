/**
 * Uma operação do `ServicosModule`, com as portas de produção, contra a base do *gate*.
 *
 * Não é um ensaio: é o programa que a `db/tests_servicos/test_lembretes.py` lança, um
 * processo por operação, porque o módulo ainda não tem rota HTTP (é do KAM-435). O
 * pedido vem na `KAMBA_ENSAIO`, em JSON, e a resposta sai numa linha.
 */

import { comTenant, type ClienteSql as ClienteDaGuarda } from "@kamba/core-ts/tenant_guard";
import { Client } from "pg";

import { servicosComPortasReais } from "../src/servicos/servicos.ts";
import { derivarSlotId, type ClienteSql, type Slot } from "../src/servicos/index.ts";

interface Pedido {
  readonly operacao: "confirmar" | "cancelar" | "remarcar";
  readonly tenantId: string;
  readonly contactId: string;
  /** O `hold_id` a confirmar, ou o `booking_id` das outras duas. */
  readonly id: string;
  readonly slot?: Slot;
}

const p = JSON.parse(process.env["KAMBA_ENSAIO"] ?? "") as Pedido;
const segredo = Buffer.alloc(32, 7);
const cliente = new Client({
  connectionString: process.env["KAMBA_COM_DB_URL"],
  application_name: "com:marcacoes-ensaio",
});
await cliente.connect();
try {
  const bd = cliente as unknown as ClienteSql;
  const servicos = servicosComPortasReais(
    (tenantId, trabalho) => comTenant(bd as ClienteDaGuarda, tenantId, () => trabalho(bd)),
    segredo,
  );
  const ctx = { tenantId: p.tenantId, contactId: p.contactId };
  const r =
    p.operacao === "confirmar"
      ? await servicos.confirmBooking(ctx, p.id)
      : p.operacao === "cancelar"
        ? await servicos.cancelBooking(ctx, p.id)
        : await servicos.rescheduleBooking(ctx, p.id, derivarSlotId(segredo, p.tenantId, p.slot as Slot));
  console.log(JSON.stringify(r));
} finally {
  await cliente.end();
}
