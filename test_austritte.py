"""Austritte aus einer Datei abgleichen (0.61, REGELN Nr. 41) – nur erfundene Mitglieder."""
import base64
import http.cookiejar
import io
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, datetime
from pathlib import Path

import openpyxl

import app
import austritte
import kenntnis
import mitglieder
import test_server
import zugang
from core import Store

KOPF = 'Mitgliedsnummer;Anrede;Titel;Vorname;Nachname;Austrittsdatum;Inaktiv_Ab;Kontostand'


def csv(*zeilen):
    return '\n'.join((KOPF, *zeilen)).encode()


def anlegen(store, number, first, last, joined='2021-01-01', **extra):
    return store.member({'number': number, 'first_name': first, 'last_name': last, 'street': 'Musterweg 1', 'zip': '20001', 'city': 'Hamburg',
                         'birth': '2000-02-01', 'joined': joined, 'kv': '5100', **extra}, 'Test')


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / 't.db')
        self.anna = anlegen(self.s, '1001', 'Anna', 'Beispiel')
        self.bernd = anlegen(self.s, '0001002', 'Bernd Otto', 'von Muster')
        self.clara = anlegen(self.s, '1003', 'Clara', 'Probe', title='Dr.', external_balance='12,00')
        self.dora = anlegen(self.s, '1004', 'Dora', 'Schon')
        mitglieder.austritt(self.s, self.dora, '2024-12-31', 'Umzug', 'Test')

    def tearDown(self):
        self.s.db.close()
        self.tmp.cleanup()

    def m(self, mid):
        return dict(self.s.db.execute('SELECT * FROM members WHERE id=?', (mid,)).fetchone())

    def vorschau(self, *zeilen):
        return austritte.vorschau(self.s, csv(*zeilen), 'austritte.csv')

    def zeile(self, prev, row_no):
        return next(r for r in prev['rows'] if r['row_no'] == row_no)


VOLL = 'Mitgliedsnummer;Anrede;Vorname;Nachname;Straße;PLZ;Ort;Geburtsdatum;Eintrittsdatum;Kreisverband;Austrittsdatum;Kontostand;E-Mail'


def voll(*zeilen):
    return '\n'.join((VOLL, *zeilen)).encode()


class AnlegenTests(Basis):
    """Ab 0.68 (Wunsch Lennert Gust 10.12.2026): Ausgetretene, die das Programm nicht kennt, mit allen Angaben der Datei anlegen."""
    def vorschau_voll(self, *zeilen):
        return austritte.vorschau(self.s, voll(*zeilen), 'austritte.csv')

    def test_unbekannte_werden_mit_allen_angaben_angelegt(self):
        p = self.vorschau_voll('2001;Frau;Erika;Musterfrau;Beispielweg 7;20002;Hamburg;03.04.1999;01.02.2018;5100;31.12.2025;-30;erika@example.org',
                               '1001;Frau;Anna;Beispiel;Musterweg 1;20001;Hamburg;01.02.2000;01.01.2021;5100;31.12.2025;;',
                               '2003;Herr;Max;Ohnekreis;Weg 2;20003;Hamburg;01.01.2001;01.01.2020;;31.12.2025;;',
                               '2004;Herr;Otto;Bleibt;Weg 3;20004;Hamburg;01.01.2001;01.01.2020;5100;;;')
        neu, anna, ohne_kv, ohne_austritt = (self.zeile(p, n) for n in (2, 3, 4, 5))
        self.assertEqual((neu['state'], neu['kv'], neu['left'], neu['hinweis']), ('anlegen', '5100', '2025-12-31', ''))
        self.assertEqual((anna['state'], ohne_austritt['state'], p['counts']['anlegen'], p['anlegen_fehlt']), ('eintragen', 'ohne', 1, []))
        self.assertEqual(ohne_kv['state'], 'fehlt')
        self.assertIn('Anlegen nicht möglich: Kreisverband fehlt.', ohne_kv['hinweis'])
        vorher = self.s.db.execute('SELECT COUNT(*) FROM members').fetchone()[0]
        res = austritte.uebernehmen(self.s, p, [2, 3], 'Test', 'laut Liste')
        self.assertEqual((res['angelegt'], res['eingetragen']), (1, 1))
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM members').fetchone()[0], vorher + 1)
        m = dict(self.s.db.execute("SELECT * FROM members WHERE number='2001'").fetchone())
        self.assertEqual((m['name'], m['salutation'], m['street'], m['zip'], m['city'], m['birth'], m['joined'], m['kv'], m['email']),
                         ('Erika Musterfrau', 'Frau', 'Beispielweg 7', '20002', 'Hamburg', '1999-04-03', '2018-02-01', '5100', 'erika@example.org'))
        self.assertEqual((m['left_on'], m['left_reason'], m['external_balance']), ('2025-12-31', 'laut Liste', -3000))
        self.assertTrue(any('angelegt' in e['text'] for e in mitglieder.verlauf(self.s, m['id'])))
        detail = json.loads(self.s.db.execute("SELECT detail FROM audit WHERE action='Mitglied angelegt' ORDER BY id DESC").fetchone()[0])
        self.assertEqual((detail['number'], detail['grund']), ('2001', austritte.GRUND))   # Herkunft: Sammelpunkt unter „Zur Kenntnis“
        self.assertEqual(json.loads(self.s.db.execute("SELECT detail FROM audit WHERE action='Austritte abgeglichen'").fetchone()[0])['angelegt'], 1)

    def test_format_der_einlesedatei(self):
        # Antwort Lennert Gust 10.12.2026: Die Austrittsliste ist aufgebaut wie die Einlesedatei (Export der CDU-Mitgliederverwaltung) –
        # erfundene Person, Spaltenköpfe wie finanzen_mitglieder_gesamt.csv plus Austrittsdatum, Windows-1252, CRLF
        kopf = ('LVKV_Name;Ortsverband;Ortsbezeichnung;Mitgliedsnummer;Anrede;Briefanrede_1;Titel;Adelname;Vorname;Nachname;Strasse;PLZ;PLZ_Ort;'
                'Nationalität;Geschlecht;Geburtstag;Geburtsmonat;Geburtsjahr;Jahre;Vereine;Verein_Eintritt;KV_Eintritt;Jubiläumjahre;Beitragsfrei;'
                'Gastmitglied;Verein;Kontostand;Jahresbeitrag;Zahler_Zahlungsart;Telefon_Privat;Handy_Privat;Email_Privat;Austrittsdatum')
        zeile = ('Hamburg-Altona;12;Testort;T0000000009;Frau;Liebe Paula;;;Paula;Probe;Teststraße 9;21999;21999 Teststadt;D;W;'
                 '17;8;2002;24;JU;14.09.22;03.10.22;3;N;N;JU;-30;30;R;040 123;0170 123;paula@example.org;30.11.2025')
        p = austritte.vorschau(self.s, ('\r\n'.join([kopf, zeile]) + '\r\n').encode('cp1252'), 'austritte.csv')
        self.assertEqual((p['anlegen_fehlt'], self.zeile(p, 2)['state']), ([], 'anlegen'))
        self.assertEqual(austritte.uebernehmen(self.s, p, [2], 'Test', '')['angelegt'], 1)
        m = dict(self.s.db.execute("SELECT * FROM members WHERE number='T0000000009'").fetchone())
        self.assertEqual((m['name'], m['street'], m['zip'], m['city'], m['birth'], m['joined'], m['kv'], m['email'], m['payment_method']),
                         ('Paula Probe', 'Teststraße 9', '21999', 'Teststadt', '2002-08-17', '2022-09-14', '5100', 'paula@example.org', 'R'))
        self.assertEqual((m['left_on'], m['external_balance']), ('2025-11-30', -3000))

    def test_namensgleiche_und_unklare_nummern_werden_nicht_angelegt(self):
        anlegen(self.s, '01234', 'Eva', 'Erste')
        anlegen(self.s, '001234', 'Ida', 'Zweite')
        p = self.vorschau_voll('9001;Frau;Anna;Beispiel;Weg 1;20001;Hamburg;01.02.2000;01.01.2021;5100;31.12.2025;;',   # gleicher Name: Treffer
                               '1234;Frau;Neue;Person;Weg 1;20001;Hamburg;01.02.2000;01.01.2021;5100;31.12.2025;;')     # Nummer mehrdeutig
        self.assertEqual(self.zeile(p, 2)['state'], 'pruefen')
        unklar = self.zeile(p, 3)
        self.assertEqual(unklar['state'], 'fehlt')
        self.assertIn('passt ohne führende Nullen zu 2 Mitgliedern', unklar['hinweis'])
        self.assertEqual(p['counts']['anlegen'], 0)

    def test_ohne_pflichtspalten_nennt_die_vorschau_was_fehlt(self):
        p = self.vorschau('2001;Frau;;Erika;Musterfrau;31.12.2025;;-30')   # wie die Musterdatei: nur Nummer, Name, Austritt, Kontostand
        self.assertEqual((self.zeile(p, 2)['state'], p['counts']['anlegen']), ('fehlt', 0))
        self.assertEqual(p['anlegen_fehlt'], ['Straße', 'PLZ', 'Ort', 'Geburtsdatum', 'Eintrittsdatum', 'Kreisverband'])

    def test_inzwischen_angelegt_bricht_alles_ab(self):
        p = self.vorschau_voll('2001;Frau;Erika;Musterfrau;Beispielweg 7;20002;Hamburg;03.04.1999;01.02.2018;5100;31.12.2025;;',
                               '1001;Frau;Anna;Beispiel;Musterweg 1;20001;Hamburg;01.02.2000;01.01.2021;5100;31.12.2025;;')
        anlegen(self.s, '2001', 'Erika', 'Musterfrau')
        with self.assertRaisesRegex(ValueError, 'inzwischen angelegt'):
            austritte.uebernehmen(self.s, p, [2, 3], 'Test')
        self.assertIsNone(self.m(self.anna)['left_on'])                 # alles oder nichts


class VorschauTests(Basis):
    def test_zustaende(self):
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2025;;0',            # 2 sicher
                          '1002;Herr;;Bernd;Muster;30.06.2025;;0',              # 3 führende Nullen
                          '1003;Frau;;Clara;Anders;31.12.2025;;5',              # 4 Nachname weicht ab
                          '1004;Frau;;Dora;Schon;31.12.2024;;0',                # 5 schon eingetragen
                          '9999;Herr;;Emil;Fremd;31.12.2023;;0',                # 6 nicht im Programm
                          '1001;Frau;;Anna;Beispiel;31.01.2026;;0',             # 7 doppelt in der Datei
                          '1003;Frau;;Clara;Probe;;01.02.2026;0')               # 8 kein Austrittsdatum (Inaktiv_Ab zählt nicht)
        self.assertEqual([(r['row_no'], r['state']) for r in p['rows']],
                         [(2, 'eintragen'), (3, 'pruefen'), (4, 'pruefen'), (5, 'gleich'), (6, 'fehlt'), (7, 'fehler'), (8, 'ohne')])
        self.assertEqual(p['counts'], {'eintragen': 1, 'aendern': 0, 'pruefen': 2, 'anlegen': 0, 'gleich': 1, 'fehlt': 1, 'ohne': 1, 'fehler': 1})
        self.assertEqual((self.zeile(p, 2)['left'], self.zeile(p, 2)['member']), ('2025-12-31', {'number': '1001', 'name': 'Anna Beispiel', 'kv': '5100'}))
        self.assertEqual(self.zeile(p, 3)['member_id'], self.bernd)
        self.assertIn('führende Nullen', self.zeile(p, 3)['hinweis'])
        self.assertIn('Nachname weicht ab', self.zeile(p, 4)['hinweis'])
        self.assertIsNone(self.zeile(p, 6)['member'])
        self.assertIn('Zeile 2', self.zeile(p, 7)['hinweis'])
        self.assertEqual((self.zeile(p, 8)['left'], self.zeile(p, 8)['member_id']), ('', None))   # kein Austritt, auch nicht zum Anwählen
        self.assertTrue(p['kontostand'])
        self.assertIsNone(self.m(self.anna)['left_on'])                         # die Vorschau speichert nichts

    def test_anderes_datum_ist_nicht_vorausgewaehlt(self):
        p = self.vorschau('1004;Frau;;Dora;Schon;30.06.2025;;0')
        self.assertEqual((p['rows'][0]['state'], p['rows'][0]['vorher']), ('aendern', '2024-12-31'))
        self.assertIn('31.12.2024', p['rows'][0]['hinweis'])

    def test_treffer_nur_ueber_den_namen_ist_unsicher(self):
        anlegen(self.s, '1005', 'Finn', 'Doppelt')
        anlegen(self.s, '1006', 'Finn', 'Doppelt')
        p = self.vorschau('7777;Frau;;Clara;Probe;31.12.2025;;0', ';Herr;;Finn;Doppelt;31.12.2025;;0', ';Frau;;Anna;Beispiel;31.12.2025;;0')
        self.assertEqual([(r['state'], r['member_id']) for r in p['rows']], [('pruefen', self.clara), ('fehlt', None), ('pruefen', self.anna)])
        self.assertIn('gleicher Name bei Nr. 1003', p['rows'][0]['hinweis'])
        self.assertIn('2 Mitglieder mit diesem Namen', p['rows'][1]['hinweis'])
        self.assertIn('Keine Mitgliedsnummer', p['rows'][2]['hinweis'])

    def test_datum_wird_geprueft(self):
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2019;;0', '1003;Frau;;Clara;Probe;kein Datum;;0',
                          f'0001002;Herr;;Bernd Otto;von Muster;01.01.{date.today().year + 3};;0')
        self.assertEqual([r['state'] for r in p['rows']], ['fehler'] * 3)
        self.assertIn('vor dem Eintritt', p['rows'][0]['hinweis'])
        self.assertIn('Datum nicht erkannt', p['rows'][1]['hinweis'])
        self.assertIn('zu weit in der Zukunft', p['rows'][2]['hinweis'])

    def test_excel_mit_leeren_zeilen_und_datum_als_zelle(self):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(KOPF.split(';'))
        sheet.append([1001, 'Frau', None, 'Anna', 'Beispiel', datetime(2025, 12, 31), None, 0])   # Nummer als Zahl
        for _ in range(5):
            sheet.append([None] * 8)
        raw = io.BytesIO()
        book.save(raw)
        p = austritte.vorschau(self.s, raw.getvalue(), 'austritte.xlsx')
        self.assertEqual([(r['state'], r['left'], r['member_id']) for r in p['rows']], [('eintragen', '2025-12-31', self.anna)])

    def test_ohne_spalte_austritt_ist_es_keine_austrittsliste(self):
        with self.assertRaisesRegex(ValueError, 'Kopfzeile nicht erkannt'):
            austritte.vorschau(self.s, b'Mitgliedsnummer;Vorname;Nachname\n1001;Anna;Beispiel', 'liste.csv')


class UebernehmenTests(Basis):
    def test_traegt_datum_kontostand_und_grund_der_auswahl_ein(self):
        p = self.vorschau('1001;Herr;Prof.;Anna;Beispiel;31.12.2025;;99', '1003;Frau;;Clara;Probe;31.12.2025;;-24,50', '1004;Frau;;Dora;Schon;30.06.2025;;0')
        self.assertEqual(austritte.uebernehmen(self.s, p, [3, 4], 'Lena', ' laut Liste  vom 18.11.2026 '), {'eingetragen': 1, 'geaendert': 1, 'kontostand': 2, 'angelegt': 0})
        anna = self.m(self.anna)
        self.assertEqual((anna['left_on'], anna['external_balance'], anna['title']), (None, None, None))   # abgewählt: nichts aus der Datei
        clara = self.m(self.clara)
        self.assertEqual((clara['left_on'], clara['left_reason'], clara['external_balance']), ('2025-12-31', 'laut Liste vom 18.11.2026', -2450))
        self.assertEqual((clara['title'], clara['salutation']), ('Dr.', None))  # Anrede und Titel der Datei bleiben unbeachtet
        dora = self.m(self.dora)
        self.assertEqual((dora['left_on'], dora['left_reason'], dora['external_balance']), ('2025-06-30', 'Umzug', 0))   # vorhandener Grund bleibt
        self.assertEqual(mitglieder.verlauf(self.s, self.clara)[0]['text'], 'Austritt zum 31.12.2025 eingetragen (Abgleich der Austritte)')
        zeile = self.s.db.execute("SELECT actor,detail FROM audit WHERE action='Austritte abgeglichen'").fetchone()
        self.assertEqual((zeile[0], json.loads(zeile[1])),
                         ('Lena', {'datei': 'austritte.csv', 'eingetragen': 1, 'geaendert': 1, 'kontostand': 2, 'angelegt': 0, 'grund': True}))

    def test_ohne_grund_und_ohne_spalte_kontostand_bleibt_beides(self):
        p = austritte.vorschau(self.s, 'Mitgliedsnummer;Vorname;Nachname;Austrittsdatum\n1003;Clara;Probe;31.12.2025'.encode(), 'kurz.csv')
        self.assertFalse(p['kontostand'])
        self.assertEqual(austritte.uebernehmen(self.s, p, [2], 'Lena', ''), {'eingetragen': 1, 'geaendert': 0, 'kontostand': 0, 'angelegt': 0})
        self.assertEqual((self.m(self.clara)['left_reason'], self.m(self.clara)['external_balance']), (None, 1200))

    def test_leere_zelle_laesst_den_kontostand_und_unlesbarer_ist_ein_fehler(self):
        p = self.vorschau('1003;Frau;;Clara;Probe;31.12.2025;;', '1001;Frau;;Anna;Beispiel;31.12.2025;;viel')
        self.assertEqual([(r['state'], r['kontostand']) for r in p['rows']], [('eintragen', None), ('fehler', None)])
        self.assertIn('Kontostand: ', p['rows'][1]['hinweis'])
        austritte.uebernehmen(self.s, p, [2], 'Lena')
        self.assertEqual(self.m(self.clara)['external_balance'], 1200)

    def test_grund_wird_geprueft(self):
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2025;;0')
        for grund, text in ((7, 'als Text'), (['x'], 'als Text'), ('x' * 201, 'höchstens 200')):
            with self.assertRaisesRegex(ValueError, text):
                austritte.uebernehmen(self.s, p, [2], 'Lena', grund)
        self.assertIsNone(self.m(self.anna)['left_on'])

    def test_ein_sammelpunkt_zur_kenntnis(self):
        stand = kenntnis.liste(self.s)
        kenntnis.abhaken(self.s, [{'id': p['id'], 'sammel': p['sammel']} for p in stand['offen']], stand['stand'], 'Test')
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2025;;0', '1003;Frau;;Clara;Probe;31.12.2025;;0')
        austritte.uebernehmen(self.s, p, [2, 3], 'Lena')
        offen = kenntnis.liste(self.s)['offen']
        self.assertEqual({(o['id'], o['anlass'], o['sammel_titel']) for o in offen},
                         {(self.anna, 'austritte', 'Abgleich der Austritte'), (self.clara, 'austritte', 'Abgleich der Austritte')})
        self.assertEqual(len({o['sammel'] for o in offen}), 1)

    def test_alles_oder_nichts_wenn_sich_inzwischen_etwas_geaendert_hat(self):
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2025;;0', '1003;Frau;;Clara;Probe;31.12.2025;;0')
        mitglieder.austritt(self.s, self.clara, '2025-01-31', None, 'Test')
        with self.assertRaisesRegex(ValueError, '1003 wurde inzwischen geändert'):
            austritte.uebernehmen(self.s, p, [2, 3], 'Lena')
        self.assertIsNone(self.m(self.anna)['left_on'])
        self.assertEqual(self.m(self.clara)['left_on'], '2025-01-31')

    def test_auswahl_wird_geprueft(self):
        p = self.vorschau('1001;Frau;;Anna;Beispiel;31.12.2025;;0', '9999;Herr;;Emil;Fremd;31.12.2023;;0', '1004;Frau;;Dora;Schon;31.12.2024;;0')
        for auswahl, text in (([], 'Keine Zeilen'), ([3], 'Nur gefundene'), ([4], 'Nur gefundene'), ([2, 99], 'Nur gefundene'),
                              (None, 'nicht lesbar'), ([True], 'nicht lesbar'), (['2'], 'nicht lesbar')):
            with self.assertRaisesRegex(ValueError, text):
                austritte.uebernehmen(self.s, p, auswahl, 'Lena')
        self.assertIsNone(self.m(self.anna)['left_on'])


class ServerTests(unittest.TestCase):
    """Die Wege am laufenden Server: Vorschau, Übernahme mit Sicherung, Rechte, abgelaufene Vorschau."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        app.DATA = Path(cls.tmp.name)
        app.DB = app.DATA / 'finanzen.sqlite3'
        (app.DATA / 'Importe').mkdir()
        app.BACKUPS = app.DATA / 'Sicherungen-Test'
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, 'Schatzmeisterin Test', test_server.PASSWORT, create=True)
            cls.anna = anlegen(store, '1001', 'Anna', 'Beispiel')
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
        cls.tmp.cleanup()

    def test_wege(self):
        client = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

        def request(path, data=None, csrf=None):
            headers = {'Origin': self.url, **({'Content-Type': 'application/json'} if data is not None else {}), **({'X-CSRF-Token': csrf} if csrf else {})}
            return json.load(client.open(urllib.request.Request(self.url + path, json.dumps(data).encode() if data is not None else None, headers)))

        def fehler(path, data, csrf=None):
            with self.assertRaises(urllib.error.HTTPError) as cm:
                request(path, data, csrf)
            return cm.exception.code, json.load(cm.exception).get('error', '')

        datei = {'filename': 'austritte.csv', 'content': base64.b64encode(csv('1001;Frau;;Anna;Beispiel;31.12.2025;;0')).decode()}
        self.assertEqual(fehler('/api/austritte-vorschau', datei)[0], 401)                 # ohne Anmeldung
        csrf = request('/api/login', {'name': 'Schatzmeisterin Test', 'password': test_server.PASSWORT})['csrf']
        self.assertEqual(fehler('/api/austritte-vorschau', datei)[0], 403)                 # ohne CSRF-Token
        p = request('/api/austritte-vorschau', datei, csrf)
        self.assertEqual((p['counts']['eintragen'], p['rows'][0]['member']['name'], p['kontostand']), (1, 'Anna Beispiel', True))
        self.assertNotIn('kontostand', p['rows'][0])                                        # Beträge bleiben auf dem Server
        neu = request('/api/austritte-vorschau', {'filename': 'voll.csv', 'content': base64.b64encode(voll(
            '2001;Frau;Erika;Musterfrau;Beispielweg 7;20002;Hamburg;03.04.1999;01.02.2018;5100;31.12.2025;;')).decode()}, csrf)
        self.assertEqual(neu['rows'][0]['state'], 'anlegen')
        self.assertNotIn('neu', neu['rows'][0])                                             # anzulegende Angaben bleiben auf dem Server
        self.assertEqual(fehler('/api/austritte-uebernehmen', {'token': p['token'], 'selected': [2]}, csrf)[0], 428)   # viele Mitglieder auf einmal: nur mit frischer Bestätigung
        request('/api/bestaetigen', {'password': test_server.PASSWORT}, csrf)
        self.assertEqual(fehler('/api/austritte-uebernehmen', {'token': 'falsch', 'selected': [2]}, csrf)[1], 'Vorschau abgelaufen. Datei erneut auswählen.')
        result = request('/api/austritte-uebernehmen', {'token': p['token'], 'selected': [2], 'grund': 'laut Liste'}, csrf)
        self.assertEqual((result['eingetragen'], result['geaendert'], result['kontostand']), (1, 0, 1))
        self.assertTrue((app.backups_dir() / 'Vor Änderungen' / result['backup']).exists())
        self.assertEqual(fehler('/api/austritte-uebernehmen', {'token': p['token'], 'selected': [2]}, csrf)[1], 'Vorschau abgelaufen. Datei erneut auswählen.')
        store = Store(app.DB)
        try:
            self.assertEqual(store.db.execute('SELECT left_on,left_reason,external_balance FROM members WHERE id=?', (self.anna,)).fetchone()[:],
                             ('2025-12-31', 'laut Liste', 0))
        finally:
            store.db.close()


if __name__ == '__main__':
    unittest.main()
