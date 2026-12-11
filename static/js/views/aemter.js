// Ämter der Mitglieder (0.71, aemter.py): Stammdaten (Einstellungen → Ämter), Amtszeiten in der Mitgliederakte und der Hinweis
// „Amtszeit abgelaufen“ auf Start und Cockpit – „Wiedergewählt“ legt die nächste Amtszeit an, „Amt beendet“ trägt bei 35 oder älter
// auf Wunsch den Austritt zum Amtsende ein (Satzung § 2 Abs. 2). Ein mit dem Mitglied verknüpfter Zugang endet mit dem letzten Amt.
import { api } from '../api.js';
import { html } from '../html.js';
import { date, todayIso } from '../format.js';
import { store, refresh, can } from '../store.js';
import { overlay, safe, toast, badge, confirmAction, empty, table } from '../ui.js';

const plusJahre = (iso, jahre) => {   // wie aemter.plus_jahre: 29. Februar → 28. Februar
  const [y, m, d] = iso.split('-').map(Number);
  const tag = m === 2 && d === 29 ? 28 : d;
  return `${y + jahre}-${String(m).padStart(2, '0')}-${String(tag).padStart(2, '0')}`;
};

export function amtStand(z, heute = todayIso()) {
  if (z.abschluss === 'beendet') return badge('beendet');
  if (z.abschluss === 'wiedergewaehlt') return badge('wiedergewählt');
  if (z.bis < heute) return badge('abgelaufen – bestätigen', 'warn');
  if (z.von > heute) return badge('ab ' + date(z.von));
  return badge('läuft', 'ok');
}

// ---------------------------------------------------------------- Mitgliederakte

export function aemterKarte(a, write) {
  const zeiten = a.aemter || [];
  return html`<section class="akte-card akte-wide" data-aemter><h4>Ämter</h4>
    ${zeiten.length ? html`<ul class="akte-years">${zeiten.map((z) => html`<li><span>${z.amt}<span class="sub">${date(z.von)} – ${date(z.bis)}</span></span>
      ${amtStand(z)}${write ? html` <button type="button" class="link small" data-amt-aendern="${z.id}">Ändern</button>` : ''}</li>`)}</ul>`
      : html`<p class="small muted">Kein Amt eingetragen.</p>`}
    ${write ? html`<button type="button" class="btn small" data-amt-neu>Amt eintragen</button>` : ''}</section>`;
}

export function aemterBinden(box, m, a, reopen) {
  box.querySelector('[data-amt-neu]')?.addEventListener('click', () => amtszeitForm(m, null, reopen));
  box.querySelectorAll('[data-amt-aendern]').forEach((b) => b.addEventListener('click', () =>
    amtszeitForm(m, a.aemter.find((z) => z.id === Number(b.dataset.amtAendern)), reopen)));
}

function amtszeitForm(m, z, done) {
  const waehlbar = store.data.aemter.filter((x) => x.aktiv || (z && x.id === z.amt_id));
  if (!waehlbar.length) { toast('Unter Einstellungen → Ämter zuerst ein Amt anlegen.', true); return; }
  const o = overlay(z ? `Amt ändern · ${m.name}` : `Amt eintragen · ${m.name}`, html`<form id="amt-form" style="display:flex;flex-direction:column;gap:12px">
    <label class="field">Amt<select name="amt_id">${waehlbar.map((x) => html`<option value="${x.id}" ${z && z.amt_id === x.id ? 'selected' : ''}>${x.name}</option>`)}</select></label>
    <div class="formgrid"><label class="field">Gewählt am<input type="date" name="von" required value="${z ? z.von : todayIso()}"></label>
      <label class="field">Amtsende<input type="date" name="bis" value="${z ? z.bis : ''}"><span class="small muted" data-ende></span></label></div>
    <div class="form-actions">${z ? html`<button type="button" class="btn ghost danger" data-loeschen>Löschen</button>` : ''}
      <button type="submit" class="btn primary">${z ? 'Speichern' : 'Eintragen'}</button></div></form>`, { wide: false });
  const form = o.querySelector('#amt-form');
  const hinweis = () => {   // leeres Amtsende: aus der üblichen Amtszeit des Amts (Stammdaten)
    const amt = store.data.aemter.find((x) => x.id === Number(form.amt_id.value));
    form.querySelector('[data-ende]').textContent = form.bis.value || !form.von.value || !amt ? ''
      : `leer = ${date(plusJahre(form.von.value, amt.jahre))} (übliche Amtszeit ${amt.jahre} ${amt.jahre === 1 ? 'Jahr' : 'Jahre'})`;
  };
  form.addEventListener('input', hinweis);
  hinweis();
  form.onsubmit = (e) => {
    e.preventDefault();
    safe(async () => {
      await api('/api/amtszeit', { ...(z ? { id: z.id } : {}), member_id: m.id, amt_id: Number(form.amt_id.value), von: form.von.value, bis: form.bis.value });
      o.close();
      await refresh();
      toast(z ? 'Amtszeit gespeichert.' : 'Amt eingetragen.');
      done();
    });
  };
  o.querySelector('[data-loeschen]')?.addEventListener('click', () => { o.close();
    confirmAction('Amtszeit löschen', `${z.amt} (${date(z.von)} – ${date(z.bis)}) bei ${m.name} löschen? Für ein beendetes Amt besser das Amtsende eintragen.`,
      () => api('/api/amtszeit-loeschen', { id: z.id }), { label: 'Löschen', done: 'Amtszeit gelöscht.' }); });
}

// ---------------------------------------------------------------- Hinweis „Amtszeit abgelaufen“ (Start, Cockpit)

export function amtsendeHinweis() {
  const offen = store.data.amtsende || [];
  if (!offen.length || !can('mitglieder', 'schreiben')) return '';
  return html`<section class="notice warn" data-amtsende><strong>${offen.length === 1 ? 'Eine Amtszeit ist abgelaufen' : `${offen.length} Amtszeiten sind abgelaufen`}</strong>
    – bitte festhalten, ob wiedergewählt wurde oder das Amt beendet ist.
    <ul style="margin:8px 0 0;padding-left:18px">${offen.map((z) => html`<li>${z.name} (${z.number}) · ${z.amt} · endete am ${date(z.bis)}${z.austritt_vorschlag
      ? html` <span class="small">· 35 oder älter</span>` : ''} <button type="button" class="link" data-amtsende-klaeren="${z.id}">Festhalten</button></li>`)}</ul></section>`;
}

export function amtsendeBinden(root, nachher = () => {}) {
  root.querySelectorAll('[data-amtsende-klaeren]').forEach((b) => b.addEventListener('click', () =>
    abschlussDialog(store.data.amtsende.find((z) => z.id === Number(b.dataset.amtsendeKlaeren)), nachher)));
}

function abschlussDialog(z, nachher) {
  const o = overlay(`Amtszeit abgelaufen · ${z.name}`, html`<form id="amtsende-form" style="display:flex;flex-direction:column;gap:12px">
    <p>${z.amt}, gewählt am ${date(z.von)}, Amtsende ${date(z.bis)}.</p>
    <label class="check"><input type="radio" name="ergebnis" value="wiedergewaehlt" checked> Wiedergewählt</label>
    <div class="formgrid" data-wieder><label class="field">Gewählt am<input type="date" name="von" value="${z.naechstes_von}"></label>
      <label class="field">Amtsende<input type="date" name="bis" value="${z.naechstes_bis}"></label></div>
    <label class="check"><input type="radio" name="ergebnis" value="beendet"> Amt beendet</label>
    ${z.austritt_vorschlag ? html`<label class="check" data-austritt-zeile hidden><input type="checkbox" name="austritt" checked>
      Austritt zum ${date(z.bis)} eintragen – ${z.name} war am Amtsende 35 oder älter und hat kein weiteres Amt (Satzung § 2 Abs. 2)</label>` : ''}
    <p class="small muted">Ein mit dem Mitglied verknüpfter Zugang zum Programm endet mit dem letzten Amt.</p>
    <div class="form-actions"><button type="submit" class="btn primary">Festhalten</button></div></form>`, { wide: false });
  const form = o.querySelector('#amtsende-form');
  const zeigen = () => {
    const wieder = form.ergebnis.value === 'wiedergewaehlt';
    form.querySelector('[data-wieder]').hidden = !wieder;
    const zeile = form.querySelector('[data-austritt-zeile]');
    if (zeile) zeile.hidden = wieder;
  };
  form.addEventListener('change', zeigen);
  zeigen();
  form.onsubmit = (e) => {
    e.preventDefault();
    safe(async () => {
      const wieder = form.ergebnis.value === 'wiedergewaehlt';
      const austritt = !wieder && Boolean(form.austritt?.checked);
      await api('/api/amtszeit-abschluss', { id: z.id, ergebnis: form.ergebnis.value, ...(wieder ? { von: form.von.value, bis: form.bis.value } : { austritt }) });
      o.close();
      await refresh();
      toast(wieder ? 'Wiederwahl eingetragen.' : austritt ? 'Amt beendet und Austritt eingetragen.' : 'Amt beendet.');
      nachher();
    });
  };
}

// ---------------------------------------------------------------- Einstellungen → Ämter

export function aemterStammdaten() {
  const liste = store.data.aemter;
  return html`<div class="panel" style="display:flex;flex-direction:column;gap:16px">
    <p class="small muted">Ämter, die Mitgliedern zugeordnet werden (Mitglied öffnen → Überblick → Ämter). Die übliche Amtszeit belegt das Amtsende vor,
      wenn beim Eintragen kein Ende angegeben ist. Wer am 35. Geburtstag ein Amt hat, bleibt bis zum Amtsende Mitglied (Satzung § 2 Abs. 2).</p>
    ${liste.length ? table(['Amt', { label: 'Übliche Amtszeit', className: 'num' }, 'Stand', ''], liste.map((x) => html`<tr>
      <td>${x.name}<span class="sub">${x.genutzt ? `${x.genutzt} Amtszeit${x.genutzt === 1 ? '' : 'en'}` : 'noch nicht zugeordnet'}</span></td>
      <td class="num">${x.jahre} ${x.jahre === 1 ? 'Jahr' : 'Jahre'}</td><td>${x.aktiv ? badge('wählbar', 'ok') : badge('inaktiv')}</td>
      <td class="nowrap"><button type="button" class="btn small" data-amt-edit="${x.id}">Bearbeiten</button></td></tr>`))
      : empty('Keine Ämter', 'Unten das erste Amt anlegen.')}
    <form data-amt-form class="formgrid">
      <label class="field">Neues Amt<input name="name" maxlength="80" autocomplete="off" required placeholder="z. B. Kreisschatzmeister"></label>
      <label class="field">Übliche Amtszeit (Jahre)<input name="jahre" inputmode="numeric" value="2" required></label>
      <div class="form-actions"><button type="submit" class="btn">Amt anlegen</button></div></form></div>`;
}

export function aemterStammdatenBinden(root, rerender) {
  const neu = root.querySelector('[data-amt-form]');
  if (!neu) return;
  neu.onsubmit = (e) => {
    e.preventDefault();
    safe(async () => {
      await api('/api/amt', { name: neu.name.value, jahre: Number(neu.jahre.value) });
      await refresh();
      toast('Amt angelegt.');
      rerender();
    });
  };
  root.querySelectorAll('[data-amt-edit]').forEach((b) => b.addEventListener('click', () => {
    const x = store.data.aemter.find((a) => a.id === Number(b.dataset.amtEdit));
    const o = overlay(`Amt bearbeiten · ${x.name}`, html`<form id="amt-stamm" style="display:flex;flex-direction:column;gap:12px">
      <label class="field">Name<input name="name" maxlength="80" required value="${x.name}"></label>
      <label class="field">Übliche Amtszeit (Jahre)<input name="jahre" inputmode="numeric" required value="${x.jahre}"></label>
      <label class="check"><input type="checkbox" name="aktiv" ${x.aktiv ? 'checked' : ''}> wählbar (inaktive Ämter bleiben bei bisherigen Amtszeiten stehen)</label>
      <div class="form-actions">${x.genutzt ? '' : html`<button type="button" class="btn ghost danger" data-amt-weg>Löschen</button>`}
        <button type="submit" class="btn primary">Speichern</button></div></form>`, { wide: false });
    const f = o.querySelector('#amt-stamm');
    f.onsubmit = (e) => {
      e.preventDefault();
      safe(async () => {
        await api('/api/amt', { id: x.id, name: f.name.value, jahre: Number(f.jahre.value), aktiv: f.aktiv.checked });
        o.close();
        await refresh();
        toast('Amt gespeichert.');
        rerender();
      });
    };
    o.querySelector('[data-amt-weg]')?.addEventListener('click', () => safe(async () => {
      await api('/api/amt-loeschen', { id: x.id });
      o.close();
      await refresh();
      toast('Amt gelöscht.');
      rerender();
    }));
  }));
}

