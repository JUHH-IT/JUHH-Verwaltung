// Kontoumsätze (0.58, REGELN Nr. 40, Wunsch Lennert Gust 23.11.2026; ab 0.64 als Tabelle wie in DATEV Unternehmen online,
// Wunsch 08.12.2026): alle Umsätze des Jahres untereinander, mit Suche, Gegenkonto, Bankverbindung, Notiz, Beleg und Stand;
// ein Klick klappt den Umsatz unter seiner Zeile auf (Zuordnung, Notiz, Belege, Aktionen). Verbucht wird in der Maske (views/verbuchen.js,
// dieselbe Kontierung wie bisher); diese Seite zeigt den Bestand und führt dorthin. Die Kasse bleibt bei views/bank.js.
import { api, download } from '../api.js';
import { html, mount } from '../html.js';
import { eur, signed, date, toInput, findIban } from '../format.js';
import { store, render, refresh, ledgerRows, kvName, accountName, titleLabel, can } from '../store.js';
import { pageHead, icon, safe, confirmAction, toast } from '../ui.js';
import { importDialog, masterDialog, learningDialog } from './imports.js';
import { reconcileDialog } from './reconcile.js';
import { voidBankDialog, roundSources } from './bank.js';
import { akteFeld, umsatzName } from './umsatz-akte.js';
import { titleFor } from '../account-picker.js';
import { verbuchen, verbuchenKeys } from './verbuchen.js';

const STAENDE = [['alle', 'Alle'], ['open', 'Offen'], ['booked', 'Verbucht'], ['parked', 'Geparkt']];
const sicht = { jahr: null, zeitraum: '', stand: 'alle', suche: '', id: null };   // zeitraum '' = ganzes Jahr (Wunsch 08.12.2026), sonst 'JJJJ-MM'

const tag = (iso, optionen) => new Date(iso + 'T12:00:00').toLocaleDateString('de-DE', optionen);
const monatName = (ym) => tag(ym + '-01', { month: 'long' });
const mehrzahl = (n, eins, viele) => `${n} ${n === 1 ? eins : viele}`;

const bereichName = (kv) => (/^5[1-7]00$/.test(kv) ? `Kreisverband ${kvName(kv)}` : kvName(kv));

/** Zur Buchungsmaske wechseln, auf Wunsch mit diesem Umsatz. */
function zurMaske(id = null) {
  Object.assign(store.bank, { modus: 'verbuchen', selected: id, search: '' });
  render();
  window.scrollTo(0, 0);
}

/** Zuordnung eines verbuchten Umsatzes für Liste und Detail: Titel, Zusatz und die gebuchten Zeilen (ohne Bank- und Parkkonto). */
function zuordnung(b, journal) {
  const zeilen = [...roundSources(b)].flatMap((q) => journal.get(q) || []).filter((j) => !['1420', '1370'].includes(j.account));
  const konto = (j) => `${j.account} ${accountName(j.account)}`;
  // der Titel ergibt sich aus dem Konto – genannt wird nur ein abweichend gewählter
  const bereich = (j) => `${bereichName(j.kv)}${j.title && j.title !== titleFor(j.account, j.kv, b.amount > 0 ? 'income' : 'expense') ? `, Titel ${titleLabel(j.title)}` : ''}`;
  const z = b.bezug;
  let titel = '', zusatz = '';
  if (z?.titel) [titel, zusatz] = [z.titel, z.zusatz];
  else if (z && zeilen.every((j) => j.account === '8100')) [titel, zusatz] = [konto(zeilen[0] || { account: '8100' }), zeilen.length === 1 ? `${z.zusatz}, ${kvName(zeilen[0].kv)}` : z.zusatz];
  else if (zeilen.length > 1) [titel, zusatz] = [`${zeilen.length} Teilbeträge`, [...new Set(zeilen.map(konto))].join(', ')];
  else if (zeilen.length) [titel, zusatz] = [konto(zeilen[0]), bereich(zeilen[0])];
  return { titel, zusatz, zeilen, konto, bereich };
}

/** Was in der Spalte „Konto“ steht – je Stand. punkt: offen oder geparkt (es ist etwas zu tun). */
function kontoSpalte(b, z, grund) {
  if (b.state === 'booked') return { titel: z.titel || 'Verbucht', zusatz: z.zusatz };
  if (b.state === 'parked') return { titel: 'Geparkt auf 1370', zusatz: grund || 'ohne Klärungsgrund', punkt: true };
  if (b.state === 'void') return { titel: 'Ungültig', zusatz: b.note || '' };
  return { titel: 'offen', zusatz: b.reversals ? 'frühere Zuordnung storniert' : '', punkt: true };
}

const notizText = (b) => (b.notiz || '').replace(/\s+/g, ' ');
const ibanText = (iban) => (iban || '').replace(/(.{4})/g, '$1 ').trim();
const STAND_TEXT = { booked: 'Verbucht', open: 'Offen', parked: 'Geparkt', void: 'Ungültig' };

/** Die Zellen einer Zeile – in der Reihenfolge von DATEV Unternehmen online, das Gegenkonto direkt hinter dem Betrag (Wunsch 08.12.2026). */
function zellen(b, s) {
  const ein = b.amount > 0 && b.state !== 'void';
  const iban = b.iban || findIban(b.reference);
  const belege = mehrzahl(b.belege, 'Beleg', 'Belege');
  return html`<td class="datum">${date(b.booked)}</td>
    <td class="datum">${date(b.valuta || b.booked)}</td>
    <td class="ku-betrag${ein ? ' ein' : ''}">${signed(b.amount)}</td>
    <td class="ku-konto${s.punkt ? ' offen' : ''}"><span class="t">${s.punkt ? html`<span class="punkt" aria-hidden="true"></span>` : ''}${s.titel}</span>${s.zusatz ? html`<span class="z">${s.zusatz}</span>` : ''}</td>
    <td class="ku-wer"><strong>${umsatzName(b)}</strong></td>
    <td class="ku-zweck">${b.reference || ''}</td>
    <td class="ku-bank">${b.bic ? html`<span>${b.bic}</span>` : ''}${iban ? html`<span class="zahl">${ibanText(iban)}</span>` : ''}</td>
    <td class="ku-notiz">${b.hat_notiz ? html`<span role="img" aria-label="mit Notiz" title="${notizText(b)}">${icon('note', 16)}</span><span class="text">${notizText(b)}</span>` : ''}</td>
    <td class="ku-beleg">${b.belege ? html`<span role="img" aria-label="${belege}" title="${belege}">${icon('clip', 16)}${b.belege > 1 ? html`<span class="zahl">${b.belege}</span>` : ''}</span>`
      : b.ohne_beleg ? html`<span class="fehlt">fehlt</span>` : ''}</td>
    <td class="ku-geprueft">${b.state === 'booked' ? html`<span class="ja" role="img" aria-label="geprüft: verbucht" title="Verbucht">${icon('check', 14)}</span>`
      : html`<span class="stand ${b.state}">${STAND_TEXT[b.state] || b.state}</span>`}</td>`;
}

const zeile = (b, s, gewaehlt) => html`<tr class="ku-zeile${b.state === 'void' ? ' ungueltig' : ''}" data-id="${b.id}" tabindex="0" aria-expanded="${gewaehlt ? 'true' : 'false'}">${zellen(b, s)}</tr>`;

function detail(b, z, grund, darf) {
  const iban = findIban(b.reference);
  const s = kontoSpalte(b, z, grund);
  const stand = b.state === 'booked' ? 'Verbucht' : b.state === 'open' ? 'Offen' : s.titel;
  return html`<header class="ku-kopf">
      <p class="ku-stand${s.punkt ? ' offen' : ''}">${s.punkt ? html`<span class="punkt" aria-hidden="true"></span>` : ''}${stand}</p>
      <div class="ku-titel"><h2>${umsatzName(b)}</h2><span class="ku-betrag${b.amount > 0 && b.state !== 'void' ? ' ein' : ''}">${signed(b.amount)}</span></div>
      <p class="ku-datum">${tag(b.booked, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })}</p>
    </header>
    <dl class="ku-fakten">
      <dt>Zweck</dt><dd>${b.reference || 'ohne Angabe'}</dd>
      ${iban ? html`<dt>IBAN</dt><dd class="zahl">${iban}</dd>` : ''}
      <dt>Quelle</dt><dd>${b.source || 'unbekannt'}${b.row_no ? `, Zeile ${b.row_no}` : ''}</dd>
    </dl>
    <section class="ku-abschnitt">
      ${b.state === 'booked' ? html`<h3>Gebucht auf</h3>
          ${b.bezug?.titel ? html`<p class="ku-bezug">${b.bezug.titel}<span>${b.bezug.zusatz}</span></p>` : ''}
          ${b.bezug?.art === 'beitrag' ? html`<p class="ku-bezug">${b.bezug.zusatz}</p>` : ''}
          ${z.zeilen.map((j) => html`<div class="ku-gebucht"><span><strong>${z.konto(j)}</strong><span>${z.bereich(j)}</span></span>
            <span class="zahl">${signed(j.credit - j.debit)}</span></div>`)}`
        : b.state === 'parked' ? html`<h3>Geparkt auf 1370</h3><p>${grund || 'Ohne Klärungsgrund'}. Beim Verbuchen wird das Parkkonto aufgelöst.</p>`
        : b.state === 'void' ? html`<h3>Ungültig</h3><p>${b.note || 'Ohne Grund'}. Der Umsatz zählt nicht mehr, weder als offen noch im Monatsbericht oder im Abgleich.</p>`
        : html`<h3>Noch nicht verbucht</h3><p>${b.reversals ? 'Die frühere Zuordnung wurde storniert. Der Umsatz wird neu zugeordnet.' : 'Mit „Jetzt verbuchen“ öffnet sich die Maske mit diesem Umsatz.'}</p>`}
    </section>
    <div class="ku-akte" data-akte></div>
    ${darf ? html`<div class="ku-aktionen">
      ${['open', 'parked'].includes(b.state) ? html`<button type="button" class="btn dark" data-jetzt>Jetzt verbuchen</button>` : ''}
      ${b.state === 'open' ? html`<button type="button" class="btn" data-void>Umsatz ungültig</button>` : ''}
      ${b.state === 'booked' ? html`<button type="button" class="btn" data-reverse>Zuordnung stornieren</button>` : ''}
      ${b.state === 'void' ? html`<button type="button" class="btn" data-unvoid>Wieder gültig</button>` : ''}
    </div>` : ''}`;
}

/** Sichtbare Umsätze nach Zeitraum (Vorgabe: ganzes Jahr), Suche und Stand. Mit Suchbegriff gilt immer das ganze Jahr. */
function auswahl(jahr, journal, grund) {
  const q = sicht.suche.trim().toLowerCase();
  const bereich = (q || !sicht.zeitraum ? jahr : jahr.filter((b) => b.booked.startsWith(sicht.zeitraum)))
    .map((b) => { const z = zuordnung(b, journal); return { b, z, s: kontoSpalte(b, z, grund.get(b.id)) }; })
    .filter(({ b, s }) => !q || `${umsatzName(b)} ${b.reference || ''} ${eur(Math.abs(b.amount))} ${toInput(b.amount)} ${date(b.booked)} ${s.titel} ${s.zusatz} ${b.iban || ''} ${b.bic || ''} ${b.notiz || ''}`.toLowerCase().includes(q));
  const zahl = { alle: bereich.length };
  for (const [id] of STAENDE.slice(1)) zahl[id] = bereich.filter(({ b }) => b.state === id).length;
  const liste = sicht.stand === 'alle' ? bereich : sicht.stand === 'ohnebeleg' ? bereich.filter(({ b }) => b.ohne_beleg || b.id === sicht.id)   /* der gewählte bleibt stehen, auch wenn er gerade seinen Beleg bekommen hat */
    : bereich.filter(({ b }) => b.state === sicht.stand);
  return { q, zahl, liste };
}

/** Den aufgeklappten Umsatz verdrahten: Notiz, Belege und was man damit tun kann. */
function verdrahten(main, x) {
  const { b } = x;
  akteFeld(main.querySelector('[data-akte]'), b, {
    geaendert: (neues) => {   // Notiz und Beleg stehen sofort in der Zeile, die Zahlen nach dem Neuladen
      Object.assign(b, neues);
      const tr = main.querySelector(`.ku-zeile[data-id="${b.id}"]`);
      if (tr) mount(tr, zellen(b, x.s));
    },
    nachBeleg: refresh,
  });
  main.querySelector('[data-jetzt]')?.addEventListener('click', () => zurMaske(b.id));
  main.querySelector('[data-void]')?.addEventListener('click', () => voidBankDialog(b));
  main.querySelector('[data-unvoid]')?.addEventListener('click', () => confirmAction('Umsatz wieder gültig',
    'Der Umsatz ist danach wieder offen und kann verbucht werden.', () => api('/api/umsatz-gueltig', { id: b.id }),
    { label: 'Wieder gültig', done: 'Umsatz ist wieder offen.' }));
  main.querySelector('[data-reverse]')?.addEventListener('click', () => confirmAction('Zuordnung stornieren',
    'Die Buchung wird gegengebucht, eine zugeordnete Rechnung wieder geöffnet. Eine zugeordnete Eingangsrechnung wird als „Zahlung storniert – prüfen“ gesperrt, bis die Abbuchung ihr wieder zugeordnet ist – so wird sie nicht ein zweites Mal überwiesen.',
    async () => {
      await api('/api/reverse-bank', { id: b.id });
      Object.assign(store.bank, { modus: 'verbuchen', selected: b.id, search: '' });   // gleich weiter zum Neuzuordnen
    }, { label: 'Stornieren', done: 'Zuordnung storniert. Der Umsatz ist wieder offen.' }));
}

function zeichne(main) {
  const jahr = ledgerRows('bank');   // neueste zuerst (Reihenfolge des Servers)
  const st = store.data.bank_stand || {};
  if (sicht.jahr !== store.year) Object.assign(sicht, { jahr: store.year, zeitraum: '', id: null });   // anderes Jahr: wieder das ganze Jahr
  const darf = can('buchhaltung', 'schreiben');
  const journal = new Map();
  for (const j of store.data.journal) journal.set(j.source, [...(journal.get(j.source) || []), j]);
  const geparkt = store.workflow.parked.filter((b) => (b.ledger || 'bank') === 'bank');   // aus allen Jahren, wie in der Maske
  const grund = new Map(geparkt.map((b) => [b.id, b.reason]));
  const zuTun = jahr.filter((b) => b.state === 'open').length + geparkt.length;

  const { q, zahl, liste } = auswahl(jahr, journal, grund);
  if (sicht.id && !liste.some(({ b }) => b.id === sicht.id)) sicht.id = null;   // nicht mehr sichtbar (Filter, Suche): zugeklappt
  const zeit = jahr.filter((b) => (!sicht.zeitraum || b.booked.startsWith(sicht.zeitraum)) && b.state !== 'void');
  const ein = zeit.filter((b) => b.amount > 0), aus = zeit.filter((b) => b.amount < 0);
  const offen = zeit.filter((b) => ['open', 'parked'].includes(b.state)), park = offen.filter((b) => b.state === 'parked').length;
  const ohne = zeit.filter((b) => b.ohne_beleg).length;
  const zeitName = sicht.zeitraum ? `${monatName(sicht.zeitraum)} ${store.year}` : `Ganzes Jahr ${store.year}`;
  const im = sicht.zeitraum ? `im ${monatName(sicht.zeitraum)}` : `in ${store.year}`;
  const summe = (rows) => eur(Math.abs(rows.reduce((s2, b) => s2 + b.amount, 0)));
  const saldo = liste.filter(({ b }) => b.state !== 'void').reduce((s2, { b }) => s2 + b.amount, 0);
  const monate = Array.from({ length: 12 }, (_, i) => `${store.year}-${String(i + 1).padStart(2, '0')}`);

  mount(main, html`<div class="page wide ku-page">
    ${pageHead(`Buchhaltung, Haushaltsjahr ${store.year}`, 'Kontoumsätze', html`
      <details class="ku-mehr"><summary class="btn">Mehr ${icon('chevron', 16)}</summary><div class="ku-menu">
        <button type="button" data-learning>Lernbeispiele (${store.workflow.examples.length})</button>
        <button type="button" data-master>Excel übernehmen</button></div></details>
      <button type="button" class="btn" data-export title="${zeitName}: Liste und alle Belege als ZIP, nach Datum geordnet">Export mit Belegen</button>
      <button type="button" class="btn" data-reconcile>Abgleich</button>
      <button type="button" class="btn" data-import>Kontoauszug importieren</button>`)}
    <div class="blatt">
      <section class="blatt-teil ku-lage" aria-label="Lage">
        <div><h2 class="blatt-aussage gross">${!jahr.length && !zuTun ? `Für ${store.year} gibt es noch keine Kontoumsätze.` : !zuTun ? 'Alles verbucht.'
          : zuTun === 1 ? '1 Umsatz ist noch nicht verbucht.' : `${zuTun} Umsätze sind noch nicht verbucht.`}</h2>
          <p class="blatt-text">${st.am ? `Zuletzt importiert am ${tag(st.am.slice(0, 10), { weekday: 'long', day: 'numeric', month: 'long' })}.${st.bis ? ` Der Auszug reicht bis zum ${tag(st.bis, { day: 'numeric', month: 'long', year: 'numeric' })}.` : ''}`
            : 'Mit „Kontoauszug importieren“ kommen die Umsätze der Bank hierher.'}</p></div>
        ${zuTun && darf ? html`<button type="button" class="btn dark large" data-verbuchen>Offene verbuchen ${icon('right', 16)}</button>` : ''}
      </section>
      <section class="kz-band" aria-label="Kennzahlen ${zeitName}">
        <div class="kz"><span class="label">Eingänge ${im}</span><span class="wert">${summe(ein)}</span><span class="note">${mehrzahl(ein.length, 'Umsatz', 'Umsätze')}</span></div>
        <div class="kz"><span class="label">Ausgänge ${im}</span><span class="wert">${summe(aus)}</span><span class="note">${mehrzahl(aus.length, 'Umsatz', 'Umsätze')}</span></div>
        <div class="kz"><span class="label">Noch offen</span><span class="wert">${offen.length}</span>
          <span class="note">${!offen.length ? `${im} ist alles verbucht` : park ? `davon ${park} geparkt auf 1370` : 'noch zu verbuchen'}</span></div>
        <div class="kz"><span class="label">Ausgaben ohne Beleg</span><span class="wert">${ohne}</span>
          <span class="note">${!ohne ? 'jede verbuchte Ausgabe hat einen Beleg' : 'Beleg direkt am Umsatz anheften.'}
            ${ohne || sicht.stand === 'ohnebeleg' ? html`<button type="button" class="blatt-link" data-ohne aria-pressed="${sicht.stand === 'ohnebeleg' ? 'true' : 'false'}">${sicht.stand === 'ohnebeleg' ? 'Wieder alle zeigen' : 'Nur diese zeigen'}</button>` : ''}</span></div>
      </section>
      <section class="ku-leiste" aria-label="Suche und Filter">
        <label class="search">${icon('search', 16)}<span class="sr-only">Umsätze durchsuchen</span>
          <input id="ku-suche" type="search" placeholder="Name, Zweck, Betrag, IBAN, Notiz oder Konto" value="${sicht.suche}" autocomplete="off"></label>
        <label class="ku-zeitraum"><span class="sr-only">Zeitraum</span>
          <select id="ku-zeitraum" ${q ? 'disabled' : ''}>
            <option value="" ${!sicht.zeitraum ? 'selected' : ''}>Ganzes Jahr ${store.year}</option>
            ${monate.map((m) => html`<option value="${m}" ${sicht.zeitraum === m ? 'selected' : ''}>${monatName(m)} ${store.year}</option>`)}
          </select></label>
        <div class="segmented" role="group" aria-label="Stand">${STAENDE.map(([id, text]) => html`
          <button type="button" data-stand="${id}" aria-pressed="${sicht.stand === id ? 'true' : 'false'}">${text} <span class="zahl">${zahl[id]}</span></button>`)}</div>
      </section>
      <section class="blatt-teil ku-liste" aria-label="Umsätze">
        ${liste.length ? html`<div class="ku-tab-rahmen" tabindex="0" role="region" aria-label="Umsätze ${zeitName}, seitlich verschiebbar">
          <table class="ku-tab">
            <colgroup><col class="c-datum"><col class="c-datum"><col class="c-betrag"><col class="c-konto"><col class="c-wer"><col class="c-zweck"><col class="c-bank"><col class="c-notiz"><col class="c-beleg"><col class="c-geprueft"></colgroup>
            <thead><tr><th scope="col">Buchungs&shy;datum</th><th scope="col">Valuta</th><th scope="col" class="ku-betrag">Betrag (EUR)</th><th scope="col">Gegenkonto</th>
              <th scope="col">Empfänger / Auftraggeber</th><th scope="col">Verwendungszweck</th><th scope="col">Bankverbindung</th>
              <th scope="col">Notiz</th><th scope="col">Beleg</th><th scope="col">Geprüft</th></tr></thead>
            <tbody>${liste.map(({ b, z, s }) => (b.id === sicht.id ? html`${zeile(b, s, true)}<tr class="ku-auf"><td colspan="10">
              <div class="ku-detail" data-detail data-id="${b.id}">${detail(b, z, grund.get(b.id), darf)}</div></td></tr>` : zeile(b, s, false)))}</tbody>
            <tfoot><tr><td colspan="2">${mehrzahl(liste.length, 'Umsatz', 'Umsätze')}</td><td class="ku-betrag">${signed(saldo)}</td><td colspan="7"></td></tr></tfoot>
          </table></div>`
        : html`<p class="ku-leer">${q ? `Kein Umsatz in ${store.year} passt zur Suche.` : sicht.stand === 'alle' ? `${zeitName}: keine Umsätze.`
          : `${zeitName}: kein Umsatz mit diesem Stand.`}</p>`}
      </section>
    </div></div>`);

  const neu = () => zeichne(main);
  main.querySelector('[data-import]').onclick = importDialog;
  main.querySelector('[data-master]').onclick = masterDialog;
  main.querySelector('[data-learning]').onclick = learningDialog;
  main.querySelector('[data-reconcile]').onclick = () => safe(reconcileDialog);
  main.querySelector('[data-export]').onclick = (e) => safe(async () => {   // ab 0.66: Liste wie DATEV und Belege, Zeitraum wie gewählt
    const monat = sicht.zeitraum ? Number(sicht.zeitraum.slice(5)) : '';
    e.target.disabled = true;
    try {
      const datei = `Kontoumsaetze-${store.year}${monat ? `-${String(monat).padStart(2, '0')}` : ''}.zip`;
      if (await download(`/api/kontoumsaetze.zip?year=${store.year}&monat=${monat}`, datei)) toast(`${zeitName}: Kontoumsätze mit Belegen heruntergeladen.`);
    } finally { e.target.disabled = false; }
  });
  const mehr = main.querySelector('.ku-mehr');
  mehr.onkeydown = (e) => { if (e.key === 'Escape' && mehr.open) { e.stopPropagation(); mehr.open = false; mehr.querySelector('summary').focus(); } };
  mehr.querySelectorAll('.ku-menu button').forEach((k) => k.addEventListener('click', () => { mehr.open = false; }));
  main.querySelector('[data-verbuchen]')?.addEventListener('click', () => zurMaske());
  main.querySelector('[data-ohne]')?.addEventListener('click', () => {
    sicht.stand = sicht.stand === 'ohnebeleg' ? 'alle' : 'ohnebeleg';
    if (sicht.stand === 'ohnebeleg') sicht.id = null;   // beim Einschalten zählt nur die Regel; gehalten wird erst, was im Filter gewählt wurde
    neu();
  });
  main.querySelectorAll('[data-stand]').forEach((k) => (k.onclick = () => { sicht.stand = k.dataset.stand; neu(); }));
  main.querySelector('#ku-zeitraum').onchange = (e) => { sicht.zeitraum = e.target.value; neu(); };
  const suche = main.querySelector('#ku-suche');
  suche.oninput = () => {
    sicht.suche = suche.value;
    const pos = suche.selectionStart;
    neu();
    const wieder = main.querySelector('#ku-suche');
    wieder.focus();
    wieder.setSelectionRange(pos, pos);
  };
  const waehlen = (tr) => {   // aufklappen unter der Zeile; ein zweiter Klick klappt wieder zu
    const id = Number(tr.dataset.id);
    sicht.id = sicht.id === id ? null : id;
    const oben = window.scrollY;
    neu();
    window.scrollTo(0, oben);
    main.querySelector(`.ku-zeile[data-id="${id}"]`)?.focus({ preventScroll: true });
  };
  main.querySelectorAll('.ku-zeile').forEach((tr) => {
    tr.onclick = () => waehlen(tr);
    tr.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); waehlen(tr); } };
  });
  const sel = liste.find(({ b }) => b.id === sicht.id);
  if (sel) verdrahten(main, sel);
}

// Menü „Mehr“ schließt beim Klick daneben (ein Hörer für die ganze Laufzeit)
document.addEventListener('click', (e) => {
  const offen = document.querySelector('.ku-mehr[open]');
  if (offen && !offen.contains(e.target)) offen.open = false;
});

/** Seite „Kontoumsätze“: die Liste oder, im Arbeitsmodus, die Buchungsmaske. */
export function kontoumsaetze(main) {
  if (store.bank.modus === 'verbuchen') verbuchen(main);
  else zeichne(main);
}

/** Tastenkürzel (aus main.js, nur außerhalb von Eingabefeldern): in der Maske wie bisher, in der Liste J/K (Zeile wechseln, Eingabe öffnet) und „/“. */
export function umsatzKeys(e) {
  if (store.bank.modus === 'verbuchen') return verbuchenKeys(e);
  const key = e.key.toLowerCase();
  if (e.key === '/') { e.preventDefault(); document.getElementById('ku-suche')?.focus(); return; }
  const schritt = key === 'j' ? 1 : key === 'k' ? -1 : 0;   // Pfeiltasten bleiben beim Blättern der Seite
  if (!schritt) return;
  const zeilen = [...document.querySelectorAll('.ku-zeile')];
  const jetzt = zeilen.indexOf(document.activeElement);
  const ziel = zeilen[Math.min(zeilen.length - 1, Math.max(0, (jetzt < 0 ? zeilen.findIndex((r) => r.getAttribute('aria-expanded') === 'true') : jetzt) + schritt))];
  if (!ziel) return;
  e.preventDefault();
  ziel.focus();
  ziel.scrollIntoView({ block: 'nearest' });
}
