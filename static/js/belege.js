// Belege an Eingangsrechnungen, Kassenbelegen und Kontoumsätzen (0.81, REGELN Nr. 56): dieselben Wege für jeden Träger (art 'rechnung',
// 'kasse' oder 'umsatz'; Server belege.py), das Belegfeld beim Erfassen und der Knopf „n Belege“ mit dem Vorschaufenster.
import { api, fileToBase64 } from './api.js';
import { html, mount } from './html.js';
import { groesse } from './format.js';
import { can, refresh } from './store.js';
import { icon, safe, toast } from './ui.js';
import { vorschau } from './vorschau.js';

const ARTEN = '.pdf,.png,.jpg,.jpeg';   // weitere Belege: nur PDF, PNG, JPG (belege.datei)

/** Dateien einzeln an den Träger heften; liefert „Name (Grund)“ je Datei, die nicht angeheftet wurde. */
export async function anheften(art, id, dateien) {
  const fehlt = [];
  for (const f of dateien) {
    try {
      await api('/api/beleg', { art, id, file: { name: f.name, content: await fileToBase64(f) } });
    } catch (e) {
      fehlt.push(`${f.name} (${e.message})`);
    }
  }
  return fehlt;
}

/** Meldung nach anheften: n angeheftet, fehlt = was nicht angeheftet wurde. */
export const angeheftet = (n, fehlt) => (fehlt.length ? toast(`${n ? `${n} angeheftet. ` : ''}Nicht angeheftet: ${fehlt.join(', ')}.`, true)
  : toast(n === 1 ? 'Beleg angeheftet.' : `${n} Belege angeheftet.`));

/** Alle Belege eines Trägers im Vorschaufenster ab Beleg i; mit „Buchhaltung schreiben“ hinzufügen und entfernen (nie den Hauptbeleg).
 *  haupt: wie der Hauptbeleg in der Leiste heißt; nachher(n) nach jeder Änderung, vor der Meldung. Liefert die Zahl der Belege. */
export async function belegeFenster(art, id, { i = 0, haupt = '', nachher = refresh } = {}) {
  const { kopf, belege } = await api(`/api/belege?art=${art}&id=${id}`);
  const liste = belege.map((x) => ({ ...x, hinweis: x.haupt ? haupt : groesse(x.size) }));
  const neu = (j) => belegeFenster(art, id, { i: j, haupt, nachher });
  const darf = can('buchhaltung', 'schreiben');
  vorschau(liste, i, {
    zusatz: [kopf.titel, kopf.zusatz].filter(Boolean).join(' · '),
    anheften: darf ? (dateien) => safe(async () => {
      const fehlt = await anheften(art, id, dateien);
      await nachher(await neu(liste.length));   // zeigt den ersten neuen Beleg
      angeheftet(dateien.length - fehlt.length, fehlt);
    }) : null,
    entfernen: darf ? (x) => safe(async () => {
      await api('/api/beleg-entfernen', { art, id: x.id });
      await nachher(await neu(liste.indexOf(x) - 1));
      toast('Beleg entfernt.');
    }) : null,
  });
  return liste.length;
}

const knopfInhalt = (n) => (n ? html`<button type="button" class="btn small" data-belege>${icon('clip', 14)} ${n === 1 ? '1 Beleg' : `${n} Belege`}</button>`
  : can('buchhaltung', 'schreiben') ? html`<button type="button" class="btn small ghost" data-anheften>${icon('clip', 14)} Beleg anheften</button>
    <input type="file" accept="${ARTEN}" multiple hidden>`
  : html`<span class="muted">kein Beleg</span>`);

/** Knopf für die n Belege eines Trägers: „n Belege“ öffnet das Vorschaufenster, ohne Beleg öffnet „Beleg anheften“ gleich die
 *  Dateiauswahl. haupt wie bei belegeFenster. Anbinden mit bindBelegeKnoepfe. */
export const belegeKnopf = (art, id, n, haupt) => html`<span class="belege-knopf" data-art="${art}" data-id="${id}" data-haupt="${haupt}">${knopfInhalt(n)}</span>`;

/** Knöpfe aus belegeKnopf in root anbinden; nachher(n) nach jeder Änderung, vor der Meldung (Standard: alles neu laden). Steht ein
 *  Knopf danach noch auf der Seite, zeigt er die neue Zahl. */
export function bindBelegeKnoepfe(root, nachher = refresh) {
  root.querySelectorAll('.belege-knopf').forEach((k) => {
    const { art, haupt } = k.dataset, id = Number(k.dataset.id);
    const fertig = async (n) => {
      await nachher(n);
      if (k.isConnected) { mount(k, knopfInhalt(n)); binde(); }
    };
    const binde = () => {
      k.querySelector('[data-belege]')?.addEventListener('click', () => safe(() => belegeFenster(art, id, { haupt, nachher: fertig })));
      const datei = k.querySelector('input[type=file]');
      if (!datei) return;
      k.querySelector('[data-anheften]').onclick = () => datei.click();
      datei.onchange = () => safe(async () => {
        const dateien = [...datei.files];
        const fehlt = await anheften(art, id, dateien);
        await fertig(dateien.length - fehlt.length);
        angeheftet(dateien.length - fehlt.length, fehlt);
      });
    };
    k.onclick = (e) => e.stopPropagation();   // in einer anklickbaren Zeile (Kassenbuch) öffnet der Knopf nicht zusätzlich die Zeile
    binde();
  });
}

/** Belegfeld zum Erfassen: gewählte Dateien als Liste mit Entfernen und eine Ablage zum Hineinziehen oder Auswählen. */
export const belegFeld = (titel, accept = ARTEN) => html`<div class="field beleg-feld"><span class="beleg-feld-titel">${titel}</span>
  <ul class="ua-belege"></ul>
  <button type="button" class="ua-ablage">${icon('clip', 16)}<span>Belege hierher ziehen oder auswählen</span></button>
  <input type="file" accept="${accept}" multiple hidden></div>`;

/** Belegfeld aus belegFeld anbinden. dateien: die gewählten Dateien (dieselbe Datei nur einmal); vorn(datei, statt) stellt eine Datei
 *  vor alle anderen und nimmt statt heraus (eingelesene E-Rechnung). */
export function bindBelegFeld(feld) {
  let dateien = [];
  const liste = feld.querySelector('.ua-belege'), ablage = feld.querySelector('.ua-ablage'), input = feld.querySelector('input[type=file]');
  const gleich = (f, g) => f.name === g.name && f.size === g.size;
  const zeige = () => {
    mount(liste, dateien.map((f, n) => html`<li>${icon('file', 16)}<span class="ua-name">${f.name}</span><span class="ua-gr">${groesse(f.size)}</span>
      <button type="button" class="ua-weg" data-datei-weg="${n}" aria-label="${f.name} entfernen">${icon('close', 16)}</button></li>`));
    liste.querySelectorAll('[data-datei-weg]').forEach((b) => (b.onclick = () => { dateien.splice(Number(b.dataset.dateiWeg), 1); zeige(); }));
  };
  const dazu = (neu) => { dateien.push(...neu.filter((f) => !dateien.some((g) => gleich(f, g)))); zeige(); };
  ablage.onclick = () => input.click();
  input.onchange = () => { dazu([...input.files]); input.value = ''; };
  ablage.ondragover = (e) => { e.preventDefault(); ablage.classList.add('ist-ziel'); };
  ablage.ondragleave = () => ablage.classList.remove('ist-ziel');
  ablage.ondrop = (e) => { e.preventDefault(); ablage.classList.remove('ist-ziel'); dazu([...e.dataTransfer.files]); };
  return {
    get dateien() { return dateien; },
    vorn(datei, statt) { dateien = [datei, ...dateien.filter((f) => f !== statt && !gleich(f, datei))]; zeige(); },
  };
}
