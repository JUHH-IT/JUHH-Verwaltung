// Browser-Durchlauf der Oberfläche mit erfundenen Daten (Playwright): die fachlichen Abläufe aller Seiten.
// Aufruf: node tests/ui_smoke.mjs [Ordner für Bildschirmfotos] – mit JU_DARSTELLUNG=glas:hell bzw. glas:dunkel im neuen Design (0.48)
// Startet einen eigenen Server mit leerem Datenordner; berührt keine echten Daten. Anmeldung, Sperre, Handy und
// Passwortbestätigung im Dialog prüft tests/ui_server.mjs.
import { createRequire } from 'node:module';
import { spawn, execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, writeFileSync, mkdirSync, readdirSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';

const { chromium } = createRequire(import.meta.url)('playwright'); // global installiert, NODE_PATH wird beachtet
const repo = join(dirname(fileURLToPath(import.meta.url)), '..');
const shots = process.argv[2] || join(tmpdir(), 'ju-ui-shots');
mkdirSync(shots, { recursive: true });
const base = mkdtempSync(join(tmpdir(), 'ju-ui-'));
const port = 8800 + Math.floor(Math.random() * 100);
const masterPath = join(base, 'master-test.xlsx');
execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); import test_uebernahme; open(${JSON.stringify(masterPath)}, 'wb').write(test_uebernahme.master_xlsx())`]);
// Gliederung (Format der Mitgliederverwaltung) und kennwortgeschützte Mitgliederliste – erfundene Daten aus test_gliederung.py
const structurePath = join(base, 'gliederung.xlsx'), lockedPath = join(base, 'geschuetzt.xlsx');
execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); import test_gliederung as t
open(${JSON.stringify(structurePath)}, 'wb').write(t.xlsx([[701, 'Hamburg-Altona', 16, 'Testmarsch', 'JU'], [707, 'Hamburg-Wandsbek', 71, 'Testtal', 'JU'], [701, 'Hamburg-Altona', 12, 'Testdorf', 'JU']], t.GliederungImportTests.HEAD2))
if t.OOXMLFile: open(${JSON.stringify(lockedPath)}, 'wb').write(t.encrypt(t.xlsx([t.person(707, 'Hamburg-Wandsbek', 71, 'Testtal', 'S-1', 'Sina', 'Schutz')])))`]);
const lockedPassword = execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); import test_gliederung as t; print(t.PASSWORD)`]).toString().trim();
const kvMasterPath = join(base, 'kv-master.xlsx');
execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); import test_kvabgleich; open(${JSON.stringify(kvMasterPath)}, 'wb').write(test_kvabgleich.workbook())`]);

const NAME = 'Test Schatzmeisterin', PASSWORT = 'Erfundenes-Passwort-2026';
// Passwort wie auf dem Server über verwaltung.py setzen (Passwort zweimal über stdin); die erste Person bekommt alle Rechte
execFileSync('python3', [join(repo, 'verwaltung.py'), '--data', join(base, 'Daten'), 'passwort', NAME], { input: `${PASSWORT}\n${PASSWORT}\n` });

const mailDir = join(base, 'Mails');
const smtp = spawn('python3', [join(repo, 'tests', 'fake_smtp.py'), mailDir], { stdio: 'ignore' });
// Start über tests/ui_start.py: erfundene Adressdaten statt des Abrufs bei der Stadt – der Durchlauf geht nie ins Netz
const server = spawn('python3', [join(repo, 'tests', 'ui_start.py'), '--port', String(port), '--data', join(base, 'Daten'), '--backups', join(base, 'Sicherungen')], { stdio: 'ignore' });
let smtpPort = 0;
const mails = () => readdirSync(mailDir).filter((f) => f.endsWith('.eml')).sort((a, b) => parseInt(a) - parseInt(b)).map((f) => readFileSync(join(mailDir, f), 'latin1'));
const failures = [];
const check = (ok, message) => { if (!ok) failures.push(message); console.log((ok ? 'ok   ' : 'FEHLER ') + message); };

async function waitForServer() {
  for (let i = 0; i < 50; i++) {
    try { const r = await fetch(`http://127.0.0.1:${port}/api/status`); if (r.ok) return; } catch { /* startet noch */ }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('Server startet nicht');
}

let browser, confirmTimer;
try {
  await waitForServer();
  for (let i = 0; i < 50 && !existsSync(join(mailDir, 'port')); i++) await new Promise((r) => setTimeout(r, 100));
  smtpPort = Number(readFileSync(join(mailDir, 'port'), 'utf8'));
  const origin = `http://127.0.0.1:${port}`;
  browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  // ganzer Durchlauf in einer anderen Darstellung (0.48), z. B. JU_DARSTELLUNG=glas:dunkel – sonst klassisch wie bisher
  const [design, farbe] = (process.env.JU_DARSTELLUNG || '').split(':');
  if (design) await context.addInitScript((wahl) => { try { localStorage.setItem('ju-finanzen-darstellung', JSON.stringify(wahl)); } catch { /* E-Mail-Vorschau: abgeschotteter Rahmen */ } }, { design, farbe: farbe || 'hell' });
  await context.grantPermissions(['clipboard-read', 'clipboard-write'], { origin: `http://127.0.0.1:${port}` });
  // Kartenkacheln (OpenStreetMap) nie wirklich laden: leeres Bild; jede andere Anfrage nach außen ist ein Fehler
  const outside = [], tiles = [];
  const blank = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGN49/ErAAWlAtW8cl6DAAAAAElFTkSuQmCC', 'base64');
  await context.route((url) => !['127.0.0.1', 'localhost'].includes(url.hostname) && !['data:', 'blob:', 'about:'].includes(url.protocol), (route) => {
    const url = new URL(route.request().url());
    if (url.hostname === 'tile.openstreetmap.org') { tiles.push(url.pathname); return route.fulfill({ status: 200, contentType: 'image/png', body: blank }); }
    outside.push(url.href);
    return route.abort();
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  let rejected = 0; // absichtlich provozierte Ablehnungen (400) werden gezählt statt als Fehler gewertet
  page.on('console', (m) => {
    if (m.type() !== 'error') return;
    if (m.text().includes('status of 400')) rejected++;
    else errors.push(m.text());
  });
  // Haushaltsposten: Knopf öffnet die Liste, Nummer eintippen, Enter übernimmt
  const pick = async (button, code) => {
    await (typeof button === 'string' ? page.locator(button).first() : button).click();
    await page.fill('#account-query', code);
    await page.keyboard.press('Enter');
    await page.waitForSelector('#account-query', { state: 'detached', timeout: 3000 }).catch(() => {});
  };
  // Meldung der nächsten Aktion: alte Meldung leeren, dann auf die neue warten.
  const clearToast = () => page.evaluate(() => { const t = document.getElementById('toast'); t.className = ''; t.textContent = ''; });
  const toast = async () => {
    await page.waitForFunction(() => document.getElementById('toast').classList.contains('show'), null, { timeout: 8000 });
    const text = await page.locator('#toast').textContent();
    await clearToast();
    return text || '';
  };
  // Arbeitsliste: in der Maske der Kontoumsätze (.vb-zeile) bzw. im Buchungsplatz der Kasse (.bank-item)
  const items = (n) => page.waitForFunction((count) => document.querySelectorAll('.vb-zeile, .bank-item').length === count, n, { timeout: 8000 }).then(() => true, () => false);
  // Kontoumsätze (0.58): Zeilen der Liste, Zahl hinter einem Stand, Menü „Mehr“, Weg in die Maske
  const zeilen = (n) => page.waitForFunction((count) => document.querySelectorAll('.ku-zeile').length === count, n, { timeout: 8000 }).then(() => true, () => false);
  const standZahl = (id) => page.locator(`[data-stand=${id}] .zahl`).textContent().then((t) => Number(t));
  const mehr = async (ziel) => { await page.click('.ku-mehr summary'); await page.click(ziel); };
  const zurMaske = async (name) => {
    await page.click('[data-page=bank]');
    await page.click('[data-verbuchen]');
    await page.waitForSelector('.vb-page #book-form');
    if (name) await page.locator(`.vb-zeile:has-text("${name}")`).first().click();
  };
  const shot = (name) => page.screenshot({ path: join(shots, name + '.png'), fullPage: false });
  const dialogClose = () => page.locator('#modal .dialog-head [data-close]').click();

  // Kritische Aktionen verlangen die Passwortbestätigung (app.CONFIRM, 5 Minuten): jede Minute im Hintergrund über die Cookies
  // des Browsers bestätigen – den Dialog dafür prüft tests/ui_server.mjs
  const confirm = async () => {
    const { csrf } = await (await context.request.get(`${origin}/api/status`)).json();
    if (csrf) await context.request.post(`${origin}/api/bestaetigen`, { headers: { 'X-CSRF-Token': csrf, Origin: origin }, data: { password: PASSWORT } });
  };
  confirmTimer = setInterval(() => confirm().catch(() => {}), 60_000);
  const login = async () => {
    await page.goto(origin);
    await page.waitForSelector('#login-form');
    await page.fill('input[name=name]', NAME);
    await page.fill('input[name=password]', PASSWORT);
    await page.click('#login-form button[type=submit]');
    await page.waitForSelector('.sidebar');
    await confirm();
  };
  await login();
  check(await page.locator('h1').textContent() === 'Start' && await page.locator('main h2#tasks-title').textContent() === 'Aufgaben', 'Einrichtung und Start (Aufgaben je Bereich)');
  check(await page.evaluate(() => { const k = document.querySelector('main .blatt .kz-band'), t = document.querySelector('main .blatt #tasks-title'); return k && t && k.getBoundingClientRect().bottom <= t.getBoundingClientRect().top; }),
    'Start: Kennzahlen stehen über den Aufgaben');
  check(await page.locator('main [data-bereich]').count() === 5 && (await page.locator('.nav-group').allTextContents()).join('|') === 'Mitgliederverwaltung|Buchhaltung|Verband|Verwaltung'
    && await page.evaluate(() => document.querySelector('.nav [data-page=overview]').nextElementSibling?.dataset.page === 'druck'), 'Navigation nach Bereichen, „Druck & Post“ direkt nach Start');
  const version = readFileSync(join(repo, 'app.py'), 'utf8').match(/^VERSION='([^']+)'/m)[1];
  check((await page.locator('.sidebar-foot').textContent()).includes(`Version ${version}`), 'Version in der Seitenleiste');

  // Stammdaten: Verein & Bank
  await page.click('[data-page=settings]');
  check((await page.locator('h1').textContent()) === 'Einstellungen', 'Einstellungen (Verwaltung)');
  check(await page.locator('.switch input[name=kv_share_auto]').count() === 1 && !(await page.locator('.switch input[name=kv_share_auto]').isChecked()), 'Schalter „Beitragsanteil automatisch“ ist zuerst aus');
  // 0.31: Schalter ein- und wieder ausschalten (gilt ab dem gewählten Haushaltsjahr); Stand steht auf der Startseite
  await page.check('.switch input[name=kv_share_auto]');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('gespeichert'), 'Schalter „Beitragsanteil automatisch“ eingeschaltet');
  await page.click('[data-page=overview]');
  const autoRow = page.locator('.task-row:has-text("Beitragsanteil der Kreisverbände automatisch")');
  check((await autoRow.textContent()).includes(`ab Haushaltsjahr ${new Date().getFullYear() + 1}`) && (await autoRow.locator('.task-count').textContent()) === 'an', 'Schalter-Stand auf der Startseite');
  await autoRow.click();
  check(await page.locator('.switch input[name=kv_share_auto]').isChecked(), 'Sprung vom Start zum Schalter');
  await shot('02b-schalter');
  await page.uncheck('.switch input[name=kv_share_auto]');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('gespeichert'), 'Schalter wieder ausgeschaltet');
  await page.click('[data-tab=verein]');
  await page.fill('input[name=issuer]', 'JU Test');
  await page.fill('textarea[name=issuer_address]', 'Teststraße 1\n20000 Hamburg');
  await page.fill('input[name=iban]', 'DE00 1234');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('IBAN'), 'Ungültige IBAN wird abgelehnt');
  await page.fill('input[name=iban]', 'de89370400440532013000');
  await page.fill('input[name=bic]', 'COBADEFFXXX');
  await page.fill('input[name=creditor_id]', 'DE98ZZZ09999999999');            // Beispiel-Gläubiger-ID der Bundesbank
  await page.fill('input[name=contact_email]', 'kasse@example.org');
  await page.fill('textarea[name=tax_note]', 'Fiktiver Steuerhinweis');
  await page.check('input[name=invoice_ready]');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('gespeichert'), 'Stammdaten speichern');
  // 0.59: Angaben für die E-Rechnung – die Steuernummer wird geprüft; die Umsatzsteuer normaler Rechnungen bleibt hier unentschieden
  await page.fill('input[name=tax_number]', '123');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('Steuernummer') && await page.locator('select[name=tax_category]').count() === 1, 'E-Rechnung: ungültige Steuernummer wird abgelehnt');
  await page.fill('input[name=tax_number]', '');
  await page.click('form[data-save] button[type=submit]');
  await toast();
  await page.click('[data-tab=schalter]');
  check(!(await page.locator('.switch input[name=erechnung]').isChecked()), 'E-Rechnung: Schalter ist in der Vorgabe aus');
  await page.check('.switch input[name=erechnung]');
  await page.click('form[data-save] button[type=submit]');
  await toast();
  check(await page.locator('.switch input[name=erechnung]').isChecked()
    && /^Neue Rechnungen bleiben dauerhaft normale PDF – es fehlt: Umsatzsteuer.*ab jetzt erstellt/s.test((await page.locator('[data-erechnung-stand]').textContent()).trim()),
    'E-Rechnung: Schalter ist an und nennt, was neuen normalen Rechnungen fehlt (Beiträge sind vollständig)');
  await shot('02c-erechnung-schalter');
  await page.click('[data-tab=verein]');
  check(await page.inputValue('input[name=liability_account]') === '1600', 'Verbindlichkeitenkonto vorbelegt (1600)');
  await page.fill('input[name=liability_name]', 'Probe');
  await page.fill('input[name=liability_account]', '1600');
  await page.dispatchEvent('input[name=liability_account]', 'change');
  check(await page.inputValue('input[name=liability_name]') === 'Verbindlichkeiten (Eingangsrechnungen)', 'vorhandenes Konto behält seine Bezeichnung');
  check(await page.inputValue('input[name=iban]') === 'DE89 3704 0044 0532 0130 00', 'IBAN wird formatiert');
  // Beiträge – ungespeicherte Eingaben (Bezeichnung oben): Rückfrage vor dem Reiterwechsel
  await page.click('[data-tab=beitraege]');
  await page.waitForSelector('#modal[open] [data-drop]');
  check((await page.locator('#modal').textContent()).includes('ungespeicherte'), 'Reiterwechsel: Rückfrage bei ungespeicherten Eingaben');
  await page.click('#modal [data-drop]');
  await page.selectOption('select[name=age_basis]', 'jan1');
  await page.click('form[data-save] button[type=submit]');
  await toast();
  check(await page.inputValue('input[name=dues_old]') === '30,00' && await page.inputValue('input[name=dues_young]') === '10,00', 'Beitragsstaffel bleibt beim Speichern erhalten');
  // E-Mail-Versand (lokaler Testserver statt Strato)
  await page.click('[data-tab=versand]');
  await page.fill('input[name=mail_from]', 'kasse@example.org');
  await page.fill('input[name=smtp_host]', '127.0.0.1');
  await page.fill('input[name=smtp_port]', String(smtpPort));
  await page.fill('input[name=smtp_user]', 'test@example.org');
  await page.fill('input[name=mail_pause]', '0');
  await page.click('form[data-save] button[type=submit]');
  await toast();
  await page.selectOption('select[name=smtp_security]', 'none');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('gespeichert'), 'E-Mail-Konto speichern');
  check(await page.locator('#pw-form input[name=remember]').isDisabled(), 'Ohne Ablage auf dem Server: Passwort nur für die Sitzung');
  await page.fill('#pw-form input[name=password]', 'falsch');
  await page.click('#pw-form button[type=submit]');
  await toast();
  await page.click('#mail-check');
  check((await toast()).includes('Anmeldung'), 'Falsches Passwort wird erkannt');
  await page.fill('#pw-form input[name=password]', 'geheim');
  await page.click('#pw-form button[type=submit]');
  check((await toast()).includes('Neustart'), 'Passwort gespeichert');
  await page.click('#mail-check');
  check((await toast()).includes('erfolgreich'), 'Verbindung prüfen');
  await page.click('#mail-test');
  check((await toast()).includes('Testmail an kasse@example.org'), 'Testmail an mich');
  check(mails().length === 1 && mails()[0].includes('[TEST]'), 'Testmail kommt an');
  await shot('12-stammdaten-versand');
  // Vorlagen mit Vorschau
  await page.click('[data-tab=vorlagen]');
  await page.fill('input[name=tpl_dues_subject]', 'Beitrag {jahr} – {nummer}');
  await page.click('[data-preview-mail=dues]');
  const frame = page.frameLocator('#preview iframe.mail-frame');
  check(await frame.locator('text=Beitrag').first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'E-Mail-Vorschau im Programm');
  check((await frame.locator('body').textContent()).includes(`Beitrag ${new Date().getFullYear() + 1} – B-0000-00000`), 'Vorschau nutzt geänderte Vorlage');
  await shot('14-vorlagen-vorschau');
  await page.locator('#preview [data-close]').first().click();
  await page.fill('textarea[name=tpl_dues_body]', 'Hallo {vornahme}');
  await page.click('form[data-save] button[type=submit]');
  check((await toast()).includes('Unbekannte Platzhalter'), 'Unbekannter Platzhalter wird abgelehnt');
  await page.click('[data-tab=verein]');
  await page.click('#modal [data-drop]');                                    // abgelehnte Eingabe verwerfen

  // Stammdaten → Gliederung: Nummer der Mitgliederverwaltung, Ortsverbände anlegen und importieren (erfundene Namen)
  await page.click('[data-tab=gliederung]');
  check(await page.inputValue('#kv-numbers input[name="5100"]') === '701', 'Gliederung: Nummer der Mitgliederverwaltung vorbelegt');
  for (const [kv, nr, name] of [['5100', '12', 'Testdorf'], ['5100', '0', 'Kreisverband'], ['5300', '31', 'Testviertel']]) {
    await page.click('#ov-new');
    await page.selectOption('#ov-form select[name=kv]', kv);
    await page.fill('#ov-form input[name=number]', nr);
    await page.fill('#ov-form input[name=name]', name);
    await page.click('#ov-form button[type=submit]');
    check((await toast()).includes('angelegt'), `Ortsverband ${name} anlegen`);
  }
  await page.click('#ov-new');
  await page.selectOption('#ov-form select[name=kv]', '5100');
  await page.fill('#ov-form input[name=number]', '12');
  await page.fill('#ov-form input[name=name]', 'Doppelt');
  await page.click('#ov-form button[type=submit]');
  check((await toast()).includes('schon den Ortsverband 12'), 'Doppelte OV-Nummer im Kreisverband abgelehnt');
  await page.keyboard.press('Escape');
  await page.click('#ov-import');
  await page.setInputFiles('#ov-file', structurePath);
  await page.waitForSelector('#ov-confirm');
  check((await page.locator('#ov-preview').textContent()).includes('2 Ortsverbände neu · 1 schon vorhanden'), 'Gliederung-Import: Vorschau neu/vorhanden');
  await page.click('#ov-confirm');
  check((await toast()).includes('2 Ortsverbände angelegt'), 'Gliederung importiert');
  check((await page.locator('main table').last().textContent()).includes('Testtal'), 'Ortsverband aus dem Import in der Liste');
  await page.selectOption('#ov-kv', '5300');   // ab 0.52 lädt der Reiter dazu die Gebiete – neu gezeichnet wird nach der Antwort
  check(await page.waitForFunction(() => [...document.querySelectorAll('main table')].pop()?.querySelectorAll('tbody tr').length === 1, null, { timeout: 5000 })
    .then(() => true, () => false), 'Ortsverbände nach Kreisverband filtern');
  await shot('12b-gliederung');

  // Mitglied anlegen und bearbeiten
  await page.click('[data-page=members]');
  await page.click('[data-new]');
  await page.keyboard.press('Escape');                                       // Esc schließt den Dialog
  check(!(await page.evaluate(() => document.getElementById('modal').open)), 'Esc schließt den Dialog');
  await page.click('[data-new]');
  await page.fill('input[name=number]', 'T-1');
  await page.fill('input[name=first_name]', 'Erika');
  await page.fill('input[name=last_name]', 'Musterfrau');
  await page.fill('input[name=birth]', '2000-02-01');
  await page.fill('input[name=joined]', '2024-01-01');
  await page.fill('input[name=street]', 'Musterweg 1');
  await page.fill('input[name=zip]', '20000');
  await page.fill('input[name=city]', 'Hamburg');
  // Beitrag automatisch nach Alter: Betrag laut Staffel erscheint, fester Betrag gesperrt (geboren 2000 → ab 22 Jahren 30 €)
  await page.waitForFunction(() => document.querySelector('#member-form [data-dues-auto]')?.textContent.includes('30,00'), null, { timeout: 8000 })
    .then(() => check(true, 'Beitrag automatisch nach Alter angezeigt'), () => check(false, 'Beitrag automatisch nach Alter angezeigt'));
  check((await page.getAttribute('#member-form input[name=dues]', 'class')).includes('is-off'), 'Fester Betrag ohne Auswahl ausgegraut');
  await page.locator('#member-form .member-dues').scrollIntoViewIfNeeded();
  await shot('10a-beitrag-nach-alter');
  const ovOptions = () => page.locator('#member-form select[name=ov_id] option').allTextContents();
  await page.selectOption('#member-form select[name=kv]', '5300');
  check((await ovOptions()).join('|') === '– kein Ortsverband –|31 Testviertel', 'Ortsverband: nur die des gewählten Kreisverbands');
  await page.selectOption('#member-form select[name=ov_id]', { label: '31 Testviertel' });
  await page.selectOption('#member-form select[name=kv]', '5100');
  const ov5100 = await ovOptions();
  check(ov5100.includes('12 Testdorf') && ov5100.includes('Kreisverband') && !ov5100.includes('31 Testviertel')
    && await page.inputValue('#member-form select[name=ov_id]') === '', 'Kreisverband gewechselt: Ortsverbände neu, alte Auswahl entfällt');
  await page.selectOption('#member-form select[name=ov_id]', { label: '12 Testdorf' });
  await page.fill('#member-form input[name=phone_work]', '040 000');
  await page.fill('#member-form input[name=payment_method]', 'R');   // 0.70: Beitragsrechnung nur für Rechnungszahler
  await page.check('#member-form input[name=no_mail]');
  await page.click('#member-form button[type=submit]');
  check((await toast()).includes('angelegt'), 'Mitglied anlegen');
  check((await page.locator('tbody tr').first().textContent()).includes('12 Testdorf'), 'Ortsverband in der Liste');
  check((await page.locator('tbody tr').first().textContent()).includes('Musterfrau, Erika'), 'Liste: Nachname, Vorname');
  await page.click('[data-member]');
  check((await page.locator('#modal h2').textContent()).includes('Erika'), 'Mitglied öffnen');
  await page.click('#modal [data-edit]');
  await page.fill('input[name=email]', 'erika@example.org');
  await page.click('#member-form input[name=dues]');                         // Klick ins Feld wählt „fester Betrag“
  check(await page.isChecked('#member-form input[name=dues_mode][value=fixed]'), 'Klick in den Betrag wählt „fester Betrag“');
  await page.fill('input[name=dues]', '30');
  await page.click('#member-form button[type=submit]');
  check((await toast()).includes('gespeichert'), 'Mitglied bearbeiten');
  check((await page.locator('tbody tr').first().textContent()).includes('erika@example.org'), 'E-Mail in der Liste');
  await shot('10-mitglieder');

  // Ämter (0.71): in der Akte eintragen, abgelaufene Amtszeit auf dem Start festhalten, Ämterliste in den Einstellungen
  const tagIso = (d) => new Date(Date.now() + d * 864e5).toISOString().slice(0, 10);
  await page.click('[data-member]');
  await page.click('#modal [data-tab=ueberblick]');                          // mit Buchhaltung öffnet die Akte im Beitragskonto
  await page.waitForSelector('#modal [data-amt-neu]');
  await page.click('#modal [data-amt-neu]');
  await page.selectOption('#amt-form select[name=amt_id]', { label: 'Kreisvorsitzender' });
  await page.fill('#amt-form input[name=von]', tagIso(-100));
  check((await page.locator('#amt-form [data-ende]').textContent()).includes('übliche Amtszeit 2 Jahre'), 'Amt: Ende aus der üblichen Amtszeit vorbelegt');
  await page.click('#amt-form button[type=submit]');
  check((await toast()).includes('Amt eingetragen'), 'Amt in der Akte eintragen');
  await page.waitForSelector('#modal [data-aemter] li');
  check((await page.locator('#modal [data-aemter]').textContent()).includes('läuft'), 'Akte zeigt das laufende Amt');
  await page.click('#modal [data-amt-neu]');
  await page.selectOption('#amt-form select[name=amt_id]', { label: 'Ortsvorsitzender' });
  await page.fill('#amt-form input[name=von]', tagIso(-800));
  await page.fill('#amt-form input[name=bis]', tagIso(-5));
  await page.click('#amt-form button[type=submit]');
  check((await toast()).includes('Amt eingetragen'), 'Abgelaufene Amtszeit eintragen');
  await page.waitForFunction(() => (document.querySelector('#modal [data-aemter]')?.textContent || '').includes('abgelaufen'), null, { timeout: 8000 });
  await dialogClose();
  await page.click('[data-page=overview]');
  await page.waitForSelector('[data-amtsende]');
  await shot('10b-amtszeit-abgelaufen');
  await page.click('[data-amtsende-klaeren]');
  await page.check('#amtsende-form input[name=ergebnis][value=beendet]');
  check(await page.locator('#amtsende-form [data-austritt-zeile]').count() === 0, 'Amt beendet: unter 35 kein Austritt angeboten');
  await page.click('#amtsende-form button[type=submit]');
  check((await toast()).includes('Amt beendet'), 'Abgelaufene Amtszeit als beendet festhalten');
  check(await page.locator('[data-amtsende]').count() === 0, 'Hinweis verschwindet nach dem Festhalten');
  await page.click('[data-page=settings]');
  await page.click('[data-tab=aemter]');
  await page.fill('[data-amt-form] input[name=name]', 'Kreisschatzmeister');
  await page.click('[data-amt-form] button[type=submit]');
  check((await toast()).includes('Amt angelegt'), 'Einstellungen: Amt anlegen');
  check((await page.locator('main table').textContent()).includes('Kreisschatzmeister'), 'Einstellungen: Ämterliste');
  await shot('10c-aemter');

  // ab 0.73: Beitragsjahre als Kästchen (mehrere Jahre auf einer Rechnung); jede Änderung lädt den Beitragslauf neu
  const beitragsjahre = async (jahre) => {
    await page.waitForSelector('#modal .dues-jahr');
    const alle = await page.locator('#modal .dues-jahr').evaluateAll((cs) => cs.map((c) => Number(c.value)));
    for (const y of [...jahre, ...alle.filter((v) => !jahre.includes(v))]) {
      const soll = jahre.includes(y), box = page.locator(`#modal .dues-jahr[value="${y}"]`);
      if ((await box.isChecked()) !== soll) {
        await (soll ? box.check() : box.uncheck());
        await page.waitForFunction(([v, on]) => document.querySelector(`#modal .dues-jahr[value="${v}"]`)?.checked === on && !!document.querySelector('#modal [data-dues-summe]'), [y, soll]);
      }
    }
  };
  // Beitragslauf mit Vorschau, Festschreiben und Versand
  await page.click('[data-page=invoices]');
  await page.click('[data-dues]');
  await beitragsjahre([2026]);
  await page.waitForSelector('#modal [data-mail]');
  check((await page.locator('#modal tbody').textContent()).includes('individueller Jahresbeitrag'), 'Beitragslauf zeigt Berechnungsgrundlage');
  check((await page.locator('#modal').textContent()).includes('Rechnungszahler (Zahlungsart R)'),
    'Beitragslauf nennt die Regel: Rechnungszahler und Lastschriftzahler mit Mandat unter 35');
  // 0.76: im Fenster Beitragslauf ein Mitglied mit Grund herausnehmen und wieder aufnehmen
  const erikaZeile = page.locator('#modal tr[data-dues-zeile]:has-text("erika@example.org")');
  await erikaZeile.locator('[data-ausnehmen]').click();
  await erikaZeile.locator('input[data-grund]').fill('Zahlungsart klären');
  await erikaZeile.locator('[data-ausnahme-ok]').click();
  await page.waitForSelector('#modal tr[data-dues-zeile]:has-text("erika@example.org") [data-aufnehmen]');
  check((await erikaZeile.textContent()).includes('Ausgenommen') && (await erikaZeile.textContent()).includes('Zahlungsart klären')
    && await erikaZeile.locator('.dues-check').isDisabled(), 'Beitragslauf: Mitglied mit Grund herausgenommen, nicht wählbar');
  await shot('14b-beitragslauf-ausnahme');
  await erikaZeile.locator('[data-aufnehmen]').click();
  await page.waitForSelector('#modal tr[data-dues-zeile]:has-text("erika@example.org") [data-ausnehmen]');
  check(await erikaZeile.locator('.dues-check').isChecked(), 'Beitragslauf: wieder aufgenommen und ausgewählt');
  await page.click('#modal [data-mail]');
  check(await page.frameLocator('#preview iframe.mail-frame').locator('text=erika@example.org').first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'E-Mail-Vorschau vor dem Festschreiben');
  await page.locator('#preview [data-close]').first().click();
  await page.click('#issue-dues');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('erstellt'), null, { timeout: 8000 });
  check((await page.locator('#modal h2').textContent()).includes('1 Beitragsrechnung erstellt'), 'Beitragslauf');
  const dueNumber = (await page.locator('main tbody tr strong').first().textContent()).trim();
  await page.click('#modal [data-send]');
  await page.waitForSelector('#modal [data-go]');
  await shot('15-versand-auswahl');
  await page.click('#modal [data-go]');
  await page.click('#modal [data-start]');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('abgeschlossen'), null, { timeout: 15000 });
  check((await page.locator('#modal').textContent()).includes('1 versendet'), 'Beitragsrechnung per E-Mail versendet');
  await shot('16-versand-fertig');
  await page.click('#modal [data-done]');
  check(mails().length === 2 && mails()[1].includes('erika@example.org') && mails()[1].includes(dueNumber + '.pdf'), 'E-Mail mit PDF beim Empfänger');
  // 0.59: Die Beitragsrechnung ist eine E-Rechnung (ZUGFeRD) – eine PDF, in der die Rechnungsdaten stecken
  const duePdf = await (await page.request.get(`http://127.0.0.1:${port}${await page.locator(`main tbody tr:has-text("${dueNumber}") a:has-text("PDF")`).getAttribute('href')}`)).body();
  check(duePdf.subarray(0, 8).toString() === '%PDF-1.7' && duePdf.includes('/AFRelationship /Alternative') && duePdf.includes('<ram:ID>' + dueNumber + '</ram:ID>') && duePdf.includes('/GTS_PDFA1'),
    'E-Rechnung: Beitragsrechnung als PDF/A-3 mit eingebetteter factur-x.xml');
  check((await page.locator(`main tbody tr:has-text("${dueNumber}") [data-versandart]`).textContent()) === 'als E-Rechnung', 'E-Rechnung: die Liste zeigt, dass die Rechnung als E-Rechnung versendet wurde');
  await page.click(`main tbody tr:has-text("${dueNumber}") [data-look]`);
  check(await page.frameLocator('#preview iframe.mail-frame').locator(`text=${dueNumber}.pdf – E-Rechnung (ZUGFeRD)`).first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'E-Rechnung: die E-Mail-Vorschau nennt die Art des Anhangs');
  await page.locator('#preview [data-close]').first().click();

  // Rechnung für mehrere Empfänger (Mitglied + Gast) mit Vorschau
  await page.click('[data-normal]');
  await page.fill('[data-line="0"][data-key=description]', 'Teilnahme 01.11.2026');
  await page.fill('[data-line="0"][data-key=amount]', '100');
  await page.fill('input[name=due]', new Date(Date.now() + 30 * 86400000).toISOString().slice(0, 10));   // nie in der Vergangenheit (bis 0.60 fest 01.12.2026)
  await page.check('#modal [data-member]');
  await page.click('[data-rtab=others]');
  await page.fill('[data-other="0"][data-key=name]', 'Test GmbH');
  await page.fill('[data-other="0"][data-key=address]', 'Adresse 1\n20000 Hamburg');
  check((await page.locator('#modal .bulkbar strong').textContent()).includes('2 Empfänger'), 'Empfänger werden gezählt');
  check((await page.locator('#series-form').textContent()).includes('Anschrift im Ausland: das Land in die letzte Zeile schreiben.'), 'Hinweis zur Auslandsanschrift bei weiteren Empfängern');
  await page.click('[data-rtab=members]');
  await shot('18-rechnung-formular');
  await page.click('#series-form button[type=submit]');
  await page.waitForSelector('#modal [data-issue]');
  check(await page.locator('#modal tbody tr').count() === 2, 'Vorschau zeigt beide Rechnungen');
  check((await page.locator('#modal [data-erechnung]').textContent()).includes('Neue Rechnungen bleiben dauerhaft normale PDF – es fehlt: Umsatzsteuer'), 'E-Rechnung: vor dem Festschreiben steht, was fehlt');
  await shot('17-rechnung-vorschau');
  await page.click('#modal [data-mail="1"]');
  check(await page.frameLocator('#preview iframe.mail-frame').locator('text=keine E-Mail-Adresse').first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'Vorschau zeigt fehlende E-Mail');
  await page.locator('#preview [data-close]').first().click();
  const [draftPdf] = await Promise.all([page.waitForEvent('popup'), page.locator('#modal a:has-text("PDF")').first().click()]);
  await draftPdf.close();
  await page.click('#modal [data-issue]');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('erstellt'), null, { timeout: 8000 });
  check((await page.locator('#modal h2').textContent()).includes('2 Rechnungen erstellt'), 'Rechnungen festgeschrieben');
  check(await page.locator('#modal [data-zu-druck]').count() === 1 && await page.locator('#modal a[href^="/api/invoices.pdf"]').count() === 0,
    'Nach dem Festschreiben: „Zu Druck & Post“ statt Sammel-PDF');
  await page.click('#modal [data-close-result]');
  check((await page.locator('main tbody').textContent()).includes('Nicht versendet'), 'Versandstatus in der Liste');
  const [pdf] = await Promise.all([page.waitForEvent('popup'), page.locator('main a:has-text("PDF")').first().click()]);
  await pdf.close();
  check(true, 'Rechnungs-PDF öffnet');
  // 0.78: Suche in der Rechnungsliste – Nummer findet genau diese Rechnung, Unsinn zeigt „Keine Treffer“, leeres Feld wieder alle
  const alleZeilen = await page.locator('main tbody tr').count();
  const ersteNummer = (await page.locator('main tbody tr td:nth-child(2) strong').first().textContent()).trim();
  await page.fill('#rechnung-suche', ersteNummer.toLowerCase());
  check(await page.locator('main tbody tr').count() === 1 && (await page.locator('main tbody').textContent()).includes(ersteNummer)
    && await page.evaluate(() => document.activeElement?.id === 'rechnung-suche'), 'Rechnungen: Suche nach Nummer findet genau diese, Feld behält den Fokus');
  await page.fill('#rechnung-suche', 'zzzz-nichts');
  check((await page.locator('main').textContent()).includes('Keine Treffer'), 'Rechnungen: Suche ohne Treffer');
  await page.fill('#rechnung-suche', '');
  check(await page.locator('main tbody tr').count() === alleZeilen, 'Rechnungen: leere Suche zeigt wieder alle');
  await page.click('[data-filter=unsent]');
  await page.check('main [data-all]');
  const printHref = await page.locator('main .bulkbar a:has-text("Drucken")').getAttribute('href');
  const printRes = await page.request.get(`http://127.0.0.1:${port}${printHref}`);
  const printBody = await printRes.body();
  check(printHref.startsWith('/api/invoices.pdf?ids=') && printRes.ok() && printBody.subarray(0, 4).toString() === '%PDF', 'Sammel-PDF zum Drucken');
  await page.click('main [data-send-picked]');
  await page.waitForSelector('#modal [data-go]');
  check((await page.locator('#modal .bulkbar strong').textContent()).includes('1 per E-Mail'), 'Ohne E-Mail nur Druck');
  await page.click('#modal [data-go]');
  await page.click('#modal [data-start]');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('abgeschlossen'), null, { timeout: 15000 });
  check(/Als normale PDF ohne E-Rechnung versendet: 1 × Bei der Ausstellung fehlte: Umsatzsteuer/.test(await page.locator('#modal [data-einfach]').textContent()), 'E-Rechnung: nach dem Versand stehen Anzahl und Grund der normalen PDF');
  await shot('18b-versand-ohne-erechnung');
  await page.click('#modal [data-done]');
  await page.click('[data-filter=all]');
  check((await page.locator('main tbody tr:has-text("ohne E-Rechnung")').first().textContent()).includes('ohne E-Rechnung: Bei der Ausstellung fehlte: Umsatzsteuer'), 'E-Rechnung: die Liste nennt, warum eine Rechnung als normale PDF versendet wurde');
  check(mails().length === 3, 'Zweite Rechnung versendet, keine Doppelversendung');
  // 0.79: Rechnung korrigieren – alte storniert, neue mit neuer Nummer und Hinweis; verschickt wird erst auf Wunsch
  const ohneMail = page.locator('main tbody tr:has-text("keine E-Mail")').first();
  const altNummer = (await ohneMail.locator('td:nth-child(2) strong').textContent()).trim();
  await ohneMail.locator('[data-korrigieren]').click();
  await page.waitForSelector('#modal [data-korrektur]');
  await page.fill('#modal [name=grund]', 'Anschrift korrigiert');
  await page.fill('#modal [name=address]', 'Neue Straße 2\n20000 Hamburg');
  await page.click('#modal [data-korrektur] button[type=submit]');
  await page.waitForSelector('#modal [data-jetzt]');
  check((await page.locator('#modal').textContent()).includes(`${altNummer} ist storniert`) && (await toast()).startsWith(`${altNummer} storniert`), 'Rechnung korrigiert: alte storniert, neue erstellt');
  await shot('18c-rechnung-korrigiert');
  await page.click('#modal [data-spaeter]');
  check((await page.locator(`main tbody tr:has-text("${altNummer}")`).textContent()).includes('Storniert') && mails().length === 3,
    'Korrigierte Rechnung steht als storniert in der Liste, nichts von selbst versendet');

  // Druck & Post (0.82): dazu ein gesperrter Posten (Anschrift ohne PLZ und Ort) – Zahl im Menü und Hinweis zählen ihn beide nicht
  execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); from core import Store
s = Store(${JSON.stringify(join(base, 'Daten', 'finanzen.sqlite3'))})
s.issue_series({'kv': 'LV', 'due': '', 'member_ids': [], 'recipients': [{'name': 'Gast Ohne Ort', 'address': 'Teichweg 3', 'email': ''}], 'lines': [{'description': 'Druckprobe', 'amount': '10', 'account': '8504'}]}, 'Test')
s.db.close()`]);
  await page.reload();
  await page.waitForSelector('[data-page=invoices]');
  await page.click('[data-page=invoices]');
  await page.click('[data-filter=unsent]');
  check((await page.locator('main [data-druck-hinweis]').textContent()).includes('1 Brief wartet')
    && (await page.locator('.nav [data-page=druck] .count').textContent()).trim() === '1', 'Druck & Post: Hinweis unter „Nicht versendet“ und Zahl im Menü gleich, ohne den gesperrten');
  await page.click('main [data-go-druck]');
  await page.waitForSelector('main [data-art=rechnung] [data-wahl]');
  const postNummer = (await page.locator('main [data-art=rechnung] tbody tr:has([data-wahl]:enabled) strong').textContent()).trim();
  check((await page.locator('#dr-rechnung').textContent()).trim() === '1 Rechnung zu drucken, 1 gesperrt' && await page.locator('main [data-wahl]:checked').count() === 1
    && (await page.locator('main [data-art=rechnung] tbody tr:has([data-wahl]:disabled)').textContent()).includes('Anschrift unvollständig'),
  'Druck & Post: Rechnung ohne E-Mail-Adresse ausgewählt, gesperrte mit Grund');
  await shot('18d-druck-post');
  await page.click('main [data-vermerken]');
  check((await page.locator('#modal [data-ungedruckt]').textContent()).includes('Nicht in diesem Fenster gedruckt: 1 Rechnung'), 'Druck & Post: Vermerken ohne Druck warnt');
  await page.click('#modal [data-vermerk] button[type=submit]');
  check(await page.locator('#modal [data-vermerk]').isVisible() && !(await page.locator('#modal [name=gegeben]').evaluate((c) => c.validity.valid)),
    'Druck & Post: ohne Häkchen „zur Post gegeben“ kein Vermerk');
  await shot('18e-druck-vermerken-ungedruckt');
  await page.click('#modal [data-abbrechen]');
  await page.click('main [data-drucken]');
  check(await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false)
    && /^\/api\/druck\.pdf\?art=rechnung&ids=\d+#/.test(await page.locator('#preview iframe').getAttribute('src')), 'Druck & Post: Drucken öffnet die Sammel-PDF im Vorschaufenster');
  const druckPdf = await page.request.get(origin + (await page.locator('#preview iframe').getAttribute('src')).split('#')[0]);
  check(druckPdf.ok() && (await druckPdf.body()).subarray(0, 4).toString() === '%PDF', 'Druck & Post: Sammel-PDF');
  await page.keyboard.press('Escape');
  await page.click('main [data-vermerken]');
  check(await page.locator('#modal [data-ungedruckt], #modal [name=gegeben]').count() === 0
    && await page.locator('#modal input[name=am]').getAttribute('max') === await page.locator('#modal input[name=am]').inputValue(), 'Druck & Post: gedruckt – ohne Warnung, Datum heute');
  await shot('18e-druck-vermerken');
  await page.click('#modal [data-vermerk] button[type=submit]');
  check((await toast()) === '1 Rechnung als per Post versendet vermerkt.' && await page.locator('.nav [data-page=druck] .count').count() === 0, 'Druck & Post: als per Post versendet vermerkt');
  await page.click('main [data-ansicht=versendet]');
  check((await page.locator(`main tr:has-text("${postNummer}")`).textContent()).includes(NAME), 'Druck & Post: unter „Versendet“ mit Person');
  await shot('18f-druck-versendet');
  await page.click('[data-page=invoices]');
  await page.click('[data-filter=all]');
  check((await page.locator(`main tbody tr:has-text("${postNummer}")`).textContent()).includes('Per Post versendet'), 'Rechnungen: per Post versendet');
  await page.click('[data-page=druck]');
  await page.click(`main tr:has-text("${postNummer}") [data-zurueck]`);
  await page.click('#modal [data-ok]');
  check((await toast()) === `${postNummer} steht wieder unter „Offen“.`, 'Druck & Post: Postversand zurückgenommen');
  await page.click('main [data-ansicht=offen]');
  check((await page.locator('main [data-art=rechnung] tbody').textContent()).includes(postNummer) && (await page.locator('.nav [data-page=druck] .count').textContent()).trim() === '1',
    'Druck & Post: wieder offen');
  await page.click('[data-page=invoices]');

  // Zahlungserinnerung für eine überfällige Rechnung (Fälligkeit und Rechnungsversand in der Testdatenbank zurückdatiert)
  execFileSync('python3', ['-c', `import sqlite3, datetime; c = sqlite3.connect(${JSON.stringify(join(base, 'Daten', 'finanzen.sqlite3'))}); c.execute('UPDATE invoices SET due=? WHERE number=?', ((datetime.date.today() - datetime.timedelta(days=30)).isoformat(), ${JSON.stringify(dueNumber)})); c.execute("UPDATE mailings SET time=? WHERE invoice_id=(SELECT id FROM invoices WHERE number=?)", ((datetime.date.today() - datetime.timedelta(days=45)).isoformat() + 'T10:00:00', ${JSON.stringify(dueNumber)})); c.commit()`]);
  await page.reload();
  await page.waitForSelector('[data-page=openitems]');
  await page.click('[data-page=openitems]');
  await page.click('[data-side=receivables]');   // erster Reiter sind die Mitgliedsbeiträge (OP-Listen)
  await page.click('[data-remind]');
  await page.waitForSelector('#modal [data-go]');
  check((await page.locator('#modal tbody').textContent()).includes('1. Erinnerung bereit'), 'Überfällige Rechnung zur Erinnerung bereit');
  await page.locator('#modal tr:has-text("Erinnerung bereit") [data-look]').click();
  check(await page.frameLocator('#preview iframe.mail-frame').locator('text=Bitte zahlen bis').first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'Vorschau der Zahlungserinnerung');
  await page.locator('#preview [data-close]').first().click();
  await shot('27-zahlungserinnerung');
  await page.click('#modal [data-go]');
  await page.click('#modal [data-start]');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('abgeschlossen'), null, { timeout: 15000 });
  await page.click('#modal [data-done]');
  const lastMail = readdirSync(mailDir).filter((f) => f.endsWith('.eml')).sort((a, b) => parseInt(a) - parseInt(b)).at(-1);
  const subject = execFileSync('python3', ['-c', 'import email, sys; from email import policy; print(email.message_from_bytes(open(sys.argv[1], "rb").read(), policy=policy.default)["Subject"])', join(mailDir, lastMail)]).toString();
  check(mails().length === 4 && subject.startsWith('Zahlungserinnerung zur Rechnung ' + dueNumber) && mails()[3].includes(dueNumber + '.pdf'), 'Zahlungserinnerung mit Rechnung beim Empfänger');
  // die Liste lädt nach dem Schließen des Dialogs neu – auf den erwarteten Stand warten statt sofort zu lesen
  check(await page.locator('main tbody', { hasText: '1× erinnert' }).first().waitFor({ timeout: 8000 }).then(() => true, () => false), 'Erinnerung in den offenen Posten');
  await page.click('[data-page=invoices]');

  // SEPA-Lastschrift: Mandat erfassen, Beitrag 2027 mit Vorabankündigung, Lastschriftdatei pain.008.001.08
  await page.click('[data-page=members]');
  await page.click('[data-new]');
  await page.fill('input[name=number]', 'T-2');
  await page.fill('input[name=first_name]', 'Lena');
  await page.fill('input[name=last_name]', 'Lastschrift');
  await page.fill('input[name=birth]', '2001-05-05');
  await page.fill('input[name=joined]', '2025-01-01');
  await page.fill('input[name=email]', 'lena@example.org');
  await page.fill('input[name=street]', 'Musterweg 2');
  await page.fill('input[name=zip]', '20000');
  await page.fill('input[name=city]', 'Hamburg');
  await page.selectOption('#member-form select[name=kv]', '5300');
  await page.fill('#member-form input[name=payment_method]', 'R');   // Rechnungszahler mit Mandat im Programm: Rechnung mit Einzug
  await page.click('#member-form button[type=submit]');
  check((await toast()).includes('angelegt'), 'Zweites Mitglied anlegen');
  await page.click('[data-member]:has-text("Lena")');
  await page.click('#modal [data-new-mandate]');
  await page.fill('#mandate-form input[name=iban]', 'DE02 1203 0000 0000 2020 51');
  await page.click('#mandate-form button[type=submit]');
  check((await toast()).includes('Mandat JUHH-T-2-1'), 'SEPA-Mandat erfassen');
  check(await page.waitForFunction(() => document.querySelector('#modal')?.textContent.includes('DE02 •••• 2051'), null, { timeout: 5000 }).then(() => true, () => false),
    'Mandat im Mitgliedskonto');
  await shot('28-mandat');
  await dialogClose();
  await page.click('[data-page=invoices]');
  await page.click('[data-dues]');
  await beitragsjahre([2027]);
  await page.waitForSelector('#modal tr:has-text("Lena")');
  // 0.70: alle abwählen, dann über die Suche genau eine Person anwählen
  await page.locator('#modal [data-dues-alle]').uncheck();
  const keiner = (await page.locator('#modal [data-dues-summe]').textContent()).trim();
  await page.fill('#dues-suche', 'lena');
  const sichtbar = await page.locator('#modal [data-dues-zeile]:visible').count();
  await page.locator('#modal [data-dues-alle]').check();
  await page.fill('#dues-suche', '');
  check(keiner.startsWith('0 ausgewählt') && sichtbar === 1 && (await page.locator('#modal [data-dues-summe]').textContent()).startsWith('1 ausgewählt')
    && await page.locator('#modal tr:has-text("Lena") .dues-check').isChecked() && !(await page.locator('#modal tr:has-text("Erika") .dues-check').isChecked())
    && await page.locator('#modal [data-dues-zeile]:visible').count() > 1, 'Beitragslauf: alle abwählen, eine Person über die Suche anwählen');
  check((await page.locator('#modal tr:has-text("Lena")').textContent()).includes('per Lastschrift'), 'Beitragslauf zeigt Lastschrift');
  await page.click('#issue-dues');
  await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('erstellt'), null, { timeout: 8000 });
  check(await page.locator('#toast.error').count() === 0, 'Beitragslauf: nach dem Festschreiben keine Fehlermeldung');
  await page.click('#modal [data-close-result]');
  await page.click('[data-sepa]');
  await page.waitForSelector('#modal [data-create]');
  check((await page.locator('#modal tbody').textContent()).includes('Vorabankündigung nicht versendet'), 'Lastschrift erst nach Versand der Vorabankündigung');
  await page.click('#modal [data-notice]');
  await page.click('#notice-form button[type=submit]');
  check((await toast()).includes('Postversand eingetragen'), 'Postversand der Vorabankündigung eintragen');
  await page.waitForSelector('#modal [data-pick]:not([disabled])');
  check((await page.locator('#modal tbody').textContent()).includes('JUHH-T-2-1'), 'Lastschrift mit Mandat bereit');
  await page.locator('#modal [data-pick]').first().check();
  await page.click('#modal [data-create]');
  check((await toast()).includes('Lastschriftdatei erstellt'), 'Lastschriftdatei erstellen');
  const [xmlDownload] = await Promise.all([page.waitForEvent('download'), page.click('#modal [data-download]')]);
  const xmlText = readFileSync(await xmlDownload.path(), 'utf8');
  check(xmlDownload.suggestedFilename().startsWith('Lastschrift-JUHH-') && xmlText.includes('pain.008.001.08') && xmlText.includes('JUHH-T-2-1')
    && xmlText.includes('DE98ZZZ09999999999'), 'Lastschriftdatei pain.008.001.08 herunterladen');
  check((await toast()).includes('Datei heruntergeladen'), 'Hinweis nach dem Herunterladen');
  await page.waitForSelector('#modal [data-submitted]');
  await shot('29-lastschriften');
  await page.click('#modal [data-submitted]');
  check((await toast()).includes('Als eingereicht markiert'), 'Als eingereicht markiert');
  await page.waitForSelector('#modal [data-submitted]', { state: 'detached' });
  check(await page.locator('#modal [data-download]').count() === 0, 'Eingereichte Datei nicht erneut herunterladbar');
  check(await page.locator('#modal [data-reject-debit]').count() === 1, 'Einzelne Lastschrift als nicht ausgeführt markierbar');
  // 0.77: Hinweis-E-Mail an Lastschriftzahler – Fenster aus „Lastschriften“ (hier ohne Versand)
  await page.click('#modal [data-hinweis]');
  await page.waitForSelector('#modal [data-test]');
  check((await page.locator('#modal h2').textContent()).includes('Hinweis an Lastschriftzahler')
    && /Keine Lastschriftzahler|SEPA-Lastschrift/.test(await page.locator('#modal').textContent()), 'Hinweis an Lastschriftzahler: Fenster mit Empfängern und Text');
  await dialogClose();
  await page.click('[data-filter=all]');
  await shot('09-rechnungen');

  // Kontoauszug importieren (Testdatei mit erfundenen Umsätzen) + Rechnungsnummer im Zweck
  const csv = `Datum;Betrag;Name;Verwendungszweck\n05.06.2026;30,00;Erika Musterfrau;Beitrag ${dueNumber}\n06.06.2026;-12,50;Büro Demo;Druckerpatronen\n07.06.2026;-40,00;Getränke Demo;Stammtisch KV Mitte\n08.06.2026;-9,90;Unklar GmbH;Ohne Beleg\n`;
  writeFileSync(join(base, 'auszug.csv'), csv);
  await page.click('[data-page=bank]');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'auszug.csv'));
  await page.click('#confirm-import');
  check((await toast()).includes('4 Umsätze importiert'), 'CSV-Import');
  await page.selectOption('#year', '2026');
  await page.waitForSelector('.ku-zeile');
  check(await page.locator('h1').textContent() === 'Kontoumsätze' && await zeilen(4) && (await page.locator('.ku-lage h2').textContent()) === '4 Umsätze sind noch nicht verbucht.'
    && (await page.locator('#ku-zeitraum option:checked').textContent()) === 'Ganzes Jahr 2026', 'Kontoumsätze: Liste zeigt die 4 importierten Umsätze, Vorgabe ganzes Jahr');
  // 0.64: Spalten wie in DATEV Unternehmen online, das Gegenkonto direkt hinter dem Betrag
  check((await page.locator('.ku-tab thead th').allTextContents()).map((t) => t.replace(/\u00ad/g, '').trim()).join('|')
      === 'Buchungsdatum|Valuta|Betrag (EUR)|Gegenkonto|Empfänger / Auftraggeber|Verwendungszweck|Bankverbindung|Notiz|Beleg|Geprüft'
    && (await page.locator('.ku-zeile td.datum').first().textContent()) === '8.6.2026' && (await page.locator('.ku-zeile .ku-betrag.ein').textContent()).includes('+30,00')
    && (await page.locator('.ku-tab tfoot').textContent()).includes('4 Umsätze') && (await page.locator('.ku-zeile .ku-geprueft').first().textContent()).includes('Offen'),
  'Kontoumsätze: Tabelle mit den Spalten wie DATEV, neueste zuerst, Summe im Fuß, Stand je Zeile');
  check((await page.locator('.kz .wert').allTextContents()).map((t) => t.trim()).join('|') === '30,00\u00a0€|62,40\u00a0€|4|0'
    && await standZahl('alle') === 4 && await standZahl('open') === 4 && await standZahl('booked') === 0, 'Kontoumsätze: Kennzahlen des Jahres und Zahlen je Stand');
  await shot('01-kontoumsaetze');
  // Suche (Name, Zweck, Betrag) und Zeitraum
  await page.fill('#ku-suche', 'stammtisch');
  check(await zeilen(1) && (await page.locator('.ku-zeile').textContent()).includes('Getränke Demo') && await page.locator('#ku-zeitraum').isDisabled(), 'Suche nach Zweck im ganzen Jahr');
  await page.fill('#ku-suche', '12,50');
  check(await zeilen(1) && (await page.locator('.ku-zeile').textContent()).includes('Büro Demo'), 'Suche nach Betrag');
  await page.fill('#ku-suche', 'gibt-es-nicht');
  check(await zeilen(0) && (await page.locator('.ku-leer').textContent()).includes('passt zur Suche'), 'Suche ohne Treffer sagt es');
  await page.fill('#ku-suche', '');
  await page.selectOption('#ku-zeitraum', '2026-05');
  check(await zeilen(0) && (await page.locator('.ku-leer').textContent()).includes('Mai 2026: keine Umsätze')
    && (await page.locator('.kz .wert').first().textContent()).trim() === '0,00\u00a0€', 'Zeitraum Mai: ohne Umsätze, Kennzahlen des Monats');
  await page.fill('#ku-suche', 'unklar');
  check(await zeilen(1), 'Suche findet auch aus einem anderen Monat');
  await page.fill('#ku-suche', '');
  await page.selectOption('#ku-zeitraum', '');
  check(await zeilen(4), 'Zeitraum wieder ganzes Jahr');

  // 0.55: dieselbe Zahlung aus einem zweiten Abruf (andere Schreibweise) – abgewählt und markiert; trotzdem importiert, lässt sie sich für ungültig erklären
  writeFileSync(join(base, 'auszug-zweiter-abruf.csv'), 'Datum;Betrag;Name;Verwendungszweck\n06.06.2026;-12,50;Bürobedarf Zweitabruf;Drucker-Patronen\n');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'auszug-zweiter-abruf.csv'));
  await page.waitForSelector('#import-preview [data-aehnlich]');
  check(await page.locator('#import-preview .import-check:checked').count() === 0 && await page.locator('#confirm-import').isDisabled()
    && (await page.locator('#import-preview .badge.warn').textContent()).includes('Sehr ähnlicher Umsatz'), 'Import: sehr ähnlicher Umsatz ist abgewählt und markiert');
  await page.check('#import-preview .import-check');
  await page.click('#confirm-import');
  check((await toast()).includes('1 Umsätze importiert') && await zeilen(5) && await standZahl('open') === 5, 'Import: ausdrücklich gewählt wird er übernommen');
  await page.click('.ku-zeile:has-text("Bürobedarf Zweitabruf")');
  await page.click('main .ku-detail [data-void]');
  await page.waitForSelector('#bank-void');
  await page.click('#bank-void button[type=submit]');
  check((await toast()).includes('ungültig') && await standZahl('open') === 4 && (await page.locator('.ku-lage h2').textContent()).startsWith('4 Umsätze'),
    'Doppelter Kontoumsatz für ungültig erklärt – nicht mehr offen');
  check(await zeilen(5) && await page.locator('.ku-zeile.ungueltig:has-text("Bürobedarf Zweitabruf")').count() === 1
    && (await page.locator('.ku-tab tfoot .ku-betrag').textContent()).includes('32,40'), 'Ungültiger Umsatz steht durchgestrichen unter „Alle“ und zählt nicht in der Summe');
  check((await page.locator('main .ku-detail .ku-abschnitt').textContent()).includes('doppelt importiert') && await page.locator('main [data-jetzt]').count() === 0
    && (await page.locator('.ku-zeile.ungueltig .ku-konto').textContent()).includes('doppelt importiert'), 'Ungültiger Umsatz bleibt unter „Alle“ mit Grund sichtbar, ohne Verbuchen');
  await page.click('[data-stand=open]');
  check(await zeilen(4) && await page.locator('.ku-zeile.ungueltig').count() === 0, 'Filter „Offen“ zeigt den ungültigen nicht');
  await page.click('[data-stand=alle]');
  await page.click('.ku-zeile:has-text("Bürobedarf Zweitabruf")');
  await page.click('main .ku-detail [data-unvoid]');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('wieder offen') && await standZahl('open') === 5, 'Ungültig zurückgenommen – wieder offen');
  await page.click('main .ku-detail [data-void]');
  await page.click('#bank-void button[type=submit]');
  check((await toast()).includes('ungültig') && await standZahl('open') === 4, 'Erneut ungültig – wieder 4 offene Umsätze');

  // Notiz am Umsatz: speichert beim Verlassen des Feldes, zeigt wer und wann; Zeichen in der Liste
  await page.click('.ku-zeile:has-text("Getränke Demo")');
  await page.waitForSelector('.ku-detail [data-notiz]');
  await page.fill('.ku-detail [data-notiz]', 'Quittung liegt beim Kreisschatzmeister');
  await page.locator('.ku-detail [data-notiz]').blur();
  check(await page.waitForFunction(() => document.querySelector('.ku-detail [data-notiz-stand]')?.textContent.startsWith('Gespeichert von '), null, { timeout: 8000 }).then(() => true, () => false)
    && await page.locator('.ku-zeile:has-text("Getränke Demo") [aria-label="mit Notiz"]').count() === 1, 'Notiz gespeichert: wer und wann, Zeichen in der Liste');
  await page.click('.ku-zeile:has-text("Büro Demo")');
  await page.click('.ku-zeile:has-text("Getränke Demo")');
  await page.waitForSelector('.ku-detail [data-notiz]');
  check(await page.inputValue('.ku-detail [data-notiz]') === 'Quittung liegt beim Kreisschatzmeister' && (await page.locator('.ku-detail [data-notiz-stand]').textContent()).includes(NAME), 'Notiz steht nach erneuter Wahl wieder da');
  // Beleg anheften (Auswahl), ansehen, falsche Dateiart, entfernen
  writeFileSync(join(base, 'quittung.pdf'), '%PDF-1.4 erfundene Quittung');
  writeFileSync(join(base, 'getarnt.pdf'), 'kein PDF');
  await page.setInputFiles('.ku-detail [data-datei]', join(base, 'quittung.pdf'));
  check((await toast()).includes('Beleg angeheftet') && (await page.locator('.ku-detail .ua-belege li').textContent()).includes('quittung.pdf')
    && await page.locator('.ku-zeile:has-text("Getränke Demo") [aria-label="1 Beleg"]').count() === 1, 'Beleg angeheftet: steht am Umsatz und als Zeichen in der Liste');
  const belegLink = await page.locator('.ku-detail .ua-belege a').getAttribute('href');
  const belegAntwort = await page.request.get(origin + belegLink);
  check(belegAntwort.ok() && (await belegAntwort.body()).toString() === '%PDF-1.4 erfundene Quittung' && belegAntwort.headers()['content-disposition'].startsWith('inline')
    && await page.locator('.ku-detail .ua-belege a').getAttribute('target') === '_blank', 'Beleg ansehen: Datei im neuen Fenster, unverändert');
  await page.click('.ku-detail .ua-belege a');
  check(await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false)
    && (await page.locator('#preview iframe').getAttribute('src')).startsWith(belegLink) && (await page.locator('#preview-title').textContent()).includes('quittung.pdf'),
    'Beleg ansehen öffnet das Vorschaufenster statt eines neuen Tabs');
  await page.keyboard.press('Escape');
  check(!(await page.locator('#preview').evaluate((d) => d.open)), 'Esc schließt das Vorschaufenster');
  await page.setInputFiles('.ku-detail [data-datei]', join(base, 'getarnt.pdf'));
  check((await toast()).includes('passt nicht zur Endung') && await page.locator('.ku-detail .ua-belege li').count() === 1, 'Beleg mit falschem Inhalt abgelehnt');
  await page.click('.ku-detail [data-weg]');
  check((await page.locator('#modal').textContent()).includes('endgültig gelöscht'), 'Entfernen fragt nach und sagt, dass die Datei gelöscht wird');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('Beleg entfernt') && await page.locator('.ku-detail .ua-belege li').count() === 0
    && await page.locator('.ku-zeile:has-text("Getränke Demo") [aria-label="1 Beleg"]').count() === 0 && !(await page.request.get(origin + belegLink)).ok(), 'Beleg entfernt: weg am Umsatz, Datei nicht mehr abrufbar');
  // Beleg per Ziehen auf das Feld, danach wieder entfernen
  await page.waitForSelector('.ku-detail [data-anheften]');   // die Akte lädt nach dem Neuzeichnen nach
  await page.evaluate(() => {
    const dt = new DataTransfer();
    dt.items.add(new File(['%PDF-1.4 gezogener Beleg'], 'gezogen.pdf', { type: 'application/pdf' }));
    document.querySelector('.ku-detail [data-anheften]').dispatchEvent(new DragEvent('drop', { dataTransfer: dt, bubbles: true, cancelable: true }));
  });
  check((await toast()).includes('Beleg angeheftet') && (await page.locator('.ku-detail .ua-belege li').textContent()).includes('gezogen.pdf'), 'Beleg per Ziehen angeheftet');
  await shot('01b-kontoumsatz-notiz');
  await page.click('.ku-detail [data-weg]');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('Beleg entfernt'), 'gezogenen Beleg wieder entfernt');

  // Maske: „Offene verbuchen“ öffnet die Arbeitsliste, der älteste zuerst
  await page.click('[data-verbuchen]');
  await page.waitForSelector('.vb-page #book-form');
  check(await page.locator('h1').textContent() === 'Verbuchen' && await items(4) && (await page.locator('.vb-stand h2').textContent()) === 'Umsatz 1 von 4 offenen'
    && (await page.locator('.vb-stand p').textContent()).includes('Juni vollständig verbucht'), 'Verbuchen: Arbeitsliste mit 4 offenen, Fortschritt');
  check(await page.locator('.vb-maske [data-notiz]').waitFor({ timeout: 8000 }).then(() => true, () => false) && await page.locator('.vb-maske [data-anheften]').count() === 1, 'Maske: Notiz und Beleg anheften am Umsatz');
  await shot('01c-verbuchen');
  // Tastatur wie bisher: J/K wechseln den Umsatz, „/“ springt in die Suche
  await page.locator('body').click({ position: { x: 5, y: 890 } });
  await page.keyboard.press('j');
  const nachJ = await page.locator('.vb-zeile[aria-current=true]').textContent();
  await page.keyboard.press('k');
  check(nachJ.includes('Büro Demo') && (await page.locator('.vb-zeile[aria-current=true]').textContent()).includes('Erika Musterfrau'), 'Tasten J und K wechseln den Umsatz');
  await page.keyboard.press('/');
  check(await page.evaluate(() => document.activeElement?.id === 'bank-search'), 'Taste „/“ springt in die Suche');
  await page.keyboard.type('getränke');
  check(await items(1), 'Suche in der Arbeitsliste');
  await page.fill('#bank-search', '');
  await page.keyboard.press('Escape');
  check(await items(4) && (await page.locator('.vb-zeile[aria-current=true]').textContent()).includes('Getränke Demo'), 'Suche geleert: wieder alle offenen, die Wahl bleibt');
  await page.click('.vb-zeile:has-text("Erika Musterfrau")');

  // 1) Rechnung erkannt → übernehmen und verbuchen
  check(await page.locator('.suggestion:has-text("Rechnung erkannt")').count() === 1, 'Rechnung im Zweck erkannt');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Beitrag auf Rechnung verbucht');
  check(await items(3), 'nächster Umsatz ausgewählt, 3 offen');

  // 2) Sachkonto mit automatischem Haushaltstitel, als Lernbeispiel
  check(await page.locator('.part select[data-account]').count() === 0 && await page.locator('.part [data-title]:visible').count() === 0, 'Ein Feld Haushaltsposten, keine zweite Titelliste');
  await pick('.part [data-account]', '4210');
  check(await page.locator('.part [data-title]').inputValue() === 'H27', 'Haushaltstitel automatisch passend zum Konto');
  check((await page.locator('.part [data-account]').textContent()).includes('Bürobedarf / Telefon / EDV') && !(await page.locator('.part [data-title-hint]').textContent()).includes('Bürobedarf'), 'Name wie in der Excel, Titel nicht doppelt');
  await page.check('#learn');
  await shot('02-kontierung');
  await page.keyboard.press('Escape');
  await page.locator('body').click({ position: { x: 5, y: 890 } });
  await page.keyboard.press('Enter');
  check((await toast()).includes('verbucht'), 'Verbuchen per Enter-Taste');

  // 3) Aufteilen: KV-Sammelkonto + Sachkonto (erst warten, bis der nächste Umsatz geladen ist)
  await items(2);
  await page.waitForFunction(() => document.querySelector('.part [data-amount]')?.value === '-40,00', null, { timeout: 8000 }).catch(() => {});
  // die Notiz aus der Liste steht in der Maske; ein Beleg dort setzt die begonnene Kontierung nicht zurück
  await page.waitForSelector('.vb-maske [data-notiz]');
  check(await page.inputValue('.vb-maske [data-notiz]') === 'Quittung liegt beim Kreisschatzmeister', 'Maske zeigt die Notiz des Umsatzes');
  await page.fill('.part [data-amount]', '-30,00');
  await pick('.part [data-account]', 'KV');
  check((await page.locator('.part [data-title-hint]').textContent()).includes('Sammelkonto KV nur mit einem Kreisverband'), 'Sammelkonto KV ohne Kreisverband abgelehnt');
  await page.selectOption('.part [data-kv]', '5500');
  check(await page.locator('.part [data-title]').inputValue() === 'H54', 'KV-Titel passend zum Bereich');
  await page.click('#add-part');
  const second = page.locator('.part').nth(1);
  check(await second.locator('[data-amount]').inputValue() === '-10,00', 'Rest wird als Teilbetrag vorgeschlagen');
  await pick(second.locator('[data-account]'), '4470');
  check(await second.locator('[data-title]').inputValue() === 'H44', 'Titel für Teilbetrag');
  check((await page.locator('#difference').textContent()).includes('Vollständig'), 'Differenz 0');
  await page.setInputFiles('.vb-maske [data-datei]', join(base, 'quittung.pdf'));
  check((await toast()).includes('Beleg angeheftet') && await page.locator('.vb-maske .ua-belege li').count() === 1 && await page.locator('.part').count() === 2
    && await second.locator('[data-amount]').inputValue() === '-10,00', 'Beleg in der Maske angeheftet, die Aufteilung bleibt stehen');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Aufteilung verbucht');

  // 4) Parken, dann auflösen
  // nach dem Verbuchen lädt die Seite neu und baut die Liste neu auf – erst danach ist das Formular stabil
  await page.waitForLoadState('networkidle').catch(() => {});
  for (let attempt = 0; ; attempt++) {
    try {
      await page.click('#park', { timeout: 5000 });
      await page.fill('#park-form input', 'Beleg fehlt', { timeout: 3000 });
      await page.click('#park-form button[type=submit]', { timeout: 3000 });
      break;
    } catch (e) { if (attempt >= 3) throw e; }
  }
  check((await toast()).includes('1370'), 'Parken');
  check(await items(1) && (await page.locator('.vb-liste h3').allTextContents()).join('|') === 'Geparkt auf 1370'
    && (await page.locator('.vb-stand h2').textContent()) === 'Geparkter Umsatz 1 von 1', 'Geparkter Umsatz bleibt in der Arbeitsliste, kein offener mehr');
  check((await page.locator('.vb-hinweis').textContent()).includes('Beleg fehlt') && (await page.locator('.vb-zeile').textContent()).includes('Beleg fehlt'), 'Klärungsgrund sichtbar');
  await pick('.part [data-account]', '4210');
  await page.click('#book-submit');
  check((await toast()).includes('aufgelöst'), 'Parkkonto aufgelöst');
  check((await page.locator('.vb-fertig').textContent()).includes('Alles verbucht'), 'Leerer Zustand „Alles verbucht“');

  // 5) Storno einer verbuchten Zuordnung: zurück zur Liste, dort stornieren, die Maske öffnet sich mit dem Umsatz
  await page.locator('[data-zurueck]').first().click();
  await page.waitForSelector('.ku-page');
  check((await page.locator('.ku-lage h2').textContent()) === 'Alles verbucht.' && await page.locator('[data-verbuchen]').count() === 0 && await standZahl('booked') === 4
    && (await page.locator('.kz:has-text("Ausgaben ohne Beleg") .wert').textContent()).trim() === '2', 'Liste: alles verbucht, 2 Ausgaben ohne Beleg (die dritte hat einen)');
  await page.click('[data-ohne]');
  check(await zeilen(2) && (await page.locator('.ku-liste').textContent()).includes('Büro Demo') && !(await page.locator('.ku-liste').textContent()).includes('Getränke Demo'), '„Nur diese zeigen“: die Ausgaben ohne Beleg');
  // Prüfung 0.58: im Filter bleibt der gewählte Umsatz nach dem Anheften gewählt (sonst landet der zweite Beleg am falschen Umsatz), und es gibt einen Weg zurück
  await page.locator('.ku-zeile').last().click();
  check(await page.locator('.ku-zeile[aria-expanded=true] + tr.ku-auf .ku-detail').count() === 1, 'Kontoumsätze: der gewählte Umsatz klappt direkt unter seiner Zeile auf');
  const ohneId = await page.locator('.ku-zeile[aria-expanded=true]').getAttribute('data-id');
  await page.waitForSelector('.ku-detail [data-datei]', { state: 'attached' });
  await page.setInputFiles('.ku-detail [data-datei]', join(base, 'quittung.pdf'));
  check((await toast()).includes('Beleg angeheftet') && await page.locator('.ku-zeile[aria-expanded=true]').getAttribute('data-id') === ohneId
    && (await page.locator('[data-ohne]').textContent()).includes('Wieder alle zeigen'), 'Filter „ohne Beleg“: nach dem Anheften bleibt der Umsatz gewählt, „Wieder alle zeigen“ bleibt');
  await page.click('.ku-detail [data-weg]');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('Beleg entfernt') && await zeilen(2), 'Filter „ohne Beleg“: nach dem Entfernen wieder 2');
  await page.click('[data-ohne]');
  check((await page.locator('.ku-zeile:has-text("Getränke Demo") .ku-konto').textContent()).includes('2 Teilbeträge')
    && (await page.locator('.ku-zeile:has-text("Erika Musterfrau") .ku-konto').textContent()).includes(`Rechnung ${dueNumber}`)
    && (await page.locator('.ku-zeile:has-text("Büro Demo") .ku-konto').textContent()).includes('4210 Bürobedarf'), 'Liste zeigt das zugeordnete Konto, Teilbeträge und die Rechnung');
  // 0.66: die zugeordnete Rechnung hängt von selbst am Umsatz; Export der Kontoumsätze mit allen Belegen, nach Datum geordnet
  await page.click('.ku-zeile:has-text("Erika Musterfrau")');
  await page.waitForSelector('.ku-detail .ua-belege li');
  const rechnungBeleg = page.locator('.ku-detail .ua-belege li').first();
  check((await rechnungBeleg.textContent()).includes(`Rechnung ${dueNumber}`) && (await rechnungBeleg.textContent()).includes('aus dem Programm')
    && await rechnungBeleg.locator('[data-weg]').count() === 0 && await page.locator('.ku-zeile:has-text("Erika Musterfrau") [aria-label="1 Beleg"]').count() === 1,
  'Zugeordnete Rechnung hängt als Beleg am Umsatz, ohne Entfernen, und zählt in der Spalte Beleg');
  const rechnungPdf = await page.request.get(origin + await rechnungBeleg.locator('a').getAttribute('href'));
  check(rechnungPdf.ok() && (await rechnungPdf.body()).subarray(0, 4).toString() === '%PDF', 'Rechnung am Umsatz ansehen');
  await shot('01d-kontoumsatz-rechnung-als-beleg');
  await page.click('.ku-zeile:has-text("Erika Musterfrau")');
  const [kuExport] = await Promise.all([page.waitForEvent('download'), page.click('[data-export]')]);
  const kuBytes = readFileSync(await kuExport.path());
  check(kuExport.suggestedFilename() === 'Kontoumsaetze-2026.zip' && kuBytes.subarray(0, 2).toString() === 'PK' && kuBytes.includes(`_Rechnung ${dueNumber}.pdf`)
    && kuBytes.includes('Kontoumsaetze-2026/Kontoumsaetze-2026.csv') && (await toast()).includes('Kontoumsätze mit Belegen heruntergeladen'), 'Export der Kontoumsätze mit Belegen');
  await page.fill('#ku-suche', '4210');
  check(await zeilen(2), 'Suche nach Konto');
  await page.fill('#ku-suche', '');
  await page.click('[data-stand=booked]');
  await page.locator('.ku-zeile:has-text("Unklar GmbH")').click();
  check((await page.locator('.ku-gebucht').textContent()).includes('4210') && (await page.locator('.ku-stand').textContent()).includes('Verbucht'), 'Gebuchte Zeilen sichtbar');
  await page.click('[data-reverse]');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('storniert'), 'Storno');
  check(await page.locator('.vb-page #book-form').count() === 1 && await items(1), 'nach Storno: Maske mit dem wieder offenen Umsatz');
  check((await page.locator('.vb-zeile[aria-current=true]').textContent()).includes('storniert, neu zuordnen'), 'Umsatz wieder offen und markiert');
  check((await page.locator('.vb-maske .notice').first().textContent()).includes('Zuletzt gebucht auf'), 'frühere Kontierung sichtbar');
  await shot('24-storno-neu-zuordnen');
  await pick('.part [data-account]', '4210');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'stornierten Umsatz neu verbucht');

  // Lernbeispiele und Excel-Übernahme stehen auf der Liste unter „Mehr“
  await page.locator('[data-zurueck]').first().click();
  await mehr('[data-learning]');
  check(await page.locator('#modal [data-forget]').count() === 1, 'Lernbeispiel gespeichert');
  await page.click('#modal [data-forget]');
  check((await toast()).includes('entfernt'), 'Lernbeispiel entfernen');

  // Excel-Übernahme (erfundene Masterdatei)
  await mehr('[data-master]');
  await page.setInputFiles('#master-file', masterPath);
  await page.waitForSelector('#confirm-master');
  await shot('03-excel-uebernahme');
  await page.click('#confirm-master');
  check((await toast()).includes('Übernommen'), 'Excel-Übernahme');

  // Mitgliedsbeitrag ohne Rechnung (8100): Mitglied suchen ist Pflicht, Vorschlag nach Zahlungspartner
  writeFileSync(join(base, 'auszug-beitrag.csv'), 'Datum;Betrag;Name;Verwendungszweck\n10.06.2026;24,00;Lena Lastschrift;Mitgliedsbeitrag 2026\n');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'auszug-beitrag.csv'));
  await page.click('#confirm-import');
  check((await toast()).includes('importiert'), 'Beitragszahlung importiert');
  await zurMaske('Lena Lastschrift');
  await page.locator('.part [data-account]').first().click();
  await page.fill('#account-query', '8100');
  await page.keyboard.press('Enter');
  check(await page.locator('#member-query').waitFor({ timeout: 4000 }).then(() => true, () => false), '8100 öffnet die Mitgliedersuche');
  check((await page.locator('#member-list').textContent()).includes('Passend zur Zahlung') && (await page.locator('#member-list .member-option').first().textContent()).includes('Lastschrift, Lena'), 'Vorschlag nach Zahlungspartner');
  await page.locator('.kv-chip:has-text("Eimsbüttel")').click();
  await page.fill('#member-query', '20000 musterweg 2');
  check(await page.locator('#member-list .member-option').count() === 1, 'Suche nach Anschrift innerhalb des Kreisverbands');
  await shot('34-mitgliedersuche');
  await page.keyboard.press('Enter');
  check((await page.locator('.part [data-members-label]').textContent()).includes('Lastschrift, Lena') && await page.locator('.part [data-kv-field]').isHidden(), 'Mitglied zugeordnet, Bereich = Kreisverband des Mitglieds');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Mitgliedsbeitrag mit Mitglied verbucht');

  // Beiträge zuordnen: 8100-Zahlungen aus der Excel-Übernahme nachträglich einem Mitglied zuordnen
  await page.waitForFunction(() => !document.querySelector('.part [data-members-label]')?.textContent.includes('Lastschrift, Lena'), null, { timeout: 8000 }).catch(() => {});
  await page.click('[data-page=members]');
  check(await page.waitForFunction(() => [...document.querySelectorAll('main tbody tr')].some((r) => r.textContent.includes('Lastschrift, Lena') && /bezahlt|offen/.test(r.textContent)),
    null, { timeout: 8000 }).then(() => true, () => false), 'Stand des Beitrags in der Mitgliederliste');
  check(!(await page.locator('main tbody').textContent()).includes('€') && await page.locator('main [data-dues], main [data-arrears], main [data-sepa]').count() === 0,
    'Mitgliederliste ohne Beträge und ohne Buchhaltungsknöpfe');
  await shot('10b-mitglieder-liste');
  await page.click('[data-page=dues]');
  check((await page.locator('h1').textContent()) === 'Beitragseingänge', 'Beitragseingänge unter Buchhaltung');
  await page.waitForSelector('main [data-pick]');
  const openDues = await page.locator('main [data-pick]').count();
  await page.locator('main [data-pick]').first().click();
  await page.fill('#member-query', 'musterfrau');
  await page.keyboard.press('Enter');
  check((await toast()).includes('zugeordnet'), 'Beitrag aus der Excel-Übernahme zugeordnet');
  await page.waitForFunction((n) => document.querySelectorAll('main [data-pick]').length === n - 1, openDues, { timeout: 5000 }).catch(() => {});
  check(await page.locator('main [data-pick]').count() === openDues - 1, 'Zugeordnete Zahlung verschwindet aus der Liste');
  await shot('34a-beitragseingaenge');

  // 0.29: Beitrag einer Person, die nicht mehr in der Mitgliederliste steht (ausgetreten), und SEPA-Sammler aus einer Lastschriftdatei
  writeFileSync(join(base, 'auszug-extern.csv'), 'Datum;Betrag;Name;Verwendungszweck\n11.06.2026;30,00;Otto Ehemalig;Beitrag 2026\n'
    + '12.06.2026;54,00;Sparkasse;SEPA-Sammler Lastschrift\n');
  await page.click('[data-page=bank]');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'auszug-extern.csv'));
  await page.click('#confirm-import');
  check((await toast()).includes('importiert'), 'Zahlung einer ausgetretenen Person und SEPA-Sammler importiert');
  await zurMaske('Otto Ehemalig');
  await page.locator('.part [data-account]').first().click();
  await page.fill('#account-query', '8100');
  await page.keyboard.press('Enter');
  await page.waitForSelector('#member-external');
  await page.click('#member-external summary');
  check(await page.inputValue('#ext-name') === 'Otto Ehemalig', 'Name aus dem Kontoauszug vorgegeben');
  await page.selectOption('#ext-kv', '5300');
  await shot('34b-nicht-in-mitgliederliste');
  await page.click('#ext-add');
  check((await page.locator('.part [data-members-label]').textContent()).includes('nicht in der Mitgliederliste'), 'Person außerhalb der Mitgliederliste zugeordnet');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Beitrag einer ausgetretenen Person verbucht');
  const tx = (no, amount, name) => `<DrctDbtTxInf><PmtId><EndToEndId>UI-E2E-${no}</EndToEndId></PmtId><InstdAmt Ccy="EUR">${amount}</InstdAmt>`
    + `<DrctDbtTx><MndtRltdInf><MndtId>UI-M-${no}</MndtId></MndtRltdInf></DrctDbtTx><Dbtr><Nm>${name}</Nm></Dbtr>`
    + `<DbtrAcct><Id><IBAN>DE89370400440532013000</IBAN></Id></DbtrAcct><RmtInf><Ustrd>Mitgliedsbeitrag 2026</Ustrd></RmtInf></DrctDbtTxInf>`;
  writeFileSync(join(base, 'lastschrift.xml'), '<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:pain.008.001.08">'
    + '<CstmrDrctDbtInitn><GrpHdr><MsgId>UI-1</MsgId><NbOfTxs>2</NbOfTxs></GrpHdr><PmtInf><PmtInfId>UI-1-1</PmtInfId><PmtMtd>DD</PmtMtd><NbOfTxs>2</NbOfTxs>'
    + `<ReqdColltnDt>2026-06-12</ReqdColltnDt>${tx(1, '24.00', 'Lena Lastschrift')}${tx(2, '30.00', 'Unbekannte Person')}</PmtInf></CstmrDrctDbtInitn></Document>`);
  await page.click('[data-page=dues]');
  await page.click('main [data-sepa]');
  await page.setInputFiles('#sepa-file', join(base, 'lastschrift.xml'));
  await page.waitForSelector('#modal .sepa-batch');
  const sepaText = await page.locator('#modal .sepa-batch').textContent();
  check(sepaText.includes('2 Einzelzahlungen') && sepaText.includes('SEPA-Sammler'), 'SEPA-Datei gelesen, Sammelbuchung im Kontoauszug gefunden');
  check(await page.locator('#modal [data-apply]').isDisabled(), 'Aufteilen erst, wenn jede Einzelzahlung zugeordnet ist');
  // 0.30: Begleitzettel (PDF) mit der Spalte „Zahler“ (erfunden, wie test_sepadatei.begleitzettel)
  execFileSync('python3', ['-c', `import sys; sys.path.insert(0, ${JSON.stringify(repo)}); import test_sepadatei as t
open(${JSON.stringify(join(base, 'begleitzettel.pdf'))}, 'wb').write(t.begleitzettel([('UI-E2E-1', 'LENA LASTSCHRIFT', 'Lastschrift, Lena', 'INGDDEFFXXX', 'DE89370400440532013000', 'UI-M-1', 'Mitgliedsbeitrag 2026', '24,00'), ('UI-E2E-2', 'UNBEKANNTE PERSON', 'Person, Unbekannte', 'INGDDEFFXXX', 'DE89370400440532013000', 'UI-M-2', 'Mitgliedsbeitrag 2026', '30,00')]))`]);
  await page.setInputFiles('#modal [data-pdf]', join(base, 'begleitzettel.pdf'));
  check((await toast()).includes('Zahler für 2 Einzelzahlungen'), 'Begleitzettel eingelesen');
  check((await page.locator('#modal .sepa-batch').textContent()).includes('Zahler: Lastschrift, Lena'), 'Zahler aus dem Begleitzettel angezeigt');
  for (const btn of await page.locator('#modal [data-choose]').all()) {
    const row = await btn.locator('xpath=ancestor::tr').textContent();
    if (row.includes('Unbekannte Person')) {
      await btn.click();
      await page.click('#member-external summary');
      await page.fill('#ext-reason', 'ausgetreten 2025, Daten gelöscht');
      await page.click('#ext-add');
    } else if (row.includes('noch nicht zugeordnet')) {
      await btn.click();
      await page.fill('#member-query', 'lastschrift');
      await page.keyboard.press('Enter');
    }
  }
  if (await page.locator('#modal [data-confirm-all]').count()) await page.click('#modal [data-confirm-all]');   // einfache Namensvorschläge auf einmal
  while (await page.locator('#modal [data-confirm]').count()) await page.locator('#modal [data-confirm]').first().click();   // Hinweise einzeln
  check(await page.locator('#modal [data-confirm]').count() === 0, 'Vorschläge bestätigt (Sammel- und Einzelbestätigung)');
  check(await page.locator('#modal [data-apply]').isEnabled(), 'Aufteilen möglich, wenn alles zugeordnet und bestätigt ist');
  await shot('34c-sepa-datei');
  await page.click('#modal [data-apply]');
  check((await toast()).includes('aufgeteilt'), 'SEPA-Sammler auf Mitglieder aufgeteilt');
  check(await page.waitForFunction(() => document.querySelector('#modal .sepa-batch')?.textContent.includes('Aufgeteilt'), null, { timeout: 8000 }).then(() => true, () => false),
    'Ergebnis im Dialog');
  await page.keyboard.press('Escape');
  await page.click('[data-page=members]');

  // Mitgliederliste importieren (erfundene Daten): ein neues Mitglied, eine Änderung, ein Fehler
  writeFileSync(join(base, 'mitglieder.csv'), 'Mitgliedsnummer;Vorname;Nachname;Straße;PLZ;Ort;Geburtsdatum;Eintritt;Kreisverband;E-Mail\n'
    + 'T-1;Erika;Musterfrau;Neuer Weg 5;20000;Hamburg;01.02.2000;01.01.2024;Altona;erika@example.org\n'
    + 'T-3;Paul;Probe;Testallee 3;21029;Hamburg;03.03.2003;01.04.2025;Bergedorf;\n'
    + 'T-4;Ohne;KV;Testallee 4;21029;Hamburg;03.03.2003;01.04.2025;;\n');
  await page.click('[data-import]');
  await page.setInputFiles('#members-file', join(base, 'mitglieder.csv'));
  await page.waitForSelector('#members-confirm');
  check((await page.locator('#members-preview').textContent()).includes('1 neu · 1 geändert'), 'Import-Vorschau mit neu/geändert/Fehler');
  await shot('35-mitglieder-import');
  await page.click('#members-confirm');
  check((await toast()).includes('1 Mitglieder angelegt, 1 aktualisiert'), 'Mitgliederliste übernommen');
  await page.fill('#member-search', 'testallee');
  check(await page.locator('main tbody tr').count() === 1 && (await page.locator('main tbody tr').textContent()).includes('Probe, Paul'), 'Mitgliedersuche nach Straße');

  // Export der CDU-Mitgliederverwaltung (Spalten wie finanzen_mitglieder_gesamt.csv, Windows-1252) – erfundene Personen
  await page.fill('#member-search', '');
  const cduHead = 'LVKV_Name;Ortsverband;Ortsbezeichnung;Mitgliedsnummer;Anrede;Briefanrede_1;Titel;Adelname;Vorname;Nachname;Strasse;PLZ;PLZ_Ort;Nationalität;'
    + 'Geschlecht;Geburtstag;Geburtsmonat;Geburtsjahr;Jahre;Vereine;Verein_Eintritt;KV_Eintritt;Jubiläumjahre;Beitragsfrei;Gastmitglied;Verein;Kontostand;'
    + 'Jahresbeitrag;Zahler_Zahlungsart;Telefon_Privat;Handy_Privat;Email_Privat';
  writeFileSync(join(base, 'cdu-export.csv'), Buffer.from([cduHead,
    'Hamburg-Altona;11;Testort;C-1;Herrn;Lieber Max;Dr.;von;Max;Probe;Teststraße 1;21999;21999 Teststadt;D;M;17;8;2002;24;CDU,JU;14.09.22;03.10.22;3;N;N;JU;0;30;R;;0170 1;max@example.org',
    'Hamburg-Nord;3;Nordort;C-2;Frau;Liebe Gina;;;Gina;Gast;Weg 2;22301;22301 Hamburg;D;W;1;12;2005;20;JU;01.07.25;01.07.25;1;N;J;JU;0;;;;;'].join('\r\n') + '\r\n', 'latin1'));
  await page.click('[data-import]');
  await page.setInputFiles('#members-file', join(base, 'cdu-export.csv'));
  await page.waitForSelector('#members-confirm');
  const cduPreview = await page.locator('#members-preview').textContent();
  check(cduPreview.includes('2 neu') && cduPreview.includes('1 Gastmitglieder') && cduPreview.includes('Austritt prüfen'), 'CDU-Export erkannt (neu, Gast, fehlende Mitglieder)');
  check(cduPreview.includes('2 Ortsverbände sind noch nicht in den Stammdaten') && cduPreview.includes('11 Testort (neu)'), 'Unbekannte Ortsverbände in der Vorschau');
  await page.click('#members-confirm');
  check((await toast()).includes('2 Mitglieder angelegt, 0 aktualisiert, 2 Ortsverbände angelegt'), 'CDU-Export übernommen');
  await page.fill('#member-search', 'teststadt');
  check((await page.locator('main tbody tr').count()) === 1 && (await page.locator('main tbody tr').textContent()).includes('Probe, Max'), 'Mitglied aus dem CDU-Export');
  await page.locator('main tbody tr').first().click();
  await page.waitForSelector('#modal [data-account] h3');
  check((await page.locator('#modal .panel-head').textContent()).includes('OV 11 Testort') && (await page.locator('#modal [data-account]').textContent()).includes('individueller Jahresbeitrag'),
    'Zusatzangaben und Jahresbeitrag aus der Mitgliederverwaltung');
  await page.click('#modal [data-edit]');
  check(await page.inputValue('#member-form input[name=mobile]') === '0170 1' && await page.inputValue('#member-form input[name=letter_salutation]') === 'Lieber Max'
    && (await page.locator('#member-form select[name=ov_id] option:checked').textContent()) === '11 Testort', 'Alle Angaben im Formular, Ortsverband gewählt');
  await shot('10b-mitglied-formular');
  await page.keyboard.press('Escape');
  // kennwortgeschützte Excel-Datei: Kennwort wird abgefragt, falsches abgelehnt
  if (existsSync(lockedPath)) {
    await page.click('[data-import]');
    await page.setInputFiles('#members-file', lockedPath);
    await page.waitForSelector('#members-preview .pw-box');
    check((await page.locator('#members-preview').textContent()).includes('Kennwort geschützt'), 'Geschützte Datei: Kennwort wird abgefragt');
    await page.fill('#members-preview input[name=pw]', 'Irrtum-999');
    await page.click('#members-preview .pw-box button[type=submit]');
    await page.waitForFunction(() => document.querySelector('#members-preview')?.textContent.includes('falsch'), null, { timeout: 8000 });
    check(true, 'Falsches Kennwort erkannt');
    await page.fill('#members-preview input[name=pw]', lockedPassword);
    await page.click('#members-preview .pw-box button[type=submit]');
    await page.waitForSelector('#members-confirm');
    check((await page.locator('#members-preview').textContent()).includes('1 neu'), 'Geschützte Datei mit Kennwort gelesen');
    await page.click('#members-confirm');
    check((await toast()).includes('1 Mitglieder angelegt'), 'Mitglied aus geschützter Datei übernommen');
  } else console.log('übersprungen: msoffcrypto-tool fehlt (geschützte Datei)');
  await page.fill('#member-search', 'gast');
  check((await page.locator('main tbody tr').first().textContent()).includes('Gast'), 'Gastmitglied gekennzeichnet');
  // Mitglied löschen: ohne Buchhaltungsbezug möglich (mit Sicherung), mit Rechnungen gesperrt
  await page.fill('#member-search', 'gast');
  await page.locator('main tbody tr').first().click();
  await page.click('#modal [data-delete]');
  await page.click('#preview [data-confirm]');
  check((await toast()).includes('Mitglied gelöscht. Sicherung: vor-mitglied-loeschen'), 'Mitglied ohne Buchhaltungsbezug gelöscht');
  check(!(await page.locator('main .ml-tabelle').textContent()).includes('Gast, Gina'), 'Gelöschtes Mitglied nicht mehr in der Liste');
  await page.fill('#member-search', 'musterfrau');
  await page.locator('main tbody tr').first().click();
  await page.click('#modal [data-delete]');
  check((await page.locator('#preview').textContent()).includes('Austritt') && await page.locator('#preview [data-confirm]').count() === 0,
    'Mitglied mit Rechnungen: Löschen gesperrt (Hinweis statt Knopf)');
  await page.locator('#preview [data-close]').last().click();
  await page.keyboard.press('Escape');
  await page.fill('#member-search', 'testallee');

  // Mitgliederbuchhaltung: Beitragskonto, Soll festlegen, Rückstände
  check(/^1 von \d+ Mitglied(ern)? der Liste „Alle aktiven“$/.test((await page.locator('main #ml-aussage').textContent()).trim()) && Number(await page.locator('main [data-liste=aktiv] .n').textContent()) >= 1,
    'Aussage über der Tabelle und Zahl der aktiven Mitglieder an der Liste');
  await page.locator('main tbody tr').first().click();
  await page.waitForSelector('#modal [data-target]');
  check((await page.locator('#modal [data-account]').textContent()).includes('Rückstand'), 'Beitragskonto mit Rückstand (Soll laut Staffel)');
  check(await page.locator('#modal a[href^="/api/member-account.pdf"]').count() === 1, 'Beitragskonto als PDF');
  const paulPdf = await page.evaluate(async () => (await fetch(document.querySelector('#modal a[href^="/api/member-account.pdf"]').href)).headers.get('content-type'));
  check(paulPdf === 'application/pdf', 'Beitragskonto-PDF wird erzeugt');
  await shot('36-beitragskonto');
  await page.locator('#modal [data-target]').last().click();
  await page.fill('#target-form input[name=amount]', '0');
  await page.fill('#target-form input[name=reason]', 'Beitragsbefreiung (Testfall)');
  await page.click('#target-form button[type=submit]');
  check((await toast()).includes('festgelegt'), 'Soll von Hand festgelegt');
  await page.waitForFunction(() => document.querySelector('#modal [data-account]')?.textContent.includes('festgelegt: Beitragsbefreiung'), null, { timeout: 5000 }).catch(() => {});
  check((await page.locator('#modal [data-account]').textContent()).includes('festgelegt: Beitragsbefreiung'), 'Festlegung im Beitragskonto sichtbar');
  await page.keyboard.press('Escape');
  await page.fill('#member-search', '');
  await page.click('[data-page=openitems]');
  await page.click('[data-side=dues]');
  check((await page.locator('.tabs button').first().textContent()).includes('Mitgliedsbeiträge'), 'Offene Posten: Mitgliedsbeiträge als erster Reiter');
  await page.waitForSelector('main [data-op] .toolbar');
  check(await page.locator('main a[href^="/api/op-liste.pdf"]').count() >= 1, 'OP-Liste mit PDF');
  check((await page.locator('main [data-op] .cards').textContent()).includes('Offene Beiträge (Stand heute)'), 'OP-Liste in der Buchhaltung angezeigt');
  const opPdf = await page.evaluate(async () => (await fetch(document.querySelector('main a[href^="/api/op-liste.pdf"]').href)).headers.get('content-type'));
  check(opPdf === 'application/pdf', 'OP-Liste als PDF');
  await shot('37-op-listen');
  await page.locator('main [data-op] tr[data-member]').first().click();
  check(await page.waitForSelector('#modal [data-account]', { timeout: 5000 }).then(() => true, () => false), 'Beitragskonto aus der OP-Liste');
  await page.keyboard.press('Escape');
  await page.click('[data-side=receivables]');
  check(await page.locator('main [data-remind]').count() === 1, 'Offene Posten: Reiter Rechnungen');
  await page.click('[data-page=dues]');
  check((await page.locator('main .cards').textContent()).includes('Zahlungen ohne Mitglied'), 'Kennzahlen der Mitgliederbuchhaltung bei den Beitragseingängen');

  // 0.31: Klärfälle – die Buchhaltung meldet, die Mitgliederverwaltung klärt (erfundene Daten)
  await page.waitForSelector('main [data-report]');
  await page.locator('main [data-report]').first().click();
  check((await toast()).includes('Klärfall'), 'Zahlung ohne Mitglied als Klärfall gemeldet');
  // Prüfbefund 0.31: „Zum Klärfall“ öffnet genau diesen Fall – auch wenn die Seite Klärfälle schon offen war und einen anderen zeigt
  await page.check('main [data-all]');
  await page.waitForSelector('main [data-go-case]');
  const caseId = await page.locator('main [data-go-case]').first().getAttribute('data-go-case');
  await page.click('[data-page=cases]');
  await page.waitForSelector('main [data-case]');
  await page.locator(`main [data-case]:not([data-case="${caseId}"])`).first().click();
  const shownBefore = await page.locator('main [data-case][aria-current=true]').getAttribute('data-case');
  await page.click('[data-page=dues]');
  await page.waitForSelector('main [data-go-case]');
  await page.locator('main [data-go-case]').first().click();
  await page.waitForSelector(`main [data-case="${caseId}"][aria-current=true]`, { timeout: 8000 }).catch(() => {});
  check(Number(caseId) > 0 && shownBefore !== caseId && (await page.locator('main [data-case][aria-current=true]').getAttribute('data-case')) === caseId
    && (await page.locator('main [data-case][aria-current=true]').textContent()).includes('ohne Zuordnung'), '„Zum Klärfall“ öffnet den gemeldeten Fall, nicht den zuletzt gezeigten');
  await page.click('[data-page=dues]');
  await page.waitForSelector('main [data-all]');
  await page.uncheck('main [data-all]');
  await page.click('[data-page=cases]');
  await page.waitForSelector('main [data-case]');
  check((await page.locator('h1').textContent()) === 'Klärfälle' && await page.locator('main [data-case]').count() === 3,
    'Klärfälle: gemeldete Zahlung und zwei als „nicht in der Mitgliederliste“ gebuchte');
  check((await page.locator('.nav [data-page=cases] .count').textContent()) === '3', 'Zähler in der Seitenleiste');
  await shot('39-klaerfaelle');
  for (const [id, name] of [['cases', 'Klärfälle'], ['dues', 'Beitragseingänge'], ['overview', 'Start'], ['members', 'Mitglieder']]) {   // Handy 390 px
    await page.setViewportSize({ width: 390, height: 844 });
    await page.click('#menu-toggle');
    await page.click(`[data-page=${id}]`);
    await page.waitForTimeout(400);
    check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, `${name} auf dem Handy ohne seitliches Scrollen`);
    if (id === 'cases') await shot('39b-klaerfaelle-handy');
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.click('[data-page=cases]');
  await page.waitForSelector('main [data-case]');
  await page.locator('main [data-case]:has-text("ohne Zuordnung")').first().click();
  await page.check('input[name="case-how"][value=former]');
  check(await page.evaluate(() => document.activeElement?.name === 'case-how' && document.activeElement.value === 'former'),
    'Auswahl im Klärfall behält den Tastaturfokus');
  await page.selectOption('[data-ext=kv]', '5100');
  await page.fill('[data-note]', 'Testnotiz: laut Kreisverband ausgetreten');
  await page.click('[data-resolve]');
  check((await toast()).includes('nicht in der Mitgliederliste'), 'Klärfall ohne Zuordnung als ehemaliges Mitglied gebucht');
  await page.waitForFunction(() => document.querySelectorAll('main [data-case]').length === 2, null, { timeout: 8000 }).catch(() => {});
  await page.locator('main [data-case]:has-text("Otto Ehemalig")').click();
  await page.check('input[name="case-how"][value=former]');
  await page.click('[data-resolve]');
  check((await toast()).includes('Bestätigt'), 'Gebuchten Klärfall bestätigt');
  await page.waitForFunction(() => document.querySelectorAll('main [data-case]').length === 1, null, { timeout: 8000 }).catch(() => {});
  await page.selectOption('[data-inquiry-kv]', '5100');
  await page.click('[data-inquiry-on]');
  check((await toast()).includes('Rückfrage vermerkt'), 'Rückfrage beim Kreisverband vermerkt');
  await page.waitForSelector('main [data-inquiry-off]');
  check((await page.locator('main [data-case]').first().textContent()).includes('Rückfrage läuft'), 'Rückfrage in der Liste sichtbar');
  await page.click('[data-resolve]');   // „Ist Mitglied“: Mitglied suchen und zuordnen
  await page.fill('#member-query', 'musterfrau');
  await page.keyboard.press('Enter');
  check((await toast()).includes('zugeordnet'), 'Klärfall einem Mitglied zugeordnet');
  await page.waitForFunction(() => !document.querySelector('main [data-case]'), null, { timeout: 8000 }).catch(() => {});
  check(await page.locator('main [data-case]').count() === 0 && await page.locator('.nav [data-page=cases] .count').count() === 0, 'Alle Klärfälle erledigt');
  await page.selectOption('main [data-status]', 'done');
  check(await page.locator('main [data-case]').count() === 3, 'Erledigte Klärfälle bleiben nachvollziehbar');
  await page.selectOption('main [data-status]', 'active');
  await page.click('[data-page=dues]');
  await page.click('[data-page=members]');
  await page.selectOption('#member-state', 'arrears');
  check(await page.locator('main tbody tr').count() >= 1, 'Filter „mit Rückstand“');
  await page.selectOption('#member-state', '');

  // 0.37: Mitgliederstatus – Austritt eintragen und zurücknehmen, Seite Wahlberechtigung
  await page.locator('main [data-member]').first().click();
  await page.waitForSelector('#modal [data-leave]');
  check(/aktiv|wahlberechtigt/.test(await page.locator('#modal [data-status]').textContent()), 'Geöffnetes Mitglied zeigt den Status');
  await page.click('#modal [data-leave]');
  await page.waitForSelector('#preview[open] #leave-form');
  const heute = await page.evaluate(() => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); });
  check(await page.inputValue('#leave-form [name=left_on]') === heute && await page.locator('#leave-form [data-undo]').count() === 0, 'Austritt eintragen: Vorgabe heute');
  await page.fill('#leave-form [name=reason]', 'Umzug');
  await shot('47-austritt');
  await page.click('#leave-form button[type=submit]');
  check((await toast()).includes('Austritt eingetragen'), 'Austritt eingetragen');
  check(await page.waitForFunction(() => document.querySelector('#modal [data-status]')?.textContent.includes('ausgetreten')
    && document.querySelector('#modal .akte-head')?.textContent.includes('(Umzug)'), null, { timeout: 5000 }).then(() => true, () => false),
  'Mitglied danach: Status ausgetreten mit Grund');
  await page.click('#modal [data-leave]');
  await page.waitForSelector('#preview[open] #leave-form [data-undo]');
  await page.click('#leave-form [data-undo]');
  check((await toast()).includes('zurückgenommen'), 'Austritt zurückgenommen');
  check(await page.waitForFunction(() => /aktiv|wahlberechtigt/.test(document.querySelector('#modal [data-status]')?.textContent || '')
    && !document.querySelector('#modal [data-status]').textContent.includes('ausgetreten'), null, { timeout: 5000 }).then(() => true, () => false), 'Mitglied wieder aktiv');
  await dialogClose();
  await page.click('[data-page=wahl]');
  await page.waitForSelector('.wr-page .cards');
  check((await page.locator('.wr-page .cards').textContent()).includes('Nicht wahlberechtigt') && await page.locator('.wr-page #wr-day option').count() >= 2,
    'Wahlberechtigung: Kennzahlen und Stichtag-Auswahl');
  check(await page.locator('.wr-page [data-member]').count() >= 1 && (await page.locator('.wr-page').textContent()).includes('Beitrittsstichtag'), 'Wahlberechtigung: Mitglieder mit Status und Grund');
  const wrPdf = await page.evaluate(async () => (await fetch(document.querySelector('.wr-page a[href^="/api/wahlrecht.pdf"]').href)).headers.get('content-type'));
  check(wrPdf === 'application/pdf', 'Wahlberechtigung als PDF');
  await shot('48-wahlberechtigung');
  await page.selectOption('#wr-day', '');
  check(await page.waitForFunction(() => document.querySelector('.wr-page #wr-day')?.value === '' && document.querySelector('.wr-page .toolbar')?.textContent.includes('Beitrittsstichtag'),
    null, { timeout: 5000 }).then(() => true, () => false), 'Wahlberechtigung: laufender Status heute');
  await page.selectOption('#wr-day', 'custom');
  await page.waitForSelector('#wr-custom');
  await page.fill('#wr-custom', '2026-03-15');
  await page.dispatchEvent('#wr-custom', 'change');
  check(await page.waitForFunction(() => document.querySelector('.wr-page .cards')?.textContent.includes('15.3.2026') && document.querySelector('#wr-day')?.value === 'custom'
    && document.querySelector('.wr-page [data-preview]')?.textContent.includes('erst ab 2027'), null, { timeout: 5000 }).then(() => true, () => false),
  'Wahlberechtigung: anderes Datum frei wählbar (2026 nur als Vorschau)');
  await page.selectOption('#wr-status', 'ausgetreten');
  check(await page.locator('.wr-page [data-member]').count() === await page.locator('.wr-page [data-member] .badge:text-is("ausgetreten")').count(), 'Wahlberechtigung: Filter nach Status');
  await page.selectOption('#wr-status', '');
  await page.locator('.wr-page [data-member]').first().click();
  await page.waitForSelector('#modal [data-leave]');
  check(true, 'Wahlberechtigung: Klick öffnet das Mitglied');
  await dialogClose();

  // 0.43: Überblick der Mitgliederverwaltung, Listen mit Auswahl, Mitgliederakte, Regelwerk
  await page.click('[data-page=mv-overview]');
  await page.waitForSelector('.mu-page .ck-wochen');
  // Welche Termine noch bevorstehen, hängt vom Tag ab (bis 0.60 fest „mindestens 4“ und „Beitragsstichtag“ – ab 1. Dezember falsch)
  const ckTermine = await page.evaluate(async () => (await (await fetch('/api/regelwerk')).json()).termine.filter((t) => !t.vorbei).map((t) => t.label));
  const ckText = await page.locator('.mu-page').textContent();
  check((await page.locator('.mu-page .kz-band').textContent()).includes('Aktive Mitglieder') && ckTermine.length >= 2
    && await page.locator('.mu-page .ck-wochen li').count() >= ckTermine.length && ckTermine.every((label) => ckText.includes(label)), 'Cockpit: Kennzahlen und Termine aus dem Regelwerk');
  check(/geändert|offen|erledigt/.test(await page.locator('.mu-page .blatt-aussage').textContent()) && await page.locator('.mu-page .ck-monate > div').count() === 12
    && await page.locator('.mu-page [data-kv]').count() >= 1, 'Cockpit: Lage in einem Satz, Bewegung je Monat, Kreisverbände');
  await shot('49-mitglieder-ueberblick');
  // 0.54: Zur Kenntnis – offene Änderungen mit Vorher und Jetzt, abhaken im Cockpit und auf der Seite
  const kOffen = async () => (await page.evaluate(() => fetch('/api/kenntnis').then((r) => r.json()))).offen.length;
  const kVorher = await kOffen();
  check(kVorher >= 1 && (await page.locator('.nav [data-page=kenntnis] .count').textContent()).trim() === String(kVorher), `Zur Kenntnis: Zahl im Menü (${kVorher})`);
  const mitglied = page.locator('main [data-ab]').first();
  if (await mitglied.count()) {
    await mitglied.click();
    check((await toast()).includes('Zur Kenntnis genommen') && await kOffen() === kVorher - 1, 'Cockpit: Änderung abgehakt');   // Meldung abwarten: sie kommt nach dem Neuladen
  }
  await page.click('[data-page=kenntnis]');
  await page.waitForSelector('.kn-page .kn-zeile');
  check(await page.locator('.kn-page .kn-zeile.is-sel').count() === 1 && (await page.locator('.kn-page .kn-kopf h2').textContent()).trim().length > 0
    && await page.waitForSelector('.kn-page .kn-stamm dt', { timeout: 5000 }).then(() => true, () => false), 'Zur Kenntnis: Liste, gewähltes Mitglied und alle Angaben');
  await shot('49b-zur-kenntnis');
  // eine echte Änderung: Ort eines Mitglieds über das Formular des Servers ändern – Vorher und Jetzt erscheinen
  const geaendert = await page.evaluate(async () => {
    const data = await fetch('/api/data?year=' + new Date().getFullYear()).then((r) => r.json());
    const m = data.members.find((x) => !x.left_on);
    return { id: m.id, name: m.name };
  });
  await page.click('[data-page=members]');
  await page.waitForSelector(`main [data-member="${geaendert.id}"]`);
  await page.click(`main [data-member="${geaendert.id}"]`);
  await page.waitForSelector('#modal .akte-head');
  await page.click('#modal [data-edit]');
  await page.waitForSelector('#modal [name=city]');
  await page.fill('#modal [name=city]', 'Teststadt');
  await page.click('#modal form button[type=submit]');
  check((await toast()).length > 0, 'Mitglied geändert (Ort)');
  await page.keyboard.press('Escape');
  await page.click(`main [data-member="${geaendert.id}"]`);
  check(await page.waitForSelector('#modal [data-kenntnis-hinweis]', { timeout: 6000 }).then(() => true, () => false), 'Akte: Hinweis „Änderung wartet auf Kenntnisnahme“');
  await page.click('#modal [data-kenntnis]');
  await page.waitForSelector('.kn-page');
  await page.click('[data-page=kenntnis]');
  await page.waitForSelector('.kn-page .kn-zeile');
  const zeile = page.locator('.kn-page .kn-zeile', { hasText: geaendert.name }).first();
  await zeile.locator('.kn-wahl').click();
  check(await page.locator('.kn-page .kn-felder', { hasText: 'Teststadt' }).count() === 1 && await page.locator('.kn-page .kn-felder s').count() >= 1,
    'Zur Kenntnis: Vorher durchgestrichen, Jetzt daneben');
  await shot('49c-zur-kenntnis-vorher-jetzt');
  const kJetzt = await kOffen();
  await page.locator('.kn-page .kn-detail [data-ab]').click();
  await toast();   // die Meldung kommt nach dem Neuladen: die Seite zeigt jetzt den neuen Stand
  check(await kOffen() === kJetzt - 1, 'Zur Kenntnis: abgehakt');
  await page.waitForSelector('.kn-page [data-ansicht=abgehakt]');
  await page.click('.kn-page [data-ansicht=abgehakt]');
  check(await page.locator('.kn-page .kn-zeile').count() >= 1 && (await page.locator('.kn-page .kn-status').textContent()).includes('Abgehakt von'), 'Zur Kenntnis: Ansicht „Abgehakt“');
  await page.click('.kn-page [data-akte]');
  await page.waitForSelector('#modal .akte-head');
  await page.click('#modal [data-tab=verlauf]');
  check(await page.waitForFunction(() => (document.querySelector('#modal [data-tab-body]')?.textContent || '').includes('Änderung zur Kenntnis genommen'), null, { timeout: 6000 }).then(() => true, () => false),
    'Akte: Abhaken steht im Verlauf des Mitglieds');
  await page.keyboard.press('Escape');
  await page.click('.kn-page [data-ansicht=offen]');
  await page.click('[data-page=mv-overview]');
  await page.waitForSelector('.mu-page .ck-wochen');
  await clearToast();   // „Zur Kenntnis genommen.“ steht sonst noch da, wenn ein späterer Schritt die nächste Meldung liest
  const todo = page.locator('.mu-page [data-list]');
  check(await todo.count() >= 1, 'Überblick: Zu tun');
  const listId = await todo.first().getAttribute('data-list');
  await todo.first().click();
  check(await page.waitForFunction((id) => document.querySelector(`main [data-liste="${id}"]`)?.getAttribute('aria-selected') === 'true', listId, { timeout: 5000 })
    .then(() => true, () => false), 'Zu tun öffnet die passende Liste');
  await page.click('main [data-liste=alle]');
  await page.check('main [data-check-all]');
  check((await page.locator('main .ml-bar').textContent()).includes('ausgewählt'), 'Auswahl: Leiste mit Serienaktionen');
  await shot('50-mitglieder-auswahl');
  const [listCsv] = await Promise.all([page.waitForEvent('download'), page.click('main .ml-bar [data-csv]')]);
  check(listCsv.suggestedFilename().startsWith('Mitgliederliste-') && readFileSync(await listCsv.path(), 'utf8').includes('Mitgliedsnummer;Anrede'), 'Auswahl als CSV');
  const [labels] = await Promise.all([page.waitForEvent('download'), page.click('main .ml-bar [data-labels]')]);
  check(readFileSync(await labels.path()).subarray(0, 4).toString() === '%PDF', 'Adressetiketten als PDF');
  await page.click('main .ml-bar [data-letter]');
  await page.fill('#letter-form [name=betreff]', 'Einladung zum Test');
  await page.fill('#letter-form [name=text]', 'Erster Absatz.\n\nZweiter Absatz.');
  const [letters] = await Promise.all([page.waitForEvent('download'), page.click('#letter-form button[type=submit]')]);
  check(letters.suggestedFilename().startsWith('Anschreiben-') && readFileSync(await letters.path()).subarray(0, 4).toString() === '%PDF', 'Anschreiben als PDF');
  await page.click('main .ml-bar [data-unpick]');
  check(await page.locator('main .ml-bar').count() === 0, 'Auswahl aufheben');
  await page.click('main [data-save-view]');
  await page.fill('#view-form [name=name]', 'Meine Testansicht');
  await page.click('#view-form button[type=submit]');
  check(await page.locator('main [data-saved]').count() === 1, 'Ansicht gespeichert');
  await page.click('main [data-delete-view]');
  check(await page.locator('main [data-saved]').count() === 0, 'Ansicht gelöscht');
  await page.click('main [data-liste=aktiv]');
  await page.locator('main [data-member]').first().click();
  await page.waitForSelector('#modal .akte-head');
  await page.click('#modal [data-tab=ueberblick]');
  await page.fill('#modal [data-note] textarea', 'Rückruf vereinbart (Test)');
  await page.click('#modal [data-note] button[type=submit]');
  check((await toast()).includes('Notiz gespeichert'), 'Akte: Notiz speichern');
  await page.waitForSelector('#modal [data-tab=verlauf]');
  await page.click('#modal [data-tab=verlauf]');
  check((await page.locator('#modal .akte-history').textContent()).includes('Notiz geändert'), 'Akte: Verlauf aus dem Protokoll');
  await page.click('#modal [data-tab=angaben]');
  check((await page.locator('#modal .akte-all').textContent()).includes('Mitgliedsnummer'), 'Akte: alle Angaben');
  await shot('51-mitgliederakte');
  await dialogClose();
  await page.click('[data-page=regelwerk]');
  await page.waitForSelector('.rw-page .rw-row');
  check(await page.locator('.rw-page .rw-row').count() >= 10 && (await page.locator('.rw-page').textContent()).includes('Satzung § 49 Abs. 1'), 'Regelwerk mit Quellen');
  await page.click('.rw-page [data-bereich=wahlen]');
  check(await page.locator('.rw-page .rw-row').count() === 2, 'Regelwerk: Filter nach Bereich');
  await page.fill('#rw-search', 'Altersgrenze');
  check(await page.locator('.rw-page .rw-row').count() === 0 && (await page.locator('.rw-page').textContent()).includes('Keine Regel gefunden'), 'Regelwerk: Suche im Bereich');
  await page.click('.rw-page [data-bereich=""]');
  check(await page.locator('.rw-page .rw-row').count() === 1, 'Regelwerk: Suche über alle Bereiche');
  await page.fill('#rw-search', '');
  await shot('52-regelwerk');

  // 0.45: doppelte Mitglieder finden, Excel je Kreisverband
  const created = await page.evaluate(async () => {
    const { csrf } = await (await fetch('/api/status')).json();
    const m = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.find((x) => x.last_name === 'Musterfrau');
    const r = await fetch('/api/member', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ number: 'D-1', first_name: m.first_name, last_name: 'Musterfrau', birth: m.birth, joined: m.joined, kv: m.kv,
        street: 'Doppelweg 3', zip: '20095', city: 'Hamburg' }) });
    return r.status;
  });
  check(created === 200, 'Zweites Mitglied mit gleichem Namen und Geburtsdatum angelegt');
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=mv-overview]');
  await page.waitForSelector('.mu-page [data-doubles]');
  check((await page.locator('.mu-page [data-doubles]').textContent()).includes('Mögliche Doppelte'), 'Überblick: mögliche Doppelte unter Zu tun');
  await page.click('.mu-page [data-doubles]');
  await page.waitForSelector('#modal .dp-group');
  check(await page.locator('#modal .dp-group tr[data-akte]').count() === 2 && (await page.locator('#modal .dp-group').textContent()).includes('gleicher Name und Geburtsdatum'),
    'Doppelte: Gruppe mit beiden Mitgliedern und Grund');
  await shot('53-doppelte');
  await page.locator('#modal .dp-group tr[data-akte]').first().click();
  await page.waitForSelector('#modal .akte-head');
  await page.click('#modal [data-back]');
  await page.waitForSelector('#modal .dp-group');
  check(true, 'Doppelte: Akte öffnen und zurück');
  await page.click('#modal .dp-group [data-nein]');
  await page.waitForSelector('#preview[open] [data-ok]');                       // Rückfrage: gilt dauerhaft für die ganze Gruppe
  await page.click('#preview [data-ok]');
  check((await toast()).includes('kein Duplikat'), 'Doppelte: kein Duplikat bestätigt');
  check(await page.waitForFunction(() => (document.querySelector('#modal [data-doppelte]')?.textContent || '').includes('Keine möglichen Doppelten'), null, { timeout: 5000 })
    .then(() => true, () => false), 'Doppelte: Gruppe danach ausgeblendet');
  // 0.47: zusammenführen – ein drittes Exemplar geht nach Vorschau im ersten auf
  const twin = await page.evaluate(async () => {
    const { csrf } = await (await fetch('/api/status')).json();
    const m = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.find((x) => x.last_name === 'Musterfrau');
    const r = await fetch('/api/member', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ number: 'D-2', first_name: m.first_name, last_name: 'Musterfrau', birth: m.birth, joined: m.joined, kv: m.kv,
        street: 'Doppelweg 5', zip: '20095', city: 'Hamburg', mobile: '0151 00000099' }) });
    return { keep: m.id, drop: (await r.json()).id };
  });
  await dialogClose();
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=mv-overview]');
  await page.click('.mu-page [data-doubles]');
  await page.waitForSelector('#modal .dp-group [data-merge]');
  await page.click('#modal .dp-group [data-merge]');
  await page.waitForSelector('#modal [data-merge-form]');
  await page.selectOption('#modal [name=keep]', String(twin.keep));
  await page.selectOption('#modal [name=drop]', String(twin.drop));
  check(await page.waitForFunction(() => (document.querySelector('#modal [data-merge-preview]')?.textContent || '').includes('D-2) wird gelöscht')
    && !document.querySelector('#modal [data-merge-ok]').disabled, null, { timeout: 5000 }).then(() => true, () => false), 'Zusammenführen: Vorschau, wer bleibt und wer gelöscht wird');
  check((await page.locator('#modal [data-merge-preview]').textContent()).includes('Handy privat'), 'Zusammenführen: fehlende Angaben werden ergänzt');
  await shot('54-zusammenfuehren');
  await page.click('#modal [data-merge-ok]');
  check((await toast()).includes('Zusammengeführt'), 'Zusammenführen: ausgeführt, Sicherung vorher');
  check(await page.waitForFunction(() => (document.querySelector('#modal [data-doppelte]')?.textContent || '').includes('Keine möglichen Doppelten'), null, { timeout: 5000 })
    .then(() => true, () => false), 'Zusammenführen: Gruppe danach weg');
  check(await page.evaluate(async (id) => !(await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.some((m) => m.id === id), twin.drop),
    'Zusammenführen: das zweite Mitglied ist gelöscht');
  await dialogClose();
  await page.click('[data-page=members]');
  await page.click('main [data-liste=aktiv]');
  await page.check('main [data-check-all]');
  const [excel] = await Promise.all([page.waitForEvent('download'), page.click('main .ml-bar [data-excel]')]);
  check(/\.(zip|xlsx)$/.test(excel.suggestedFilename()) && readFileSync(await excel.path()).subarray(0, 2).toString() === 'PK', 'Auswahl als Excel je Kreisverband (mehrere als ZIP)');
  await page.click('main .ml-bar [data-unpick]');

  // 0.61: Austritte aus einer Datei abgleichen – Treffer ansehen, einen abwählen, nur der Rest wird eingetragen
  const auIds = await page.evaluate(async () => {
    const { csrf } = await (await fetch('/api/status')).json();
    const add = async (number, first) => (await (await fetch('/api/member', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ number, first_name: first, last_name: 'Austrittsprobe', birth: '2001-03-04', joined: '2022-01-01', kv: '5100',
        street: 'Abschiedsweg 1', zip: '20095', city: 'Hamburg' }) })).json()).id;
    return [await add('AU-1', 'Erika'), await add('AU-2', 'Jonas')];
  });
  writeFileSync(join(base, 'austritte.csv'), 'Mitgliedsnummer;Anrede;Titel;Vorname;Nachname;Austrittsdatum;Inaktiv_Ab;Kontostand\n'
    + 'AU-1;Frau;;Erika;Austrittsprobe;31.12.2025;;0\nAU-2;Herr;;Jonas;Austrittsprobe;31.12.2025;;0\nZZ-404;Herr;;Niemand;Unbekannt;31.12.2024;;0\n'
    + 'AU-2;Herr;;Jonas;Austrittsprobe;31.01.2026;;0\nAU-2;Herr;;Jonas;Austrittsprobe;;01.02.2026;0\n');
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=members]');
  await page.waitForSelector('main [data-austritte]');
  await page.click('main [data-austritte]');
  await page.setInputFiles('#austritte-file', join(base, 'austritte.csv'));
  await page.waitForSelector('#austritte-confirm');
  const auZahlen = await page.locator('#modal [data-austritte-zahlen]').textContent();
  check(auZahlen.includes('2 sicher gefunden') && auZahlen.includes('1 nicht im Programm') && auZahlen.includes('1 mit Fehler')
    && await page.locator('#modal .austritte-check:checked').count() === 2 && await page.locator('#modal tr[data-state=fehler] .austritte-check').isDisabled()
    && (await page.locator('#modal [data-austritte-fehlt]').textContent()).includes('Niemand Unbekannt') && auZahlen.includes('1 ohne Austrittsdatum')
    && (await page.inputValue('#austritte-grund')).startsWith('laut Austrittsliste vom ')
    && (await page.locator('#austritte-confirm').textContent()).trim() === '2 Austritte eintragen', 'Austritte abgleichen: Vorschau mit Treffern, ohne Treffer und Fehler');
  await shot('54-austritte-abgleichen');
  await page.locator('#modal tr', { hasText: 'Jonas Austrittsprobe' }).first().locator('.austritte-check').uncheck();
  check((await page.locator('#austritte-confirm').textContent()).trim() === '1 Austritt eintragen', 'Austritte abgleichen: einzelner Treffer abgewählt');
  await clearToast();
  await page.click('#austritte-confirm');
  check((await toast()).includes('1 Austritt eingetragen'), 'Austritte abgleichen: Auswahl eingetragen');
  const auDanach = await page.evaluate(async (ids) => {
    const { csrf } = await (await fetch('/api/status')).json();
    const members = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members;
    const left = ids.map((id) => members.find((m) => m.id === id)?.left_on || null);
    const weg = [];   // die beiden Probe-Mitglieder wieder löschen: die folgenden Abläufe zählen Mitglieder
    for (const id of ids) weg.push((await fetch('/api/member-delete', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ id, arrears_ok: true }) })).status);
    return { left, weg };
  }, auIds);
  check(auDanach.left[0] === '2025-12-31' && auDanach.left[1] === null && auDanach.weg.every((x) => x === 200), 'Austritte abgleichen: nur das gewählte Mitglied ist ausgetreten');
  await page.reload();
  await page.waitForSelector('.sidebar');
  // 0.68: wer gar nicht im Programm steht, wird mit allen Angaben der Datei als ausgetretenes Mitglied angelegt
  writeFileSync(join(base, 'austritte-voll.csv'), 'Mitgliedsnummer;Anrede;Vorname;Nachname;Straße;PLZ;Ort;Geburtsdatum;Eintrittsdatum;Kreisverband;Austrittsdatum;E-Mail\n'
    + 'AU-NEU;Frau;Ella;Ehemalig;Altweg 3;20095;Hamburg;05.06.1998;01.03.2019;5100;31.12.2025;ella@example.org\n');
  await page.click('[data-page=members]');
  await page.waitForSelector('main [data-austritte]');
  await page.click('main [data-austritte]');
  await page.setInputFiles('#austritte-file', join(base, 'austritte-voll.csv'));
  await page.waitForSelector('#austritte-confirm');
  const neuZeile = page.locator('#modal tr[data-state=anlegen]');
  check(await neuZeile.count() === 1 && await neuZeile.locator('.austritte-check').isChecked() && (await neuZeile.textContent()).includes('wird angelegt')
    && (await page.locator('#modal [data-austritte-zahlen]').textContent()).includes('1 neu anzulegen'), 'Austritte abgleichen: Unbekannte werden zum Anlegen angeboten');
  await shot('54b-austritte-neu-anlegen');
  await clearToast();
  await page.click('#austritte-confirm');
  check((await toast()).includes('1 Ausgetretener neu angelegt'), 'Austritte abgleichen: Ausgetretene neu angelegt');
  const neuDanach = await page.evaluate(async () => {
    const { csrf } = await (await fetch('/api/status')).json();
    const m = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.find((x) => x.number === 'AU-NEU');
    const weg = m && (await fetch('/api/member-delete', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify({ id: m.id, arrears_ok: true }) })).status;
    return m && { left: m.left_on, kv: m.kv, name: m.name, weg };
  });
  check(neuDanach && neuDanach.left === '2025-12-31' && neuDanach.kv === '5100' && neuDanach.name === 'Ella Ehemalig' && neuDanach.weg === 200,
    'Austritte abgleichen: angelegtes Mitglied mit Austritt und Kreisverband (danach wieder gelöscht)');
  await page.reload();
  await page.waitForSelector('.sidebar');

  // 0.29: Auswertung der Mitgliederdaten; 0.54: ein Blatt mit Abschnitten, jeder beginnt mit einer Aussage aus den Zahlen
  await page.click('[data-page=auswertung]');
  await page.waitForSelector('.aw-page .blatt');
  const awTeile = ['bestand', 'struktur', 'gliederung', 'dichte', 'bindung', 'listen'];
  check(await page.evaluate((teile) => teile.every((t) => document.querySelector(`.aw-page .blatt > #aw-${t}`)?.getClientRects().length), awTeile)
    && await page.locator('.aw-page .blatt').count() === 1, 'Auswertung: ein Blatt mit Bestand, Struktur, Gliederung, Dichte, Bindung und Listen');
  check(/^\d[\d.]* Mitglied/.test(await page.locator('#aw-t-bestand').textContent())
    && await page.evaluate(() => [...document.querySelectorAll('.aw-page .blatt-aussage')].every((h) => h.textContent.trim().endsWith('.'))), 'Auswertung: jeder Abschnitt beginnt mit einer Aussage');
  check(await page.locator('.aw-page .aw-sprung [data-sprung]').count() === awTeile.length, 'Auswertung: Sprungmenü zu allen Abschnitten');
  // die Aussagen müssen für jede Datenlage stimmen: leer, Gleichstand, Rückgang, kein eindeutiger Erster, zu kleine Gruppen
  const awSaetze = await page.evaluate(async () => {
    const m = await import('/js/views/auswertung.js');
    const r = (active, ends) => ({ stichtag: '2026-06-15', cards: { active }, development: ends.map((end, i) => ({ year: 2026 - ends.length + 1 + i, end })) });
    const kv = (...n) => ({ cards: { active: n.reduce((a, b) => a + b, 0) }, ov_rows: [], kv_rows: n.map((active, i) => ({ name: `KV${i}`, code: String(i), active })) });
    return [m.aussageBestand(r(0, [0])), m.aussageBestand(r(5, [5])), m.aussageBestand(r(5, [5, 5])), m.aussageBestand(r(7, [5, 7])), m.aussageBestand(r(1, [3, 1])),
      m.aussageGliederung(kv(5, 3, 2)), m.aussageGliederung(kv(5, 2, 2)), m.aussageGliederung(kv(3, 3, 2)), m.aussageGliederung(kv(4)), m.aussageGliederung(kv(0, 0, 0)),
      m.aussageStruktur({ cards: { active: 3 }, ages: [{ label: '16–17', count: 2 }, { label: '18–20', count: 1 }] }), m.aussageStruktur({ cards: { active: 2 }, ages: [{ label: 'a', count: 1 }, { label: 'b', count: 1 }] }),
      m.aussageStruktur({ cards: { active: 2 }, ages: [{ label: 'a', count: 0 }] }),
      m.aussageBindung({ cohorts: [{ year: 2024, joined: 10, kept: [0.8] }, { year: 2025, joined: 2, kept: [] }] }), m.aussageBindung({ cohorts: [{ year: 2024, joined: 2, kept: [null] }] }),
      m.aussageDichte([{ name: 'A', n: 2 }, { name: 'B', n: 1 }, { name: 'C', n: 0 }]), m.aussageDichte([{ name: 'A', n: 1 }, { name: 'B', n: 1 }]), m.aussageDichte([{ name: 'A', n: 0 }])].map((t) => t.replaceAll('⁠', ''));
  });
  const awErwartet = ['Keine Mitglieder in dieser Auswahl.', '5 Mitglieder am 15.6.2026.', '5 Mitglieder, so viele wie Ende 2025.', '7 Mitglieder, 2 mehr als Ende 2025.', '1 Mitglied, 2 weniger als Ende 2025.',
    'KV0 und KV1 stellen 80 % der Mitglieder.', 'KV0 stellt 56 % der Mitglieder.', 'Die Kreisverbände im Vergleich.', 'KV0 hat 4 Mitglieder.', 'Keine Mitglieder in dieser Auswahl.',
    'Am stärksten ist die Altersgruppe 16–17 mit 2 von 3 Mitgliedern.', 'Mehrere Altersgruppen sind gleich stark besetzt.', 'Für diese Auswahl sind keine Geburtsdaten eingetragen.',
    'Von 10 Eintritten 2024 waren nach einem Jahr noch 80 % Mitglied.', 'Für eine Aussage zur Bindung gibt es noch zu wenige Eintritte.',
    'In 2 von 3 Stadtteilen wohnen Mitglieder, die meisten in A.', 'In 2 von 2 Stadtteilen wohnen Mitglieder.', 'Kein Mitglied dieser Auswahl ist einem Stadtteil zugeordnet.'];
  check(JSON.stringify(awSaetze) === JSON.stringify(awErwartet), `Auswertung: Aussagen stimmen für jede Datenlage ${awSaetze.filter((t, i) => t !== awErwartet[i]).join(' | ')}`);
  await page.click('.aw-page .aw-sprung [data-sprung=bindung]');
  check(await page.waitForFunction(() => { const r = document.querySelector('#aw-bindung').getBoundingClientRect(); return r.top < innerHeight && r.bottom > 0; }, null, { timeout: 5000 }).then(() => true, () => false),
    'Auswertung: Sprungmenü führt zum Abschnitt');
  check(await page.locator('.aw-page .aw-vgl tbody tr').count() === 8 && (await page.locator('.aw-page .aw-vgl').textContent()).includes('Frauenanteil')
    && (await page.locator('.aw-page .aw-vgl thead').textContent()).includes(String(new Date().getFullYear() - 1)), 'Auswertung: Vergleich mit dem Vorjahr (Wert heute, vor einem Jahr, Änderung)');
  // Diagramme: jeder Wert steht als Text da (ohne Zeigen lesbar), jedes Diagramm hat eine Beschreibung, nichts läuft auf dem Handy über
  check(await page.locator('.aw-page .aw-pyr:not(.kopf)').count() === 7 && (await page.locator('.aw-page .aw-pyramide').textContent()).includes('35 und älter'),
    'Auswertung: Alterspyramide nach Geschlecht');
  check(await page.locator('.aw-page .aw-verlauf').count() === 2 && await page.locator('.aw-page .aw-plot polyline').count() === 1
    && await page.locator('.aw-page .aw-verlauf').last().locator('.aw-saeulen li').count() === 12, 'Auswertung: Bestand als Linie, Ein-/Austritte je Jahr und je Monat');
  check(await page.evaluate(() => [...document.querySelectorAll('.aw-page .aw-saeulen li:not(.leer), .aw-page .aw-punkte li, .aw-page .aw-pyr:not(.kopf), .aw-page .aw-reihen li')]
    .every((e) => /\d/.test(e.textContent) && e.title)), 'Auswertung: jedes Diagramm nennt seine Zahlen als Text und im Hinweis');
  check(await page.evaluate(() => { const d = [...document.querySelectorAll('.aw-page [role=img]')]; return d.length >= 4 && d.every((e) => (e.getAttribute('aria-label') || '').length > 20); }),
    'Auswertung: Diagramme mit Beschreibung für Vorleseprogramme');
  check(await page.locator('.aw-page .aw-stapel').count() === 1 && (await page.locator('#aw-struktur').textContent()).includes('Mitgliedsdauer'), 'Auswertung: Frauenanteil mit gestapeltem Balken, Mitgliedsdauer');
  check(await page.locator('.aw-page .aw-kohorten tbody tr').count() === 7 && (await page.locator('#aw-bindung').textContent()).includes('Altersgrenze in den nächsten Jahren')
    && (await page.locator('#aw-bindung').textContent()).includes('mit eingetragenem Werber'), 'Auswertung: Bindung mit Kohorten, Austritten nach Dauer, Altersgrenze und Werbung');
  // Gliederung: Sichten umschalten, ohne die Seite neu zu laden
  check(await page.locator('.aw-page table.aw-kv .aw-skala .aw-pt, .aw-page table.aw-kv .aw-skala .wert').count() >= 2 && (await page.locator('.aw-page table.aw-kv').textContent()).includes('Daten vollständig'),
    'Auswertung: Kreisverbände im Vergleich (Frauenanteil auf der Skala, Daten vollständig)');
  await page.click('.aw-page [data-sicht=erreichbar]');
  check((await page.locator('.aw-page table.aw-kv thead').textContent()).includes('Mit SEPA-Mandat') && await page.locator('.aw-page [data-sicht=erreichbar][aria-pressed=true]').count() === 1
    && await page.evaluate(() => document.activeElement?.dataset.sicht === 'erreichbar'), 'Auswertung: Sicht „Erreichbarkeit“ (Knopf bleibt im Fokus)');
  await page.click('.aw-page [data-sicht=beitrag]');
  check((await page.locator('.aw-page table.aw-kv thead').textContent()).includes('Beitrag Soll') && await page.locator('.aw-page [data-op-kv]').count() >= 1, 'Auswertung: Sicht „Beitrag“ mit OP-Liste je Kreisverband (nur mit Buchhaltung)');
  await page.click('.aw-page [data-sicht=ov]');
  check(await page.locator('.aw-page table.aw-ov tbody tr').count() >= 1 && (await page.locator('.aw-page table.aw-ov thead').textContent()).includes('unter 18'), 'Auswertung: Sicht „Ortsverbände“ mit Altersschwerpunkt');
  // Dichte: ohne amtliche Adressdaten ein ruhiger Hinweis statt der Karte (die Karte selbst prüft der Durchlauf nach dem Laden der Adressdaten)
  check(await page.waitForFunction(() => document.querySelector('#aw-dichte [data-zur-karte]'), null, { timeout: 8000 }).then(() => true, () => false)
    && (await page.locator('#aw-t-dichte').textContent()).includes('Adressdaten') && await page.locator('#aw-dichte svg').count() === 0, 'Auswertung: Dichte ohne Adressdaten zeigt einen Hinweis statt der Karte');
  await page.setViewportSize({ width: 390, height: 844 });
  // erst prüfen, wenn main.js auf die kompakte Ansicht umgeschaltet hat (sonst misst man noch die Seitenleiste daneben – in der CI gescheitert)
  await page.waitForFunction(() => document.documentElement.classList.contains('compact'));
  const awFits = () => page.evaluate(() => {   // nichts ragt über den Bildschirm oder aus seinem Abschnitt (Tabellen haben eigene Rahmen)
    const out = [...document.querySelectorAll('.aw-page .blatt-teil *')].filter((e) => !e.closest('.tablewrap, .sr-only, svg') && e.getClientRects().length).filter((e) => {
      const box = e.closest('.blatt-teil').getBoundingClientRect(), r = e.getBoundingClientRect();
      return r.right > box.right + 0.5 || r.left < box.left - 0.5 || (!e.children.length && getComputedStyle(e).display !== 'inline' && e.scrollWidth > e.clientWidth + 1);
    }).map((e) => `${e.tagName.toLowerCase()}.${e.className} „${e.textContent.trim().slice(0, 20)}“`);
    return { ok: document.documentElement.scrollWidth <= window.innerWidth && !out.length, out: out.slice(0, 5) };
  });
  let fits = await awFits();
  check(fits.ok, `Auswertung: Handy (390 px) ohne seitliches Scrollen ${fits.out.join(' | ')}`);
  const awKarten = () => page.evaluate(() => [...document.querySelectorAll('.aw-page table.aw-karten, .aw-page table.aw-vgl')].every((t) => { const w = t.closest('.tablewrap'); return w.scrollWidth <= w.clientWidth; }));
  check(await awKarten(), 'Auswertung: Ortsverbände und Vergleich auf dem Handy ohne Scrollen in der Tabelle');
  await page.click('.aw-page [data-sicht=struktur]');
  check(await awKarten() && (await awFits()).ok, 'Auswertung: Kreisverbände auf dem Handy als Blöcke ohne Scrollen');
  const wide = await page.addStyleTag({ content: '* { font-family: "DejaVu Sans", Verdana, sans-serif !important; letter-spacing: .06em; }' });   // Geräte mit breiterer Schrift
  await page.waitForTimeout(300);
  fits = await awFits();
  check(fits.ok, `Auswertung: Handy (390 px) auch mit breiter Schrift ohne Überlauf ${fits.out.join(' | ')}`);
  await wide.evaluate((e) => e.remove());
  await page.evaluate(() => window.scrollTo(0, 0));
  await page.locator('.aw-page h1').scrollIntoViewIfNeeded();
  await shot('38-auswertung-handy');
  await page.locator('#aw-gliederung').scrollIntoViewIfNeeded();
  await shot('38-auswertung-handy-gliederung');
  await page.setViewportSize({ width: 1440, height: 900 });
  const awPdf = await page.evaluate(async () => (await fetch(document.querySelector('.aw-page a[href^="/api/auswertung.pdf"]').href)).headers.get('content-type'));
  check(awPdf === 'application/pdf', 'Auswertung als PDF');
  await page.locator('.aw-page h1').scrollIntoViewIfNeeded();
  await shot('38-auswertung');
  for (const t of ['struktur', 'gliederung', 'bindung', 'listen']) {
    await page.evaluate((id) => document.querySelector(`#aw-${id}`).scrollIntoView({ block: 'start' }), t);
    await shot(`38-auswertung-${t}`);
  }
  await page.click('[data-list=gaps]');
  check(await page.locator('.aw-page [data-gap]').count() === 5, 'Datenlücken nach Art');
  await page.selectOption('#aw-kv', { index: 1 });
  await page.waitForFunction(() => document.querySelector('.aw-page .eyebrow')?.textContent && !document.querySelector('.aw-page .eyebrow').textContent.includes('alle Kreisverbände'), null, { timeout: 5000 }).catch(() => {});
  check(!(await page.locator('.aw-page .eyebrow').textContent()).includes('alle Kreisverbände'), 'Auswertung je Kreisverband');
  check(await page.locator('.aw-page .blatt-aussage').count() >= 5 && await page.locator('.aw-page table.aw-kv tfoot tr').count() === 0, 'Auswertung je Kreisverband: Aussagen bleiben, keine Summenzeile für eine einzelne Zeile');
  await page.click('.aw-page [data-op]');
  await page.waitForSelector('main [data-op] .toolbar');
  check(await page.waitForFunction(() => document.querySelectorAll('main .toolbar a[href^="/api/op-liste.pdf?kv=5"]').length === 1, null, { timeout: 5000 }).then(() => true, () => false),
    'OP-Liste aus der Auswertung für den Kreisverband (Buchhaltung → Offene Posten)');
  await page.selectOption('main [data-op] [data-kv]', '');

  // Kasse (0.25): Anfangsbestand, Ausgabe erfassen und wie einen Kontoumsatz verbuchen, Geldtransit, Kassenbuch
  await page.click('[data-page=cash]');
  check((await page.locator('main .notice').first().textContent()).includes('noch nicht eingerichtet'), 'Kasse ohne Anfangsbestand');
  await page.click('[data-opening]');
  await page.fill('#cash-opening input[name=amount]', '100');
  await page.click('#cash-opening button[type=submit]');
  check((await toast()).includes('Anfangsbestand'), 'Anfangsbestand der Kasse');
  // 0.81: Kassenbeleg mit zwei Belegen; im Buchungsplatz die Vorschau öffnen und den weiteren Beleg entfernen – die begonnene Kontierung bleibt
  execFileSync('python3', ['-c', `from reportlab.pdfgen import canvas; c = canvas.Canvas(${JSON.stringify(join(base, 'quittung-porto.pdf'))}, pagesize=(420, 595))
c.setFont('Helvetica-Bold', 16); c.drawString(48, 520, 'Quittung'); c.setFont('Helvetica', 12)
for i, t in enumerate(['Porto Testbrief', 'Betrag: 12,50 EUR bar', 'Erfundener Beleg zum Testen']): c.drawString(48, 480 - 22 * i, t)
c.save()`]);
  writeFileSync(join(base, 'briefmarken.png'), blank);
  writeFileSync(join(base, 'auszahlung.pdf'), '%PDF-1.4 erfundener Auszahlungsbeleg');
  await page.click('[data-new-cash]');
  await page.fill('#cash-form input[name=amount]', '12,50');
  await page.fill('#cash-form input[name=text]', 'Porto Testbrief');
  await page.setInputFiles('#cash-form .beleg-feld input', [join(base, 'quittung-porto.pdf'), join(base, 'briefmarken.png')]);
  check(await page.locator('#cash-form .beleg-feld li').count() === 2, 'Kassenbeleg: zwei Belege gewählt');
  await shot('37a-kassenbeleg-belege');
  await page.click('#cash-form button[type=submit]');
  const kassenbelegErfasst = await toast();
  check(kassenbelegErfasst.includes('jetzt verbuchen') && !kassenbelegErfasst.includes('Nicht angeheftet'), 'Kassenbeleg mit zwei Belegen erfasst');
  await page.waitForSelector('#book-form');
  await pick('.part [data-account]', '4220');
  check((await page.locator('main .detail [data-belege]').textContent()).includes('2 Belege'), 'Buchungsplatz: Knopf „2 Belege“ am Kassenbeleg');
  await shot('37b-kassenbeleg-buchungsplatz');
  await page.click('main .detail [data-belege]');
  const kasseVorschau = await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false);
  check(kasseVorschau && await page.locator('#preview .vs-blatt').count() === 2 && /K-\d{4}-0001/.test(await page.locator('#preview .vs-zusatz').textContent()),
    'Vorschau zeigt beide Belege des Kassenbelegs, im Kopf die Belegnummer');
  await shot('37c-kassenbeleg-vorschau');
  if (kasseVorschau) {
    await page.click('#preview [data-vs-weg="1"]');
    await page.click('#preview [data-vs="loeschen"]');
    check((await toast()).includes('Beleg entfernt') && await page.locator('#preview .vs-blatt').count() === 1
      && await page.locator('#preview [data-vs-weg]').count() === 0, 'Weiteren Beleg entfernt, der erste lässt sich nicht entfernen');
    await page.keyboard.press('Escape');
  }
  check((await page.locator('main .detail [data-belege]').textContent()).includes('1 Beleg') && await page.locator('.part [data-account]').first().evaluate((b) => b.value) === '4220',
    'Buchungsplatz: danach „1 Beleg“, die begonnene Kontierung bleibt stehen');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Kassenbeleg wie Kontoumsatz verbucht');
  await page.click('[data-new-cash]');
  await page.check('#cash-form input[value=withdraw]');
  await page.fill('#cash-form input[name=amount]', '50');
  await page.click('#cash-form button[type=submit]');
  check((await toast()).includes('2380'), 'Geldtransit gebucht');
  await page.waitForSelector('[data-cash-csv]');
  const kbZeile = (nr) => page.locator('[data-custom] tbody tr').filter({ hasText: new RegExp(`K-\\d{4}-000${nr}`) });
  check((await kbZeile(1).first().locator('[data-belege]').textContent()).includes('1 Beleg') && await kbZeile(2).locator('[data-anheften]').count() === 1,
    'Kassenbuch: „1 Beleg“ bzw. „Beleg anheften“ je Kassenbeleg');
  const [auswahl] = await Promise.all([page.waitForEvent('filechooser'), kbZeile(2).locator('[data-anheften]').click()]);
  await auswahl.setFiles(join(base, 'auszahlung.pdf'));
  const kbAngeheftet = (await toast()).includes('Beleg angeheftet');
  const nochKassenbuch = await page.locator('[data-cash-csv]').waitFor({ timeout: 8000 }).then(() => true, () => false);   // das Kassenbuch lädt nach dem Neuzeichnen nach
  check(kbAngeheftet && nochKassenbuch && (await kbZeile(2).locator('[data-belege]').textContent()).includes('1 Beleg'), 'Kassenbuch: Beleg angeheftet, die Zeile öffnet dabei nicht den Buchungsplatz');
  await page.setViewportSize({ width: 390, height: 844 });
  await kbZeile(1).first().locator('[data-belege]').click();
  check(await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false)
    && await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, 'Handy: Vorschau des Kassenbelegs ohne seitliches Scrollen');
  await shot('37d-kassenbeleg-vorschau-handy');
  await page.keyboard.press('Escape');
  await page.click('[data-new-cash]');
  await page.setInputFiles('#cash-form .beleg-feld input', [join(base, 'quittung-porto.pdf'), join(base, 'briefmarken.png')]);
  check(await page.evaluate(() => document.getElementById('modal').scrollWidth - document.getElementById('modal').clientWidth) <= 0, 'Handy: Belegfeld im Formular ohne seitliches Scrollen');
  await shot('37e-kassenbeleg-belege-handy');
  await page.keyboard.press('Escape');
  await page.setViewportSize({ width: 1440, height: 900 });
  const cashBook = await page.locator('[data-custom]').textContent();
  check(cashBook.includes('Anfangsbestand') && cashBook.includes('137,50') && cashBook.includes('4220'), 'Kassenbuch mit Kontierung und Bestand');
  check((await page.locator('main .cards').textContent()).includes('Geldtransit'), 'Kennzahlen der Kasse');
  await shot('38-kassenbuch');
  const cashPdf = await page.evaluate(async () => (await fetch(document.querySelector('a[href^="/api/kasse.pdf"]').href)).headers.get('content-type'));
  check(cashPdf === 'application/pdf', 'Kassenbuch als PDF');

  // Weitere Kasse der Art Bargeld (0.60): Handkasse einrichten, Beleg erfassen und verbuchen, Umbuchung auf die Bank über 2380, eigenes Kassenbuch, zurück zur Bargeldkasse
  check(await page.locator('main [data-kasse]').count() === 0, 'Eine Kasse: kein Umschalter');
  await page.click('[data-add-kasse]');
  check(await page.inputValue('#cash-add input[name=account]') === '1430', 'Weitere Kasse: freies Konto vorgeschlagen');
  await page.fill('#cash-add input[name=name]', 'Handkasse');
  check(await page.locator('#cash-add input[name=art]:checked').count() === 0, 'Weitere Kasse: Art ist bewusst zu wählen');
  await page.check('#cash-add input[name=art][value=bar]');
  await page.fill('#cash-add input[name=account]', '1420');
  await page.fill('#cash-add input[name=prefix]', 'hk');
  await page.fill('#cash-add input[name=amount]', '40');
  await page.click('#cash-add button[type=submit]');
  check((await toast()).includes('1420 gibt es schon'), 'Weitere Kasse: vorhandenes Konto abgewiesen');
  await page.fill('#cash-add input[name=account]', '1430');
  await page.click('#cash-add button[type=submit]');
  check((await toast()).includes('Handkasse ist eingerichtet'), 'Weitere Kasse eingerichtet');
  check(await page.locator('main [data-kasse]').count() === 2 && (await page.locator('main [data-kasse][aria-pressed=true]').textContent()).includes('Handkasse'), 'Umschalter zeigt beide Kassen, Handkasse gewählt');
  check((await page.locator('main .cards').textContent()).includes('Bestand Handkasse heute') && (await page.locator('main .cards .card').first().textContent()).includes('40,00'), 'Handkasse mit eigenem Anfangsbestand');
  await page.click('[data-new-cash]');
  const hkForm = await page.locator('#modal').textContent();
  check(hkForm.includes('Beleg erfassen – Handkasse') && hkForm.includes('Umbuchung auf die Bank') && !hkForm.includes('Abhebung') && !hkForm.includes('Kassenbon'), 'Handkasse: Dialog nennt die Kasse, Wörter ohne Bargeld');
  await page.fill('#cash-form input[name=amount]', '1,50');
  await page.fill('#cash-form input[name=text]', 'Gebühr Handkasse');
  await page.click('#cash-form button[type=submit]');
  check(/^Handkasse: HK-\d{4}-0001 erfasst – jetzt verbuchen/.test(await toast()), 'Handkasse-Beleg mit eigenem Nummernkreis erfasst, Meldung nennt die Kasse');
  await page.waitForSelector('#book-form');
  await page.locator('.part [data-account]').first().click();
  await page.fill('#account-query', '14');
  check(!(await page.locator('#preview').textContent()).includes('Handkasse') && !(await page.locator('#preview').textContent()).includes('1400'), 'Handkasse-Beleg: Kassenkonten nicht als Kontierung wählbar');
  await page.keyboard.press('Escape');
  await pick('.part [data-account]', '4225');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Handkasse-Beleg wie Kontoumsatz verbucht');
  await page.click('[data-new-cash]');
  await page.check('#cash-form input[value=deposit]');
  await page.fill('#cash-form input[name=amount]', '20');
  await page.click('#cash-form button[type=submit]');
  check(/HK-\d{4}-0002 erfasst und auf Geldtransit 2380 gebucht/.test(await toast()), 'Handkasse: Umbuchung auf die Bank über 2380');
  await page.waitForSelector('[data-cash-csv]');
  const hkBook = await page.locator('[data-custom]').textContent();
  check(hkBook.includes('Kassenbuch Handkasse') && hkBook.includes('18,50') && hkBook.includes('4225') && hkBook.includes('2380') && hkBook.includes('auf 1430') && !/\bK-\d{4}-/.test(hkBook),
    'Kassenbuch Handkasse mit Kontierung, Umbuchung und Bestand – ohne Bargeldbelege');
  const hkJournal = await page.evaluate(async () => (await (await fetch('/api/data?year=' + new Date().getFullYear())).json()).journal.filter((j) => /Gebühr Handkasse/.test(j.description)).map((j) => j.account).sort().join());
  check(hkJournal === '1430,4225', 'Handkasse-Beleg bucht 1430 statt 1400/1420');
  const hkPdf = await page.evaluate(async () => { const r = await fetch(document.querySelector('a[href^="/api/kasse.pdf"]').href); return r.headers.get('content-type') + ' ' + r.headers.get('content-disposition'); });
  check(hkPdf.startsWith('application/pdf') && hkPdf.includes('Kassenbuch-Handkasse-1430-'), 'Kassenbuch Handkasse als PDF (Dateiname mit Konto)');
  // Geldtransit zugeordnet statt saldiert: Handkasse-Umbuchung (20) und Bargeld-Abhebung (50) haben beide noch keinen Kontoumsatz – jede Kasse zeigt ihren Posten
  const hkTransit = await page.locator('main [data-transit]').textContent();
  check(hkTransit.includes('20,00') && /1 Beleg ohne Gegenseite im Kontoauszug: HK-\d{4}-0002/.test(hkTransit) && !/\bK-\d{4}/.test(hkTransit), 'Geldtransit Handkasse: eigener offener Posten mit Belegnummer');
  await shot('38b-kasse-handkasse');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(150);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, 'Kasse mit Umschalter auf dem Handy ohne seitliches Scrollen');
  await shot('38c-kasse-handkasse-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  const gewaehlt = () => page.locator('main [data-kasse][aria-pressed=true]').textContent();
  await page.click('[data-page=overview]');
  const transitTasks = await page.locator('main').textContent();
  check(transitTasks.includes('Geldtransit 2380: Handkasse') && transitTasks.includes('Geldtransit 2380: Bargeldkasse'), 'Start: offener Geldtransit je Kasse');
  await page.click('[data-page=cash]');
  check((await gewaehlt()).includes('Handkasse'), 'Gewählte Kasse (Handkasse) bleibt beim Seitenwechsel');
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=cash]');
  check((await gewaehlt()).includes('Handkasse') && (await page.locator('main .cards').textContent()).includes('Bestand Handkasse heute'), 'Gewählte Kasse (Handkasse) bleibt nach dem Neuladen der Seite');
  await page.click('[data-opening]');
  check((await page.locator('#modal .dialog-head').textContent()).includes('Anfangsbestand Handkasse'), 'Anfangsbestand: Dialog nennt die Kasse');
  await dialogClose();
  await page.click('main [data-kasse="0"]');
  await page.click('main [data-filter=book]');   // nach dem Neuladen steht wieder die Arbeitsliste vorn
  await page.waitForSelector('[data-cash-csv]');
  const barBook = await page.locator('[data-custom]').textContent();
  check((await page.locator('main .cards').textContent()).includes('Kassenbestand heute') && barBook.includes('137,50') && !barBook.includes('HK-') && !barBook.includes('Handkasse'),
    'Zurück zur Bargeldkasse: Kassenbuch und Bestand unverändert');
  const barTransit = await page.locator('main [data-transit]').textContent();
  check(barTransit.includes('50,00') && /K-\d{4}-0002/.test(barTransit) && !barTransit.includes('HK-'), 'Geldtransit Bargeldkasse: nur der eigene Posten');
  await page.click('[data-new-cash]');
  check((await page.locator('#modal .dialog-head').textContent()).includes('Kassenbeleg erfassen – Bargeldkasse'), 'Belegdialog der Bargeldkasse nennt die Kasse');
  await dialogClose();
  await page.evaluate(() => localStorage.setItem('ju-finanzen-kasse', '99'));   // gemerkte Kasse gibt es nicht (mehr)
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=cash]');
  check((await gewaehlt()).includes('Bargeldkasse'), 'Gemerkte Kasse gibt es nicht: Bargeldkasse');
  await page.click('main [data-kasse="0"]');
  // PayPal als Konto bei einem Zahlungsdienst (0.60, Antworten Lennert Gust 23.11.2026) – ohne Geldtransit: Ausgabe erfassen (Bestand im
  // Minus, Hinweis), Abbuchung im Kontoauszug direkt auf das PayPal-Konto buchen (Bestand 0), umbenennen, stilllegen
  await page.click('[data-add-kasse]');
  check(await page.inputValue('#cash-add input[name=account]') === '1431', 'PayPal: nächstes freies Konto vorgeschlagen');
  await page.fill('#cash-add input[name=name]', 'PayPal');
  await page.check('#cash-add input[name=art][value=dienst]');
  await shot('38d-kasse-einrichten-art');
  await page.fill('#cash-add input[name=prefix]', 'pp');
  await page.fill('#cash-add input[name=amount]', '0');
  await page.click('#cash-add button[type=submit]');
  check((await toast()).includes('PayPal ist eingerichtet'), 'PayPal als Zahlungsdienst eingerichtet');
  check((await gewaehlt()).includes('PayPal') && (await page.locator('main .cards').textContent()).includes('Bestand PayPal heute') && await page.locator('main [data-transit]').count() === 0,
    'PayPal: eigene Kennzahlen, keine Kennzahl Geldtransit');
  await page.click('[data-new-cash]');
  const ppForm = await page.locator('#modal').textContent();
  check(ppForm.includes('Beleg erfassen – PayPal') && !ppForm.includes('Umbuchung') && await page.locator('#cash-form input[name=kind]').count() === 2, 'PayPal: nur Ausgabe und Einnahme, keine Umbuchung über 2380');
  await page.fill('#cash-form input[name=amount]', '12,50');
  await page.fill('#cash-form input[name=text]', 'Plakate über PayPal');
  await page.click('#cash-form button[type=submit]');
  check(/^PayPal: PP-\d{4}-0001 erfasst – jetzt verbuchen/.test(await toast()), 'PayPal: Ausgabe vor dem Einzug vom Bankkonto angenommen');
  await page.waitForSelector('#book-form');
  await pick('.part [data-account]', '4220');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'PayPal-Ausgabe verbucht');
  // Buchungsplatz der Kasse neben den neuen Kontoumsätzen (0.58): parken, Parkkonto auflösen, stornieren, ungültig – am zweiten PayPal-Beleg
  await page.click('[data-new-cash]');
  await page.fill('#cash-form input[name=amount]', '3');
  await page.fill('#cash-form input[name=text]', 'Unklare PayPal-Zahlung');
  await page.click('#cash-form button[type=submit]');
  check(/^PayPal: PP-\d{4}-0002 erfasst/.test(await toast()), 'PayPal: zweiter Beleg erfasst');
  await page.waitForSelector('#book-form');
  await page.click('#park');
  await page.fill('#park-form input', 'Beleg fehlt');
  await page.click('#park-form button[type=submit]');
  check((await toast()).includes('Parkkonto 1370'), 'PayPal-Beleg geparkt');
  await page.click('main [data-filter=parked]');
  check(await items(1) && (await page.locator('main [data-filter=parked] .n').textContent()) === '1', 'PayPal: geparkter Beleg steht unter Parkkonto 1370');
  await page.waitForSelector('#book-form');
  await pick('.part [data-account]', '4225');
  await page.click('#book-submit');
  check((await toast()).includes('aufgelöst'), 'PayPal: Parkkonto aufgelöst');
  await page.click('main [data-filter=booked]');
  await page.locator('.bank-item:has(.amount:has-text("3,00"))').click();
  check((await page.locator('main .detail .reference').textContent()).includes('Unklare PayPal-Zahlung'), 'PayPal: verbuchter Beleg mit Kontierung gewählt');
  await page.click('main [data-reverse]');
  await page.click('#modal [data-ok]');
  check((await toast()).includes('storniert') && await items(1), 'PayPal-Beleg storniert: wieder offen');
  await page.click('main [data-void]');
  await page.fill('#cash-void input[name=reason]', 'doppelt erfasst');
  await page.click('#cash-void button[type=submit]');
  check(/PP-\d{4}-0002 ist ungültig/.test(await toast()) && (await page.locator('main [data-filter=open] .n').textContent()) === '0', 'PayPal-Beleg für ungültig erklärt: zählt nicht mehr');
  const minus = await page.locator('main [data-minus]').textContent();
  check(minus.includes('Bestand im Minus') && minus.includes('12,50') && minus.includes('Konto 1431') && (await page.locator('main .cards .card').first().textContent()).includes('-12,50'),
    'PayPal: Bestand im Minus mit Hinweis auf den fehlenden Einzug');
  await shot('38e-kasse-paypal-im-minus');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(150);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, 'PayPal im Minus auf dem Handy ohne seitliches Scrollen');
  await shot('38e-kasse-paypal-im-minus-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.click('[data-page=overview]');
  check((await page.locator('main [data-bereich=bh]').textContent()).includes('PayPal: Einzug vom Bankkonto fehlt'), 'Start: Hinweis auf den fehlenden Einzug bei PayPal');
  await shot('38f-start-mit-kassen');
  const heuteDe = new Date().toLocaleDateString('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' });
  writeFileSync(join(base, 'paypal-einzug.csv'), `Datum;Betrag;Name;Verwendungszweck\n${heuteDe};-12,50;PAYPAL EUROPE;Lastschrift PP Plakate\n${heuteDe};4,00;PAYPAL EUROPE;Auszahlung PP Guthaben\n`);
  await page.click('[data-page=bank]');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'paypal-einzug.csv'));
  await page.click('#confirm-import');
  check((await toast()).includes('2 Umsätze importiert'), 'Kontoauszug mit der Abbuchung von PayPal und einer Auszahlung');
  // Der Buchungsplatz des Kontoauszugs ist die Maske „Verbuchen“ (0.58): Liste → „Offene verbuchen“ → direkt auf das PayPal-Konto
  const imMenue = async () => Number((await page.locator('.nav [data-page=bank] .count').textContent()).trim());
  const offenVorher = await imMenue();
  check(offenVorher >= 2 && (await page.locator('.ku-lage h2').textContent()) === `${offenVorher} Umsätze sind noch nicht verbucht.`, `Kontoumsätze: Zahl im Menü und Satz über der Liste stimmen (${offenVorher})`);
  await page.click('[data-verbuchen]');
  await page.waitForSelector('.vb-page #book-form');
  await page.locator('.vb-zeile:has-text("PAYPAL EUROPE"):has-text("12,50")').click();
  await page.locator('.part [data-account]').first().click();
  await page.fill('#account-query', '1431');
  check((await page.locator('#account-list').textContent()).includes('PayPal'), 'Maske „Verbuchen“: das Konto der Kasse PayPal ist wählbar');
  await page.keyboard.press('Enter');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Abbuchung im Kontoauszug direkt auf das PayPal-Konto gebucht');
  await page.locator('[data-zurueck]').first().click();
  await page.waitForSelector('.ku-page');
  const ppZeile = page.locator('.ku-zeile:has-text("Lastschrift PP Plakate")');
  await ppZeile.click();
  const ppDaten = await page.evaluate(async () => (await (await fetch('/api/data?year=' + new Date().getFullYear())).json()).bank.find((b) => /Lastschrift PP Plakate/.test(b.reference)));
  check((await ppZeile.locator('.ku-konto').textContent()).includes('1431 PayPal') && (await page.locator('.ku-gebucht').textContent()).includes('1431 PayPal')
    && (await page.locator('.ku-stand').textContent()).includes('Verbucht'), 'Kontoumsätze: der Einzug steht als zugeordnet mit Konto und Namen der Kasse');
  check(ppDaten.state === 'booked' && ppDaten.ohne_beleg === false && (await ppZeile.locator('.ku-beleg').textContent()).trim() === '',   // die Kennzahl zählt ab 0.64 das ganze Jahr
    'Umbuchung auf das Konto der Kasse zählt nicht als Ausgabe ohne Beleg');
  check(await imMenue() === offenVorher - 1 && (await page.locator('.ku-lage h2').textContent()) === (offenVorher === 2 ? '1 Umsatz ist noch nicht verbucht.' : `${offenVorher - 1} Umsätze sind noch nicht verbucht.`),
    'Kontoumsätze: Zahl im Menü und Satz nach dem Verbuchen');
  await shot('38i-kontoumsaetze-paypal-gebucht');
  await page.click('[data-page=cash]');
  check((await gewaehlt()).includes('PayPal') && await page.locator('main [data-minus]').count() === 0 && (await page.locator('main .cards .card').first().textContent()).includes('0,00'),
    'PayPal: nach dem Einzug Bestand 0, Hinweis weg');
  // Bestand im Plus (0.60): bei einem Zahlungsdienst liegt gewöhnlich kein Guthaben – ruhiger Hinweis auf der Seite Kasse und auf dem
  // Start (fehlt ein Beleg, oder liegt Guthaben dort?). Hier über eine Einnahme; der Beleg wird danach für ungültig erklärt.
  await page.click('[data-new-cash]');
  await page.check('#cash-form input[name=kind][value=in]');
  await page.fill('#cash-form input[name=amount]', '4');
  await page.fill('#cash-form input[name=text]', 'Teilnahmebeitrag über PayPal');
  await page.click('#cash-form button[type=submit]');
  check(/^PayPal: PP-\d{4}-0003 erfasst/.test(await toast()), 'PayPal: Einnahme erfasst');
  const plus = await page.locator('main [data-plus]').textContent();
  check(plus.includes('Bestand im Buch +4,00') && plus.includes('Fehlt ein Beleg für eine Zahlung, oder liegt Guthaben bei PayPal?') && await page.locator('main [data-minus]').count() === 0,
    'PayPal: Bestand im Plus mit ruhigem Hinweis (Beleg fehlt oder Guthaben)');
  await shot('38j-kasse-paypal-im-plus');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(150);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, 'PayPal im Plus auf dem Handy ohne seitliches Scrollen');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.click('[data-page=overview]');
  const plusZeile = page.locator('.task-row:has-text("PayPal: Bestand im Buch im Plus")');
  check((await plusZeile.textContent()).includes('liegt Guthaben bei PayPal?') && (await plusZeile.locator('.zahl').textContent()).includes('+4,00') && await plusZeile.locator('.punkt').count() === 0,
    'Start: Bestand im Plus bei PayPal als Zeile ohne Punkt');
  await plusZeile.scrollIntoViewIfNeeded();
  await shot('38j-start-paypal-im-plus');
  await plusZeile.click();
  check((await gewaehlt()).includes('PayPal') && await page.locator('main [data-plus]').count() === 1, 'Start → Kasse PayPal mit dem Hinweis');
  await page.click('main [data-filter=open]');
  await page.waitForSelector('main [data-void]');
  await page.click('main [data-void]');
  await page.fill('#cash-void input[name=reason]', 'nur zur Probe');
  await page.click('#cash-void button[type=submit]');
  check(/PP-\d{4}-0003 ist ungültig/.test(await toast()) && await page.locator('main [data-plus]').count() === 0 && (await page.locator('main .cards .card').first().textContent()).includes('0,00'),
    'PayPal: Beleg ungültig, Bestand 0, Hinweis weg');
  await page.click('main [data-filter=book]');
  await page.waitForSelector('[data-cash-csv]');
  const ppBook = await page.locator('[data-custom]').textContent();
  check(ppBook.includes('Kassenbuch PayPal') && ppBook.includes('Einzug vom Bankkonto') && ppBook.includes('direkt auf Konto 1431') && !ppBook.includes('2380'), 'Kassenbuch PayPal: Einzug vom Bankkonto, ohne 2380');
  const ppJournal = await page.evaluate(async () => (await (await fetch('/api/data?year=' + new Date().getFullYear())).json()).journal.filter((j) => /Lastschrift PP Plakate/.test(j.description)).map((j) => j.account).sort().join());
  check(ppJournal === '1420,1431', 'Einzug bucht Bank an PayPal-Konto (1420/1431), nicht über 2380');
  await shot('38g-kassenbuch-paypal');
  const kassenZeile = (name) => page.locator(`#modal [data-kasse-zeile]:has(strong:text-is("${name}"))`);
  await page.click('[data-manage-kassen]');
  check(await page.locator('#modal [data-kasse-zeile]').count() === 2 && !(await page.locator('#modal .cash-kassen').textContent()).includes('Bargeldkasse'), 'Kassen verwalten: nur die weiteren Kassen');
  await shot('38h-kassen-verwalten');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForTimeout(150);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth <= 0 && [...document.querySelectorAll('#modal .cash-kassen button')].every((b) => b.getBoundingClientRect().right <= window.innerWidth)),
    'Kassen verwalten auf dem Handy: alle Knöpfe sichtbar, kein seitliches Scrollen');
  await shot('38h-kassen-verwalten-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  await kassenZeile('PayPal').locator('[data-rename]').click();
  await page.fill('#cash-rename input[name=name]', 'PayPal JU');
  await page.click('#cash-rename button[type=submit]');
  check((await toast()).includes('heißt jetzt PayPal JU') && (await gewaehlt()).includes('PayPal JU'), 'PayPal umbenannt');
  const kontoName = await page.evaluate(async () => (await (await fetch('/api/data?year=' + new Date().getFullYear())).json()).accounts.find((a) => a.code === '1431').name);
  check(kontoName === 'PayPal JU', 'Umbenennen: der Kontoname im Kontenrahmen zieht mit');
  await page.click('[data-manage-kassen]');
  await kassenZeile('Handkasse').locator('[data-active]').click();
  check((await toast()).includes('Handkasse hat noch Belege im Geldtransit 2380'), 'Stilllegen abgewiesen: offener Geldtransit');
  await kassenZeile('PayPal JU').locator('[data-active]').click();
  check((await toast()).includes('PayPal JU ist stillgelegt'), 'PayPal stillgelegt (Bestand 0, nichts offen)');
  check(await page.locator('main [data-kasse]').count() === 2 && !(await page.locator('main .segmented').textContent()).includes('PayPal') && (await gewaehlt()).includes('Bargeldkasse'),
    'Stillgelegt: nicht mehr im Umschalter, Bargeldkasse gewählt');
  // Gegenrichtung in der Maske (Auszahlung von PayPal aufs Bankkonto): eine stillgelegte Kasse nimmt keine Buchung an – der Umsatz
  // bleibt offen und wird hier für ungültig erklärt, damit er die folgenden Abläufe nicht berührt
  await zurMaske('PAYPAL EUROPE');
  await pick('.part [data-account]', '1431');
  await page.click('#book-submit');
  check((await toast()).includes('PayPal JU ist stillgelegt') && (await page.locator('.vb-zeile[aria-current=true]').textContent()).includes('PAYPAL EUROPE'),
    'Maske „Verbuchen“: Buchung auf das Konto einer stillgelegten Kasse abgewiesen, Umsatz bleibt offen');
  await page.click('.vb-maske [data-void]');
  await page.waitForSelector('#bank-void');
  await page.click('#bank-void button[type=submit]');
  check((await toast()).includes('ungültig'), 'Auszahlung von PayPal für ungültig erklärt');
  await page.click('[data-page=cash]');
  await page.click('[data-manage-kassen]');
  const still = await kassenZeile('PayPal JU').textContent();
  check(still.includes('stillgelegt') && still.includes('Wieder aktivieren') && still.includes(`Kassenbuch ${new Date().getFullYear()}`), 'Kassen verwalten: stillgelegte Kasse mit Kassenbuch und „Wieder aktivieren“');
  const stillPdf = await page.evaluate(async () => (await fetch(document.querySelector('#modal a[href^="/api/kasse.pdf"]').href)).headers.get('content-type'));
  check(stillPdf === 'application/pdf', 'Kassenbuch der stillgelegten Kasse als PDF');
  await page.click('#modal .form-actions [data-close]');
  check(!(await page.locator('#modal').evaluate((d) => d.open)), 'Kassen verwalten: „Schließen“ schließt den Dialog');

  // Eingangsrechnung erfassen → Zahlungsvorschlag (Kopieren, GiroCode) → Kontoauszug → Abgleich
  const billNo = `E-${new Date().getFullYear()}-00001`;
  await page.click('[data-page=bills]');
  await page.click('[data-new-bill]');
  await page.fill('#bill-form input[name=creditor]', 'Druckerei Muster GmbH');
  await page.fill('#bill-form input[name=ext_number]', 'RE-4711');
  await page.fill('#bill-form input[name=iban]', 'DE02 1203 0000 0000 2020 51');
  await page.fill('#bill-form input[name=issued]', '2026-10-20');
  await page.fill('.bill-line [data-key=description]', 'Flyer Sommerfest');
  await page.fill('.bill-line [data-key=amount]', '119');
  await page.click('.bill-line [data-account]');
  await page.fill('#account-query', 'büro');
  check(await page.locator('#account-list [data-code]').count() >= 1 && (await page.locator('#account-list').textContent()).includes('4210'), 'Kontenliste filtert nach Bezeichnung');
  await shot('23-kontenauswahl');
  await page.fill('#account-query', '4210');
  await page.keyboard.press('Enter');
  check(await page.locator('.bill-line [data-key=account]').evaluate((e) => e.value) === '4210', 'Konto aus der Liste übernommen');
  check(await page.inputValue('.bill-line [data-key=title]') === 'H27', 'Haushaltstitel der Eingangsrechnung automatisch');
  await pick('.bill-line [data-key=account]', '7200');                        // zwei Titel → Auswahl erscheint
  check(await page.locator('.bill-line [data-key=title]').isVisible(), 'Titelauswahl nur bei mehrdeutigem Posten');
  await page.selectOption('.bill-line [data-key=title]', 'H47');
  await pick('.bill-line [data-key=account]', '4210');                        // Kontowechsel: Titel wieder aus dem Konto
  check(await page.inputValue('.bill-line [data-key=title]') === 'H27' && !(await page.locator('.bill-line [data-key=title]').isVisible()), 'Kontowechsel setzt den Titel zurück');
  writeFileSync(join(base, 'beleg.pdf'), '%PDF-1.4 fiktiver Beleg');
  writeFileSync(join(base, 'lieferschein.png'), blank);
  writeFileSync(join(base, 'nachtrag.pdf'), '%PDF-1.4 fiktiver Nachtrag');
  await page.setInputFiles('#bill-form .beleg-feld input', [join(base, 'beleg.pdf'), join(base, 'lieferschein.png')]);
  check(await page.locator('#bill-form .beleg-feld li').count() === 2, 'Eingangsrechnung: zwei Belege gewählt');
  await page.click('#bill-form button[type=submit]');
  const erfasst = await toast();
  check(erfasst.includes(`${billNo} erfasst`) && !erfasst.includes('Nicht angeheftet'), 'Eingangsrechnung mit zwei Belegen erfassen und buchen');
  const belegeKnopf = await page.locator('main [data-belege]').textContent({ timeout: 8000 }).catch(() => '');
  check(belegeKnopf.includes('2 Belege'), 'Liste: Knopf „2 Belege“');
  if (belegeKnopf) await page.click('main [data-belege]');
  const belegeOffen = await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false);
  const beleg = belegeOffen ? await page.request.get(origin + (await page.locator('#preview iframe').getAttribute('src')).split('#')[0]) : null;
  check(belegeOffen && beleg.ok() && (await beleg.body()).subarray(0, 4).toString() === '%PDF' && beleg.headers()['x-frame-options'] === 'SAMEORIGIN'
    && await page.locator('#preview .vs-blatt').count() === 2, 'Vorschau zeigt den ersten Beleg (einbettbar) und beide Belege in der Leiste');
  if (belegeOffen) {
    await page.setInputFiles('#preview [data-vs-datei]', join(base, 'nachtrag.pdf'));
    check((await toast()).includes('Beleg angeheftet') && await page.locator('#preview .vs-blatt').count() === 3
      && (await page.locator('#preview .vs-zaehler').textContent()) === '3 von 3', 'Beleg in der Vorschau hinzugefügt und gleich gezeigt');
    await shot('19b-belege-vorschau');
    await page.click('#preview [data-vs-weg="2"]');
    check((await page.locator('#preview .vs-frage').textContent()).includes('endgültig gelöscht'), 'Entfernen fragt nach');
    await page.click('#preview [data-vs="loeschen"]');
    check((await toast()).includes('Beleg entfernt') && await page.locator('#preview .vs-blatt').count() === 2, 'Weiteren Beleg entfernt');
    check(await page.locator('#preview .vs-blatt').first().locator('[data-vs-weg]').count() === 0, 'Erster Beleg (Rechnung) lässt sich nicht entfernen');
    await page.keyboard.press('Escape');
  }
  await shot('19-eingangsrechnungen');
  // Dieselbe Rechnung noch einmal → Warnung statt doppelter Buchung
  await page.click('[data-new-bill]');
  await page.fill('#bill-form input[name=creditor]', 'druckerei muster gmbh');
  await page.fill('#bill-form input[name=ext_number]', 're 4711');
  await page.fill('#bill-form input[name=issued]', '2026-10-20');
  await page.fill('.bill-line [data-key=description]', 'Flyer');
  await page.fill('.bill-line [data-key=amount]', '119');
  await pick('.bill-line [data-key=account]', '4210');
  await page.click('#bill-form button[type=submit]');
  check(await page.locator('#preview h2:has-text("Möglicherweise doppelt")').waitFor({ timeout: 8000 }).then(() => true, () => false), 'Doppelte Eingangsrechnung wird erkannt');
  await page.locator('#preview [data-close]').last().click();
  await dialogClose();
  check(await page.locator('main tbody tr').count() === 1, 'Keine doppelte Eingangsrechnung angelegt');
  await page.click('[data-pay]');
  await page.waitForSelector('#modal [data-show]');
  check((await page.locator('#modal .bulkbar strong').textContent()).includes('1 Überweisung'), 'Zahlungsvorschlag wählt fällige Rechnung vor');
  await page.click('#modal [data-show]');
  await page.waitForSelector('.transfer-card');
  await page.locator('.transfer-card [aria-label="IBAN kopieren"]').click();
  check((await toast()).includes('IBAN kopiert') && await page.evaluate(() => navigator.clipboard.readText()) === 'DE02120300000000202051', 'IBAN in die Zwischenablage');
  await page.locator('.transfer-card [aria-label="Betrag kopieren"]').click();
  check(await page.evaluate(() => navigator.clipboard.readText()) === '119,00', 'Betrag zum Einfügen');
  await clearToast();
  check(await page.waitForFunction(() => document.querySelector('.transfer-qr img')?.naturalWidth > 0, null, { timeout: 5000 }).then(() => true, () => false), 'GiroCode wird angezeigt');
  await shot('20-zahlungsvorschlag');
  await page.click('#modal [data-mark-all]');
  check((await toast()).includes('Als überwiesen markiert'), 'Als überwiesen markieren');
  await dialogClose();
  await page.click('[data-filter=transferred]');
  check((await page.locator('main tbody').textContent()).includes('Angewiesen'), 'Status angewiesen');
  writeFileSync(join(base, 'abbuchung.csv'), 'Datum;Betrag;Name;Verwendungszweck\n27.10.2026;-119,00;Druckerei Muster GmbH;RE-4711 Flyer\n');
  await page.click('[data-page=bank]');
  await page.click('[data-import]');
  await page.setInputFiles('#bank-file', join(base, 'abbuchung.csv'));
  await page.click('#confirm-import');
  check((await toast()).includes('1 Umsätze importiert'), 'Kontoauszug mit Abbuchung');
  await zurMaske('Druckerei');
  check(await page.locator('.suggestion:has-text("Eingangsrechnung erkannt")').waitFor({ timeout: 8000 }).then(() => true, () => false), 'Maske erkennt die Eingangsrechnung');
  check(await page.locator('.part[data-mode=bill]').count() === 1 && (await page.locator('.part [data-bill]').inputValue()) !== '', 'Zuordnung zur Eingangsrechnung vorbelegt');
  await page.locator('[data-zurueck]').first().click();
  await page.click('[data-reconcile]');
  await page.waitForSelector('#modal [data-apply]');
  check((await page.locator('#modal tbody').textContent()).includes(billNo), 'Abgleich schlägt Zuordnung vor');
  await shot('22-abgleich');
  await page.click('#modal [data-apply]');
  check((await toast()).includes('1 Kontoumsätze zugeordnet'), 'Abgleich verbucht');
  await page.click('[data-page=openitems]');
  await page.click('[data-side=receivables]');
  check((await page.locator('h1').textContent()) === 'Offene Posten' && await page.locator('main tbody tr').count() >= 1, 'Offene Posten: Forderungen');
  await shot('21-offene-posten');
  await page.click('[data-side=payables]');
  check((await page.locator('main').textContent()).includes('Keine offenen Verbindlichkeiten'), 'Eingangsrechnung nach Abgleich bezahlt');

  // Freigabe über 500 € (Finanzordnung § 7 Abs. 4) und Quartalsprüfung (§ 7 Abs. 3) – Rechnung im Vorquartal
  const now = new Date();
  const prevQuarter = new Date(now.getFullYear(), (Math.floor(now.getMonth() / 3) - 1) * 3, 15, 12);
  const prevDay = `${prevQuarter.getFullYear()}-${String(prevQuarter.getMonth() + 1).padStart(2, '0')}-15`;
  await page.click('[data-page=bills]');
  await page.click('[data-new-bill]');
  await page.fill('#bill-form input[name=creditor]', 'Saalvermietung Beispiel KG');
  await page.fill('#bill-form input[name=ext_number]', 'SV-77');
  await page.fill('#bill-form input[name=iban]', 'DE89 3704 0044 0532 0130 00');
  await page.fill('#bill-form input[name=issued]', prevDay);
  await page.fill('.bill-line [data-key=description]', 'Saalmiete Landesversammlung');
  await page.fill('.bill-line [data-key=amount]', '750');
  check(await page.locator('#bill-approval-hint').isVisible(), 'Hinweis: über 500 € Freigabe nötig');
  await pick('.bill-line [data-key=account]', '4210');
  await page.click('#bill-form button[type=submit]');
  check((await toast()).includes('erfasst'), 'Fremdrechnung über 500 € erfasst');
  await page.click('[data-filter=open]');
  check((await page.locator('main tbody').textContent()).includes('Freigabe 0/2'), 'Freigabestand 0/2');
  await page.click('[data-pay]');
  await page.waitForSelector('#modal [data-show]');
  check(await page.locator('#modal tbody tr:has-text("Saalvermietung") input[type=checkbox]').isDisabled(), 'Zahlungsvorschlag sperrt Rechnung ohne Freigabe');
  await dialogClose();
  await page.click('[data-approve]');
  await page.fill('#modal form[data-role=chair] input[name=name]', 'Vorsitz Beispiel');
  await page.click('#modal form[data-role=chair] button[type=submit]');
  check((await toast()).includes('Freigabe eingetragen'), 'Freigabe Landesvorsitz');
  await page.fill('#modal form[data-role=treasurer] input[name=name]', 'Schatz Beispiel');
  await page.selectOption('#modal form[data-role=treasurer] select[name=how]', 'schriftlich');
  await page.click('#modal form[data-role=treasurer] button[type=submit]');
  check((await toast()).includes('Freigabe eingetragen'), 'Freigabe Landesschatzmeister');
  check(await page.locator('#modal .approval-card.done').count() === 2, 'beide Freigaben dokumentiert');
  await shot('25-freigabe');
  await dialogClose();
  check((await page.locator('main tbody').textContent()).includes('Freigegeben'), 'Status freigegeben');
  await page.click('[data-review]');
  await page.waitForSelector('#review-form');
  check((await page.locator('#modal tbody').textContent()).includes('Saalvermietung'), 'Quartalsprüfung listet die Rechnung');
  const protocol = await page.request.get(new URL(await page.locator('#modal a[href*="quarter-review.pdf"]').getAttribute('href'), page.url()).href);
  check((await protocol.body()).subarray(0, 4).toString() === '%PDF', 'Prüfprotokoll als PDF');
  await page.fill('#review-form input[name=reviewer]', 'Schatz Beispiel');
  await page.selectOption('#review-form select[name=result]', 'remarks');
  await page.fill('#review-form textarea[name=remarks]', 'Beleg der Saalmiete nachreichen.');
  await shot('26-quartalspruefung');
  await page.click('#review-form button[type=submit]');
  check((await toast()).includes('protokolliert'), 'Quartalsprüfung protokolliert');
  check((await page.locator('#modal .review-list').textContent()).includes('mit Bemerkungen'), 'Protokollierte Prüfung sichtbar');
  await dialogClose();

  // E-Rechnung (XRechnung UBL) einlesen und erfassen; Auslagenerstattung mit Antrag (Finanzordnung § 8)
  const xrechnung = readFileSync(join(repo, 'tests', 'beispiel-xrechnung.xml'));
  writeFileSync(join(base, 'xrechnung.xml'), xrechnung);
  await page.click('[data-new-bill]');
  await page.setInputFiles('#einvoice-file', join(base, 'xrechnung.xml'));
  check((await toast()).includes('E-Rechnung eingelesen'), 'E-Rechnung einlesen');
  check((await page.locator('#einvoice-result').textContent()).includes('XRechnung (UBL)') && await page.inputValue('#bill-form input[name=creditor]') === 'Saalvermietung Muster e.K.'
    && await page.locator('.bill-line').count() === 2, 'Formular aus der E-Rechnung gefüllt');
  for (const line of await page.locator('.bill-line [data-key=account]').all()) await pick(line, '4210');
  await shot('32-e-rechnung');
  await page.click('#bill-form button[type=submit]');
  check((await toast()).includes('erfasst'), 'E-Rechnung als Eingangsrechnung erfasst');
  await page.click('[data-filter=all]');
  await page.locator('main tbody tr', { hasText: 'Saalvermietung Muster' }).locator('[data-belege]').click({ timeout: 8000 }).catch(() => {});
  const sichtOffen = await page.locator('#preview.vs[open] iframe').waitFor({ timeout: 8000 }).then(() => true, () => false);
  const view = sichtOffen ? await page.request.get(origin + (await page.locator('#preview iframe').getAttribute('src')).split('#')[0]) : null;
  const xml = sichtOffen ? await page.request.get(origin + await page.locator('#preview a[download]').getAttribute('href')) : null;
  check(sichtOffen && view.ok() && (await view.body()).subarray(0, 4).toString() === '%PDF' && xml.ok() && (await xml.body()).toString().includes('<'),
    'E-Rechnung: Sichtfassung in der Vorschau, Herunterladen liefert die XML');
  await page.keyboard.press('Escape');
  await page.click('[data-new-bill]');
  await page.selectOption('#bill-form select[name=kind]', 'refund');
  check(await page.locator('#refund-fields').isVisible() && (await page.textContent('#issued-label')).includes('Ausgabe'), 'Erstattungsfelder sichtbar');
  await page.selectOption('#bill-form select[name=member_id]', { label: 'Lena Lastschrift (T-2)' });
  check(await page.inputValue('#bill-form input[name=creditor]') === 'Lena Lastschrift', 'Antragsteller als Kreditor');
  const refundForm = await page.request.get(`http://127.0.0.1:${port}` + await page.locator('#refund-form-link').getAttribute('href'));
  check((await refundForm.body()).subarray(0, 4).toString() === '%PDF', 'Antragsformular als PDF');
  await page.fill('#bill-form input[name=iban]', 'DE02 1203 0000 0000 2020 51');
  await page.fill('.bill-line [data-key=description]', 'Getränke Stammtisch');
  await page.fill('.bill-line [data-key=amount]', '23,40');
  await pick('.bill-line [data-key=account]', '4210');
  writeFileSync(join(base, 'kassenbon.jpg'), Buffer.from([0xff, 0xd8, 0xff, 0xe0, 0, 0]));
  await page.setInputFiles('#bill-form .beleg-feld input', join(base, 'kassenbon.jpg'));
  await page.click('#bill-form button[type=submit]');
  check((await toast()).includes('unterschrieben'), 'Erstattung ohne Bestätigungen abgelehnt');
  for (const name of ['signed', 'complete', 'authorized', 'no_other']) await page.check(`#bill-form input[name=${name}]`);
  await shot('33-erstattung');
  await page.click('#bill-form button[type=submit]');
  check((await toast()).includes('erfasst'), 'Auslagenerstattung erfasst');
  check((await page.locator('main tbody').textContent()).includes('Erstattung · Antrag vom'), 'Erstattung in der Liste');

  // RPJ-Mittel (0.26): Haushalt importieren, Bescheid, Mittelabruf, Excel-Buchung auf 1592 zuordnen, Pflicht beim Verbuchen
  // (Kasse und Eingangsrechnung), Einzelübersicht mit PDF/CSV – erfundene Projekte
  writeFileSync(join(base, 'rpj.csv'), 'Jahr;Nr.;Maßnahme;Veranstaltung;Quartal;Teilnehmer;Antrag vom;a) Raummiete;b) An- und Abreisekosten;c) Verpflegungskosten;'
    + 'd) Referentenkosten;e) Marketing / Bewerbungskosten;f) Reisekosten;g) Eintritte;h) sonstige Veranstaltungskosten;i) Teilnahmebeiträge;j) Technische Ausstattung;k) Geschäftsführungskosten\n'
    + '2026;1;Podiumsdiskussion;Erfundenes Podium;Q2;30;20.12.2025;900;;400;;50;;;;;;\n2026;2;Bildungsreise;Erfundene Reise;Q3;15;20.12.2025;;1.200;;;25;;;2.400;1.125;;\n');
  await page.click('[data-page=rpj]');
  await page.waitForSelector('main [data-import]');
  check((await page.locator('main').textContent()).includes('Noch keine Projekte') && await page.locator('[data-page=rpj] .count').count() === 1, 'RPJ-Seite: Excel-Buchung auf 1592 noch ohne Zuordnung');
  await page.click('main [data-import]');
  await page.setInputFiles('#rpj-file', join(base, 'rpj.csv'));
  await page.waitForSelector('#modal [data-apply]');
  check((await page.locator('#modal').textContent()).includes('2 neu'), 'RPJ-Haushalt: Vorschau');
  await page.click('#modal [data-apply]');
  check((await toast()).includes('2 neu'), 'RPJ-Haushalt importiert');
  await page.waitForSelector('main [data-project]');
  check(await page.locator('main [data-project]').count() === 2 && (await page.locator('main .cards').textContent()).includes('3.850,00'), 'Projekte mit beantragten Mitteln');
  await page.click('main [data-year]');
  await page.fill('#rpj-year input[name=contingent]', '3.850');
  await page.click('#rpj-year button[type=submit]');
  check((await toast()).includes('Bescheid gespeichert'), 'RPJ-Bescheid');
  await page.click('main .pagehead [data-request]');
  await page.selectOption('#rpj-request select[name=quarter]', '2');
  await page.fill('#rpj-request input[name=amount]', '500');
  await page.click('#rpj-request button[type=submit]');
  check((await toast()).includes('Mittelabruf gespeichert'), 'Mittelabruf erfasst');
  await page.click('main .pagehead [data-assign]');
  await page.waitForSelector('#modal [data-select]');
  await page.check('#modal [data-select]');                                  // Auswahl → gemeinsame Zuordnung
  check(await page.locator('#modal [data-bulk]').isVisible(), 'Leiste für ausgewählte Buchungen');
  const requestOption = await page.locator('#modal [data-bulk-target] option[value^="r:"]').first().getAttribute('value');
  await page.selectOption('#modal [data-bulk-target]', requestOption);
  await page.click('#modal [data-bulk-apply]');
  check((await toast()).includes('1 RPJ-Buchung zugeordnet'), 'Excel-Buchung dem Mittelabruf zugeordnet');
  check(await page.waitForFunction(() => !document.querySelector('[data-page=rpj] .count'), null, { timeout: 5000 }).then(() => true, () => false), 'Keine offenen RPJ-Buchungen mehr');
  await dialogClose();
  // Pflicht beim Verbuchen: Kassenausgabe auf 4380 nur mit Projekt und Kostenart
  await page.click('[data-page=cash]');
  await page.click('[data-new-cash]');
  await page.fill('#cash-form input[name=amount]', '20');
  await page.fill('#cash-form input[name=text]', 'Getränke Podium');
  await page.click('#cash-form button[type=submit]');
  check((await toast()).includes('jetzt verbuchen'), 'Kassenbeleg für RPJ erfasst');
  await page.waitForSelector('#book-form');
  await pick('.part [data-account]', '4380');
  check(await page.locator('.part [data-rpj]').isVisible() && await page.locator('#book-submit').isDisabled()
    && (await page.textContent('#difference')).includes('RPJ-Projekt wählen'), 'RPJ-Zuordnung beim Verbuchen Pflicht');
  const projectOption = await page.locator('.part [data-rpj-target] option[value^="p:"]').first().getAttribute('value');
  await page.selectOption('.part [data-rpj-target]', projectOption);
  check(await page.locator('#book-submit').isDisabled() && (await page.textContent('#difference')).includes('Kostenart'), 'Kostenart ebenfalls Pflicht');
  await page.selectOption('.part [data-rpj-category]', 'c');
  await shot('41-rpj-buchung');
  await page.click('#book-submit');
  check((await toast()).includes('verbucht'), 'Kassenausgabe mit RPJ-Projekt verbucht');
  // Eingangsrechnung mit RPJ-Position
  await page.click('[data-page=bills]');
  await page.click('[data-new-bill]');
  await page.fill('#bill-form input[name=creditor]', 'Tagungshaus Beispiel');
  await page.fill('#bill-form input[name=ext_number]', 'TH-2026-1');
  await page.fill('#bill-form input[name=iban]', 'DE89 3704 0044 0532 0130 00');
  await page.fill('#bill-form input[name=issued]', '2026-10-21');
  await page.fill('.bill-line [data-key=description]', 'Saalmiete Podium');
  await page.fill('.bill-line [data-key=amount]', '300');
  await pick('.bill-line [data-key=account]', '4380');
  check(await page.locator('.bill-line [data-rpj]').isVisible(), 'RPJ-Feld in der Eingangsrechnung');
  await page.selectOption('.bill-line [data-rpj-target]', projectOption);
  await page.selectOption('.bill-line [data-rpj-category]', 'a');
  await page.click('#bill-form button[type=submit]');
  check((await toast()).includes('erfasst'), 'Eingangsrechnung mit RPJ-Projekt erfasst');
  // Einzelübersicht, PDF und CSV
  await page.click('[data-page=rpj]');
  await page.waitForSelector('main [data-project]');
  await shot('39-rpj');
  await page.locator('main [data-project]').first().click();
  await page.waitForSelector('#modal [data-edit]');
  const projectText = await page.locator('#modal').textContent();
  check(projectText.includes('Kasse') && projectText.includes('Eingangsrechnung') && projectText.includes('320,00'), 'Einzelübersicht mit Kasse und Eingangsrechnung');
  await shot('40-rpj-projekt');
  await page.locator('#modal tr:has-text("Getränke Podium") [data-reassign]').click();   // Zuordnung einer Buchung ändern
  await page.waitForSelector('#rpj-assign');
  await page.selectOption('#rpj-assign [data-category]', 'e');
  await page.click('#rpj-assign button[type=submit]');
  check((await toast()).includes('RPJ-Zuordnung gespeichert'), 'Zuordnung aus der Einzelübersicht geändert');
  await page.waitForFunction(() => (document.querySelector('#modal')?.textContent || '').includes('e) Marketing'), null, { timeout: 5000 });
  const projectPdf = await page.request.get(new URL(await page.locator('#modal a[href^="/api/rpj-projekt.pdf"]').getAttribute('href'), page.url()).href);
  check((await projectPdf.body()).subarray(0, 4).toString() === '%PDF', 'Einzelübersicht als PDF');
  const [projectCsv] = await Promise.all([page.waitForEvent('download'), page.click('#modal [data-csv]')]);
  check(projectCsv.suggestedFilename() === 'RPJ-2026-Projekt-01-Buchungen.csv' && readFileSync(await projectCsv.path(), 'utf8').includes('e) Marketing'), 'Buchungen des Projekts als CSV');
  await dialogClose();
  const yearPdf = await page.request.get(new URL(await page.locator('main a[href^="/api/rpj.pdf"]').getAttribute('href'), page.url()).href);
  check((await yearPdf.body()).subarray(0, 4).toString() === '%PDF', 'RPJ-Jahresübersicht als PDF');
  const [yearCsv] = await Promise.all([page.waitForEvent('download'), page.click('main [data-csv]')]);
  check(yearCsv.suggestedFilename() === 'RPJ-2026.csv' && readFileSync(await yearCsv.path(), 'utf8').includes('Erfundene Reise'), 'RPJ-Jahresübersicht als CSV');
  check((await page.locator('main .cards').textContent()).includes('500,00'), 'Eingang des Mittelabrufs in den Kennzahlen');

  // Start: Aufgaben je Bereich, Kennzahlen; Kreisverbandsseite über die Budgets
  await page.click('[data-page=overview]');
  check(await page.locator('main .kz-band .kz').count() === 4, 'Kennzahlen');
  check(await page.locator('main [data-bereich]').count() === 5 && await page.locator('.task-row').count() >= 4, 'Aufgaben je Bereich');
  await shot('04-start-aufgaben');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click('#menu-toggle');
  await page.click('[data-page=overview]');
  await page.waitForTimeout(400);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0 && await page.evaluate(() => [...document.querySelectorAll('main [data-bereich] :is(h2, h3)')].sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map((h) => h.textContent).join('|')) === 'Druck & Post|Mitgliederverwaltung|Buchhaltung|Kreisverbände und Haushalt|Verwaltung', 'Start auf dem Handy: eine Spalte ohne seitliches Scrollen, Reihenfolge wie im Dokument');
  await shot('04b-start-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.locator('.task-row:has-text("KV-Budgets")').click();
  await page.locator('[data-kv-open]').first().click();
  check(await page.waitForFunction(() => (document.querySelector('main')?.textContent || '').includes('Budgetkonto 2026'), null, { timeout: 6000 })
    .then(() => true, () => false), 'Seite des Kreisverbands aus der Übersicht');
  check((await page.locator('main').textContent()).includes('Beitragseingänge'), 'KV-Seite zeigt Beitragseingänge');
  await shot('30-kv-seite');
  await page.click('[data-page=overview]');
  await page.click('[data-monthly]');
  await page.waitForSelector('#modal select[name=month]');
  const month = await page.locator('#modal select[name=month] option').last().getAttribute('value');
  await page.selectOption('#modal select[name=month]', month);
  const monthly = await page.request.get(`http://127.0.0.1:${port}` + await page.locator('#modal [data-open]').getAttribute('href'));
  check(monthly.ok() && (await monthly.body()).subarray(0, 4).toString() === '%PDF' && monthly.headers()['content-disposition'].includes(`Monatsbericht-${month}`), 'Monatsbericht für einen gewählten Monat');
  await dialogClose();
  const [pkg] = await Promise.all([page.waitForEvent('download'), page.click('[data-audit-package]')]);
  const pkgBytes = readFileSync(await pkg.path());
  check(pkg.suggestedFilename() === 'Kassenpruefung-2026.zip' && pkgBytes.subarray(0, 2).toString() === 'PK', 'Kassenprüfer-Paket herunterladen');
  check((await toast()).includes('Kassenprüfer-Paket 2026'), 'Hinweis zum Kassenprüfer-Paket');

  // Haushalt
  await page.click('[data-page=budgets]');
  await page.click('[data-mode=household]');                                  // zuletzt war die Kreisverbandsseite offen
  check(await page.locator('.hh-table tbody tr').count() > 40, 'Haushaltstabelle');
  check(await page.locator('.plan-cell[data-plan=H4][data-year="2026"]').count() === 0, 'Plan Mitgliedsbeiträge kommt aus dem Beitragssoll (0.73)');
  await page.locator('.plan-cell[data-plan=H5][data-year="2026"]').click();
  await page.fill('#plan-form input', '50');
  await page.click('#plan-form button[type=submit]');
  check((await toast()).includes('Planwert'), 'Planwert bearbeiten');
  await page.locator('.plan-cell[data-plan=H27][data-year="2026"]').click();
  await page.fill('#plan-form input', '-10');
  await page.click('#plan-form button[type=submit]');
  await toast();
  check((await page.locator('.notice.warn').first().textContent()).includes('Titelüberschreitung'), '10-%-Hinweis bei Überschreitung');
  await page.click('[data-dev="1"]');
  const deviationRows = await page.locator('.hh-table tbody tr').count();
  check(deviationRows > 0 && deviationRows < 20, 'Filter „Nur Abweichungen“');
  await page.click('[data-dev="0"]');
  await shot('05-haushalt');
  await page.click('[data-reference]');
  check(await page.waitForFunction(() => (document.querySelector('#modal h2')?.textContent || '').includes('Excel-Plan'), null, { timeout: 5000 }).then(() => true, () => false), 'Excel-Plan-Dialog');
  await dialogClose();
  await page.click('[data-mode=kv]');
  check(await page.locator('.kv-table [data-kv-open]').count() === 8, 'Kreisverbände als Tabelle');
  await page.locator('[data-kv-values]').first().click();
  await page.fill('#kv-values-form input[name="plan-5100"]', '600');
  await page.fill('#kv-values-form input[name="ffk-5100"]', '150');
  await page.fill('#kv-values-form input[name="dues-5800"]', '350');
  await shot('34-kv-werte');
  await page.click('#kv-values-form button[type=submit]');
  check((await toast()).includes('Werte gespeichert'), 'Werte festlegen (Plan, FFK, Budget Schüler Union)');
  const altonaRow = await page.locator('.kv-table tr:has-text("Altona")').textContent();
  check(altonaRow.includes('600,00') && altonaRow.includes('150,00'), 'Plan und FFK in der Tabelle');
  // Abgleich mit der Masterdatei (erfundene Arbeitsmappe; KV-Budgets beginnen hier 2026 → Hinweis, nichts zu übernehmen)
  await page.click('[data-kv-master]');
  await page.setInputFiles('#kv-master-file', kvMasterPath);
  await page.waitForSelector('#kv-master-preview h3');
  const kvPreview = await page.locator('#kv-master-preview').textContent();
  check(kvPreview.includes('ab Haushaltsjahr') && kvPreview.includes('KV Altona'), 'Abgleich Masterdatei: Vorschau mit Hinweis zum Beginn');
  await shot('35-kv-abgleich');
  await dialogClose();
  // Budget-Umbuchung: KV Mitte beteiligt sich an Kosten von KV Nord (gemeinsame Feier)
  await page.click('[data-transfer-new]');
  await page.selectOption('#transfer-form select[name=to]', '5500');
  await page.selectOption('#transfer-form select[name=from]', '5600');
  await page.fill('#transfer-form input[name=amount]', '25');
  await page.fill('#transfer-form input[name=reason]', 'Beteiligung gemeinsames Sommerfest');
  check((await page.textContent('#transfer-effect')).includes('KV Mitte wird belastet'), 'Umbuchung: Wirkung angezeigt');
  await shot('33-budget-umbuchung');
  await page.click('#transfer-form button[type=submit]');
  check((await toast()).includes('umgebucht'), 'Budget umgebucht');
  check(await page.locator('main tr:has-text("Beteiligung gemeinsames Sommerfest")').count() === 1, 'Umbuchung in der Liste');
  await page.click('[data-transfer-reverse]');
  await page.fill('#transfer-reverse input[name=reason]', 'Testlauf');
  await page.click('#transfer-reverse button[type=submit]');
  check((await toast()).includes('storniert'), 'Umbuchung storniert');
  await shot('06-kreisverbaende');
  await page.fill('#kv-search', 'alt');
  check(await page.locator('.kv-table [data-kv-open]').count() === 1, 'KV-Suche');
  await page.locator('.kv-table [data-kv-open]').first().click();
  await page.waitForSelector('[data-kv-back]');
  check((await page.locator('main .cards').textContent()).includes('600,00'), 'KV-Seite mit Plan');
  check((await page.locator('main .cards').textContent()).includes('Freundes- und Förderkreis'), 'FFK als eigener Punkt');
  const kvPdf = await page.request.get(`http://127.0.0.1:${port}` + await page.locator('main a[href^="/api/kv.pdf"]').getAttribute('href'));
  check(kvPdf.ok() && (await kvPdf.body()).subarray(0, 4).toString() === '%PDF', 'PDF für den Kreisvorsitz');
  if (await page.locator('[data-kv-label]').count()) {
    await page.locator('[data-kv-label]').first().click();
    await page.fill('#kv-label-form input[name=label]', 'Getränke Stammtisch');
    await page.click('#kv-label-form button[type=submit]');
    check((await toast()).includes('Bezeichnung gespeichert'), 'Bezeichnung im KV-Budget ändern');
    check(await page.waitForFunction(() => (document.querySelector('.kv-statement')?.textContent || '').includes('Getränke Stammtisch'), null, { timeout: 6000 })
      .then(() => true, () => false), 'Bezeichnung im Budgetkonto');
  }
  await shot('31-kv-budgetkonto');
  await page.click('[data-kv-back]');
  await page.fill('#kv-search', '');
  // Haushalt: derselbe Planwert in der Zeile des Kreisverbands (nur ein Planwert)
  await page.click('[data-mode=household]');
  check((await page.locator('.hh-table tr:has-text("KV Altona")').textContent()).includes('-600,00'), 'KV-Plan steht im Gesamthaushalt');
  await page.click('[data-mode=kv]');
  await page.click('[data-mode=donations]');
  await page.waitForSelector('[data-cash]');
  await page.click('[data-cash]');
  const old = new Date(Date.now() - 40 * 86400000).toISOString().slice(0, 10);
  await page.fill('#cash-form input[name=received_on]', old);
  await page.fill('#cash-form input[name=amount]', '50');
  await page.fill('#cash-form input[name=donor]', 'Max Spender');
  await page.fill('#cash-form input[name=receiver1]', 'Vorsitz Beispiel');
  await page.fill('#cash-form input[name=receiver2]', 'vorsitz beispiel');
  await page.fill('#cash-form input[name=receipt]', 'Q-2026-001');
  await page.click('#cash-form button[type=submit]');
  check((await toast()).includes('zwei verschiedene Vertreter'), 'Barspende: zwei verschiedene Vertreter nötig');
  await page.fill('#cash-form input[name=receiver2]', 'Schatz Beispiel');
  await page.click('#cash-form button[type=submit]');
  check((await toast()).includes('Barspende gespeichert'), 'Barspende erfassen');
  await page.waitForSelector('main tr:has-text("Max Spender")');
  check((await page.locator('main tr:has-text("Max Spender")').textContent()).includes('Einzahlung überfällig'), 'Barspende: 30-Tage-Frist überwacht');
  await shot('31-spenden');
  await page.click('[data-page=overview]');
  check((await page.locator('main [data-bereich=vb]').textContent()).includes('Barspenden einzahlen'), 'Frist Barspende auf der Startseite');

  // Konten: alle Konten des Kontenrahmens, Kontenblatt mit Anfangsbestand, CSV
  await page.click('[data-page=konten]');
  await page.waitForSelector('.konten-table');
  check(await page.locator('.konten-table [data-konto]').count() > 140, 'Alle Konten des Kontenrahmens');
  check((await page.locator('.konten-table').textContent()).includes('Klasse 0 · Anlagevermögen'), 'Gliederung nach Kontenklassen');
  await page.fill('#konten-search', '1420');
  await page.locator('[data-konto="1420"]').click();
  await page.waitForSelector('[data-back]');
  await page.waitForFunction(() => document.querySelector('main .cards'), null, { timeout: 5000 });
  check((await page.locator('main .cards').textContent()).includes('Anfangsbestand') && await page.locator('main tbody tr').count() > 3, 'Kontenblatt Bank mit Anfangsbestand');
  await shot('36-kontenblatt');
  const [kontoCsv] = await Promise.all([page.waitForEvent('download'), page.click('[data-csv]')]);
  check(kontoCsv.suggestedFilename() === 'Konto-1420-2026.csv' && readFileSync(await kontoCsv.path(), 'utf8').includes('Saldo (Soll − Haben)'), 'Kontenblatt als CSV');
  await page.click('[data-back]');
  await page.fill('#konten-search', '');

  // Journal
  await page.click('[data-page=journal]');
  check(await page.locator('tbody tr').count() > 5, 'Journal');
  await page.fill('#journal-search', 'Storno');
  check(await page.locator('tbody tr').first().textContent().then((t) => t.includes('Storno')), 'Journal-Suche');
  await shot('11-journal');

  // Druckansicht ohne Fehler
  await page.click('[data-page=budgets]');
  await page.click('[data-mode=household]');
  await page.emulateMedia({ media: 'print' });
  await page.screenshot({ path: join(shots, '07-druck.png') });
  check(await page.locator('.pagehead').isHidden() && await page.locator('.print-head').isVisible(), 'Druck: eigener Kopf statt Seitentitel');
  await page.emulateMedia({ media: 'screen' });

  // 0.32: Karte – Adressdaten laden (erfunden, tests/ui_start.py), Mitglieder auf der Karte, Listen „zu prüfen“, Adressprüfung im Mitglied
  await page.click('[data-page=overview]');
  const addressTask = page.locator('.task-row:has-text("Amtliche Adressdaten laden")');
  check(await addressTask.count() === 1, 'Start weist auf fehlende Adressdaten hin');
  await addressTask.click();
  await page.waitForSelector('main [data-load]');
  check((await page.locator('h1').textContent()) === 'Karte' && (await page.locator('main .map-missing').textContent()).includes('keine Mitgliederadresse'), 'Karte ohne Adressdaten erklärt den Abruf');
  await shot('40-karte-ohne-daten');
  await page.click('main [data-load]');
  await page.waitForSelector('main .map-canvas.leaflet-container', { timeout: 20000 });
  await page.waitForTimeout(800);
  check(await page.locator('main .map-legend [data-kv]').count() === 7, 'Karte: sieben Kreisverbände in der Legende');
  const onMap = Number((await page.locator('main .map-toolbar .small').textContent()).match(/^(\d+) von/)?.[1] || 0);
  check(onMap >= 2, `Karte: Mitglieder an ihrer Anschrift (${onMap})`);
  check(tiles.length > 0, 'Kartenhintergrund: nur Kartenbilder von OpenStreetMap angefragt');
  check(await page.locator('main .leaflet-tooltip.map-area-label').count() === 7, 'Namen der Kreisverbände stehen auf der Karte');
  await shot('41-karte');
  const fremd = Number(await page.locator('main [data-check=fremd] .map-check-count').textContent());
  const unknown = Number(await page.locator('main [data-check=ausserhalb] .map-check-count').textContent());
  check(fremd >= 1 && unknown >= 1, `Zu prüfen: Wohnort in anderem Bezirk (${fremd}), außerhalb Hamburgs (${unknown})`);
  await page.click('main [data-check=ausserhalb]');
  await page.waitForSelector('#modal [data-edit]');
  check((await page.locator('#modal table').textContent()).includes('außerhalb Hamburgs'), 'Liste „Wohnt außerhalb Hamburgs“ mit Hinweis');
  await shot('42-karte-pruefen');
  await page.locator('#modal [data-edit]').first().click();
  await page.waitForSelector('#member-form [data-address-check]');
  await page.fill('#member-form input[name=street]', 'Musterwegg 3, 2. OG');
  await page.fill('#member-form input[name=zip]', '20000');
  await page.fill('#member-form input[name=city]', 'Hamburg');
  await page.fill('#member-form input[name=country]', '');
  await page.locator('#member-form input[name=street]').focus();
  await page.waitForSelector('#member-form [data-suggestion]', { timeout: 6000 }).catch(() => {});
  check((await page.locator('#member-form [data-address-check]').textContent()).includes('gemeint ist wohl'), 'Mitglied: Tippfehler in der Straße wird gemeldet');
  await page.locator('#member-form [data-suggestion]').first().click();
  await page.waitForFunction(() => document.querySelector('#member-form [data-address-check]')?.textContent.includes('Adresse gefunden'), null, { timeout: 6000 }).catch(() => {});
  check(await page.inputValue('#member-form input[name=street]') === 'Musterweg 3, 2. OG' && (await page.locator('#member-form [data-address-check]').textContent()).includes('Adresse gefunden'),
    'Mitglied: Vorschlag ersetzt nur den Straßennamen (Hausnummer und Zusatz bleiben), Adresse gefunden');
  await shot('43-mitglied-adresspruefung');
  await page.click('#member-form button[type=submit]');
  await page.waitForSelector('main .map-canvas.leaflet-container', { timeout: 10000 });
  await page.waitForFunction((n) => Number(document.querySelector('main [data-check=ausserhalb] .map-check-count')?.textContent) === n - 1, unknown, { timeout: 8000 }).catch(() => {});
  check(Number(await page.locator('main [data-check=ausserhalb] .map-check-count').textContent()) === unknown - 1
    && Number((await page.locator('main .map-toolbar .small').textContent()).match(/^(\d+) von/)?.[1] || 0) === onMap + 1, 'Nach dem Berichtigen steht das Mitglied auf der Karte');
  await page.click('main [data-mode=density]');
  check(await page.locator('main .map-scale span').count() === 5, 'Dichte je Stadtteil mit Farbstufen');
  await shot('44-karte-dichte');
  await page.click('main [data-mode=members]');
  await page.locator('main .map-legend [data-kv]').first().click();
  check(await page.locator('main .map-legend [data-kv][aria-pressed=true]').count() === 1, 'Filter auf einen Kreisverband');
  await page.locator('main .map-legend [data-kv][aria-pressed=true]').click();
  await page.fill('main [data-search]', 'musterw');
  await page.waitForSelector('main .map-result', { timeout: 6000 }).catch(() => {});
  check(await page.locator('main .map-result[data-street]').count() >= 1 && await page.locator('main .map-result[data-member]').count() >= 1, 'Suche findet Straße und Mitglied');
  await page.locator('main .map-result[data-street]').first().click();
  // Prüfbefund 0.32: mitten im Zoomen die Seite wechseln und zurück – genau eine Karte, keine Reste, keine Fehler
  for (let i = 0; i < 3; i++) {
    await page.click('[data-page=members]');
    await page.click('[data-page=map]');
    await page.waitForSelector('main .map-canvas.leaflet-container');
  }
  await page.waitForTimeout(500);
  check(await page.evaluate(() => document.querySelectorAll('.leaflet-container').length) === 1 && await page.locator('main .leaflet-control-zoom-in').getAttribute('title') === 'Vergrößern',
    'Seitenwechsel: genau eine Karte, Zoom-Knöpfe auf Deutsch');
  // CI-Befund 19.11.2026 (clearRect): Karte neu zeichnen und noch vor dem nächsten Bild verlassen – nichts zeichnet danach auf der abgebauten Karte
  const beforeLeave = errors.length;
  for (let i = 0; i < 3; i++) {
    await page.evaluate(() => { document.querySelector('main [data-mode=members]').click(); document.querySelector('[data-page=members]').click(); });
    await page.click('[data-page=map]');
    await page.waitForSelector('main .map-canvas.leaflet-container');
  }
  await page.evaluate(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))));
  check(errors.length === beforeLeave, 'Karte neu zeichnen und sofort verlassen: kein Zeichnen auf der abgebauten Karte');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click('#menu-toggle');
  await page.click('[data-page=map]');
  await page.waitForSelector('main .map-canvas.leaflet-container');
  await page.waitForTimeout(400);
  check(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth) <= 0, 'Karte auf dem Handy ohne seitliches Scrollen');
  await shot('45-karte-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  // Schalter: Kartenhintergrund aus – dann geht für die Karte gar nichts mehr ins Netz
  await page.click('[data-page=settings]');
  await page.click('[data-tab=schalter]').catch(() => {});
  await page.waitForFunction(() => /Adressen in/.test(document.querySelector('main [data-address-state]')?.textContent || ''), null, { timeout: 6000 }).catch(() => {});
  check(/\d+ Adressen in \d+ Straßen/.test(await page.locator('main [data-address-state]').textContent()), 'Einstellungen zeigen den Stand der Adressdaten');
  await page.uncheck('main .switch input[name=map_tiles]');
  await page.selectOption('main select[name=kenntnis_hoechstfrist]', '180');   // 0.55: Höchstfrist und ausgenommene Angaben
  await page.click('main .kn-ohne summary');
  await page.check('main .kn-ohne input[value=phone_work]');
  await page.click('main form[data-save] button[type=submit]');
  await toast();
  const kEin = await page.evaluate(() => fetch('/api/data?year=' + new Date().getFullYear()).then((r) => r.json()).then((d) => [d.settings.kenntnis_hoechstfrist, d.settings.kenntnis_ohne]));
  check(kEin[0] === '180' && kEin[1] === 'phone_work' && (await page.locator('main [data-ohne-zahl]').textContent()).includes('1 ausgenommen'), `Einstellungen: Höchstfrist und ausgenommene Angabe gespeichert (${kEin} / ${await page.locator('main [data-ohne-zahl]').textContent()})`);
  const before = tiles.length;
  await page.click('[data-page=map]');
  await page.waitForSelector('main .map-canvas.map-plain');
  await page.waitForTimeout(600);
  check(tiles.length === before && (await page.locator('main .map-side').textContent()).includes('Kartenhintergrund ist ausgeschaltet'), 'Schalter aus: keine Kartenbilder aus dem Netz');
  await shot('46-karte-ohne-hintergrund');
  check(outside.length === 0, 'Keine Anfrage an fremde Adressen' + (outside.length ? ': ' + outside.slice(0, 3).join(' | ') : ''));

  // 0.52: Ortsverband nach Adresse – Gebiet festlegen, abgleichen, Vorschlag im neuen Mitglied, „geworben von“ (erfundene Mitglieder)
  await page.click('[data-page=settings]');
  await page.click('[data-tab=gliederung]');
  await page.waitForSelector('main [data-ov-gebiete-info]');
  await page.selectOption('#ov-kv', '5100');
  await page.locator('main tbody tr', { hasText: 'Testdorf' }).locator('[data-ov-edit]').click();
  await page.waitForSelector('#ov-form input[name=stadtteil][value=Ottensen]');
  check(await page.locator('#ov-form input[name=stadtteil][value="Eimsbüttel"]').count() === 0, 'Gebiet: nur Stadtteile des eigenen Kreisverbands');
  await page.check('#ov-form input[name=stadtteil][value=Ottensen]');
  await shot('47-ov-gebiet');
  await page.click('#ov-form button[type=submit]');
  await toast();
  check(await page.waitForFunction(() => [...document.querySelectorAll('main [data-ov-gebiet]')].some((td) => td.textContent.includes('Ottensen')), null, { timeout: 5000 })
    .then(() => true, () => false), 'Gebiet gespeichert und in der Tabelle der Ortsverbände');
  const ova = await page.evaluate(async () => {
    const { csrf } = await (await fetch('/api/status')).json();
    const add = async (number, street, zip, city, kv) => (await (await fetch('/api/member', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ number, first_name: 'Ole', last_name: `Abgleich${number}`, birth: '2001-01-01', joined: '2025-01-01', kv, street, zip, city,
        mobile: '0151 00000042', gender: 'D' }) })).json()).id;
    const data = await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json();
    return { gleich: await add('O-1', 'Musterweg 4', '20000', 'Hamburg', '5100'), anders: await add('O-2', 'Musterweg 5', '20000', 'Hamburg', '5300'),
      kiel: await add('O-3', 'Testgasse 1', '24103', 'Kiel', '5100'), testdorf: data.ovs.find((o) => o.name === 'Testdorf').id };
  });
  await page.reload();
  await page.waitForSelector('.sidebar');
  await page.click('[data-page=members]');
  await page.click('main [data-ov-abgleich]');
  await page.waitForSelector('#modal [data-ova-form]');
  // Gebiete auch aus der Mitgliederverwaltung (Prüfbefund 0.52: der Landesmitgliederbeauftragte hat kein Einstellungsrecht)
  await page.click('#modal [data-ova-gliederung]');
  check(await page.waitForFunction(() => [...document.querySelectorAll('#modal [data-gebiet-zelle]')].some((td) => td.textContent.includes('Ottensen')), null, { timeout: 5000 })
    .then(() => true, () => false), 'Abgleich → Gebiete der Ortsverbände (ohne Einstellungen)');
  await page.click('#modal [data-gebiete-zurueck]');
  await page.waitForSelector('#modal [data-ova-form]');
  const wahl = (id) => page.inputValue(`#modal [data-ova-wahl="${id}"]`);
  check(await wahl(ova.gleich) === `ov:${ova.testdorf}`, 'Abgleich: Vorschlag im selben Kreisverband vorausgewählt');
  check(await wahl(ova.anders) === '' && (await page.locator(`#modal [data-ova-row="${ova.anders}"]`).textContent()).includes('anderer Kreisverband'),
    'Abgleich: Wechsel des Kreisverbands markiert und nicht vorausgewählt');
  check((await page.locator(`#modal [data-ova-fehler] [data-ova-row="${ova.kiel}"]`).textContent()).includes('außerhalb Hamburgs'), 'Abgleich: Adresse außerhalb Hamburgs unter „Adresse prüfen“');
  await page.click(`#modal [data-ova-edit="${ova.kiel}"]`);   // aus dem Abgleich bearbeiten: Angaben, die nur in der Akte stehen, bleiben erhalten
  await page.waitForSelector('#member-form');
  check(await page.inputValue('#member-form input[name=mobile]') === '0151 00000042', 'Abgleich → Bearbeiten: Dialog mit allen Angaben (auch Handy)');
  await page.click('#member-form button[type=submit]');
  await page.waitForSelector('#modal [data-ova-form]');
  check(await page.evaluate(async (id) => (await (await fetch(`/api/member-account?id=${id}`)).json()).member.mobile === '0151 00000042', ova.kiel),
    'Abgleich → Bearbeiten → Speichern: Handy bleibt erhalten');
  await page.selectOption(`#modal [data-ova-wahl="${ova.kiel}"]`, 'fest');
  await shot('48-ov-abgleich');
  await page.click('#modal [data-ova-ok]');
  const ovaToast = await toast();
  check(/\d+ Mitglieder? geändert, 1 mit festem Ortsverband/.test(ovaToast) && ovaToast.includes('Sicherung vorher'), `Abgleich übernommen, vorher gesichert (${ovaToast})`);
  check(await page.evaluate(async (o) => {
    const ms = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members;
    const by = (id) => ms.find((m) => m.id === id);
    return by(o.gleich).ov_id === o.testdorf && by(o.anders).kv === '5300' && !by(o.anders).ov_id && by(o.kiel).ov_fest === 1;
  }, ova), 'Abgleich: nur die Auswahl übernommen (Wechsel des Kreisverbands nicht), „Ortsverband fest“ gesetzt');
  await page.waitForFunction((id) => document.querySelector('#modal [data-ova-form]') && !document.querySelector(`#modal [data-ova-row="${id}"]`), ova.gleich, { timeout: 5000 }).catch(() => {});
  check(await page.locator(`#modal [data-ova-row="${ova.gleich}"], #modal [data-ova-row="${ova.kiel}"]`).count() === 0
    && await page.locator(`#modal [data-ova-row="${ova.anders}"]`).count() === 1, 'Abgleich danach: übernommene und feste Mitglieder sind weg, der Rest bleibt');
  await page.setViewportSize({ width: 390, height: 844 });
  check(await page.evaluate(() => document.querySelector('#modal').scrollWidth - document.querySelector('#modal').clientWidth) <= 0, 'Abgleich auf dem Handy ohne seitliches Scrollen');
  await page.setViewportSize({ width: 1440, height: 900 });
  await dialogClose();
  await page.click('[data-new]');
  // 0.53: Mitgliedsnummer wird vorgeschlagen (änderbar), Bankverbindung am Mitglied
  check(await page.waitForFunction(() => document.querySelector('#member-form input[name=number]')?.value
    && !document.querySelector('#member-form [data-nummer-vorschlag]').hidden, null, { timeout: 5000 }).then(() => true, () => false),
    'Neues Mitglied: Mitgliedsnummer vorgeschlagen');
  await page.fill('#member-form input[name=number]', 'O-4');
  await page.fill('#member-form input[name=iban]', 'DE02 1203 0000 0000 2020 51');
  await page.fill('#member-form input[name=first_name]', 'Nele');
  await page.fill('#member-form input[name=last_name]', 'Neumitglied');
  await page.fill('#member-form input[name=birth]', '2002-02-02');
  await page.fill('#member-form input[name=joined]', '2026-01-01');
  await page.fill('#member-form input[name=street]', 'Musterweg 6');
  await page.fill('#member-form input[name=zip]', '20000');
  await page.fill('#member-form input[name=city]', 'Hamburg');
  await page.locator('#member-form input[name=street]').focus();
  check(await page.waitForFunction(() => (document.querySelector('#member-form [data-ov-vorschlag]')?.textContent || '').includes('vorausgewählt'), null, { timeout: 6000 })
    .then(() => true, () => false) && await page.inputValue('#member-form select[name=kv]') === '5100'
    && await page.inputValue('#member-form select[name=ov_id]') === String(ova.testdorf), 'Neues Mitglied: Kreis- und Ortsverband nach der Adresse vorausgewählt');
  await page.click('#member-form [data-werber-pick]');
  await page.fill('#preview #member-query', 'AbgleichO-1');
  await page.click('#preview [data-member]');
  check((await page.locator('#member-form [data-werber-name]').textContent()).includes('O-1') && await page.locator('#member-form input[name=geworben_text]').isHidden(),
    'Geworben von: Mitglied ausgewählt, Freitext ausgeblendet');
  await shot('49-mitglied-ov-vorschlag');
  await page.click('#member-form button[type=submit]');
  check((await toast()).includes('angelegt'), 'Neumitglied mit Vorschlag angelegt');
  check(await page.evaluate(async (o) => {
    const m = (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.find((x) => x.number === 'O-4');
    return m.ov_id === o.testdorf && m.geworben_von === o.gleich;
  }, ova), 'Neumitglied: Ortsverband und „geworben von“ gespeichert');
  const neuId = await page.evaluate(async () => (await (await fetch(`/api/data?year=${new Date().getFullYear()}`)).json()).members.find((x) => x.number === 'O-4').id);
  check(await page.evaluate(async (id) => {
    const m = (await (await fetch(`/api/member-account?id=${id}`)).json()).member;
    return m.iban === 'DE02120300000000202051' && !m.kontoinhaber;
  }, neuId), 'Neumitglied: IBAN gespeichert (kompakt), Kontoinhaber leer = Mitglied');
  await page.click('main [data-liste="iban-ohne-mandat"]');
  check(await page.waitForSelector(`main [data-member="${neuId}"]`, { timeout: 5000 }).then(() => true, () => false), 'Liste „IBAN ohne Mandat“ zeigt das Neumitglied');
  await page.check(`main [data-pick="${neuId}"]`);
  const [mandate] = await Promise.all([page.waitForEvent('download'), page.click('main .ml-bar [data-mandates]')]);
  check(mandate.suggestedFilename().startsWith('SEPA-Mandate-') && readFileSync(await mandate.path()).subarray(0, 4).toString() === '%PDF', 'SEPA-Mandate als PDF zum Unterschreiben');
  await shot('49b-iban-ohne-mandat');
  await page.click('main .ml-bar [data-unpick]');

  // 0.54: Auswertung – Dichte je Stadtteil als Flächen (jetzt mit Adressdaten): eigenes SVG ohne Leaflet, Umschalter, Legende, Rangliste
  await page.click('[data-page=auswertung]');
  await page.selectOption('#aw-kv', '');
  check(await page.waitForSelector('#aw-dichte .aw-karte svg path.aw-st', { timeout: 15000 }).then(() => true, () => false), 'Auswertung: Karte der Stadtteile gezeichnet');
  const awKarte = await page.evaluate(async () => {
    const geo = await (await fetch('/api/karte-gebiete')).json(), box = document.querySelector('#aw-dichte .aw-karte'), m = await import('/js/views/auswertung.js');
    const pfade = [...box.querySelectorAll('path.aw-st')], kante = 0.01, feld = [[[[10, 53.55], [10 + kante, 53.55], [10 + kante, 53.55 + kante], [10, 53.55 + kante]]]];
    return { alle: pfade.length === geo.stadtteile.length, titel: pfade.every((p) => /: \d/.test(p.querySelector('title')?.textContent || '')),
      gefaerbt: pfade.some((p) => /\bs[1-5]\b/.test(p.getAttribute('class'))), bezirke: box.querySelectorAll('.aw-bezirk').length, grenzen: box.querySelectorAll('path.aw-bz').length,
      label: box.querySelector('svg').getAttribute('role') === 'img' && !!box.querySelector('svg').getAttribute('aria-label'), leaflet: !!box.querySelector('.leaflet-container'),
      flaeche: m.flaecheKm2(feld), loch: m.flaecheKm2([[feld[0][0], feld[0][0]]]), klassen: m.klassen([0, 1, 1, 2, 3, 10]), stufen: [0, 1, 10].map((v) => m.stufe(v, m.klassen([0, 1, 1, 2, 3, 10]))) };
  });
  check(awKarte.alle && awKarte.titel && awKarte.gefaerbt && awKarte.bezirke === 7 && awKarte.grenzen === 7 && awKarte.label && !awKarte.leaflet,
    `Auswertung: alle Stadtteile als Flächen mit Hinweis, Bezirksgrenzen und Bezirksnamen (${JSON.stringify({ ...awKarte, flaeche: undefined })})`);
  check(Math.abs(awKarte.flaeche - 0.7313) < 0.005 && Math.abs(awKarte.loch) < 1e-9 && JSON.stringify(awKarte.klassen) === '[1,2,3,10]' && JSON.stringify(awKarte.stufen) === '[0,1,5]',
    `Auswertung: Fläche aus den Grenzen (0,01° × 0,01° bei Hamburg = ${awKarte.flaeche.toFixed(4)} km², Loch zählt ab) und Farbstufen`);
  check(await page.locator('#aw-dichte [data-dichte-legende] li').count() >= 3 && await page.locator('#aw-dichte .aw-reihen.rang li').count() >= 1
    && /Stadtteile ohne Mitglied\s*\d+ von \d+/.test(await page.locator('#aw-dichte .aw-liste').textContent()) && /^In \d+ von \d+ Stadtteilen/.test(await page.locator('#aw-t-dichte').textContent()),
    'Auswertung: Dichte mit Legende, stärksten Stadtteilen und Zahl der Stadtteile ohne Mitglied');
  await page.locator('#aw-dichte').scrollIntoViewIfNeeded();
  await page.evaluate(() => document.querySelector('#aw-dichte').scrollIntoView({ block: 'start' }));
  await shot('38-auswertung-dichte');
  await page.click('#aw-dichte [data-dichte=flaeche]');
  check((await page.locator('#aw-dichte [data-dichte-legende]').textContent()).includes('je km²') && await page.locator('#aw-dichte [data-dichte=flaeche][aria-pressed=true]').count() === 1
    && (await page.locator('#aw-dichte .blatt-fuss').textContent()).includes('keine Dichte je Einwohner'), 'Auswertung: Dichte je km² (keine Dichte je Einwohner)');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.waitForFunction(() => document.documentElement.classList.contains('compact'));
  check(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && document.querySelector('#aw-dichte .aw-karte').getBoundingClientRect().right <= window.innerWidth),
    'Auswertung: Karte der Stadtteile auf dem Handy (390 px) ohne seitliches Scrollen');
  await page.evaluate(() => document.querySelector('#aw-dichte').scrollIntoView({ block: 'start' }));
  await shot('38-auswertung-dichte-handy');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.waitForFunction(() => !document.documentElement.classList.contains('compact'));

  // Kleiner Bildschirm
  await page.setViewportSize({ width: 390, height: 844 });
  await page.click('#menu-toggle');                                          // Seitenleiste ist auf dem Handy ein Menü
  await page.click('[data-page=bank]');
  await shot('08-mobil');
  await page.setViewportSize({ width: 1440, height: 900 });

  // 0.48: Darstellung „Glas“ mit den Daten dieses Durchlaufs – hell und dunkel, danach zurück zu Klassisch
  const glassShots = async (prefix) => {
    for (const [id, name] of [['overview', 'start'], ['druck', 'druck-post'], ['mv-overview', 'mitglieder-ueberblick'], ['members', 'mitglieder'], ['bank', 'kontoauszuege'],
      ['budgets', 'haushalt'], ['auswertung', 'auswertung'], ['settings', 'einstellungen']]) {
      await page.click(`[data-page=${id}]`);
      await page.waitForTimeout(400);
      await shot(`${prefix}-${name}`);
      if (id === 'druck') check(await page.locator('main [data-art=rechnung] [data-drucken]').isVisible() && await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), `${prefix}: Druck & Post`);
    }
    await page.click('[data-page=members]');
    await page.click('main [data-liste=aktiv]');
    await page.locator('main [data-member]').first().click();
    await page.waitForSelector('#modal .akte-head');
    await shot(`${prefix}-akte`);
    await dialogClose();
  };
  await page.click('#darstellung');
  await page.waitForSelector('#modal [data-darstellung]');
  await page.click('#modal .ds-option:has(input[value=glas])');
  await page.click('#modal .ds-farben label:has(input[value=hell])');
  check(await page.evaluate(() => document.documentElement.dataset.design === 'glas' && document.documentElement.dataset.farbe === 'hell'), 'Darstellung: Glas hell');
  await shot('70-glas-darstellung');
  await dialogClose();
  await glassShots('71-glas');
  await page.click('#darstellung');
  await page.click('#modal .ds-farben label:has(input[value=dunkel])');
  check(await page.evaluate(() => document.documentElement.dataset.farbe === 'dunkel'), 'Darstellung: Glas dunkel');
  await dialogClose();
  await glassShots('72-glas-dunkel');
  await page.click('#darstellung');
  await page.click('#modal .ds-option:has(input[value=klassisch])');
  check(await page.evaluate(() => !document.documentElement.hasAttribute('data-design')), 'Darstellung: zurück zu Klassisch');
  await dialogClose();

  // Abmelden und wieder anmelden
  await page.click('#logout');
  await page.waitForSelector('.login');
  await shot('13-anmeldung');
  await login();
  check(true, 'Abmelden und Anmelden');

  // 6 bisherige + doppelte OV-Nummer + ungültige Steuernummer (0.59) + Beleg mit falschem Inhalt (0.58)
  // + vorhandenes Konto für eine weitere Kasse (0.60) + Stilllegen mit offenem Geldtransit (0.60)
  // + Buchung auf das Konto einer stillgelegten Kasse (0.60) + geschützte Datei (Kennwort fehlt, Kennwort falsch)
  const expected = 12 + (existsSync(lockedPath) ? 2 : 0);
  check(rejected === expected, `Nur die ${expected} absichtlich falschen Eingaben abgelehnt (${rejected})`);
  check(errors.length === 0, 'Keine Fehler in der Browser-Konsole' + (errors.length ? ': ' + errors.join(' | ') : ''));
} catch (e) {
  failures.push(e.message);
  console.log('ABBRUCH ' + e.stack);
} finally {
  clearInterval(confirmTimer);
  await browser?.close();
  server.kill();
  smtp.kill();
}
console.log(failures.length ? `\n${failures.length} Fehler` : '\nAlle Prüfungen bestanden');
process.exit(failures.length ? 1 : 0);
