/**
 * As três páginas da cópia dos dados de um cliente (KAM-576). Todos os textos são *proposta*.
 *
 * Tudo o que vem da base passa pelo `escapar`: o cliente escreveu-o, e a loja também.
 */

import { CAMINHO_DA_COPIA, MINUTOS_DA_COPIA } from "@kamba/core-ts/resposta";

import { pagina } from "../documentos/pagina.ts";
import type { CopiaDosDados } from "../lote/copia_dos_dados.ts";
import { MAXIMO_DE_MENSAGENS } from "../lote/copia_dos_dados.ts";
import { dataEmLuanda, escapar, horaEmLuanda, kz, NOMES_DOS_ESTADOS } from "../painel/pagina.ts";

const TITULO = "Os meus dados";

/** Tira a chave do endereço logo que a lê: não fica no histórico de um telemóvel emprestado. */
const GUIAO = `
const f = document.getElementById("abrir");
const chave = location.hash.slice(1);
history.replaceState(null, "", location.pathname);
f.hidden = chave === "";
document.getElementById("sem").hidden = chave !== "";
f.elements.chave.value = chave;
`.trim();

const OUTRA_VEZ = "Peça outra vez a cópia na conversa do WhatsApp com a loja.";

export function paginaParaAbrir(nonce: string): string {
  return pagina(
    TITULO,
    nonce,
    `<h1>Os meus dados</h1>
<form id="abrir" method="post" action="${CAMINHO_DA_COPIA}" hidden>
<p>Aqui vê o que a loja tem sobre si. Abra num telemóvel ou computador seu.</p>
<input type="hidden" name="chave">
<p><button type="submit">Ver os meus dados</button></p>
</form>
<p id="sem">Este endereço não está completo. ${OUTRA_VEZ}</p>`,
    GUIAO,
  );
}

export function paginaSemCopia(nonce: string, estado: 404 | 429 | 503): string {
  const porque = {
    404: `Este endereço já não abre: só dura ${String(MINUTOS_DA_COPIA)} minutos. ${OUTRA_VEZ}`,
    429: "Houve muitos pedidos seguidos nesta rede. Espere um pouco e peça outra vez a cópia na conversa com a loja.",
    503: `Agora não foi possível abrir os seus dados. ${OUTRA_VEZ}`,
  }[estado];
  return pagina(TITULO, nonce, `<h1>Os meus dados</h1>\n<p class="aviso">${porque}</p>`, "");
}

type Linha = Readonly<Record<string, unknown>>;

const NOMES_DOS_CAMPOS: Readonly<Record<string, string>> = {
  nome: "Nome",
  numero: "Número",
  nif: "NIF",
  segundo_contacto: "Segundo contacto",
  email: "Email",
  observacoes: "Observações",
};
const NOMES_DOS_FICHEIROS: Readonly<Record<string, string>> = {
  media_imagem: "Imagem",
  media_audio: "Mensagem de voz",
  media_documento: "Documento",
};

const NOMES_DOS_MEIOS: Readonly<Record<string, string>> = {
  referencia: "por referência",
  express_push: "no telemóvel",
  manual: "por transferência",
  cod: "em numerário",
};
/** Os de `payment_charges`, `quote_requests` e `bookings`. */
const NOMES_DO_QUE_SE_PASSOU: Readonly<Record<string, string>> = {
  iniciada: "por pagar",
  emitida: "por pagar",
  aguarda_cliente: "por pagar",
  pendente_confirmacao: "à espera de confirmação da loja",
  paga: "pago",
  expirada: "fora do prazo",
  falhada: "não se fez",
  cancelada: "cancelado",
  reembolso_pendente: "por devolver",
  reembolsada: "devolvido",
  pedido: "à espera da loja",
  respondido: "respondido",
  enviado: "respondido",
  aguarda_janela: "respondido, por enviar",
  expirado: "fora do prazo",
  cancelado: "cancelado",
  hold: "por confirmar",
  confirmada: "confirmada",
};
const NOMES_DO_QUE_AUTORIZOU: Readonly<Record<string, string>> = {
  transacao: "Tratar dos seus pedidos",
  atendimento: "Responder às suas mensagens",
  marketing: "Promoções e novidades",
  analytics_agregado: "Contas gerais, sem dizer quem é",
  melhoria_servico: "Melhorar o serviço",
  sugestoes_patrocinadas: "Sugestões patrocinadas",
  partilha_loja: "Partilhar os dados com a loja",
  partilha_parceiros: "Partilhar os dados com parceiros",
  partilha_estafeta: "Partilhar os dados com quem entrega",
  notificacao_dono: "Avisar o dono da loja",
};

const quando = (v: unknown): string => {
  if (v === null || v === undefined) return "";
  const iso = v instanceof Date ? v.toISOString() : String(v);
  return `${dataEmLuanda(iso)} às ${horaEmLuanda(iso)}`;
};
const texto = (v: unknown): string => (v === null || v === undefined ? "" : escapar(typeof v === "object" ? JSON.stringify(v) : String(v)));
const legivel = (v: unknown, nomes = NOMES_DO_QUE_SE_PASSOU): string => nomes[String(v)] ?? texto(String(v ?? "").replaceAll("_", " "));
const valor = (v: unknown): string => (v === null || v === undefined ? "" : kz(BigInt(String(v))));
const lista = (itens: readonly string[]): string => `<ul>${itens.map((i) => `<li>${i}</li>`).join("\n")}</ul>`;
const linhaDe = (...partes: readonly string[]): string => partes.filter((p) => p !== "").join(". ");
const seccao = (titulo: string, itens: readonly string[]): string =>
  `<h2>${titulo}</h2>\n${itens.length === 0 ? "<p>Nada.</p>" : lista(itens)}`;

const artigos = (v: unknown): string =>
  (Array.isArray(v) ? (v as Linha[]) : [])
    .map((a) => `${a["qty"] === undefined ? "" : `${texto(a["qty"])} x `}${texto(a["nome"] ?? a["sku"])}`)
    .join(", ");

function encomenda(e: Linha): string {
  const pagamentos = (Array.isArray(e["pagamentos"]) ? (e["pagamentos"] as Linha[]) : []).map(
    (p) => `Pagamento de ${valor(p["valor_minor"])}, ${legivel(p["metodo"], NOMES_DOS_MEIOS)}: ${legivel(p["estado"])}`,
  );
  const outros = ["devolucoes", "artigos_em_falta", "pedidos_de_cancelamento", "entregas", "correccoes"].some((c) => Array.isArray(e[c]));
  return linhaDe(
    `Pedido ${texto(e["numero"])}, de ${quando(e["criado_at"])}`,
    artigos(e["artigos"]),
    `Total: ${valor(e["total_minor"])}`,
    texto(NOMES_DOS_ESTADOS[String(e["estado"])] ?? e["estado"]),
    ...pagamentos,
    outros ? "O que mudou depois neste pedido está no ficheiro" : "",
  );
}

export function paginaDaCopia(nonce: string, c: CopiaDosDados, chave: string): string {
  const { telefones, dados, moradas } = c.contactos;
  const contactos = [
    ...telefones.map((t) => `Telefone: ${texto(t)}`),
    ...dados.map((d) => `${NOMES_DOS_CAMPOS[String(d["campo"])] ?? texto(d["campo"])}: ${texto(d["valor"])}`),
    ...moradas.map((m) => `Morada: ${[texto(m["bairro"]), texto(m["referencia"]), m["localizacao"] === null ? "" : "com a localização"].filter((p) => p !== "").join(", ")}`),
  ];
  const corpo = `<h1>Os meus dados</h1>
<p>O que ${escapar(c.loja)} tem sobre si, a ${quando(c.escrita_em)}. As horas são as de Luanda.</p>
<form method="post" action="${CAMINHO_DA_COPIA}">
<input type="hidden" name="chave" value="${escapar(chave)}">
<input type="hidden" name="formato" value="ficheiro">
<p><button type="submit">Guardar num ficheiro</button></p>
</form>
${seccao("Contactos e morada", contactos)}
${seccao("Pedidos e pagamentos", c.encomendas.map(encomenda))}
${seccao("Carrinhos", c.carrinhos.map((l) => linhaDe(quando(l["criado_at"]), artigos(l["artigos"]), `Total: ${valor(l["total_minor"])}`)))}
${seccao("Orçamentos", c.orcamentos.map((l) => linhaDe(quando(l["criado_at"]), texto(l["artigo"]), legivel(l["estado"]), valor(l["valor_minor"]))))}
${seccao("Marcações", c.marcacoes.map((l) => linhaDe(quando(l["inicio_at"]), texto(l["servico"]), legivel(l["estado"]))))}
${seccao("O que autorizou", c.autorizacoes.map((l) => linhaDe(legivel(l["para"], NOMES_DO_QUE_AUTORIZOU), l["aceite"] === true ? "Aceitou" : "Recusou", quando(l["ocorrido_em"]))))}
${seccao("Ficheiros que mandou", c.ficheiros.map((l) => linhaDe(NOMES_DOS_FICHEIROS[String(l["tipo"])] ?? "Ficheiro", quando(l["criado_at"]))))}
${seccao("Mensagens", c.mensagens.map((l) => `<strong>${l["de"] === "cliente" ? "Escreveu" : "A loja respondeu"}</strong>, ${quando(l["em"])}: ${texto(l["texto"])}`))}
${c.mensagens.length === MAXIMO_DE_MENSAGENS ? "<p>Só estão aqui as mensagens mais recentes.</p>" : ""}
<h2>O que não está aqui</h2>
<p>As imagens e os ficheiros que mandou, e o que falou directamente com um colega da loja. Para os ter, fale com a loja na
conversa do WhatsApp. Os registos técnicos do serviço também não estão.</p>
<p>Se algum dado estiver errado, diga-o à loja. Se quiser que apague os seus dados, escreva na conversa «apaguem os meus dados».</p>`;
  return pagina(TITULO, nonce, corpo, "");
}
