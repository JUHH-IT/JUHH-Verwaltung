// Rechnungen: Liste mit Versandstatus, Beitragslauf mit Vorschau, neue (Serien-)Rechnung, E-Mail-Versand, Druck, Storno.
import { api } from '../api.js';
import { html, mount } from '../html.js';
import { eur, date } from '../format.js';
import { store, refresh, go, can } from '../store.js';
import { pageHead, icon, table, empty, badge, dialog, confirmAction, safe, mailPreview, toast } from '../ui.js';
import { createDialog } from './invoice-create.js';
import { sendDialog, mailBadge, printLink, afterIssue, erechnungHinweis } from './mailing.js';
import { sepaDialog } from './sepa.js';
import { fold } from '../member-picker.js';

let filter = 'all';
let suche = '';   // Suche in der Rechnungsliste (ab 0.78): Nummer, Empfänger, Anschrift, E-Mail, Mitgliedsnummer, Beitragsjahr, Betrag
const selected = new Set();

export function invoiceBadge(i) {
  if (i.status === 'cancelled') return badge('Storniert');
  if (i.total === i.paid) return badge(i.total ? 'Bezahlt' : 'Beitragsfrei', 'ok');
  return i.paid ? badge('Teilzahlung', 'warn') : badge('Offen', 'warn');
}

const FILTERS = [
  ['all', 'Alle', () => true],
  ['open', 'Offen', (i) => i.status === 'issued' && i.total > i.paid],
  ['unsent', 'Nicht versendet', (i) => i.status === 'issued' && !i.sent_at && i.total > i.paid && !i.pilot],
  ['paid', 'Bezahlt', (i) => i.status === 'issued' && i.total === i.paid],
  ['cancelled', 'Storniert', (i) => i.status === 'cancelled'],
];

async function duesDialog(years = [store.year], { suche = '', gewaehlt = null } = {}) {
  // ab 0.70: Tabelle einmal aufbauen; Suche blendet nur Zeilen aus, Häkchen ändern nur die Leiste – sonst verlöre die Suche bei jedem Klick ihren Text
  // ab 0.73: mehrere Beitragsjahre auf einer Rechnung je Mitglied (z. B. 2026 und 2027); gebucht wird erst die Zahlung, je Jahr
  const label = years.join('/');
  const rows = await api('/api/dues-preview?years=' + years.join(','));
  // ab 0.70 Rechnungszahler; ab 0.75 auch Lastschriftzahler mit gültigem Mandat (die JU zieht selbst ein, die Rechnung kündigt den Einzug an)
  const ready = (r) => !r.error && !r.existing && !r.ausnahme && r.amount !== null && (r.zahlweg === 'rechnung' || (r.zahlweg === 'sepa' && r.debit));
  const cfg = store.data.settings;
  const anzahl = (f) => rows.filter(f).length;
  const ohneMandat = anzahl((r) => (r.error || '').startsWith('Lastschrift'));
  const klaeren = anzahl((r) => (r.error || '').startsWith('Zahlungsart'));
  const ab35 = anzahl((r) => r.basis === 'am 1. Januar 35 oder älter');
  const ausgenommen = anzahl((r) => r.ausnahme);
  // nach Ausnehmen/Aufnehmen baut sich das Fenster neu auf: Suche und Auswahl bleiben (gewaehlt), wer nicht bereit ist, fällt heraus
  const chosen = new Set(rows.filter(ready).map((r) => r.id).filter((id) => !gewaehlt || gewaehlt.includes(id)));
  const byId = new Map(rows.map((r) => [r.id, r]));
  const schon = (r) => Object.entries(r.taken || {}).map(([y, n]) => `${y}: ${n}`).join(' · ');
  const el = dialog('Beitragslauf', html`
    <div class="toolbar"><fieldset class="field" style="flex-direction:row;align-items:center;gap:12px;border:0;padding:0;margin:0"><legend class="sr-only">Beitragsjahre</legend>Beitragsjahre
      ${[store.year - 1, store.year, store.year + 1].map((y) => html`<label class="check"><input type="checkbox" class="dues-jahr" value="${y}" ${years.includes(y) ? 'checked' : ''}> ${y}</label>`)}</fieldset>
      <label class="field" style="flex:1 1 240px;min-width:0">Suchen<input id="dues-suche" type="search" placeholder="Name, Mitgliedsnummer oder E-Mail" autocomplete="off"
        autocapitalize="off" autocorrect="off" spellcheck="false"></label></div>
    <p class="small muted">Staffel und Zahlungsziel aus den Stammdaten; individuelle Beiträge am Mitglied haben Vorrang. Das Kästchen im Tabellenkopf
      wählt alle gerade angezeigten an oder ab – mit der Suche also auch einzelne Personen.${years.length > 1 ? ' Mehrere Jahre: eine Rechnung je Mitglied mit einer Zeile je Jahr, das noch keine Rechnung hat; die Zahlung wird je Jahr gebucht, Vorauszahlungen zählen im Beitragsjahr.' : ''}</p>
    <p class="small">Beitragsrechnungen bekommen Mitglieder, die am 1. Januar des Beitragsjahres unter 35 sind: Rechnungszahler (Zahlungsart ${cfg.zahlart_rechnung})
      und Lastschriftzahler (${cfg.zahlart_sepa}) mit gültigem Mandat – ihre Rechnung kündigt den Einzug an, die Datei entsteht unter Lastschriften.
      ${ohneMandat ? html`<strong>${ohneMandat} mit Lastschrift ohne gültiges Mandat</strong> – Mandat am Mitglied erfassen. ` : ''}${ab35 ? `${ab35} sind am 1. Januar 35 oder älter. ` : ''}${ausgenommen
        ? `${ausgenommen} aus dem Beitragslauf genommen. ` : ''}Ausgetretene stehen nicht in der Liste. ${klaeren
        ? html`<strong>${klaeren} mit unbekannter Zahlungsart</strong> – im Mitglied ändern oder unter Einstellungen → Beiträge zuordnen.` : ''}</p>
    ${erechnungHinweis('dues')}
    ${rows.length ? table([{ label: html`<input type="checkbox" data-dues-alle aria-label="Alle angezeigten an- oder abwählen">` }, 'Mitglied',
      { label: 'Beitrag', className: 'num' }, 'Fällig', 'Prüfung', 'Vorschau'], rows.map((r) => html`<tr data-dues-zeile="${r.id}"
        data-suche="${fold(`${r.name} ${r.number} ${r.email || ''}`)}">
      <td><input class="dues-check" type="checkbox" value="${r.id}" ${chosen.has(r.id) ? 'checked' : ''} ${ready(r) ? '' : 'disabled'} aria-label="${r.name} auswählen"></td>
      <td>${r.name}<span class="sub">${r.number} · ${r.email || 'keine E-Mail'}</span></td>
      <td class="num">${r.amount === null ? '—' : eur(r.amount)}${r.basis ? html`<span class="sub">${years.length > 1 && r.years?.length ? `${r.years.join(', ')} · ` : ''}${r.basis}</span>` : ''}</td>
      <td>${r.due ? date(r.due) : '—'}${r.debit && ready(r) ? html`<span class="sub">per Lastschrift</span>` : ''}</td>
      <td>${r.ausnahme ? html`${badge('Ausgenommen', 'warn')}<span class="sub">${r.ausnahme.reason}</span>` : r.error ? badge(r.error, 'danger') : r.existing ? badge(r.existing) : r.amount === null ? badge('kein Beitrag')
        : r.zahlweg === 'sepa' && !r.debit ? badge('0 € – keine Rechnung') : badge(r.zahlweg === 'sepa' ? 'Bereit (Lastschrift)' : 'Bereit', 'ok')}${!r.existing && schon(r) ? html`<span class="sub">schon berechnet: ${schon(r)}</span>` : ''}</td>
      <td style="white-space:nowrap">${ready(r) ? html`<a class="btn small" href="/api/preview.pdf?dues=${r.id}&years=${years.join(',')}" target="_blank" rel="noopener">PDF</a>
        <button type="button" class="btn small ghost" data-mail="${r.id}">E-Mail</button>` : ''}
        ${r.ausnahme ? html`<button type="button" class="btn small" data-aufnehmen="${r.id}">Wieder aufnehmen</button>`
          : r.existing ? '' : html`<button type="button" class="btn small ghost" data-ausnehmen="${r.id}">Ausnehmen</button>`}</td></tr>`))
      : empty('Keine Mitglieder', 'Zuerst Mitglieder anlegen.')}
    <p class="small muted" data-dues-keine hidden>Niemand passt zur Suche.</p>
    <div class="bulkbar"><strong data-dues-summe></strong>
      <button type="button" class="btn primary" id="issue-dues">Beitragsrechnungen ${label} festschreiben</button></div>
    <p class="small muted">Festgeschriebene Rechnungen sind unveränderlich; bereits erstellte werden nicht erneut angelegt. Der Versand folgt im nächsten Schritt.</p>`, { wide: true });
  const checks = [...el.querySelectorAll('.dues-check')];
  const alle = el.querySelector('[data-dues-alle]');
  const sichtbar = () => checks.filter((c) => !c.disabled && !c.closest('tr').hidden);
  const zaehlen = () => {
    const gewaehlt = rows.filter((r) => chosen.has(r.id));
    const sum = gewaehlt.reduce((s, r) => s + (r.amount || 0), 0);
    const noMail = gewaehlt.filter((r) => !r.email).length;
    el.querySelector('[data-dues-summe]').textContent = `${chosen.size} ausgewählt · ${eur(sum)}${noMail ? ` · ${noMail} ohne E-Mail` : ''}`;
    el.querySelector('#issue-dues').disabled = !chosen.size;
    const v = sichtbar();
    if (alle) {
      alle.disabled = !v.length;
      alle.checked = v.length > 0 && v.every((c) => c.checked);
      alle.indeterminate = v.some((c) => c.checked) && !alle.checked;
    }
  };
  checks.forEach((c) => (c.onchange = () => { c.checked ? chosen.add(Number(c.value)) : chosen.delete(Number(c.value)); zaehlen(); }));
  if (alle) alle.onchange = () => {
    sichtbar().forEach((c) => { c.checked = alle.checked; alle.checked ? chosen.add(Number(c.value)) : chosen.delete(Number(c.value)); });
    zaehlen();
  };
  el.querySelector('#dues-suche').oninput = (e) => {
    const teile = fold(e.target.value).split(/\s+/).filter(Boolean);
    let treffer = 0;
    el.querySelectorAll('[data-dues-zeile]').forEach((tr) => {
      tr.hidden = !teile.every((t) => tr.dataset.suche.includes(t));
      treffer += !tr.hidden;
    });
    el.querySelector('[data-dues-keine]').hidden = treffer > 0 || !rows.length;
    zaehlen();
  };
  el.querySelectorAll('.dues-jahr').forEach((c) => (c.onchange = () => {
    const neu = [...el.querySelectorAll('.dues-jahr')].filter((x) => x.checked).map((x) => Number(x.value));
    if (!neu.length) { c.checked = true; return; }   // mindestens ein Jahr
    safe(() => duesDialog(neu));
  }));
  // ab 0.76: einzelne Mitglieder aus dem Beitragslauf nehmen (mit Grund) und wieder aufnehmen – bleibt bis zum Aufnehmen
  const neuAufbauen = (plus) => duesDialog(years, { suche: el.querySelector('#dues-suche').value, gewaehlt: [...chosen, ...(plus ? [plus] : [])] });
  el.querySelectorAll('[data-ausnehmen]').forEach((b) => (b.onclick = () => {
    const id = Number(b.dataset.ausnehmen);
    mount(b.closest('td'), html`<label class="field">Grund<input data-grund maxlength="200" autocomplete="off" placeholder="z. B. Zahlungsart klären"></label>
      <button type="button" class="btn small primary" data-ausnahme-ok>Ausnehmen</button>
      <button type="button" class="btn small ghost" data-ausnahme-abbrechen>Abbrechen</button>`);
    const td = el.querySelector(`[data-dues-zeile="${id}"] td:last-child`);
    td.querySelector('[data-grund]').focus();
    td.querySelector('[data-ausnahme-abbrechen]').onclick = () => safe(() => neuAufbauen());
    td.querySelector('[data-ausnahme-ok]').onclick = () => safe(async () => {
      await api('/api/dues-ausnahme', { member: id, aus: true, reason: td.querySelector('[data-grund]').value });
      await neuAufbauen();
    });
  }));
  el.querySelectorAll('[data-aufnehmen]').forEach((b) => (b.onclick = () => safe(async () => {
    await api('/api/dues-ausnahme', { member: Number(b.dataset.aufnehmen), aus: false });
    await neuAufbauen(Number(b.dataset.aufnehmen));
  })));
  if (suche) { const s = el.querySelector('#dues-suche'); s.value = suche; s.oninput({ target: s }); }
  el.querySelectorAll('[data-mail]').forEach((b) => (b.onclick = () => mailPreview(`dues=${b.dataset.mail}&years=${years.join(',')}`, 'Vorschau Beitragsrechnung')));
  el.querySelector('#issue-dues').onclick = (e) => safe(async () => {
    e.target.disabled = true;
    let result;
    try {
      result = await api('/api/dues', { years, ids: [...chosen].filter((id) => ready(byId.get(id))) });
    } catch (err) { zaehlen(); throw err; }   // nur bei Fehler: danach zeigt dasselbe Dialogfenster das Ergebnis
    await refresh();
    afterIssue(result.ids, result.ids.length === 1 ? 'Beitragsrechnung' : 'Beitragsrechnungen');
  });
  zaehlen();
}

/** Suchtext einer Rechnung (gefaltet wie die Mitgliedersuche: Groß/klein, Umlaute egal). */
function suchtext(i, nummer) {
  return fold([i.number, i.recipient, i.address, i.mail_to, nummer.get(i.member_id), i.kind === 'dues' ? `Beitrag ${i.jahre || i.year}` : 'Rechnung',
    eur(i.total), (i.total / 100).toFixed(2).replace('.', ','), date(i.due), date(i.issued)].filter(Boolean).join(' '));
}

const betrag = (cent) => (cent / 100).toFixed(2).replace('.', ',');

/** Rechnung korrigieren (0.79, Wunsch Lennert Gust 11.12.2026): alte stornieren, neue mit neuer Nummer festschreiben. PDF und E-Mail der
 *  neuen nennen die ersetzte Rechnung und was sich geändert hat; danach direkt senden. Positionen der alten: Text und Betrag änderbar,
 *  einzelne entfernbar (Konto und Beitragsjahr bleiben). Verbindlich prüft der Server (Store.correct_invoice). */
async function korrekturDialog(id) {
  const r = await api(`/api/rechnung-korrektur?id=${id}`);
  if (r.grund) return toast(r.grund, true);
  const weg = new Set();
  const el = dialog(`Rechnung ${r.number} korrigieren`, html`<form class="form" data-korrektur style="display:flex;flex-direction:column;gap:14px">
    <p class="small muted">${r.number} wird storniert und durch eine neue Rechnung mit neuer Nummer ersetzt. PDF und E-Mail der neuen nennen die alte Nummer
      und was sich geändert hat. Danach kannst du sie gleich senden.</p>
    <label class="field">Was hat sich geändert?<input name="grund" required maxlength="200" autocomplete="off" placeholder="z. B. Betrag angepasst, Anschrift korrigiert">
      <span class="small muted">Steht so in der E-Mail an den Empfänger.</span></label>
    <h3>Positionen</h3>
    <div style="display:flex;flex-direction:column;gap:8px">${r.lines.map((l, k) => html`<div class="line-row" data-zeile="${k}" style="grid-template-columns:minmax(0,1fr) 130px auto">
      <input data-text value="${l.description}" aria-label="Beschreibung Position ${k + 1}${l.year ? ` (Beitragsjahr ${l.year})` : ''}">
      <input data-betrag value="${betrag(l.amount)}" inputmode="decimal" aria-label="Betrag Position ${k + 1}">
      ${r.lines.length > 1 ? html`<button type="button" class="btn small ghost" data-weg="${k}">Entfernen</button>` : ''}</div>`)}</div>
    <div class="formgrid">
      <label class="field">Empfänger<input name="recipient" value="${r.recipient}" required></label>
      <label class="field">Fällig am<input name="due" type="date" value="${r.due}" required></label>
      <label class="field">Anschrift<textarea name="address" rows="3" required>${r.address}</textarea></label>
      <label class="field">E-Mail<input name="email" type="email" value="${r.email}" autocomplete="off" autocapitalize="off" spellcheck="false"
        placeholder="${r.member_id ? 'leer = E-Mail des Mitglieds' : ''}"></label>
    </div>
    <div class="form-actions"><button type="button" class="btn ghost" data-abbrechen>Abbrechen</button>
      <button type="submit" class="btn primary">Alte stornieren und neue erstellen</button></div></form>`, { wide: true });
  el.querySelector('[data-abbrechen]').onclick = () => el.close();
  el.querySelectorAll('[data-weg]').forEach((b) => (b.onclick = () => {
    const k = Number(b.dataset.weg);
    if (weg.size + 1 >= r.lines.length && !weg.has(k)) return toast('Mindestens eine Position bleibt.', true);
    weg.has(k) ? weg.delete(k) : weg.add(k);
    const zeile = el.querySelector(`[data-zeile="${k}"]`);
    zeile.style.opacity = weg.has(k) ? '0.45' : '';
    zeile.querySelectorAll('input').forEach((x) => (x.disabled = weg.has(k)));
    b.textContent = weg.has(k) ? 'Wieder aufnehmen' : 'Entfernen';
  }));
  el.querySelector('[data-korrektur]').onsubmit = (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const lines = r.lines.map((_, k) => k).filter((k) => !weg.has(k)).map((k) => {
      const zeile = el.querySelector(`[data-zeile="${k}"]`);
      return { index: k, description: zeile.querySelector('[data-text]').value, amount: zeile.querySelector('[data-betrag]').value };
    });
    safe(async () => {
      const neu = await api('/api/rechnung-korrigieren', { id, lines, grund: f.get('grund'), recipient: f.get('recipient'), address: f.get('address'),
        email: f.get('email'), due: f.get('due') });
      await refresh();
      const nummer = store.data.invoices.find((i) => i.id === neu.id)?.number || 'Die neue Rechnung';
      const ok = dialog('Rechnung korrigiert', html`<p>${r.number} ist storniert, <strong>${nummer}</strong> ersetzt sie.</p>
        <p class="small muted">PDF und E-Mail nennen die alte Nummer und was sich geändert hat.</p>
        <div class="form-actions"><a class="btn" href="/api/invoice.pdf?id=${neu.id}" target="_blank" rel="noopener">PDF</a>
          <button type="button" class="btn ghost" data-spaeter>Später senden</button>
          <button type="button" class="btn primary" data-jetzt>${icon('mail', 16)} Jetzt per E-Mail senden …</button></div>`);
      ok.querySelector('[data-spaeter]').onclick = () => ok.close();
      ok.querySelector('[data-jetzt]').onclick = () => safe(() => sendDialog([neu.id]));
      toast(`${r.number} storniert, ${nummer} erstellt.`);
    });
  };
}

export function invoices(main) {
  const nummer = new Map((store.data.members || []).map((m) => [m.id, m.number]));
  const teile = fold(suche).split(/\s+/).filter(Boolean);
  const all = store.data.invoices.filter((i) => !teile.length || teile.every((t) => suchtext(i, nummer).includes(t)));
  const test = FILTERS.find((f) => f[0] === filter)[2];
  const shown = all.filter(test);
  for (const id of [...selected]) if (!store.data.invoices.some((i) => i.id === id)) selected.delete(id);
  const picked = store.data.invoices.filter((i) => selected.has(i.id));
  const perPost = filter === 'unsent' ? shown.filter((i) => !i.mail_to && i.paid === 0).length : 0;
  mount(main, html`<div class="page">
    ${pageHead('Alle Jahre · offene Rechnungen bleiben sichtbar', 'Rechnungen', html`<button type="button" class="btn" data-dues>Beitragslauf</button>
      <button type="button" class="btn" data-send>${icon('mail', 16)} E-Mail-Versand</button>
      <button type="button" class="btn" data-sepa>Lastschriften${store.data.sepa_ready ? ` (${store.data.sepa_ready})` : ''}</button>
      <button type="button" class="btn primary" data-normal>${icon('plus', 16)} Rechnung erstellen</button>`)}
    <div class="tabs" role="tablist" aria-label="Rechnungen filtern">${FILTERS.map(([id, label, f]) => html`
      <button type="button" role="tab" data-filter="${id}" aria-selected="${filter === id}">${label}<span class="n">${all.filter(f).length}</span></button>`)}</div>
    <div class="toolbar"><label class="search grow">${icon('search', 16)}<span class="sr-only">Rechnungen durchsuchen</span><input id="rechnung-suche" type="search" autocomplete="off"
      placeholder="Nummer, Name, E-Mail, Mitgliedsnummer, Beitragsjahr oder Betrag" value="${suche}"></label>
      ${teile.length ? html`<span class="small muted">${all.length} von ${store.data.invoices.length} Rechnungen</span>` : ''}</div>
    ${picked.length ? html`<div class="bulkbar"><strong>${picked.length} ausgewählt</strong>
      <button type="button" class="link" data-clear>Auswahl aufheben</button>${printLink(picked.map((i) => i.id), 'Drucken')}
      <button type="button" class="btn primary" data-send-picked>${icon('mail', 16)} Per E-Mail senden …</button></div>` : ''}
    ${perPost ? html`<p class="notice" data-druck-hinweis>${perPost === 1 ? '1 Rechnung ohne E-Mail-Adresse wartet' : `${perPost} Rechnungen ohne E-Mail-Adresse warten`}
      unter ${can('druck') ? html`<button type="button" class="link" data-go-druck>„Druck & Post“</button>` : '„Druck & Post“'} auf den Postversand.</p>` : ''}
    <section class="panel" style="padding:6px 12px">${shown.length ? table([html`<input type="checkbox" data-all aria-label="Alle angezeigten auswählen" ${shown.every((i) => selected.has(i.id)) ? 'checked' : ''}>`, 'Nummer', 'Empfänger', 'Fällig', { label: 'Betrag', className: 'num' }, { label: 'Offen', className: 'num' }, 'Status', 'Versand', ''],
      shown.map((i) => html`<tr><td><input type="checkbox" data-pick="${i.id}" ${selected.has(i.id) ? 'checked' : ''} aria-label="${i.number} auswählen"></td>
        <td class="nowrap"><strong style="font-weight:600">${i.number}</strong><span class="sub">${i.kind === 'dues' ? 'Beitrag ' + (i.jahre || i.year) : 'Rechnung'}</span></td>
        <td>${i.recipient}<span class="sub">${i.mail_to || 'keine E-Mail'}</span></td><td>${date(i.due)}</td><td class="num">${eur(i.total)}</td>
        <td class="num">${i.status === 'cancelled' ? '—' : eur(i.total - i.paid)}</td><td>${invoiceBadge(i)}</td><td>${mailBadge(i)}</td>
        <td style="white-space:nowrap"><a class="btn small" href="/api/invoice.pdf?id=${i.id}" target="_blank" rel="noopener">PDF</a>
          <button type="button" class="btn small ghost" data-look="${i.id}" aria-label="E-Mail-Vorschau ${i.number}">${icon('eye', 14)}</button>
          ${i.status === 'issued' && i.paid === 0 && !i.pilot ? html` <button type="button" class="btn small ghost" data-korrigieren="${i.id}">Korrigieren</button>` : ''}
          ${i.status === 'issued' && i.paid === 0 ? html` <button type="button" class="btn small ghost danger" data-cancel="${i.id}">Stornieren</button>` : ''}</td></tr>`))
      : teile.length ? empty('Keine Treffer', 'Suchbegriff ändern oder Filter „Alle“ wählen.') : empty('Keine Rechnungen', 'Beitragslauf starten oder eine Rechnung erstellen.')}</section>
    <p class="small muted">Rechnungsnummern werden automatisch fortlaufend vergeben (B = Beitrag, R = Rechnung). Jede versendete E-Mail wird protokolliert; versendete Rechnungen werden nicht versehentlich doppelt verschickt.</p>
  </div>`);
  const again = () => invoices(main);
  main.querySelector('[data-dues]').onclick = () => safe(() => duesDialog());
  main.querySelector('[data-sepa]').onclick = () => safe(sepaDialog);
  main.querySelector('[data-normal]').onclick = createDialog;
  main.querySelector('[data-send]').onclick = () => safe(() => sendDialog());
  const sendPicked = main.querySelector('[data-send-picked]');
  if (sendPicked) sendPicked.onclick = () => safe(() => sendDialog([...selected]));
  const clear = main.querySelector('[data-clear]');
  if (clear) clear.onclick = () => { selected.clear(); again(); };
  main.querySelector('[data-go-druck]')?.addEventListener('click', () => go('druck'));
  main.querySelectorAll('[data-filter]').forEach((b) => (b.onclick = () => { filter = b.dataset.filter; again(); }));
  const feld = main.querySelector('#rechnung-suche');
  feld.oninput = () => {   // Liste neu aufbauen, Feld behält Fokus und Cursor
    suche = feld.value; const pos = feld.selectionStart; again();
    const neu = main.querySelector('#rechnung-suche'); neu.focus(); neu.setSelectionRange(pos, pos);
  };
  main.querySelectorAll('[data-pick]').forEach((c) => (c.onchange = () => { c.checked ? selected.add(Number(c.dataset.pick)) : selected.delete(Number(c.dataset.pick)); again(); }));
  const allBox = main.querySelector('[data-all]');
  if (allBox) allBox.onchange = () => { shown.forEach((i) => (allBox.checked ? selected.add(i.id) : selected.delete(i.id))); again(); };
  main.querySelectorAll('[data-look]').forEach((b) => (b.onclick = () => mailPreview('id=' + b.dataset.look, 'Vorschau ' + all.find((i) => i.id === Number(b.dataset.look)).number)));
  main.querySelectorAll('[data-korrigieren]').forEach((b) => (b.onclick = () => safe(() => korrekturDialog(Number(b.dataset.korrigieren)))));
  main.querySelectorAll('[data-cancel]').forEach((b) => (b.onclick = () => confirmAction('Rechnung stornieren',
    'Der Beleg bleibt erhalten, eine Gegenbuchung hebt die Forderung auf. Eine stornierte Beitragsrechnung lässt sich im Beitragslauf neu abrechnen (neue Nummer).',
    () => api('/api/cancel-invoice', { id: Number(b.dataset.cancel) }), { label: 'Stornieren', done: 'Rechnung storniert.' })));
}
