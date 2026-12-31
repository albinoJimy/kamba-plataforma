/**
 * A fotografia de um produto no painel: o dono sabe se os clientes a vêem, tira-a (KAM-606), e põe ou troca uma (KAM-614).
 *
 *     POST  /painel/produtos/:id/fotografia        tira-a
 *     POST  /painel/produtos/:id/fotografia/nova   os octetos da imagem, JPEG ou PNG, com `Idempotency-Key`
 *
 * A imagem nova passa daqui para o AGR, que a confere e guarda a cópia (`tls/fotografia_no_painel.py` de lá); quem a põe no
 * produto é o COM, em nome do dono. **Se alguma coisa falhar, fica a que lá estava.** A chave é a do ficheiro: o mesmo pedido
 * repetido escreve por cima, e por isso esta rota não precisa da `./idempotencia.ts`.
 *
 * shortcut: uma cópia guardada que não chegou ao produto fica no armazenamento se o dono não repetir o pedido; rever se o
 * `painel_fotografia_por_por` do registo aparecer.
 *
 * A imagem não se mostra: este processo não chega ao armazenamento.
 */

import type { Actor, Resposta } from "./comercio.ts";
import type { Guardada } from "./idempotencia.ts";
import { escapar } from "./pagina.ts";
import { guiaoDaSeccao } from "./seccao.ts";
import { CABECALHO_DA_CREDENCIAL } from "./social.ts";

export interface FotografiaDoPainel {
  tirarFotografia(tenantId: string, a: Actor, sku: string): Promise<Resposta<unknown>>;
  /** `posta: false` quando já há outra mais nova. */
  porFotografia(tenantId: string, a: Actor, sku: string, fotoRef: string): Promise<Resposta<{ readonly posta: boolean }>>;
}

/** A rota do AGR. Igual à `ROTA` de `services/agr/src/kamba_agr/tls/fotografia_no_painel.py`. */
export const ROTA_NO_AGR = "/internal/painel/fotografia-do-produto";

/** *Proposta*. O AGR dá 15 s à leitura da imagem e 8 s ao que se vê nela. */
export const ESPERA_PELA_CONFERENCIA_MS = 35_000;

/** O AGR só aceita um UUID aleatório, e é ele que acaba a chave do ficheiro. */
export const FORMA_DO_ENVIO = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

export type Conferida =
  | { readonly tipo: "guardada"; readonly fotoRef: string }
  | { readonly tipo: "recusada"; readonly motivo: string }
  /** `sem_resposta`: o AGR pode ter guardado a cópia e não o ter dito. */
  | { readonly tipo: "ocupado" | "indisponivel" | "sem_quem_confira" | "sem_resposta" };

/** Conferir uma imagem e guardar a cópia que o cliente vê. Em produção, `fotografiaPeloAgr`. */
export interface ConferenciaDaFotografia {
  guardar(tenantId: string, sku: string, imagem: Uint8Array, envio: string): Promise<Conferida>;
}

export function fotografiaPeloAgr({ agr, credencial, buscar = fetch }: {
  readonly agr: string;
  /** O `agr_painel_token`. Lido a cada pedido, porque o segredo roda. */
  readonly credencial: () => Promise<string> | string;
  readonly buscar?: typeof fetch;
}): ConferenciaDaFotografia {
  return {
    async guardar(tenantId, sku, imagem, envio) {
      try {
        const r = await buscar(`${agr}${ROTA_NO_AGR}`, {
          method: "POST",
          headers: {
            "content-type": "application/octet-stream", "x-kamba-tenant": tenantId, "idempotency-key": envio,
            "x-kamba-sku": encodeURIComponent(sku),
            [CABECALHO_DA_CREDENCIAL]: await credencial(),
          },
          body: imagem as never,
          signal: AbortSignal.timeout(ESPERA_PELA_CONFERENCIA_MS),
        });
        if (r.status === 429) return { tipo: "ocupado" };
        if (r.status === 503) {
          const porque = (await r.json()) as Record<string, unknown> | null;
          // Sem modelo ou sem autorização para ler imagens: tentar daqui a pouco não resolve, e o dono tem de o saber.
          return { tipo: porque?.["motivo"] === "sem_destino" ? "sem_quem_confira" : "indisponivel" };
        }
        if (r.status !== 200) return { tipo: "indisponivel" };
        const c = ((await r.json()) ?? {}) as Record<string, unknown>;
        if (c["outcome"] === "guardada" && typeof c["foto_ref"] === "string") return { tipo: "guardada", fotoRef: c["foto_ref"] };
        return c["outcome"] === "recusada" ? { tipo: "recusada", motivo: String(c["motivo"]) } : { tipo: "indisponivel" };
      } catch {
        return { tipo: "sem_resposta" };
      }
    },
  };
}

const TEXTOS: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o pedido. Recarregue a página.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  indisponivel: "Não foi possível tirar a fotografia. Tente outra vez daqui a pouco.",
};

export const recusaDaFotografia = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS[erro] }, guardar: false,
});

export function respostaDaFotografia(r: Resposta<unknown>): Guardada {
  if (r.tipo === "ok") return { estado: 200, corpo: {} };
  return r.tipo === "erro" && r.erro === "NOT_FOUND"
    ? recusaDaFotografia(404, "nao_encontrado")
    : recusaDaFotografia(503, "indisponivel");
}

/** *Proposta*, todos. As chaves de uma imagem recusada são os motivos do AGR. */
const TEXTOS_DA_NOVA: Readonly<Record<string, string>> = {
  corpo: "Não foi possível ler o pedido. Recarregue a página.",
  nao_encontrado: "Este produto já não existe.",
  sessao: "A sessão terminou. Entre outra vez.",
  tipo: "Esta imagem não se consegue ler. Envie uma em JPEG ou PNG.",
  tamanho: "A imagem é grande demais. Envie uma até 5 MB.",
  ocupado: "Ainda estamos a conferir uma imagem, ou já enviou muitas seguidas. Espere uns minutos e tente outra vez.",
  indisponivel: "Não conseguimos conferir a imagem agora. Nada mudou no produto. Tente outra vez daqui a pouco.",
  sem_quem_confira: "Ainda não é possível conferir fotografias nesta loja. Nada mudou no produto. Para saber quando, fale com a KAMBÁ.",
  ultrapassada: "Este envio é antigo, e o produto já mudou depois dele. Recarregue a página.",
  formato: "Esta imagem não se consegue ler. Envie uma em JPEG ou PNG.",
  ilegivel: "Esta imagem não se consegue ler. Tire outra fotografia.",
  pequena: "A imagem é pequena demais. Envie uma maior.",
  desfocada: "A imagem está desfocada. Tire outra com o telefone parado e boa luz.",
  sem_produto: "Não se vê nenhum produto na imagem. Tire outra mais perto dele.",
  com_preco: "A imagem tem um preço escrito, ou uma etiqueta que não conseguimos ler. Tire outra sem a etiqueta: o preço que o cliente vê é o da loja.",
  categoria: "O que se vê na imagem não pode ser vendido sem aprovação da KAMBÁ. Envie uma só com o produto, ou fale com a KAMBÁ.",
  so_sinteticas: "Neste ambiente de ensaio não entram fotografias verdadeiras, só os desenhos de ensaio da equipa.",
};

const NAO_SERVE = "Esta imagem não serve. Envie outra.";

export const recusaDaNova = (estado: number, erro: string): Guardada => ({
  estado, corpo: { erro, texto: TEXTOS_DA_NOVA[erro] ?? NAO_SERVE },
});

/** O que o dono lê na página. Com `nova`, também pode pôr ou trocar a fotografia. */
export function seccaoDaFotografia(sku: string, tem: boolean, nova: boolean): string {
  const alvo = `cartao" data-sku="${escapar(sku)}"`;
  const tirar = !tem ? "" : `<form class="fotografia ${alvo}><h2>Fotografia</h2>
<p>Este produto tem uma fotografia, e o assistente pode mostrá-la aos clientes. Se a tirar${nova ? " ou trocar" : ""}, deixa de a mostrar. As que já foram enviadas ficam no WhatsApp de quem as recebeu, e uma resposta que já vá a caminho ainda a pode levar.</p>
<label><input type="checkbox" name="confirmar" required> Quero tirar a fotografia.${nova ? "" : " Não a posso voltar a pôr neste produto."}</label>
<button type="submit">Tirar fotografia</button> <span class="saida" role="status"></span></form>`;
  if (!nova) return tirar;
  return `${tirar}
<form class="fotografia-nova ${alvo} data-tem="${tem ? "sim" : "nao"}"><h2>${tem ? "Trocar a fotografia" : "Fotografia"}</h2>
<p>${tem ? "A imagem nova toma o lugar da que lá está." : "Este produto não tem fotografia. Se puser uma, o assistente pode mostrá-la aos clientes."} Envie uma em JPEG ou PNG, sem nenhum preço escrito.</p>
<label>Imagem <input type="file" name="imagem" accept="image/jpeg,image/png" required></label>
<button type="submit">${tem ? "Trocar fotografia" : "Pôr fotografia"}</button> <span class="saida" role="status"></span></form>`;
}

export const GUIAO_DA_FOTOGRAFIA = guiaoDaSeccao("fotografia", []);

/** Reduz no telefone uma imagem que passa do tecto do servidor. Se o navegador não a sabe ler, segue como está. */
export const REDUZIR_A_IMAGEM = String.raw`  async function reduzir(ficheiro) {
    if (ficheiro.size <= 1500000 && (ficheiro.type === 'image/jpeg' || ficheiro.type === 'image/png')) return ficheiro;
    try {
      var imagem = await createImageBitmap(ficheiro);
      var escala = Math.min(1, 1600 / Math.max(imagem.width, imagem.height));
      var tela = document.createElement('canvas');
      tela.width = Math.round(imagem.width * escala);
      tela.height = Math.round(imagem.height * escala);
      var pincel = tela.getContext('2d');
      pincel.fillStyle = '#fff';
      pincel.fillRect(0, 0, tela.width, tela.height);
      pincel.drawImage(imagem, 0, 0, tela.width, tela.height);
      return (await new Promise(function (ok) { tela.toBlob(ok, 'image/jpeg', 0.85); })) || ficheiro;
    } catch (x) { return ficheiro; }
  }`;

/** A mesma chave enquanto a imagem é a mesma e não houve resposta que a feche: repetir por falta de rede não deixa ficheiros soltos. */
export const GUIAO_DA_FOTOGRAFIA_NOVA = `
document.querySelectorAll('form.fotografia-nova').forEach(function (f) {
  var saida = f.querySelector('.saida'), botao = f.querySelector('button'), campo = f.elements.imagem, chave = '';
  campo.addEventListener('change', function () { chave = ''; saida.textContent = ''; });
${REDUZIR_A_IMAGEM}
  f.addEventListener('submit', async function (ev) {
    ev.preventDefault();
    var ficheiro = campo.files[0];
    if (!ficheiro) return;
    if (chave === '') chave = crypto.randomUUID();
    botao.disabled = campo.disabled = true;
    saida.textContent = 'A conferir a imagem. Pode demorar meio minuto...';
    try {
      var pronta = await reduzir(ficheiro);
      var r = await fetch('/painel/produtos/' + encodeURIComponent(f.dataset.sku) + '/fotografia/nova', {
        method: 'POST', credentials: 'same-origin', headers: { 'content-type': pronta.type, 'idempotency-key': chave }, body: pronta });
      if (r.status < 500 && r.status !== 429) chave = '';
      if (r.ok && f.dataset.tem === 'nao') { window.location.reload(); return; }
      var j = await r.json().catch(function () { return {}; });
      if (r.ok) { f.reset(); saida.textContent = 'A fotografia foi trocada.'; }
      else saida.textContent = j.texto || 'Não foi possível guardar a imagem. Tente outra vez.';
    } catch (x) {
      saida.textContent = 'Sem ligação. Tente outra vez.';
    } finally { botao.disabled = campo.disabled = false; }
  });
});`;
