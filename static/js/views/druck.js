// Druck & Post (0.82, REGELN Nr. 57, Wunsch Lennert Gust 23.12.2026): was per Post rausgeht, heute Rechnungen ohne E-Mail-Adresse.
// Was hier steht, was gesperrt ist und die Texte je Art liefert der Server (druck.ARTEN über /api/druck); die Seite schickt nur Kennungen.
import { api } from '../api.js';
import { html, mount } from '../html.js';
import { eur, date, todayIso } from '../format.js';
import { refresh, can } from '../store.js';
import { pageHead, icon, safe, toast, dialog, confirmAction, table } from '../ui.js';
import { vorschau } from '../vorschau.js';

// je Art, solange das Fenster offen ist: Ansicht, abgewählte Posten, zuletzt mit „Drucken“ geöffnete Posten
const ansicht = new Map();
const abgewaehlt = new Map();
const gedruckt = new Map();

const bereit = (a) => a.offen.filter((p) => !p.sperre);
const gewaehlt = (a) => bereit(a).filter((p) => !abgewaehlt.get(a.art)?.has(p.id));
const anzahl = (a, n) => `${n || 'Keine'} ${a.einheit[n > 1 ? 1 : 0]}`;
const pdf = (a, ids) => `/api/druck.pdf?art=${encodeURIComponent(a.art)}&ids=${ids.join(',')}`;

export function druck(main) {
  mount(main, html`<div class="page wide"><p class="small muted">Wird geladen …</p></div>`);
  safe(async () => draw(main, await api('/api/druck')));
}

function draw(main, d) {
  const schreiben = can('druck', 'schreiben');
  mount(main, html`<div class="page wide">
    ${pageHead('Postausgang', 'Druck & Post')}
    <div class="blatt">${d.arten.map((a) => teil(a, schreiben))}</div>
  </div>`);
  for (const a of d.arten) binden(main.querySelector(`[data-art="${CSS.escape(a.art)}"]`), a, () => draw(main, d));
}

function teil(a, schreiben) {
  const offen = ansicht.get(a.art) !== 'versendet';
  const n = bereit(a).length, gesperrt = a.offen.length - n;
  const aussage = offen ? `${anzahl(a, n)} zu drucken${gesperrt ? `, ${gesperrt} gesperrt` : ''}` : `${anzahl(a, a.erledigt.length)} per Post versendet`;
  return html`<section class="blatt-teil" data-art="${a.art}" aria-labelledby="dr-${a.art}">
    <div class="dr-kopf"><div><p class="blatt-marke">${a.titel}</p><h2 class="blatt-aussage" id="dr-${a.art}">${aussage}</h2>
        <p class="small muted">${a.hinweis}</p></div>
      <div class="segmented" role="group" aria-label="Ansicht ${a.titel}">
        <button type="button" data-ansicht="offen" aria-pressed="${offen ? 'true' : 'false'}">Offen <span class="zahl">${n}</span></button>
        <button type="button" data-ansicht="versendet" aria-pressed="${offen ? 'false' : 'true'}">Versendet <span class="zahl">${a.erledigt.length}</span></button></div></div>
    ${offen && n ? html`<div class="dr-aktionen">
      <button type="button" class="btn primary" data-drucken>${icon('print', 16)}<span>Drucken (<span data-n></span>)</span></button>
      ${schreiben ? html`<button type="button" class="btn" data-vermerken><span>Als versendet vermerken (<span data-n></span>) …</span></button>` : ''}
      <span class="small muted">Fensterumschlag DIN lang · einseitig drucken</span></div>` : ''}
    ${offen ? offenTabelle(a) : versendetTabelle(a, schreiben)}
    ${offen && gesperrt ? html`<p class="blatt-fuss">${a.sperre_hinweis}</p>` : ''}
  </section>`;
}

const nummer = (p) => html`<td class="nowrap"><strong>${p.nummer}</strong><span class="sub">${p.was}</span></td>`;
const ansehen = (a, p) => html`<a class="blatt-link" href="${pdf(a, [p.id])}" data-vorschau="druck-${a.art}" data-name="${p.nummer}.pdf">Ansehen</a>`;

function offenTabelle(a) {
  if (!a.offen.length) return '';
  const n = bereit(a).length, ab = abgewaehlt.get(a.art);
  return table([{ label: html`<input type="checkbox" class="ml-check" data-alle aria-label="Alle ${n} auswählen" ${n ? '' : 'disabled'}>`, className: 'ml-pick' },
    'Nummer', 'Empfänger', { label: 'Betrag', className: 'num' }, 'Fällig', ''],
  [...a.offen].sort((x, y) => !!x.sperre - !!y.sperre).map((p) => html`<tr>
    <td class="ml-pick"><input type="checkbox" class="ml-check" data-wahl="${p.id}" aria-label="${p.nummer} auswählen" ${p.sperre ? 'disabled' : ab?.has(p.id) ? '' : 'checked'}></td>
    ${nummer(p)}<td>${p.empfaenger}<span class="sub">${p.ort}</span>${p.sperre ? html`<span class="ml-fehlt"><span class="punkt" aria-hidden="true"></span>${p.sperre}</span>` : ''}</td>
    <td class="num">${eur(p.betrag)}</td><td class="nowrap">${date(p.faellig)}</td><td class="dr-tun">${ansehen(a, p)}</td></tr>`), { className: 'blatt-tab' });
}

function versendetTabelle(a, schreiben) {
  if (!a.erledigt.length) return '';
  return table(['Nummer', 'Empfänger', { label: 'Betrag', className: 'num' }, 'Versendet', ''],
    a.erledigt.map((p) => html`<tr>${nummer(p)}<td>${p.empfaenger}<span class="sub">${p.ort}</span></td><td class="num">${eur(p.betrag)}</td>
      <td class="nowrap">${date(p.versendet_am)}<span class="sub">${p.von}</span></td>
      <td class="dr-tun">${!schreiben ? '' : p.nicht_zuruecknehmbar ? html`<span class="small muted">${p.nicht_zuruecknehmbar}</span>`
        : html`<button type="button" class="blatt-link" data-zurueck="${p.id}">Zurücknehmen</button>`}${ansehen(a, p)}</td></tr>`), { className: 'blatt-tab' });
}

function binden(sec, a, neu) {
  const zaehlen = () => {
    const n = gewaehlt(a).length, alle = sec.querySelector('[data-alle]');
    sec.querySelectorAll('[data-n]').forEach((s) => (s.textContent = n));
    sec.querySelectorAll('[data-drucken], [data-vermerken]').forEach((b) => (b.disabled = !n));
    if (alle) { alle.checked = n > 0 && n === bereit(a).length; alle.indeterminate = n > 0 && !alle.checked; }
  };
  const je = (sel, ereignis, f) => sec.querySelectorAll(sel).forEach((el) => (el[ereignis] = () => f(el)));
  je('[data-ansicht]', 'onclick', (b) => { ansicht.set(a.art, b.dataset.ansicht); neu(); });
  je('[data-wahl]', 'onchange', (c) => {
    const ab = new Set(abgewaehlt.get(a.art)), id = Number(c.dataset.wahl);
    if (c.checked) ab.delete(id); else ab.add(id);
    abgewaehlt.set(a.art, ab);
    zaehlen();
  });
  je('[data-alle]', 'onchange', (alle) => {
    abgewaehlt.set(a.art, new Set(alle.checked ? [] : bereit(a).map((p) => p.id)));
    sec.querySelectorAll('[data-wahl]:not(:disabled)').forEach((c) => (c.checked = alle.checked));
    zaehlen();
  });
  je('[data-drucken]', 'onclick', () => drucken(a));
  je('[data-vermerken]', 'onclick', () => vermerken(a, gewaehlt(a)));
  je('[data-zurueck]', 'onclick', (b) => {
    const p = a.erledigt.find((x) => x.id === Number(b.dataset.zurueck));
    confirmAction('Postversand zurücknehmen', `${p.nummer} steht danach wieder unter „Offen“ und gilt als nicht versendet.`,
      () => api('/api/druck-zuruecknehmen', { art: a.art, id: p.id }), { label: 'Zurücknehmen', done: `${p.nummer} steht wieder unter „Offen“.` });
  });
  zaehlen();
}

function drucken(a) {
  const ids = gewaehlt(a).map((p) => p.id);
  gedruckt.set(a.art, new Set(ids));
  vorschau([{ url: pdf(a, ids), name: `Post-${a.einheit[1]}-${todayIso()}.pdf`, art: 'pdf' }], 0,
    { zusatz: `${anzahl(a, ids.length)} · Fensterumschlag DIN lang · einseitig drucken` });
}

function vermerken(a, posten) {
  const heute = todayIso(), n = posten.length;
  const ungedruckt = posten.filter((p) => !gedruckt.get(a.art)?.has(p.id)).length;
  const nummern = n > 5 ? `${posten.slice(0, 4).map((p) => p.nummer).join(', ')} und ${n - 4} weitere` : posten.map((p) => p.nummer).join(', ');
  const el = dialog('Als per Post versendet vermerken', html`<form class="dr-vermerk" data-vermerk>
    <p>Vermerkt werden <strong>${anzahl(a, n)}</strong> (${nummern}).</p>
    ${ungedruckt ? html`<p class="notice warn" data-ungedruckt>Nicht in diesem Fenster gedruckt: ${ungedruckt === n ? anzahl(a, n) : `${ungedruckt} von ${anzahl(a, n)}`}.</p>
      <label class="check"><input type="checkbox" name="gegeben" required> Ja, diese Briefe sind zur Post gegeben</label>` : ''}
    <label class="field">Zur Post gegeben am<input type="date" name="am" value="${heute}" min="${posten.map((p) => p.datum).sort().at(-1)}" max="${heute}" required></label>
    <p class="small muted">${a.folge}</p>
    <div class="form-actions"><button type="button" class="btn ghost" data-abbrechen>Abbrechen</button>
      <button type="submit" class="btn primary">Vermerken</button></div></form>`);
  el.querySelector('[data-abbrechen]').onclick = () => el.close();
  el.querySelector('[data-vermerk]').onsubmit = (e) => {
    e.preventDefault();
    safe(async () => {
      const r = await api('/api/druck-versendet', { art: a.art, ids: posten.map((p) => p.id), am: e.target.am.value });
      el.close();
      await refresh();
      toast(`${anzahl(a, r.vermerkt)} als per Post versendet vermerkt.`);
    });
  };
}
