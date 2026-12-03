/**
 * Identidade do serviço, lida do seu próprio `package.json` (o padrão dos outros
 * quatro serviços Node).
 */

import { createRequire } from "node:module";

import type { ServiceName } from "@kamba/contracts";

const require = createRequire(import.meta.url);
const manifest = require("../package.json") as { version: string };

export const SERVICE: ServiceName = "pay";
export const VERSION: string = manifest.version;
