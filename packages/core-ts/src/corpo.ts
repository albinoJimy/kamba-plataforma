/**
 * O corpo de um pedido, com tecto (KAM-588).
 *
 * Quem recebe pedidos da Internet lê o corpo por aqui, ou com o `bodyLimit` do Hono na rota, e nunca com o
 * `c.req.text()`, o `c.req.json()` ou o `c.req.arrayBuffer()` a seco: esses guardam tudo antes de alguém contar.
 * O `tests/corpos_com_tecto.test.ts` do `onboarding-web` confere-o nos três serviços da borda.
 */

/** O espaço com que se começa a ler, em octetos. */
const INICIAL = 4096;

/** Os bytes de um corpo, ou `null` se passar do tecto. Lê aos pedaços, e pára nele. */
export async function lerAte(pedido: Request, maximo: number): Promise<Uint8Array | null> {
  const declarado = Number(pedido.headers.get("content-length") ?? Number.NaN);
  if (Number.isFinite(declarado) && declarado > maximo) return null;
  if (pedido.body === null) return new Uint8Array();
  const leitor = pedido.body.getReader();
  // Um só espaço, que cresce até ao tecto: guardar os pedaços um a um gastava memória por pedaço, e não por octeto.
  let guardado = new Uint8Array(Math.min(maximo, INICIAL));
  let total = 0;
  for (;;) {
    const { done, value } = await leitor.read();
    if (done) break;
    if (total + value.byteLength > maximo) {
      await leitor.cancel().catch(() => undefined);
      return null;
    }
    if (total + value.byteLength > guardado.byteLength) {
      const maior = new Uint8Array(Math.min(maximo, Math.max(total + value.byteLength, guardado.byteLength * 2)));
      maior.set(guardado.subarray(0, total));
      guardado = maior;
    }
    guardado.set(value, total);
    total += value.byteLength;
  }
  return guardado.slice(0, total);
}

/** O JSON de um corpo, ou `undefined` se passar do tecto, não for JSON, ou a ligação cair a meio. */
export async function lerJsonAte(pedido: Request, maximo: number): Promise<unknown> {
  try {
    const bytes = await lerAte(pedido, maximo);
    return bytes === null ? undefined : JSON.parse(new TextDecoder().decode(bytes));
  } catch {
    return undefined;
  }
}
