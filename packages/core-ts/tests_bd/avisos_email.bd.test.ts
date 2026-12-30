/** O email de entrada do dono contra um PostgreSQL real (KAM-580): os privilégios, o código e quando deixa de servir. */

import assert from "node:assert/strict";
import { randomBytes, randomUUID } from "node:crypto";
import { after, before, beforeEach, describe, it } from "node:test";

import type pg from "pg";

import { activarTenant, apagarTenant, criarTenant, ligar, poolDe } from "./apoio.ts";
import { cifraDoContacto, EmailDoDono } from "../src/avisos/index.ts";
import { ContadoresEmMemoria, Email, Telefone } from "../src/inscricao/index.ts";

const PEPPER = randomBytes(32);
const KEK = randomBytes(32).toString("base64");
const INICIO = new Date("2027-01-04T11:00:00.000Z");
const SESSAO = new Date(INICIO.getTime() - 3_600_000);
const EMAIL = "dona@loja.example";
const cifra = cifraDoContacto({ versions: async () => ["k1"], getRing: async () => [KEK, null] });

describe("o email de entrada contra a base", () => {
  let admin: pg.Client;
  let app: pg.Pool;
  let loja = "";
  let outra = "";
  let agora = INICIO;
  let enviados: { para: string; codigo: string }[] = [];
  let aoMandar: () => Promise<void> = async () => {};
  let contadores: ContadoresEmMemoria;
  let contacto: EmailDoDono;
  const telefone = new Telefone("+244923456789", [PEPPER, null]);
  const mais = (ms: number): void => void (agora = new Date(agora.getTime() + ms));
  const ultimo = (): string => enviados.at(-1)?.codigo ?? assert.fail("não saiu nenhum");

  async function provar(email = EMAIL): Promise<void> {
    assert.deepEqual(await contacto.pedir(loja, telefone, new Email(email)), { enviado: true });
    assert.equal(await contacto.confirmar(loja, ultimo(), SESSAO), "acertou");
    mais(61_000);
  }

  /** Uma troca de número já feita, à hora dada. */
  async function troca(em: Date): Promise<void> {
    await admin.query(
      "INSERT INTO platform.owner_phone_changes (tenant_id, pedido, telefone_hmac, telefone_enc, owner_channel_wa, estado, prazo, contact_id, decidido_at, criado_at) " +
        "SELECT $1, $2, $3, $4, true, 'feita', $5, contact_id, $5, $5 FROM platform.contacts WHERE tenant_id = $1 LIMIT 1",
      [loja, `troca:${randomUUID()}`, randomBytes(32).toString("hex"), randomBytes(44), em],
    );
  }

  before(async () => {
    admin = await ligar("admin");
    app = poolDe("app", 4);
    loja = await criarTenant(admin, "email-a");
    outra = await criarTenant(admin, "email-b");
    for (const t of [loja, outra]) await activarTenant(admin, t);
    await admin.query("INSERT INTO platform.contacts (tenant_id, papel) VALUES ($1, 'dono')", [loja]);
  });

  beforeEach(async () => {
    for (const t of ["owner_contacts", "owner_phone_changes"]) {
      await admin.query(`DELETE FROM platform.${t} WHERE tenant_id = ANY($1::uuid[])`, [[loja, outra]]);
    }
    agora = INICIO;
    enviados = [];
    aoMandar = async () => {};
    contadores = new ContadoresEmMemoria();
    contacto = new EmailDoDono({
      app, cifra, contadores, pepper: PEPPER, relogio: () => agora,
      correio: {
        enviar: async (para, codigo) => {
          await aoMandar();
          enviados.push({ para: para.revelar(), codigo: codigo.revelar() });
        },
        mandar: async (para, mensagem) => void enviados.push({ para: para.revelar(), codigo: mensagem.assunto }),
      },
    });
  });

  after(async () => {
    for (const t of ["owner_contacts", "owner_phone_changes"]) {
      await admin.query(`DELETE FROM platform.${t} WHERE tenant_id = ANY($1::uuid[])`, [[loja, outra]]);
    }
    await apagarTenant(admin, loja);
    await apagarTenant(admin, outra);
    await app.end();
    await admin.end();
  });

  it("grava-se cifrado, confirma-se com o código, abre a entrada, e retira-se sem ficar gravado", async () => {
    assert.deepEqual(await contacto.estado(loja), { estado: "nenhum" });
    assert.equal(await contacto.mandarEntrada(loja, telefone), "sem_email");
    await contacto.pedir(loja, telefone, new Email(EMAIL));
    assert.deepEqual(await contacto.estado(loja), { estado: "por_provar", emailMascarado: "d•••@loja.example" });
    const { rows } = await admin.query("SELECT * FROM platform.owner_contacts WHERE tenant_id = $1", [loja]);
    assert.ok(!JSON.stringify(rows.map((r) => ({ ...r, endereco_enc: r.endereco_enc.toString("latin1") }))).includes("loja.example"));
    // Por confirmar, não abre nada, nem com o código certo, e não gasta as tentativas dele.
    mais(61_000);
    assert.equal(await contacto.mandarEntrada(loja, telefone), "sem_email");
    for (let i = 0; i < 6; i += 1) assert.equal(await contacto.verificarEntrada(loja, ultimo()), false);
    assert.equal(await contacto.confirmar(loja, ultimo(), SESSAO), "acertou");
    assert.equal((await contacto.estado(loja)).estado, "provado");
    assert.equal(await contacto.mandarEntrada(loja, telefone), "enviado");
    assert.equal(enviados.at(-1)?.para, EMAIL);
    assert.equal(await contacto.verificarEntrada(outra, ultimo()), false);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), true);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), false, "um código só serve uma vez");
    await contacto.retirar(loja);
    assert.deepEqual(await contacto.estado(loja), { estado: "nenhum" });
    const resto = await admin.query("SELECT endereco_enc FROM platform.owner_contacts WHERE tenant_id = $1", [loja]);
    assert.deepEqual(resto.rows, [{ endereco_enc: null }]);
    mais(61_000);
    assert.equal(await contacto.mandarEntrada(loja, telefone), "sem_email");
  });

  it("um código de entrar não confirma um email, e retirar mata o código que está a caminho", async () => {
    await provar();
    await contacto.mandarEntrada(loja, telefone);
    assert.equal(await contacto.confirmar(loja, ultimo(), SESSAO), "sem_desafio");
    await contacto.retirar(loja);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), false);
  });

  it("cinco códigos errados gastam o de entrar, e passado o prazo também não serve", async () => {
    await provar();
    await contacto.mandarEntrada(loja, telefone);
    const errado = ultimo() === "000000" ? "111111" : "000000";
    for (let i = 0; i < 5; i += 1) assert.equal(await contacto.verificarEntrada(loja, errado), false);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), false);
    mais(61_000);
    await contacto.mandarEntrada(loja, telefone);
    mais(5 * 60_000);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), false);
  });

  it("depois de uma troca de número o email de antes não abre nada, até se confirmar outra vez", async () => {
    await provar();
    await contacto.mandarEntrada(loja, telefone);
    await troca(agora);
    assert.equal(await contacto.verificarEntrada(loja, ultimo()), false);
    assert.deepEqual(await contacto.estado(loja), { estado: "do_anterior" });
    mais(61_000);
    assert.equal(await contacto.mandarEntrada(loja, telefone), "sem_email");
    await contacto.pedir(loja, telefone, new Email(EMAIL));
    // Uma sessão de antes da troca já não confirma.
    assert.equal(await contacto.confirmar(loja, ultimo(), SESSAO), "sem_desafio");
    mais(61 * 60_000);
    await contacto.pedir(loja, telefone, new Email(EMAIL));
    assert.equal(await contacto.confirmar(loja, ultimo(), agora), "acertou");
    assert.equal((await contacto.estado(loja)).estado, "provado");
  });

  it("um email que não sai deixa o que lá estava, confirmado", async () => {
    await provar();
    aoMandar = async () => Promise.reject(new Error("em baixo"));
    await assert.rejects(contacto.pedir(loja, telefone, new Email("outra@loja.example")));
    assert.deepEqual(await contacto.estado(loja), { estado: "provado", emailMascarado: "d•••@loja.example" });
  });

  it("mudar o email a meio de um pedido de entrada não deixa sair o código", async () => {
    await provar();
    const guarda = contadores.reservar.bind(contadores);
    contadores.reservar = async (...a) => {
      contadores.reservar = guarda;
      await admin.query("UPDATE platform.owner_contacts SET verificado_at = NULL WHERE tenant_id = $1", [loja]);
      return guarda(...a);
    };
    const antes = enviados.length;
    await assert.rejects(contacto.mandarEntrada(loja, telefone));
    assert.equal(enviados.length, antes);
  });

  it("os envios contam-se à parte dos SMS, e os de entrar à parte dos de confirmar", async () => {
    await provar();
    for (let i = 0; i < 3; i += 1) await contadores.anotar(`otp:envios:${telefone.hmac}`, agora, 3_600_000);
    for (let i = 0; i < 3; i += 1) {
      assert.equal(await contacto.mandarEntrada(loja, telefone), "enviado");
      mais(61_000);
    }
    assert.equal(await contacto.mandarEntrada(loja, telefone), "frequencia", "o quarto email da hora não sai");
    // Quem gastou os de entrar, que pode não ser o dono, não o impede de mudar de email.
    assert.equal(await contacto.podePedir(loja, telefone), true);
    assert.deepEqual(await contacto.pedir(loja, telefone, new Email("outra@loja.example")), { enviado: true });
    assert.equal(await contacto.podePedir(loja, telefone), false, "ainda não passou o minuto");
  });

  it("uma mensagem de quem encerra a loja (KAM-098) só vai a um email provado, e do dono de agora", async () => {
    const mensagem = { assunto: "A sua loja foi encerrada", texto: "Guarde-o." };
    assert.equal(await contacto.mandar(loja, mensagem), "sem_email");
    assert.deepEqual(await contacto.pedir(loja, telefone, new Email(EMAIL)), { enviado: true });
    assert.equal(await contacto.mandar(loja, mensagem), "sem_email", "por provar");
    assert.equal(await contacto.confirmar(loja, ultimo(), SESSAO), "acertou");
    assert.equal(await contacto.mandar(outra, mensagem), "sem_email");
    assert.equal(await contacto.mandar(loja, mensagem), "enviado");
    assert.deepEqual(enviados.at(-1), { para: EMAIL, codigo: mensagem.assunto });
    mais(61_000);
    await troca(agora);
    assert.equal(await contacto.mandar(loja, mensagem), "sem_email", "o dono mudou de número");
  });

  it("um email retirado enquanto se confere o código já não abre a porta", async () => {
    await provar();
    await contacto.mandarEntrada(loja, telefone);
    const comAtaque = new EmailDoDono({
      cifra, contadores, pepper: PEPPER, relogio: () => agora, correio: { enviar: async () => {}, mandar: async () => {} },
      app: {
        connect: async () => {
          // O código já se gastou: é entre isso e a última leitura.
          await admin.query(
            "UPDATE platform.owner_contacts SET verificado_at = NULL, endereco_enc = NULL WHERE tenant_id = $1 AND confirmacao_hash IS NULL",
            [loja],
          );
          return app.connect();
        },
      },
    });
    assert.equal(await comAtaque.verificarEntrada(loja, ultimo()), false);
  });
});
