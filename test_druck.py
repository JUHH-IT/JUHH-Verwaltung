"""Druck & Post (0.82, REGELN Nr. 57) – Rechnungen ohne E-Mail-Adresse drucken und als per Post versendet vermerken; nur erfundene Daten."""
import io
import json
import sqlite3
import tempfile
import unittest
import urllib.request
from contextlib import closing, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import app
import berichte
import druck
import pypdf
import lastschrift
import test_rollen   # Anmeldung und Aufrufe am laufenden Server (Hilfen ohne dessen Tests)
import test_server
import versand
from core import Store

IBAN = 'DE89 3704 0044 0532 0130 00'
EINSTELLUNGEN = {'issuer': 'JU Test', 'issuer_address': 'Teststraße 1\n20000 Hamburg', 'iban': IBAN, 'bic': 'COBADEFFXXX', 'age_basis': 'jan1',
                 'invoice_ready': 'yes', 'tax_note': 'Fiktiv', 'creditor_id': 'DE98ZZZ09999999999'}
heute = date.today().isoformat()
vor = lambda tage: (date.today() - timedelta(days=tage)).isoformat()


def mitglied(store, nummer, email='', **extra):
    return store.member(dict(number=nummer, name=f'Erika {nummer}', address='Musterweg 1\n20095 Hamburg', email=email, payment_method='R',
                             birth='2000-02-01', joined='2024-01-01', kv='5100', **extra), 'Test')


def beitrag(store, nummer, email='', jahr=2026, **extra):
    return store.issue_dues(jahr, [mitglied(store, nummer, email, **extra)], 'Test')[0]


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store(Path(self.tmp.name) / 't.db')
        self.addCleanup(self.s.db.close)
        self.s.save_settings(EINSTELLUNGEN, 'Test')
        self.r = druck.art('rechnung')

    def offen(self):
        return self.r.offen(self.s)

    def erledigt(self):
        return self.r.erledigt(self.s)

    def nummer(self, iid):
        return self.s.db.execute('SELECT number FROM invoices WHERE id=?', (iid,)).fetchone()[0]

    def versandzeile(self, iid, status='sent', kind='invoice'):
        with self.s.db:
            self.s.db.execute('INSERT INTO mailings(invoice_id,time,recipient,subject,status,kind) VALUES(?,?,?,?,?,?)',
                              (iid, heute + 'T10:00:00', 'erika@example.org', 'Rechnung', status, kind))

    def protokoll(self, aktion):
        return [json.loads(r[0]) for r in self.s.db.execute('SELECT detail FROM audit WHERE action=? ORDER BY id', (aktion,))]


class PostausgangTests(Basis):
    def test_nur_offene_rechnungen_ohne_email_adresse(self):
        ohne = beitrag(self.s, 'M1')
        fehlgeschlagen = beitrag(self.s, 'M2')
        self.versandzeile(fehlgeschlagen, 'failed')                                  # gescheiterter Versuch: bleibt im Postausgang
        beitrag(self.s, 'M3', email='erika@example.org')
        bezahlt = beitrag(self.s, 'M4')
        with self.s.db:
            bank = self.s.db.execute("INSERT INTO bank(booked,amount,name,reference,fingerprint,state) VALUES(?,3000,'Erika M4','Beitrag','f4','booked')", (heute,)).lastrowid
            self.s.db.execute('INSERT INTO payments(bank_id,invoice_id,amount) VALUES(?,?,3000)', (bank, bezahlt))
        pilot = beitrag(self.s, 'M5')
        with self.s.db:
            self.s.db.execute("UPDATE invoices SET snapshot=json_set(snapshot,'$.pilot',1) WHERE id=?", (pilot,))   # Rechnung aus einer Vorversion
        self.s.reverse_invoice(beitrag(self.s, 'M6'), 'Test')
        self.versandzeile(beitrag(self.s, 'M7'))
        self.versandzeile(beitrag(self.s, 'M8'), 'unknown')
        self.assertEqual([p['id'] for p in self.offen()], [ohne, fehlgeschlagen])
        self.assertEqual((druck.anzahl(self.s), self.s.snapshot(2026)['druck']), (2, {'offen': 2}))

    def test_posten_und_sperren(self):
        ohne = beitrag(self.s, 'M1')
        gesperrt = beitrag(self.s, 'M2', no_mail=True)
        frei = self.s.issue_series({'kv': 'LV', 'due': '', 'member_ids': [], 'recipients': [{'name': 'Gast', 'address': 'Weg 1', 'email': ''}],
                                    'lines': [{'description': 'Sommerfest', 'amount': '10', 'account': '8504'}]}, 'Test')[0]
        inv = self.s.db.execute('SELECT * FROM invoices WHERE id=?', (ohne,)).fetchone()
        posten = {p['id']: p for p in self.offen()}
        self.assertEqual(posten[ohne], {'id': ohne, 'nummer': inv['number'], 'was': 'Beitrag 2026', 'empfaenger': 'Erika M1',
                                        'anschrift': ['Musterweg 1', '20095 Hamburg'], 'ort': '20095 Hamburg', 'betrag': 3000, 'datum': inv['issued'],
                                        'faellig': inv['due'], 'sperre': None})
        self.assertEqual(posten[gesperrt]['sperre'], 'Postausschluss')
        self.assertEqual((posten[frei]['was'], posten[frei]['sperre']), ('Sommerfest', 'Anschrift unvollständig'))
        self.assertEqual(druck.anzahl(self.s), 1)                                     # gesperrte stehen da, zählen aber nicht
        mehrjahr = self.s.issue_dues('2026,2027', [mitglied(self.s, 'M3')], 'Test')[0]
        self.assertEqual({p['id']: p['was'] for p in self.offen()}[mehrjahr], 'Beitrag 2026/2027')

    def test_anschrift_mit_plz_und_ort(self):
        anschriften = ('Ring 1\n1010 Wien', 'Ring 1\nA-1010 Wien', 'Weg 2\nD-20095 Hamburg', 'Gasse 3\nCH-8001 Zürich', 'Weg 1', 'Weg 1\nHamburg')
        ids = self.s.issue_series({'kv': 'LV', 'due': '', 'member_ids': [], 'lines': [{'description': 'Sommerfest', 'amount': '10', 'account': '8504'}],
                                   'recipients': [{'name': f'Gast {n}', 'address': a, 'email': ''} for n, a in enumerate(anschriften)]}, 'Test')
        posten = {p['id']: p for p in self.offen()}
        self.assertEqual([(posten[i]['ort'], posten[i]['sperre']) for i in ids],
                         [('1010 Wien', None), ('A-1010 Wien', None), ('D-20095 Hamburg', None), ('CH-8001 Zürich', None),
                          ('Weg 1', 'Anschrift unvollständig'), ('Hamburg', 'Anschrift unvollständig')])

    def test_liste_je_druckart(self):
        beitrag(self.s, 'M1')
        art, = druck.liste(self.s)['arten']
        self.assertEqual((art['art'], art['titel'], art['einheit'], len(art['offen']), art['erledigt']),
                         ('rechnung', 'Rechnungen ohne E-Mail', ['Rechnung', 'Rechnungen'], 1, []))
        self.assertTrue(all(art[text] for text in ('hinweis', 'sperre_hinweis', 'folge')))   # die Seite hat keine eigenen Texte je Art
        for falsch in (None, 'brief', ['rechnung'], 1):
            with self.subTest(art=falsch), self.assertRaisesRegex(ValueError, 'Unbekannte Druckart'):
                druck.art(falsch)

    def test_pdf_nur_aus_dem_postausgang(self):
        a, b = beitrag(self.s, 'M1'), beitrag(self.s, 'M2')
        mit_mail = beitrag(self.s, 'M3', email='erika@example.org')
        pdf = lambda ids: druck.pdf(self.r, self.s, ids)
        seiten = lambda ids: len(pypdf.PdfReader(io.BytesIO(pdf(ids))).pages)
        self.assertEqual((seiten([b, a, b]), seiten([a])), (2, 1))                     # doppelte einmal
        for fremd in ([a, mit_mail], [999]):                                           # ohne Rechnungsnummer: keine Auskunft über fremde Kennungen
            with self.subTest(ids=fremd), self.assertRaisesRegex(ValueError, '^Nicht im Postausgang\\.$'):
                pdf(fremd)
        with self.assertRaisesRegex(ValueError, 'Bitte 1 bis 2000'):
            pdf([])
        self.r.vermerken(self.s, [a], None, 'Test')
        self.assertTrue(pdf([a]).startswith(b'%PDF'))                                  # versendet: weiter ansehen


class VermerkenTests(Basis):
    def test_per_post_versendet_gilt_ueberall_als_versendet(self):
        a, b = beitrag(self.s, 'M1'), beitrag(self.s, 'M2')
        mit_mail = beitrag(self.s, 'M3', email='erika@example.org')
        self.versandzeile(mit_mail)
        self.assertEqual(self.r.vermerken(self.s, [a, a], None, 'Lena'), {'vermerkt': 1})
        self.assertEqual([p['id'] for p in self.offen()], [b])
        rechnung = next(i for i in self.s.invoices() if i['id'] == a)
        self.assertEqual((rechnung['sent_at'][:10], rechnung['sent_kanal'], rechnung['last_status']), (heute, 'post', 'sent'))
        zeile = self.s.db.execute('SELECT recipient,subject,status,kind,kanal,actor FROM mailings WHERE invoice_id=?', (a,)).fetchone()
        self.assertEqual(tuple(zeile), ('Post: Erika M1, Musterweg 1, 20095 Hamburg', f'Rechnung {self.nummer(a)} per Post', 'sent', 'invoice', 'post', 'Lena'))
        erledigt, = self.erledigt()
        self.assertEqual((erledigt['id'], erledigt['versendet_am'], erledigt['von'], erledigt['nicht_zuruecknehmbar']), (a, heute, 'Lena', None))
        self.assertEqual(self.protokoll('Per Post versendet'), [{'art': 'rechnung', 'anzahl': 1, 'am': heute, 'nummern': [self.nummer(a)]}])
        self.assertEqual(druck.anzahl(self.s), 1)
        with self.s.db:                                                                # E-Mail-Adresse kommt später dazu: keine zweite Zusendung
            self.s.db.execute("UPDATE members SET email='neu@example.org' WHERE number='M1'")
        self.assertEqual(versand.plan(self.s, [a])[1][0]['reason'], 'bereits versendet')
        jahr = date.today().year
        dateien = berichte.audit_files(self.s, jahr, Path(self.tmp.name))[0]
        csv = dateien[f'E-Mail-Protokoll-{jahr}.csv'].decode('utf-8-sig').splitlines()
        self.assertTrue(csv[0].startswith('Rechnung;Art;Weg;Zeit;') and csv[2].startswith(f'{self.nummer(a)};Rechnung;Post;'), csv)
        csv = {z.split(';')[0]: z for z in dateien[f'Ausgangsrechnungen-{jahr}.csv'].decode('utf-8-sig').splitlines()}
        self.assertTrue(csv['Nummer'].endswith(';Fällig;Versendet;Weg;Erinnerungen'), csv['Nummer'])
        self.assertEqual([csv[self.nummer(i)].split(';')[-3:] for i in (a, b, mit_mail)], [[heute, 'Post', '0'], ['', '', '0'], [heute, 'E-Mail', '0']])

    def test_datum(self):
        a = beitrag(self.s, 'M1')
        with self.s.db:
            self.s.db.execute('UPDATE invoices SET issued=? WHERE id=?', (vor(10), a))     # ältere Rechnung
        with self.assertRaisesRegex(ValueError, 'nicht in der Zukunft'):
            self.r.vermerken(self.s, [a], (date.today() + timedelta(days=1)).isoformat(), 'Test')
        with self.assertRaisesRegex(ValueError, 'vor dem Rechnungsdatum'):
            self.r.vermerken(self.s, [a], vor(11), 'Test')
        self.r.vermerken(self.s, [a], vor(3), 'Test')
        self.assertEqual(self.s.db.execute('SELECT time FROM mailings WHERE invoice_id=?', (a,)).fetchone()[0], vor(3) + 'T12:00:00')
        self.assertEqual(self.erledigt()[0]['versendet_am'], vor(3))

    def test_versendet_ohne_zeitfenster(self):
        alt, neu = beitrag(self.s, 'M1'), beitrag(self.s, 'M2')
        with self.s.db:
            self.s.db.execute('UPDATE invoices SET issued=? WHERE id=?', (vor(400), alt))
        self.r.vermerken(self.s, [neu], None, 'Test')
        self.r.vermerken(self.s, [alt], vor(300), 'Test')                              # zuletzt eingetragen, weit rückdatiert
        self.assertEqual([(p['id'], p['versendet_am']) for p in self.erledigt()], [(alt, vor(300)), (neu, heute)])
        with mock.patch.object(druck, 'ERLEDIGT_MAX', 1):                               # die neuesten Eintragungen, nicht die jüngsten Tage
            self.assertEqual([p['id'] for p in self.erledigt()], [alt])

    def test_alles_oder_nichts_und_erneute_pruefung(self):
        a, gesperrt = beitrag(self.s, 'M1'), beitrag(self.s, 'M2', no_mail=True)
        mit_mail = beitrag(self.s, 'M3', email='erika@example.org')
        with self.assertRaisesRegex(ValueError, f'{self.nummer(gesperrt)}: Postausschluss'):
            self.r.vermerken(self.s, [a, gesperrt], None, 'Test')
        with self.assertRaisesRegex(ValueError, '^Nicht im Postausgang\\.$'):
            self.r.vermerken(self.s, [a, mit_mail], None, 'Test')
        for falsch in ([], 'x', [True], ['1'], [0], list(range(1, 2002)), None):
            with self.subTest(ids=str(falsch)[:20]), self.assertRaisesRegex(ValueError, 'Bitte 1 bis 2000'):
                self.r.vermerken(self.s, falsch, None, 'Test')
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM mailings').fetchone()[0], 0)
        self.assertEqual(self.protokoll('Per Post versendet'), [])
        self.r.vermerken(self.s, [a], None, 'Test')
        with self.assertRaisesRegex(ValueError, 'Nicht im Postausgang'):              # zweites Fenster mit altem Stand
            self.r.vermerken(self.s, [a], None, 'Test')
        b = beitrag(self.s, 'M4')
        with self.s.db:                                                                # inzwischen E-Mail-Adresse eingetragen
            self.s.db.execute("UPDATE members SET email='neu@example.org' WHERE number='M4'")
        with self.assertRaisesRegex(ValueError, 'Nicht im Postausgang'):
            self.r.vermerken(self.s, [b], None, 'Test')
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM mailings WHERE kanal='post'").fetchone()[0], 1)

    def test_vorabankuendigung_der_lastschrift(self):
        mid = mitglied(self.s, 'M1')
        lastschrift.create_mandate(self.s, mid, {'iban': 'DE02120300000000202051', 'signed_on': '2025-03-01'}, 'Test')
        iid = self.s.issue_dues(2027, [mid], 'Test')[0]
        self.assertEqual([p['id'] for p in self.offen()], [iid])
        self.assertEqual(lastschrift.collectable(self.s)[0]['state'], 'unnotified')
        self.r.vermerken(self.s, [iid], None, 'Test')
        self.assertEqual(lastschrift.notified_on(self.s, iid), heute)
        self.assertEqual(lastschrift.collectable(self.s)[0]['reason'], None)
        with self.assertRaisesRegex(ValueError, 'schon versendet'):                   # kein zweiter Postversand im Lastschriftdialog
            lastschrift.record_notice(self.s, iid, heute, 'Test')
        lastschrift.create_batch(self.s, [iid], 'Test')
        self.assertEqual(self.erledigt()[0]['nicht_zuruecknehmbar'], 'Lastschrift in einer Datei')
        with self.assertRaisesRegex(ValueError, 'nicht mehr zurücknehmbar – Lastschrift in einer Datei'):
            self.r.zuruecknehmen(self.s, iid, 'Test')
        self.assertEqual(lastschrift.notified_on(self.s, iid), heute)


class LastschriftDialogTests(Basis):
    """Postversand aus dem Lastschrift-Dialog ist ab 0.82 dieselbe Zeile in `mailings` wie Druck & Post."""
    def test_postversand_eintragen_schreibt_die_postzeile(self):
        mid = mitglied(self.s, 'M1')
        lastschrift.create_mandate(self.s, mid, {'iban': 'DE02120300000000202051', 'signed_on': '2025-03-01'}, 'Test')
        iid = self.s.issue_dues(2027, [mid], 'Test')[0]
        lastschrift.record_notice(self.s, iid, heute, 'Lena')
        zeile = self.s.db.execute('SELECT time,recipient,subject,status,kind,kanal,actor FROM mailings WHERE invoice_id=?', (iid,)).fetchone()
        self.assertEqual(tuple(zeile), (heute + 'T12:00:00', 'Post: Erika M1, Musterweg 1, 20095 Hamburg', f'Rechnung {self.nummer(iid)} per Post',
                                        'sent', 'invoice', 'post', 'Lena'))
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM debit_notices').fetchone()[0], 0)
        self.assertEqual((self.offen(), [p['id'] for p in self.erledigt()], lastschrift.notified_on(self.s, iid)), ([], [iid], heute))
        self.assertEqual(self.protokoll('Vorabankündigung per Post eingetragen'), [{'invoice': self.nummer(iid), 'sent_on': heute}])

    def test_einmalige_uebernahme_aus_debit_notices(self):
        aktion = 'Postversand aus dem Lastschrift-Dialog übernommen'
        self.assertEqual(self.protokoll(aktion), [])                                   # nichts zu übernehmen: kein Eintrag
        a, b, c = beitrag(self.s, 'M1'), beitrag(self.s, 'M2'), beitrag(self.s, 'M3')
        druck.art('rechnung').vermerken(self.s, [c], None, 'Test')
        with self.s.db:                                                                # Stand einer Datenbank aus 0.81
            for iid in (a, c):
                self.s.db.execute("INSERT INTO debit_notices(invoice_id,sent_on,actor,created) VALUES(?,?,'Lena',?)", (iid, vor(5), vor(5) + 'T09:00:00'))
            self.s.db.execute('DELETE FROM settings WHERE key=?', (druck.UEBERNOMMEN,))
        self.neu_oeffnen()
        self.assertEqual([tuple(r) for r in self.s.db.execute("SELECT invoice_id,actor FROM mailings WHERE kanal='post' ORDER BY id")], [(c, 'Test'), (a, 'Lena')])
        self.assertEqual(self.s.db.execute("SELECT time FROM mailings WHERE invoice_id=?", (a,)).fetchone()[0], vor(5) + 'T12:00:00')
        self.assertEqual(self.protokoll(aktion), [{'anzahl': 1}])
        self.assertEqual(([p['id'] for p in self.offen()], lastschrift.notified_on(self.s, a)), ([b], vor(5)))
        druck.art('rechnung').zuruecknehmen(self.s, a, 'Test')                         # später zurückgenommen: kommt nicht wieder
        self.neu_oeffnen()
        self.assertEqual(([p['id'] for p in self.offen()], self.protokoll(aktion)), ([a, b], [{'anzahl': 1}]))
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM debit_notices').fetchone()[0], 2)   # Tabelle bleibt
        spaeter = (datetime.now() + timedelta(minutes=1)).isoformat(timespec='seconds')   # zurück auf 0.81, dort eingetragen
        with self.s.db:
            self.s.db.execute("INSERT INTO debit_notices(invoice_id,sent_on,actor,created) VALUES(?,?,'Lena',?)", (b, vor(1), spaeter))
        self.neu_oeffnen()
        self.assertEqual(([p['id'] for p in self.offen()], self.protokoll(aktion)), ([a], [{'anzahl': 1}, {'anzahl': 1}]))

    def neu_oeffnen(self):
        self.s = Store(Path(self.tmp.name) / 't.db')
        self.addCleanup(self.s.db.close)


class VersionswechselTests(unittest.TestCase):
    def test_sicherung_vor_der_uebernahme(self):
        """app.main sichert beim Versionswechsel, bevor Store() den Postversand aus debit_notices übernimmt."""
        def posten(pfad):
            with closing(sqlite3.connect(pfad)) as con:
                return con.execute("SELECT COUNT(*) FROM mailings WHERE kanal='post'").fetchone()[0]
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            daten = Path(tmp) / 'Daten'
            daten.mkdir()
            s = Store(daten / 'finanzen.sqlite3')
            try:
                s.save_settings(EINSTELLUNGEN, 'Test')
                iid = beitrag(s, 'M1')
                with s.db:
                    s.db.execute("INSERT INTO debit_notices(invoice_id,sent_on,actor,created) VALUES(?,?,'Lena','x')", (iid, heute))
                    s.db.execute('DELETE FROM settings WHERE key=?', (druck.UEBERNOMMEN,))
            finally:
                s.db.close()
            (daten / '.version').write_text('0.81', encoding='utf-8')
            saved = (app.DATA, app.DB, app.BACKUPS, app.ADDRESSES, app.THROTTLE, app.KEYCLOAK, app.KC_ADMIN)
            try:
                with mock.patch.object(app, 'LocalServer', side_effect=OSError):           # endet vor dem Serverstart
                    self.assertEqual(app.main(['--data', str(daten), '--backups', f'{tmp}/Sicherungen']), 2)
            finally:
                app.DATA, app.DB, app.BACKUPS, app.ADDRESSES, app.THROTTLE, app.KEYCLOAK, app.KC_ADMIN = saved
            sicherung, = (Path(tmp) / 'Sicherungen' / 'Vor Änderungen').glob(f'vor-version-{app.VERSION}-*.sqlite3')
            self.assertEqual((posten(sicherung), posten(daten / 'finanzen.sqlite3')), (0, 1))


class ZuruecknehmenTests(Basis):
    def test_postversand_zuruecknehmen(self):
        a = beitrag(self.s, 'M1')
        self.r.vermerken(self.s, [a], None, 'Test')
        self.r.zuruecknehmen(self.s, a, 'Lena')
        self.assertEqual(([p['id'] for p in self.offen()], self.erledigt()), ([a], []))
        self.assertIsNone(next(i for i in self.s.invoices() if i['id'] == a)['sent_at'])
        self.assertEqual(self.protokoll('Postversand zurückgenommen'), [{'art': 'rechnung', 'nummer': self.nummer(a)}])
        for falsch, meldung in ((a, 'Kein Postversand vermerkt'), (999, 'Kein Postversand vermerkt'), ('1', 'Ungültige Angaben'), (True, 'Ungültige Angaben')):
            with self.subTest(id=falsch), self.assertRaisesRegex(ValueError, meldung):
                self.r.zuruecknehmen(self.s, falsch, 'Test')

    def test_nach_zahlungserinnerung_nicht_mehr(self):
        a = beitrag(self.s, 'M1')
        self.r.vermerken(self.s, [a], None, 'Test')
        self.versandzeile(a, 'sent', 'reminder')
        self.assertEqual(self.erledigt()[0]['nicht_zuruecknehmbar'], 'Zahlungserinnerung versendet')
        with self.assertRaisesRegex(ValueError, 'nicht mehr zurücknehmbar – Zahlungserinnerung versendet'):
            self.r.zuruecknehmen(self.s, a, 'Test')
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM mailings WHERE kanal='post'").fetchone()[0], 1)

    def test_storniert_nicht_mehr(self):
        a = beitrag(self.s, 'M1')
        self.r.vermerken(self.s, [a], None, 'Test')
        self.s.reverse_invoice(a, 'Test')
        self.assertEqual(self.erledigt()[0]['nicht_zuruecknehmbar'], 'Rechnung storniert')
        with self.assertRaisesRegex(ValueError, 'nicht mehr zurücknehmbar – Rechnung storniert'):
            self.r.zuruecknehmen(self.s, a, 'Test')

    def test_nur_die_postzeile_geht(self):
        a = beitrag(self.s, 'M1')
        self.r.vermerken(self.s, [a], None, 'Test')
        self.versandzeile(a, 'failed')                                                 # späterer E-Mail-Versuch bleibt im Protokoll
        self.r.zuruecknehmen(self.s, a, 'Test')
        self.assertEqual([tuple(r) for r in self.s.db.execute('SELECT status,kanal FROM mailings')], [('failed', 'mail')])


class DruckHttpTests(unittest.TestCase):
    """Das Recht „Druck & Post“ am laufenden Server: Postausgang ja, übrige Rechnungen nein."""
    setUpClass = classmethod(test_server.ServerHttpTests.setUpClass.__func__)
    tearDownClass = classmethod(test_server.ServerHttpTests.tearDownClass.__func__)
    call = test_server.ServerHttpTests.call
    login, get, post, person, rolle = (test_rollen.RollenHttpTests.login, test_rollen.RollenHttpTests.get, test_rollen.RollenHttpTests.post,
                                       test_rollen.RollenHttpTests.person, test_rollen.RollenHttpTests.rolle)

    def setUp(self):
        test_rollen.RollenHttpTests.setUp(self)
        store = Store(app.DB)
        try:
            store.save_settings(EINSTELLUNGEN, 'Test')
            self.rechnung = beitrag(store, 'M-2')
            self.mit_mail = store.issue_dues(2026, [1], 'Test')[0]                       # Erika Muster aus test_rollen hat eine E-Mail-Adresse
        finally:
            store.db.close()

    def pdf(self, who, path):
        req = urllib.request.Request(self.url + path, headers={'Host': 'ju-finanzen.beispiel.ts.net', 'Cookie': f"__Host-ju_session={who['cookie']}; ju_session={who['cookie']}"})
        with urllib.request.urlopen(req) as r:
            return r.read()

    def test_nur_druck_lesen(self):
        self.rolle('Post', {'druck': 'lesen'})
        post = self.person('Post.Person', 'Post')
        status, body = self.get(post, '/api/druck')
        self.assertEqual((status, [p['id'] for p in body['arten'][0]['offen']]), (200, [self.rechnung]))
        self.assertTrue(self.pdf(post, f'/api/druck.pdf?art=rechnung&ids={self.rechnung}').startswith(b'%PDF'))
        self.assertEqual(self.get(post, f'/api/druck.pdf?art=rechnung&ids={self.mit_mail}'), (400, {'error': 'Nicht im Postausgang.'}))
        for path in (f'/api/invoice.pdf?id={self.rechnung}', f'/api/invoices.pdf?ids={self.rechnung}', f'/api/invoices.pdf?ids={self.mit_mail}'):
            self.assertEqual(self.get(post, path)[0], 403, path)
        for path, data in (('/api/druck-versendet', {'art': 'rechnung', 'ids': [self.rechnung]}), ('/api/druck-zuruecknehmen', {'art': 'rechnung', 'id': self.rechnung})):
            self.assertEqual(self.post(post, path, data)[0], 403, path)
        daten = self.get(post, '/api/data?year=2026')[1]
        self.assertEqual((daten['druck'], daten['invoices'], daten['members']), ({'offen': 1}, [], []))

    def test_ohne_recht_und_mit_schreiben(self):
        fremd = self.person('Mitglieder.Person', 'Landesmitgliederbeauftragter')
        self.assertEqual(self.get(fremd, '/api/druck')[0], 403)
        self.assertEqual(self.get(fremd, f'/api/druck.pdf?art=rechnung&ids={self.rechnung}')[0], 403)
        self.assertEqual(self.get(fremd, '/api/data?year=2026')[1]['druck'], {'offen': 0})
        self.rolle('Poststelle', {'druck': 'schreiben'})
        stelle = self.person('Post.Stelle', 'Poststelle')
        self.assertEqual(self.post(stelle, '/api/druck-versendet', {'art': 'rechnung', 'ids': [self.rechnung], 'am': heute}), (200, {'vermerkt': 1}))
        self.assertEqual(self.get(stelle, '/api/data?year=2026')[1]['druck'], {'offen': 0})
        status, body = self.post(stelle, '/api/druck-versendet', {'art': 'brief', 'ids': [self.rechnung]})
        self.assertEqual((status, body['error']), (400, 'Unbekannte Druckart.'))
        self.assertEqual(self.post(stelle, '/api/druck-zuruecknehmen', {'art': 'rechnung', 'id': self.rechnung})[0], 200)
        self.assertEqual(self.get(stelle, '/api/data?year=2026')[1]['druck'], {'offen': 1})

    def test_buchhaltung_sieht_nur_die_zahl(self):
        self.rolle('Buch', {'buchhaltung': 'lesen'})
        buch = self.person('Buch.Person', 'Buch')
        self.assertEqual(self.get(buch, '/api/data?year=2026')[1]['druck'], {'offen': 1})   # Hinweis unter „Nicht versendet“
        self.assertEqual(self.get(buch, '/api/druck')[0], 403)

    def test_schatzmeister_hat_druck(self):
        schatz = self.person('Schatz.Person', 'Schatzmeister')
        self.assertEqual(self.get(schatz, '/api/status')[1]['rights']['druck'], 'schreiben')


if __name__ == '__main__':
    unittest.main()
