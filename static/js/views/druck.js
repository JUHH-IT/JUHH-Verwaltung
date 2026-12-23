// Druck & Post (0.82, REGELN Nr. 57, Wunsch Lennert Gust 23.12.2026): was per Post rausgeht, heute Rechnungen ohne E-Mail-Adresse.
// Was hier steht und was gesperrt ist, entscheidet der Server (druck.ARTEN über /api/druck); die Seite schickt nur Kennungen.
import { api } from '../api.js';
import { html, mount } from '../html.js';
import { eur, date, todayIso } from '../format.js';
import { refresh, can } from '../store.js';
import { pageHead, icon, safe, toast, dialog, confirmAction, table } from '../ui.js';
import { vorschau } from '../vorschau.js';

const ansicht = new Map();
const abgewaehlt = new Map();

const abwahl = (a) => abgewaehlt.get(a.art) ?? abgewaehlt.set(a.art, new Set()).get(a.art);
const bereit = (a) => a.offen.filter((p) => !p.sperre);
const gewaehlt = (a) => bereit(a).filter((p) => !abwahl(a).has(p.id));
const anzahl = (a, n) => `${n || 'Keine'} ${a.einheit[n > 1 ? 1 : 0]}`;
const pdf = (a, ids) => `/api/druck.pdf?art=${encodeURIComponent(a.art)}&ids=${ids.join(',')}`;
const ort = (p) => p.anschrift.find((z) => /\b\d{5}\b/.test(z)) || p.anschrift.at(-1) || '';

export function druck(main) {
  mount(main, html`<div class="page wide"><p class="small muted">Wird geladen …</p></div>`);
  safe(async () => draw(main, await api('/api/druck')));
}

function draw(main, d) {
  const schreiben = can('druck', 'schreiben');
  mount(main, html`<div class="page wide dr-page">
    ${pageHead('Postausgang', 'Druck & Post')}
    <p class="dr-einleitung">Hier steht, was per Post rausgeht, weil die E-Mail-Adresse fehlt.
      ${schreiben ? 'Drucken, kuvertieren, dann als versendet vermerken.' : 'Als versendet vermerken kann, wer Druck & Post ändern darf.'}</p>
    <div class="blatt">${d.arten.map((a) => teil(a, schreiben))}</div>
  </div>`);
  for (const a of d.arten) binden(main.querySelector(`[data-art="${CSS.escape(a.art)}"]`), a, () => draw(main, d));
}

function teil(a, schreiben) {
  const offen = ansicht.get(a.art) !== 'versendet';
  const n = bereit(a).length, gesperrt = a.offen.length - n;
  const aussage = offen ? `${anzahl(a, n)} zu drucken${gesperrt ? `, ${gesperrt} gesperrt` : ''}`
    : `${anzahl(a, a.erledigt.length)} in den letzten 90 Tagen per Post versendet`;
  const nummer = (p) => html`<td class="nowrap"><strong>${p.nummer}</strong><span class="sub">${p.was}</span></td>`;
  const empfaenger = (p) => html`${p.empfaenger}<span class="sub">${ort(p)}</span>`;
  const ansehen = (p) => html`<a class="blatt-link" href="${pdf(a, [p.id])}" data-vorschau="druck-${a.art}" data-name="${p.nummer}.pdf">Ansehen</a>`;

  const liste = offen ? (a.offen.length ? table([
    { label: html`<input type="checkbox" data-alle aria-label="Alle ${n} auswählen" ${n ? '' : 'disabled'}>`, className: 'dr-wahl' },
    'Nummer', 'Empfänger', { label: 'Betrag', className: 'num' }, 'Fällig', ''],
  [...a.offen].sort((x, y) => !!x.sperre - !!y.sperre).map((p) => html`<tr>
      <td class="dr-wahl"><input type="checkbox" data-wahl="${p.id}" aria-label="${p.nummer} auswählen" ${p.sperre ? 'disabled' : abwahl(a).has(p.id) ? '' : 'checked'}></td>
      ${nummer(p)}<td>${empfaenger(p)}${p.sperre ? html`<span class="dr-sperre"><span class="punkt" aria-hidden="true"></span>${p.sperre}</span>` : ''}</td>
      <td class="num">${eur(p.betrag)}</td><td class="nowrap">${date(p.faellig)}</td><td class="dr-tun">${ansehen(p)}</td></tr>`), { className: 'blatt-tab' }) : '')
    : a.erledigt.length ? table(['Nummer', 'Empfänger', { label: 'Betrag', className: 'num' }, 'Versendet', ''],
      a.erledigt.map((p) => html`<tr>${nummer(p)}<td>${empfaenger(p)}</td><td class="num">${eur(p.betrag)}</td>
        <td class="nowrap">${date(p.versendet_am)}<span class="sub">${p.von}</span></td>
        <td class="dr-tun">${schreiben && p.kann_zuruecknehmen ? html`<button type="button" class="blatt-link" data-zurueck="${p.id}">Zurücknehmen</button>` : ''}${ansehen(p)}</td></tr>`),
      { className: 'blatt-tab' }) : '';

  return html`<section class="blatt-teil" data-art="${a.art}" aria-labelledby="dr-${a.art}">
    <div class="dr-kopf"><div><p class="blatt-marke">${a.titel}</p><h2 class="blatt-aussage" id="dr-${a.art}">${aussage}</h2></div>
      <div class="segmented" role="group" aria-label="Ansicht ${a.titel}">
        <button type="button" data-ansicht="offen" aria-pressed="${offen ? 'true' : 'false'}">Offen <span class="zahl">${n}</span></button>
        <button type="button" data-ansicht="versendet" aria-pressed="${offen ? 'false' : 'true'}">Versendet <span class="zahl">${a.erledigt.length}</span></button></div></div>
    ${offen && n ? html`<div class="dr-aktionen">
      <button type="button" class="btn primary" data-drucken>${icon('print', 16)}<span>Drucken (<span data-n></span>)</span></button>
      ${schreiben ? html`<button type="button" class="btn" data-vermerken><span>Als versendet vermerken (<span data-n></span>) …</span></button>` : ''}
      <span class="small muted">Fensterumschlag DIN lang · einseitig drucken</span></div>` : ''}
    ${liste}
    ${offen && gesperrt ? html`<p class="blatt-fuss">Gesperrte gehen erst raus, wenn die Buchhaltung die Anschrift korrigiert oder die Mitgliederverwaltung den Postausschluss klärt.</p>` : ''}
  </section>`;
}

function binden(sec, a, neu) {
  const zaehlen = () => {
    const n = gewaehlt(a).length, alle = sec.querySelector('[data-alle]');
    sec.querySelectorAll('[data-n]').forEach((s) => (s.textContent = n));
    sec.querySelectorAll('[data-drucken], [data-vermerken]').forEach((b) => (b.disabled = !n));
    if (alle) { alle.checked = n > 0 && n === bereit(a).length; alle.indeterminate = n > 0 && !alle.checked; }
  };
  sec.querySelectorAll('[data-ansicht]').forEach((b) => (b.onclick = () => { ansicht.set(a.art, b.dataset.ansicht); neu(); }));
  sec.querySelectorAll('[data-wahl]').forEach((c) => (c.onchange = () => {
    c.checked ? abwahl(a).delete(Number(c.dataset.wahl)) : abwahl(a).add(Number(c.dataset.wahl));
    zaehlen();
  }));
  const alle = sec.querySelector('[data-alle]');
  if (alle) alle.onchange = () => {
    abgewaehlt.set(a.art, new Set(alle.checked ? [] : bereit(a).map((p) => p.id)));
    sec.querySelectorAll('[data-wahl]:not(:disabled)').forEach((c) => (c.checked = alle.checked));
    zaehlen();
  };
  sec.querySelector('[data-drucken]')?.addEventListener('click', () => {
    const w = gewaehlt(a);
    vorschau([{ url: pdf(a, w.map((p) => p.id)), name: `Post-${a.einheit[1]}-${todayIso()}.pdf`, art: 'pdf' }], 0,
      { zusatz: `${anzahl(a, w.length)} · Fensterumschlag DIN lang · einseitig drucken` });
  });
  sec.querySelector('[data-vermerken]')?.addEventListener('click', () => vermerken(a, gewaehlt(a)));
  sec.querySelectorAll('[data-zurueck]').forEach((b) => (b.onclick = () => {
    const p = a.erledigt.find((x) => x.id === Number(b.dataset.zurueck));
    confirmAction('Postversand zurücknehmen', `${p.nummer} steht danach wieder unter „Offen“ und gilt als nicht versendet.`,
      () => api('/api/druck-zuruecknehmen', { art: a.art, id: p.id }), { label: 'Zurücknehmen', done: `${p.nummer} steht wieder unter „Offen“.` });
  }));
  zaehlen();
}

function vermerken(a, posten) {
  const heute = todayIso(), n = posten.length;
  const nummern = n > 5 ? `${posten.slice(0, 4).map((p) => p.nummer).join(', ')} und ${n - 4} weitere` : posten.map((p) => p.nummer).join(', ');
  const el = dialog('Als per Post versendet vermerken', html`<form class="dr-vermerk" data-vermerk>
    <p>Vermerkt werden <strong>${anzahl(a, n)}</strong> (${nummern}).</p>
    <label class="field">Zur Post gegeben am<input type="date" name="am" value="${heute}" min="${posten.map((p) => p.datum).sort().at(-1)}" max="${heute}" required></label>
    <p class="small muted">Danach ${n === 1 ? 'gilt sie überall als versendet und steht' : 'gelten sie überall als versendet und stehen'} nicht mehr unter „Nicht versendet“.
      Bei Lastschrift zählt dieses Datum als Vorabankündigung.</p>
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
