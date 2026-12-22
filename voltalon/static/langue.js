"use strict";
/* Langue de l'interface. Les textes sont écrits en français dans le code ; en.js donne leur version anglaise. */
const LANGUE=(()=>{let v=null;try{v=localStorage.getItem("voltalon.langue")}catch{}return v==="fr"||v==="en"?v:(navigator.language||"en").toLowerCase().startsWith("fr")?"fr":"en"})();
const ANGLAIS=LANGUE==="en",LOC=ANGLAIS?"en-GB":"fr-FR";
/* messages du serveur qui contiennent une valeur */
const MOTIFS=[
[/^Pas de données pour (.+) sur cette période\. /,z=>`No data for ${tr(z)} in this period. Load the prices on the Data page.`],
[/^Ligne (\d+) : colonne ou produit inconnu \((.*)\)\./,(n,x)=>`Line ${n}: unknown column or product (${x}). Products: da, id, fcr, afrr_capacity, afrr_energy, pv, costs, outage`],
[/^Ligne (\d+) : ([^]*)$/,(n,x)=>`Line ${n}: ${tr(x)}`],
[/^Value error, ([^]*)$/,x=>tr(x)],
[/^Dispatch sans solution : ([^]*)$/,x=>`No feasible dispatch: ${x}`],
[/^([^;]+) ; ([^]+(?:injoignable|inattendue) .*)$/,(a,b)=>`${tr(a)}; ${tr(b)}`],
[/^([^;]+) injoignable \((.+)\)$/,(n,x)=>`${n} unreachable (${x})`],
[/^([^;]+) : réponse inattendue \((.+)\)$/,(n,x)=>`${n}: unexpected response (${x})`]];
function tr(x){if(!ANGLAIS||typeof x!=="string")return x;if(Object.hasOwn(EN,x))return EN[x];for(const[r,f]of MOTIFS){const m=r.exec(x);if(m)return f(...m.slice(1))}return x}
/* phrase à trous : Tr`${n} jours` cherche "{0} jours" */
function Tr(p,...a){return tr(p.reduce((s,q,i)=>s+`{${i-1}}`+q)).replace(/\{(\d)\}/g,(_,i)=>tr(a[i]))}
function changerLangue(){localStorage.setItem("voltalon.langue",ANGLAIS?"fr":"en");location.reload()}
