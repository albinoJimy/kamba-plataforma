/**
 * Um valor em Kz como o painel o mostra (KAM-644): «1500», «1 500», «1.500», «1.500,00», com ou sem «Kz» no fim.
 * Os milhares são de três em três, com o mesmo separador. «1.5», «1,500» e «15.00» podiam ser duas quantias, e não passam.
 * Num ficheiro sem importações, porque a página e a validação se importam uma à outra por caminhos diferentes. É texto porque o guião da página do produto usa a mesma.
 */
export const FORMA_DE_KZ = "^([0-9]{1,15}|[0-9]{1,3}([ .])[0-9]{3}(?:\\2[0-9]{3}){0,3})(?:,([0-9]{2}))?(?: ?kz)?$";
