// Vorschaufenster für Belege (0.81, REGELN Nr. 56, Wunsch Lennert Gust 22.12.2026): PDF im Rahmen, PNG/JPG als Bild, E-Rechnung
// als Sichtfassung (PDF). Jeder Link mit data-vorschau öffnet hier statt in einem neuen Tab; Links mit gleichem Wert bilden eine Reihe
// (vor/zurück, Pfeiltasten). Das Fenster ist die obere Ebene (#preview, ui.overlay): Esc und Klick daneben schließen es.
import { html, mount } from './html.js';
import { overlay, icon } from './ui.js';

const fenster = () => document.getElementById('preview');
let blaettern = null;   // vor/zurück im zuletzt geöffneten Vorschaufenster

/** belege [{url, name, art: 'pdf'|'bild'|'xml', haupt?, hinweis?}] ab Nummer i zeigen (Kopf: zusatz unter dem Dateinamen).
 *  Mit anheften(dateien) gibt es „Beleg hinzufügen“, mit entfernen(beleg) je Beleg außer dem Hauptbeleg „Entfernen“ mit Rückfrage. */
export function vorschau(belege, i = 0, { zusatz = '', anheften = null, entfernen = null } = {}) {
  let frage = null;   // Beleg, dessen Entfernen gerade bestätigt werden soll

  const zeichne = (ziel = null) => {
    const vorher = fenster().contains(document.activeElement) ? document.activeElement.dataset : {};
    ziel ??= vorher.vs ? `[data-vs="${vorher.vs}"]` : vorher.vsZu ? `[data-vs-zu="${i}"]` : '[data-close]';   // Tastaturfokus bleibt am selben Knopf
    i = Math.max(0, Math.min(i, belege.length - 1));
    const x = belege[i];
    const laden = x?.art === 'xml' ? 'E-Rechnung (XML) herunterladen' : 'Herunterladen';   // E-Rechnung: gezeigt wird die Sichtfassung, geladen die XML
    const knopf = (wohin, symbol, label) => html`<button type="button" class="btn ghost icon-btn" data-vs="${wohin}" aria-label="${label}">${icon(symbol)}</button>`;
    const kopf = x ? html`<div class="vs-aktionen">
        ${belege.length > 1 ? html`<span class="vs-reihe">${knopf('zurueck', 'left', 'Voriger Beleg')}<span class="vs-zaehler">${i + 1} von ${belege.length}</span>${knopf('weiter', 'right', 'Nächster Beleg')}</span>` : ''}
        <a class="btn small" href="${x.url}" target="_blank" rel="noopener">In neuem Tab</a>
        <a class="btn ghost icon-btn" href="${x.art === 'xml' ? x.url.replace('&view=1', '') : x.url}" download="${x.name}" aria-label="${laden}" title="${laden}">${icon('download')}</a></div>` : '';
    const buehne = !x ? html`<p class="vs-hinweis">Noch kein Beleg angeheftet.</p>`
      : html`<p class="vs-hinweis">Beleg wird geladen …</p>${x.art === 'bild' ? html`<img class="vs-bild" src="${x.url}" alt="${x.name}">` : html`<iframe src="${x.url}#navpanes=0" title="${x.name}"></iframe>`}`;
    const leiste = frage ? html`<div class="vs-leiste vs-frage"><p>„${frage.name}“ wird entfernt und die Datei endgültig gelöscht.</p>
        <span class="vs-knoepfe"><button type="button" class="btn small ghost" data-vs="behalten">Abbrechen</button>
          <button type="button" class="btn small danger" data-vs="loeschen">Beleg entfernen</button></span></div>`
      : belege.length > 1 || anheften ? html`<div class="vs-leiste"><div class="vs-blaetter">${belege.map((y, n) => html`<span class="vs-blatt">
          <button type="button" data-vs-zu="${n}" aria-current="${n === i}"><span class="vs-blatt-name">${y.name}</span>${y.hinweis ? html`<span class="vs-blatt-hinweis">${y.hinweis}</span>` : ''}</button>
          ${entfernen && !y.haupt ? html`<button type="button" class="ua-weg" data-vs-weg="${n}" aria-label="${y.name} entfernen" title="Entfernen">${icon('trash', 16)}</button>` : ''}</span>`)}</div>
        ${anheften ? html`<span class="vs-knoepfe"><button type="button" class="btn small ghost" data-vs="anheften">${icon('plus', 16)} Beleg hinzufügen</button>
          <input type="file" data-vs-datei accept=".pdf,.png,.jpg,.jpeg" multiple hidden></span>` : ''}</div>` : '';

    const el = overlay(html`<span class="vs-name">${x ? x.name : 'Belege'}</span>${zusatz ? html`<span class="vs-zusatz">${zusatz}</span>` : ''}`,
      html`<div class="vs-buehne">${buehne}</div>${leiste}`, { kopf });
    el.classList.add('vs');
    const an = (wohin, fn) => { const b = el.querySelector(`[data-vs="${wohin}"]`); if (b) b.onclick = fn; };
    an('zurueck', () => blaettern(-1));
    an('weiter', () => blaettern(1));
    an('behalten', () => { frage = null; zeichne(`[data-vs-zu="${i}"]`); });
    an('loeschen', () => entfernen(frage));
    el.querySelectorAll('[data-vs-zu]').forEach((b) => (b.onclick = () => { i = Number(b.dataset.vsZu); zeichne(); }));
    el.querySelectorAll('[data-vs-weg]').forEach((b) => (b.onclick = () => { frage = belege[Number(b.dataset.vsWeg)]; zeichne('[data-vs="behalten"]'); }));
    el.querySelector('.vs-bild')?.addEventListener('error', () => mount(el.querySelector('.vs-buehne'),
      html`<p class="vs-hinweis">Das Bild lässt sich hier nicht anzeigen. Über „In neuem Tab“ oder „Herunterladen“ öffnen.</p>`));
    const datei = el.querySelector('[data-vs-datei]');
    if (datei) {
      an('anheften', () => datei.click());
      datei.onchange = () => {
        const k = el.querySelector('[data-vs="anheften"]');
        k.disabled = true;
        mount(k, 'Wird angeheftet …');
        anheften([...datei.files]).finally(() => { if (k.isConnected) zeichne(); });
      };
    }
    el.querySelector('[aria-current="true"]')?.parentElement.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    (el.querySelector(ziel) || el.querySelector('[data-close]')).focus();
  };

  blaettern = (d) => {
    if (belege.length < 2 || frage) return;
    i = (i + d + belege.length) % belege.length;
    zeichne();
  };
  zeichne();
}

/** Ein Link mit data-vorschau als Eintrag: Name aus data-name (Dateiname, sonst Linktext); Bilder an der Endung erkannt. */
function ausLink(a) {
  const name = a.dataset.name || a.textContent.trim();
  return { url: a.getAttribute('href'), name, art: a.dataset.art || (/\.(png|jpe?g)$/i.test(name) ? 'bild' : 'pdf') };
}

// Erfassen vor allen anderen Klicks: der Link öffnet nur die Vorschau, nicht zusätzlich die Zeile darunter (Kassenbuch).
// Strg/Cmd/Umschalt/Alt und Mittelklick bleiben ein normaler Link (neuer Tab bzw. Fenster).
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-vorschau]');
  if (!a || e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  e.stopPropagation();
  const ort = a.closest('dialog') || document.getElementById('main');
  const reihe = [...ort.querySelectorAll(`a[data-vorschau="${CSS.escape(a.dataset.vorschau)}"]`)];
  vorschau(reihe.map(ausLink), reihe.indexOf(a));
}, true);

document.addEventListener('keydown', (e) => {
  const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (!d || !fenster().open || !fenster().classList.contains('vs') || e.altKey || e.ctrlKey || e.metaKey || e.target.closest('input, textarea, select')) return;
  e.preventDefault();
  blaettern(d);
});

fenster().addEventListener('click', (e) => { if (e.target === fenster() && fenster().classList.contains('vs')) fenster().close(); });   // Klick daneben
