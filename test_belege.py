"""Mehrere Belege je Eingangsrechnung und Auslagenerstattung (0.81, REGELN Nr. 56, Wunsch Lennert Gust 22.12.2026): weitere Belege
neben dem Hauptbeleg, Abruf für das Vorschaufenster, Wege des Servers mit Rechten und die Zahl in den Gesamtdaten. Nur erfundene Daten."""
import base64
import csv
import http.cookiejar
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import app
import belege
import bereinigung
import berichte
import freigabe
import rollen
import test_server   # Passwort und schnelles Hashing der Tests
import umsatzakte
import verbindlichkeiten
import zugang
from core import Store

PDF = b'%PDF-1.4 erfundener Beleg'
PNG = b'\x89PNG erfundenes Foto'
JPG = b'\xff\xd8\xff erfundener Bon'
XRECHNUNG = (Path(__file__).parent / 'tests' / 'beispiel-xrechnung.xml').read_bytes()
b64 = lambda raw: base64.b64encode(raw).decode()  # noqa: E731


def rechnung(store, ordner, betrag='40', endung='.pdf'):
    """Eingangsrechnung wie über den Server erfasst; mit `endung` liegt der Hauptbeleg im Belegordner. → (Kennung, Nummer)"""
    bill, nummer, datei = verbindlichkeiten.create(store, {'creditor': 'Druckerei Muster GmbH', 'ext_number': f'RE-{betrag}', 'issued': '2026-05-20', 'kv': 'LV',
                                                           'lines': [{'description': 'Flyer', 'amount': betrag, 'account': '4210'}]}, 'Test', endung)
    if datei:
        (ordner / datei).write_bytes(XRECHNUNG if endung == '.xml' else PDF)
    return bill, nummer


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ordner = Path(self.tmp.name) / 'Belege'
        self.ordner.mkdir()
        self.s = Store(Path(self.tmp.name) / 't.db')

    def tearDown(self):
        self.s.db.close()
        self.tmp.cleanup()

    def rechnung(self, betrag='40', endung='.pdf'):
        return rechnung(self.s, self.ordner, betrag, endung)

    def anheften(self, bill, name='Quittung.pdf', raw=PDF):
        """Wie der Server: prüfen, eintragen, Datei in den Belegordner schreiben."""
        suffix, inhalt = belege.datei(name, b64(raw))
        return belege.anheften(self.s, belege.RECHNUNG, bill, name, suffix, len(inhalt), 'Lena', lambda rid, nummer, datei: (self.ordner / datei).write_bytes(inhalt))

    def protokoll(self, aktion):
        return [json.loads(r[0]) for r in self.s.db.execute('SELECT detail FROM audit WHERE action=? ORDER BY id', (aktion,))]


class RechnungsbelegTests(Basis):
    def test_anheften_ansehen_entfernen(self):
        bill, nummer = self.rechnung()
        eins = self.anheften(bill, 'Quittung Taxi.pdf')
        zwei = self.anheften(bill, '../Bon vom Kiosk.JPG', JPG)
        self.assertEqual(sorted(f.name for f in self.ordner.iterdir()), sorted([f'{nummer}.pdf', f'Eingang-{bill}-{eins}.pdf', f'Eingang-{bill}-{zwei}.jpg']))
        self.assertEqual([(x['id'], x['name'], x['size'], x['von']) for x in belege.liste(self.s, belege.RECHNUNG, bill)],
                         [(eins, 'Quittung Taxi.pdf', len(PDF), 'Lena'), (zwei, 'Bon vom Kiosk.JPG', len(JPG), 'Lena')])
        self.assertEqual(belege.beleg(self.s, belege.RECHNUNG, zwei, self.ordner)['pfad'].read_bytes(), JPG)
        self.assertEqual(belege.entfernen(self.s, belege.RECHNUNG, eins, self.ordner, 'Tom'), bill)
        self.assertEqual(sorted(f.name for f in self.ordner.iterdir()), sorted([f'{nummer}.pdf', f'Eingang-{bill}-{zwei}.jpg']))   # der Hauptbeleg bleibt
        self.assertEqual(self.protokoll('Eingangsrechnung: Beleg angeheftet')[0], {'bill_id': bill, 'beleg': eins, 'datei': 'Quittung Taxi.pdf'})
        self.assertEqual(self.protokoll('Eingangsrechnung: Beleg entfernt'), [{'bill_id': bill, 'beleg': eins, 'datei': 'Quittung Taxi.pdf'}])
        with self.assertRaises(ValueError):
            belege.beleg(self.s, belege.RECHNUNG, eins, self.ordner)
        self.assertGreater(self.anheften(bill), zwei)                               # Kennung und Dateiname werden nie neu vergeben

    def test_nur_pdf_png_jpg(self):
        bill, _ = self.rechnung()
        for name, raw in (('rechnung.xml', XRECHNUNG), ('seite.html', b'<html>'), ('getarnt.pdf', b'MZ kein PDF')):
            with self.assertRaises(ValueError, msg=name):
                self.anheften(bill, name, raw)
        self.assertEqual(belege.liste(self.s, belege.RECHNUNG, bill), [])

    def test_hoechstzahl_je_rechnung(self):
        bill, _ = self.rechnung()
        andere, _ = self.rechnung('45')
        for _ in range(belege.MAX_BELEGE):
            self.anheften(bill)
        with self.assertRaises(ValueError):
            self.anheften(bill)
        self.assertEqual(len(belege.liste(self.s, belege.RECHNUNG, bill)), belege.MAX_BELEGE)
        self.anheften(andere)                                                       # die Grenze gilt je Rechnung

    def test_unbekannte_rechnung(self):
        for fremd in (9999, '1', None, True, 2 ** 70):
            with self.assertRaises(ValueError, msg=fremd):
                self.anheften(fremd)
        self.assertEqual((list(self.ordner.iterdir()), self.s.db.execute('SELECT COUNT(*) FROM bill_belege').fetchone()[0]), ([], 0))

    def test_gesamtdaten_zaehlen_alle_belege(self):
        nur_haupt, mit_weiteren, nur_weitere, ohne = self.rechnung('10'), self.rechnung('20'), self.rechnung('30', None), self.rechnung('40', None)
        self.anheften(mit_weiteren[0])
        self.anheften(mit_weiteren[0], 'Foto.png', PNG)
        self.anheften(nur_weitere[0])
        zahl = {b['id']: b['belege'] for b in self.s.snapshot(2026)['bills']}
        self.assertEqual([zahl[b[0]] for b in (nur_haupt, mit_weiteren, nur_weitere, ohne)], [1, 3, 1, 0])

    def test_belege_einer_rechnung_fuer_die_vorschau(self):
        bill, nummer = self.rechnung()
        foto = self.anheften(bill, 'Foto.png', PNG)
        ansicht = belege.eingangsrechnung(self.s, bill)
        self.assertEqual(ansicht['rechnung'], {'id': bill, 'number': nummer, 'kind': 'external', 'creditor': 'Druckerei Muster GmbH'})
        self.assertRegex(ansicht['belege'][1].pop('am'), r'^\d{4}-\d\d-\d\dT')
        self.assertEqual(ansicht['belege'], [
            {'id': None, 'name': f'{nummer}.pdf', 'haupt': True, 'url': f'/api/bill-file?id={bill}', 'art': 'pdf'},
            {'id': foto, 'name': 'Foto.png', 'size': len(PNG), 'von': 'Lena', 'haupt': False, 'url': f'/api/bill-beleg?id={foto}', 'art': 'bild'}])
        e, enummer = self.rechnung('45', '.xml')                                     # E-Rechnung: im Fenster nur die Sichtfassung
        self.assertEqual(belege.eingangsrechnung(self.s, e)['belege'],
                         [{'id': None, 'name': f'{enummer}.xml', 'haupt': True, 'url': f'/api/bill-file?id={e}&view=1', 'art': 'xml'}])
        ohne, _ = self.rechnung('50', None)
        self.assertEqual(belege.eingangsrechnung(self.s, ohne)['belege'], [])
        jpg = self.anheften(ohne, 'Bon.jpeg', JPG)
        self.assertEqual([(x['id'], x['haupt'], x['art']) for x in belege.eingangsrechnung(self.s, ohne)['belege']], [(jpg, False, 'bild')])
        for fremd in (9999, 'x', None):
            with self.assertRaises(ValueError):
                belege.eingangsrechnung(self.s, fremd)


class VerbraucherTests(Basis):
    """Überall, wo das Programm fragt, ob eine Eingangsrechnung einen Beleg hat, zählen weitere Belege mit – auch ohne Hauptbeleg."""
    def bezahlt(self, bill, betrag, tag='2026-06-01'):
        raw = f'Datum;Betrag;Name;Verwendungszweck;Bankreferenz\n{tag};-{betrag};Druckerei Muster GmbH;RE-{betrag};u{betrag}\n'.encode()
        self.s.import_bank(self.s.preview_bank(raw, f'auszug-{betrag}.csv'), [2], 'Test')
        bid = self.s.db.execute('SELECT MAX(id) FROM bank').fetchone()[0]
        self.s.book(bid, [{'amount': f'-{betrag}', 'bill_id': bill}], 'Test')
        return bid

    def test_kontoumsatz_kennt_die_weiteren_belege(self):
        (haupt, nummer), (nur_weitere, nummer2), (ohne, _) = self.rechnung('40'), self.rechnung('45', None), self.rechnung('50', None)
        quittung = self.anheften(haupt, 'Quittung Taxi.pdf')
        bon = self.anheften(nur_weitere, 'Bon.png', PNG)
        a, b, c = self.bezahlt(haupt, '40'), self.bezahlt(nur_weitere, '45'), self.bezahlt(ohne, '50')
        self.assertEqual(umsatzakte.akte(self.s, a)['verknuepft'], [
            {'art': 'eingangsrechnung', 'titel': f'Eingangsrechnung {nummer}', 'url': f'/api/bill-file?id={haupt}'},
            {'art': 'eingangsrechnung', 'titel': f'Eingangsrechnung {nummer} – Quittung Taxi', 'url': f'/api/bill-beleg?id={quittung}'}])
        self.assertEqual(umsatzakte.akte(self.s, b)['verknuepft'],
                         [{'art': 'eingangsrechnung', 'titel': f'Eingangsrechnung {nummer2} – Bon', 'url': f'/api/bill-beleg?id={bon}'}])
        zeilen = {x['id']: x for x in self.s.snapshot(2026)['bank']}
        self.assertEqual([(zeilen[i]['belege'], zeilen[i]['ohne_beleg']) for i in (a, b, c)], [(2, False), (1, False), (0, True)])
        self.assertEqual(umsatzakte.ohne_beleg(self.s, 2026), 1)
        out = io.BytesIO()                                                           # Kontoumsätze als ZIP nehmen sie mit
        berichte.umsatz_paket(self.s, 2026, None, self.ordner.parent, out)
        z = zipfile.ZipFile(out)
        self.assertEqual(sorted(n.split('/Belege/', 1)[1] for n in z.namelist() if '/Belege/' in n),
                         [f'2026-06-01_0001-1_Eingangsrechnung {nummer}.pdf', f'2026-06-01_0001-2_Eingangsrechnung {nummer} _ Quittung Taxi.pdf',
                          f'2026-06-01_0002-1_Eingangsrechnung {nummer2} _ Bon.png'])

    def test_pruefpaket_und_freigabe(self):
        (haupt, nummer), (nur_weitere, nummer2), (ohne, nummer3) = self.rechnung('40'), self.rechnung('45', None), self.rechnung('50', None)
        self.anheften(haupt, 'Quittung Taxi.pdf')
        self.anheften(haupt, 'Foto.png', PNG)
        weg = self.anheften(nur_weitere, 'Bon.jpg', JPG)
        self.anheften(nur_weitere, 'Beleg.pdf')
        (self.ordner / f'Eingang-{nur_weitere}-{weg}.jpg').unlink()
        out = io.BytesIO()
        berichte.audit_package(self.s, 2026, self.ordner.parent, out)
        z = zipfile.ZipFile(out)
        dateien = {n.split('/', 1)[1]: z.read(n) for n in z.namelist()}
        self.assertEqual(sorted(n for n in dateien if n.startswith('Belege/')),
                         [f'Belege/{nummer}-2-Quittung Taxi.pdf', f'Belege/{nummer}-3-Foto.png', f'Belege/{nummer}-{nummer}.pdf', f'Belege/{nummer2}-3-Beleg.pdf'])
        self.assertEqual(dateien[f'Belege/{nummer}-3-Foto.png'], PNG)
        spalte = {r[0]: r[10] for r in csv.reader(io.StringIO(dateien['Eingangsrechnungen-2026.csv'].decode('utf-8-sig')), delimiter=';')}
        self.assertEqual((spalte['Beleg'], spalte[nummer], spalte[nummer2], spalte[nummer3]), ('Belegdatei', f'{nummer}.pdf + 2 weitere', '2 weitere', 'fehlt'))
        _, hinweise = berichte.audit_files(self.s, 2026, self.ordner.parent)
        self.assertEqual({h for h in hinweise if 'fehlt' in h and 'Beleg' in h}, {f'Beleg fehlt: {nummer3} (Druckerei Muster GmbH)', f'Belegdatei fehlt: {nummer2} (Bon.jpg)'})
        bericht = {b['number']: b for b in freigabe.report(self.s, 2026, 2)['bills']}
        self.assertEqual([(bericht[n]['attachment'], 'Beleg fehlt' in bericht[n]['findings']) for n in (nummer, nummer2, nummer3)],
                         [(True, False), (True, False), (False, True)])

    def test_bereinigung_loescht_keine_eingangsrechnungen(self):
        """Die Bereinigung löscht Eingangsrechnungen nie (eine vor dem Stichtag hält sie auf) – ihre weiteren Belege bleiben also stehen."""
        alt, _ = self.rechnung('40')
        self.s.db.execute("UPDATE bills SET issued='2024-12-20' WHERE id=?", (alt,))
        self.s.db.commit()
        self.anheften(alt)
        with self.assertRaises(ValueError):
            bereinigung.purge_before(self.s, '2025-01-01', 'Test')
        self.assertEqual(len(belege.liste(self.s, belege.RECHNUNG, alt)), 1)


class ServerTests(unittest.TestCase):
    """Die Wege am laufenden Server: „Buchhaltung lesen“ sieht die Belege, nur „Buchhaltung schreiben“ heftet an und entfernt; CSRF."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.vorher = (app.DATA, app.DB, app.BACKUPS)
        app.DATA = Path(cls.tmp.name)
        app.DB = app.DATA / 'finanzen.sqlite3'
        (app.DATA / 'Importe').mkdir()
        (app.DATA / 'Belege').mkdir()
        app.BACKUPS = app.DATA / 'Sicherungen-Test'
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, 'Schatzmeisterin Test', test_server.PASSWORT, create=True)   # erste Person: alle Rechte
            leitung = store.db.execute("SELECT id FROM roles WHERE name='Landesgeschäftsführer'").fetchone()[0]   # Buchhaltung lesen
            rollen.save_user(store.db, {'name': 'leser.test', 'vorname': 'Test', 'nachname': 'Leser', 'email': 'leser@example.org',
                                        'password': test_server.PASSWORT, 'roles': [leitung]}, 'Test')
            cls.bill, cls.nummer = rechnung(store, app.DATA / 'Belege')
        finally:
            store.db.close()
        cls.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.url = f'http://127.0.0.1:{cls.server.server_port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        app.DATA, app.DB, app.BACKUPS = cls.vorher
        app.SESSIONS.clear()
        cls.tmp.cleanup()

    def sitzung(self, name=None):
        """Anfragen mit eigener Sitzung; mit Namen angemeldet. → (request, CSRF-Token)"""
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        def request(path, data=None, csrf=None, kopf=None):
            headers = {'Origin': self.url, **({'Content-Type': 'application/json'} if data is not None else {}), **({'X-CSRF-Token': csrf} if csrf else {}), **(kopf or {})}
            return client.open(urllib.request.Request(self.url + path, json.dumps(data).encode() if data is not None else None, headers))
        csrf = json.load(request('/api/login', {'name': name, 'password': test_server.PASSWORT}))['csrf'] if name else None
        return request, csrf

    def fehler(self, request, path, data=None, csrf=None):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            request(path, data, csrf)
        return cm.exception.code, json.load(cm.exception).get('error', '')

    def test_dokumente_im_vorschaufenster(self):
        """Das Vorschaufenster bettet Belege als iframe ein: Dokumente (inline) darf nur dieselbe Herkunft einbetten, alles andere niemand."""
        lesen, _ = self.sitzung('leser.test')
        dokument = lesen(f'/api/bill-file?id={self.bill}').headers
        self.assertEqual((dokument['X-Frame-Options'], dokument['Content-Disposition']), ('SAMEORIGIN', f'inline; filename="{self.nummer}.pdf"'))
        self.assertIn("frame-ancestors 'self'", dokument['Content-Security-Policy'])
        self.assertIn("script-src 'self'", dokument['Content-Security-Policy'])
        for path in (f'/api/bill-belege?id={self.bill}', '/'):
            andere = lesen(path).headers
            self.assertEqual(andere['X-Frame-Options'], 'DENY', path)
            self.assertIn("frame-ancestors 'none'", andere['Content-Security-Policy'], path)

    def test_fehler_im_vorschaufenster_lesbar(self):
        """Fehler (Beleg fehlt, abgemeldet) zeigt das Vorschaufenster als Text statt als blockierten Rahmen – nur für Anfragen eines iframe."""
        for name, path, status, text in ((None, '/api/bill-beleg?id=1', 401, 'Bitte anmelden.'),
                                         ('leser.test', '/api/bill-beleg?id=999999', 400, 'Beleg nicht gefunden.')):
            request, _ = self.sitzung(name)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                request(path, kopf={'Sec-Fetch-Dest': 'iframe'})
            e = cm.exception
            self.assertEqual((e.code, e.headers['X-Frame-Options'], e.headers['Content-Type']), (status, 'SAMEORIGIN', 'text/html; charset=utf-8'), path)
            self.assertIn(text, e.read().decode())
            self.assertEqual(self.fehler(request, path), (status, text), path)   # ohne iframe weiter JSON (und DENY)

    def test_wege_und_rechte(self):
        gast, _ = self.sitzung()
        for path in (f'/api/bill-belege?id={self.bill}', '/api/bill-beleg?id=1'):
            self.assertEqual(self.fehler(gast, path)[0], 401, path)               # ohne Sitzung nichts
        schreiben, csrf = self.sitzung('Schatzmeisterin Test')
        lesen, csrf_lesen = self.sitzung('leser.test')
        quittung = {'name': 'Quittung Taxi.pdf', 'content': b64(PDF)}
        for path, data in (('/api/bill-beleg', {'id': self.bill, 'file': quittung}), ('/api/bill-beleg-entfernen', {'id': 1})):
            self.assertEqual(self.fehler(schreiben, path, data)[0], 403, path)    # ohne CSRF
            self.assertEqual(self.fehler(lesen, path, data, csrf_lesen)[0], 403, path)   # „Buchhaltung lesen“ heftet nichts an
        eins = json.load(schreiben('/api/bill-beleg', {'id': self.bill, 'file': quittung}, csrf))['id']
        zwei = json.load(schreiben('/api/bill-beleg', {'id': self.bill, 'file': {'name': 'Foto.png', 'content': b64(PNG)}}, csrf))['id']
        ansicht = json.load(lesen(f'/api/bill-belege?id={self.bill}'))
        self.assertEqual(ansicht['rechnung']['number'], self.nummer)
        self.assertEqual([(x['id'], x['name'], x['url']) for x in ansicht['belege']],
                         [(None, f'{self.nummer}.pdf', f'/api/bill-file?id={self.bill}'), (eins, 'Quittung Taxi.pdf', f'/api/bill-beleg?id={eins}'),
                          (zwei, 'Foto.png', f'/api/bill-beleg?id={zwei}')])
        antwort = lesen(f'/api/bill-beleg?id={eins}')
        self.assertEqual((antwort.read(), antwort.headers['Content-Type'], antwort.headers['Content-Disposition']),
                         (PDF, 'application/pdf', f'inline; filename="Eingang-{self.bill}-{eins}.pdf"'))
        self.assertEqual(lesen(f'/api/bill-beleg?id={zwei}').headers['Content-Type'], 'image/png')
        zeile = [b for b in json.load(lesen('/api/data?year=2026'))['bills'] if b['id'] == self.bill][0]
        self.assertEqual(zeile['belege'], 3)
        self.assertIn('PDF, PNG oder JPG', self.fehler(schreiben, '/api/bill-beleg', {'id': self.bill, 'file': {'name': 'r.xml', 'content': b64(XRECHNUNG)}}, csrf)[1])
        for kaputt in ('text', None, {'name': 'a.pdf'}):
            self.assertEqual(self.fehler(schreiben, '/api/bill-beleg', {'id': self.bill, 'file': kaputt}, csrf)[0], 400, kaputt)
        for fremd in (999999, 'x', None):
            self.assertEqual(self.fehler(schreiben, '/api/bill-beleg', {'id': fremd, 'file': quittung}, csrf)[0], 400, fremd)
            self.assertEqual(self.fehler(schreiben, '/api/bill-beleg-entfernen', {'id': fremd}, csrf)[0], 400, fremd)
        for adresse in ('/api/bill-belege?id=999999', '/api/bill-belege?id=abc', '/api/bill-beleg?id=999999', f'/api/bill-beleg?id={2 ** 70}'):
            self.assertEqual(self.fehler(lesen, adresse)[0], 400, adresse)
        self.assertEqual(json.load(schreiben('/api/bill-beleg-entfernen', {'id': eins}, csrf)), {'bill_id': self.bill})
        self.assertEqual(self.fehler(lesen, f'/api/bill-beleg?id={eins}'), (400, 'Beleg nicht gefunden.'))
        self.assertEqual(sorted(f.name for f in (app.DATA / 'Belege').iterdir()), sorted([f'{self.nummer}.pdf', f'Eingang-{self.bill}-{zwei}.png']))
        self.assertEqual(lesen(f'/api/bill-file?id={self.bill}').read(), PDF)       # der Hauptbeleg bleibt


if __name__ == '__main__':
    unittest.main()
