/** Um LiteLLM em memória, para os ensaios do KAM-530: só os três pedidos do `offboarding/litellm.ts`. */

import { resumoDaChave } from "../src/provisioning/index.ts";

export class LiteLlmFalso {
  readonly chaves: Record<string, unknown>[] = [];
  readonly pedidos: string[] = [];
  /** O caminho que responde com erro, como `/key/generate`. */
  falhaEm: string | null = null;

  readonly buscar = (async (url: string, o: RequestInit = {}) => {
    const { pathname: caminho } = new URL(url);
    this.pedidos.push(caminho);
    // O 400 verdadeiro ecoa parte da chave (medido, KAM-250): o que se guarda do erro não a pode levar.
    if (caminho === this.falhaEm) return new Response(`avaria ${String(o.body)}`, { status: 400 });
    const corpo = (o.body === undefined ? {} : JSON.parse(String(o.body))) as Record<string, unknown>;
    if (caminho === "/key/generate") {
      const { key, ...resto } = corpo;
      this.chaves.push({ ...resto, token: resumoDaChave(String(key)) });
      return Response.json({ token: resumoDaChave(String(key)) });
    }
    if (caminho === "/key/delete") {
      const [campo, quais] = "keys" in corpo ? ["token", corpo["keys"]] : ["key_alias", corpo["key_aliases"]];
      const fora = this.chaves.filter((k) => (quais as unknown[]).includes(k[campo as string]));
      if (fora.length === 0) return new Response("{}", { status: 404 });
      for (const k of fora) this.chaves.splice(this.chaves.indexOf(k), 1);
      return Response.json({ deleted_keys: quais });
    }
    if (caminho === "/key/list") return Response.json({ keys: this.chaves, total_count: this.chaves.length });
    return new Response("{}", { status: 404 });
  }) as unknown as typeof fetch;

  de(tenantId: string): Record<string, unknown>[] {
    return this.chaves.filter((k) => k["key_alias"] === `tenant-${tenantId}`);
  }
}
