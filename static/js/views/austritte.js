// Austritte aus einer Datei abgleichen (0.61, Wunsch Lennert Gust 02.12.2026): der Server (austritte.py) sucht je Zeile das Mitglied
// (Mitgliedsnummer, dann Name) und zeigt eine Vorschau. Vorausgewählt ist nur, was sicher ist (Nummer und Name stimmen, noch kein
// Austritt im Programm); abweichende Daten und unsichere Treffer wählt man selbst an. Eingetragen werden Austrittsdatum, Kontostand der
// Mitgliederverwaltung (falls die Datei die Spalte hat) und auf Wunsch ein Austrittsgrund, wo noch keiner steht. Eine Zeile ohne
// Austrittsdatum ist kein Austritt (Entscheidungen Lennert Gust 02.12.2026).
import { api } from '../api.js';
import { html, mount } from '../html.js';
import { date, todayIso } from '../format.js';
import { kvName, refresh } from '../store.js';
import { dialog, badge, safe, toast, table, uploadProtected } from '../ui.js';

const STATE = { pruefen: ['bitte prüfen', 'warn'], aendern: ['Datum ändern', 'navy'], eintragen: ['Austritt eintragen', 'ok'], fehler: ['Fehler', 'danger'] };
const ORDER = ['pruefen', 'aendern', 'eintragen', 'fehler'];
const zeilen = (n) => `${n} ${n === 1 ? 'Zeile' : 'Zeilen'}`;

export function austritteDialog() {
  const el = dialog('Austritte abgleichen', html`
    <div class="filebox"><label class="field">Excel (.xlsx, .xls) oder CSV
      <input id="austritte-file" type="file" accept=".xlsx,.xls,.csv,.txt"></label>
      <p class="small muted">Liste mit Mitgliedsnummer, Vorname, Nachname und Austrittsdatum – auch kennwortgeschützt. Das Programm sucht jedes
        Mitglied und zeigt die Treffer; eingetragen wird erst nach „Auswahl übernehmen“: das Austrittsdatum, der Kontostand (falls die
        Datei die Spalte hat) und auf Wunsch ein Austrittsgrund. Eine Zeile ohne Austrittsdatum ist kein Austritt. Alle anderen Spalten
        bleiben unbeachtet. Vorher wird automatisch gesichert, die Datei selbst wird nicht gespeichert.</p></div>
    <div id="austritte-preview"></div>`, { wide: true });
  el.querySelector('#austritte-file').onchange = (e) => safe(async () => {
    const file = e.target.files[0];
    if (!file) return;
    const box = el.querySelector('#austritte-preview');
    mount(box, '');
    const p = await uploadProtected('/api/austritte-vorschau', file, box);
    if (!p) return;   // inzwischen andere Datei gewählt
    const rows = p.rows.filter((r) => ORDER.includes(r.state)).sort((a, b) => ORDER.indexOf(a.state) - ORDER.indexOf(b.state) || a.row_no - b.row_no);
    const rest = (state) => p.rows.filter((r) => r.state === state);
    const waehlbar = rows.filter((r) => r.state !== 'fehler').length;
    const c = p.counts;
    mount(box, html`<h3>Vorschau „${p.filename}“ · ${zeilen(p.rows.length)}</h3>
      <p class="muted" data-austritte-zahlen>${c.eintragen} sicher gefunden · ${c.pruefen + c.aendern} zu prüfen · ${c.gleich} schon eingetragen ·
        ${c.fehlt} nicht im Programm · ${c.ohne} ohne Austrittsdatum · ${c.fehler} mit Fehler. Vorausgewählt ist nur, was sicher ist.
        ${p.kontostand ? 'Der Kontostand aus der Datei wird mit übernommen.' : ''}</p>
      ${rows.length ? table([{ label: html`<input type="checkbox" data-austritte-alle aria-label="Alle sicheren Treffer an- oder abwählen" ${c.eintragen ? 'checked' : 'disabled'}>` },
        'Zeile', 'Laut Datei', 'Im Programm', 'Austritt', 'Prüfung'], rows.map((r) => html`<tr data-state="${r.state}">
        <td><input class="austritte-check" type="checkbox" value="${r.row_no}" ${r.state === 'eintragen' ? 'checked' : r.state === 'fehler' ? 'disabled' : ''}
          aria-label="Zeile ${r.row_no} übernehmen"></td>
        <td>${r.row_no}</td><td><strong style="font-weight:500">${r.name || '—'}</strong><span class="sub">${r.number || 'ohne Nummer'}</span></td>
        <td>${r.member ? html`${r.member.name}<span class="sub">${r.member.number} · ${kvName(r.member.kv)}</span>` : '—'}</td>
        <td>${r.left ? date(r.left) : '—'}</td>
        <td>${badge(...STATE[r.state])}${r.hinweis ? html`<span class="sub over">${r.hinweis}</span>` : ''}</td></tr>`)) : ''}
      ${c.fehlt ? html`<details class="notice warn" data-austritte-fehlt><summary>${zeilen(c.fehlt)} ohne Treffer im Programm – daran ändert der Abgleich nichts.</summary>
        <p class="small">${rest('fehlt').map((r, i) => html`${i ? ' · ' : ''}${r.name || '—'} (${r.number || 'ohne Nummer'}${r.hinweis ? `, ${r.hinweis}` : ''})`)}</p></details>` : ''}
      ${c.gleich ? html`<details class="notice" data-austritte-gleich><summary>${zeilen(c.gleich)}: Austritt steht schon mit diesem Datum im Programm.</summary>
        <p class="small">${rest('gleich').map((r, i) => html`${i ? ' · ' : ''}${r.member.name} (${r.member.number})`)}</p></details>` : ''}
      ${c.ohne ? html`<details class="notice" data-austritte-ohne><summary>${zeilen(c.ohne)} ohne Austrittsdatum – kein Austritt, daran ändert der Abgleich nichts.</summary>
        <p class="small">${rest('ohne').map((r, i) => html`${i ? ' · ' : ''}${r.name || '—'} (${r.number || 'ohne Nummer'})`)}</p></details>` : ''}
      ${waehlbar ? html`<label class="field">Austrittsgrund für alle gewählten Mitglieder (freiwillig)
        <input id="austritte-grund" maxlength="200" autocomplete="off" value="laut Austrittsliste vom ${date(todayIso())}">
        <span class="small muted">Gilt nur, wo noch kein Austrittsgrund steht. Feld leeren, wenn keiner eingetragen werden soll.</span></label>` : ''}
      <div class="form-actions"><button type="button" class="btn primary" id="austritte-confirm" ${waehlbar ? '' : 'disabled'}>Auswahl übernehmen</button></div>`);
    const confirm = el.querySelector('#austritte-confirm');
    const checks = () => [...el.querySelectorAll('.austritte-check:checked')];
    const zaehlen = () => {
      const n = checks().length;
      confirm.textContent = n ? `${n} ${n === 1 ? 'Austritt' : 'Austritte'} eintragen` : 'Auswahl übernehmen';
      confirm.disabled = !n;
    };
    el.querySelectorAll('.austritte-check').forEach((b) => (b.onchange = zaehlen));
    const alle = el.querySelector('[data-austritte-alle]');
    if (alle) alle.onchange = () => {   // nur die sicheren Treffer: Unsicheres wählt man einzeln an
      el.querySelectorAll('tr[data-state="eintragen"] .austritte-check').forEach((b) => (b.checked = alle.checked));
      zaehlen();
    };
    zaehlen();
    confirm.onclick = () => safe(async () => {
      if (confirm.disabled) return;
      confirm.disabled = true;
      try {
        const result = await api('/api/austritte-uebernehmen', { token: p.token, selected: checks().map((b) => Number(b.value)),
          grund: el.querySelector('#austritte-grund')?.value || '' });
        el.close();
        await refresh();
        toast(`${result.eingetragen} ${result.eingetragen === 1 ? 'Austritt' : 'Austritte'} eingetragen${result.geaendert ? `, ${result.geaendert} geändert` : ''}. Sicherung: ${result.backup}`);
      } finally { zaehlen(); }
    });
  });
}
