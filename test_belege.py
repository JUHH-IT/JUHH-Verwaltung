"""Mehrere Belege je Eingangsrechnung, Auslagenerstattung und Kassenbeleg (0.81, REGELN Nr. 56, Wunsch Lennert Gust 22.12.2026): weitere
Belege neben dem Hauptbeleg, Abruf für das Vorschaufenster, die einheitlichen Wege des Servers mit Rechten und die Zahl in den
Gesamtdaten. Nur erfundene Daten."""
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
from datetime import date
from pathlib import Path

import app
import belege
import bereinigung
import berichte
import freigabe
import kasse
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
YEAR = date.today().year
START = f'{YEAR}-01-01'


def kassenbeleg(store, ordner, endung='.pdf', betrag='12,50', name='Kiosk Muster'):
    """Kassenausgabe wie über den Server erfasst; mit `endung` liegt der Hauptbeleg im Belegordner. → (Kennung, Nummer)"""
    k = kasse.create(store, {'kind': 'out', 'amount': betrag, 'day': START, 'text': 'Porto', 'name': name}, 'Test', endung)
    if endung:
        (ordner / k['filename']).write_bytes(PDF)
    return k['id'], k['number']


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

    def anheften(self, tid, name='Quittung.pdf', raw=PDF, t=belege.RECHNUNG):
        """Wie der Server: prüfen, eintragen, Datei in den Belegordner schreiben."""
        suffix, inhalt = belege.datei(name, b64(raw))
        return belege.anheften(self.s, t, tid, name, suffix, len(inhalt), 'Lena', lambda rid, nummer, datei: (self.ordner / datei).write_bytes(inhalt))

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
        ansicht = belege.alle(self.s, belege.RECHNUNG, bill)
        self.assertEqual(ansicht['kopf'], {'titel': nummer, 'zusatz': 'Druckerei Muster GmbH'})
        self.assertRegex(ansicht['belege'][1].pop('am'), r'^\d{4}-\d\d-\d\dT')
        self.assertEqual(ansicht['belege'], [
            {'id': None, 'name': f'{nummer}.pdf', 'haupt': True, 'url': f'/api/bill-file?id={bill}', 'art': 'pdf'},
            {'id': foto, 'name': 'Foto.png', 'size': len(PNG), 'von': 'Lena', 'haupt': False, 'url': f'/api/beleg?art=rechnung&id={foto}', 'art': 'bild'}])
        e, enummer = self.rechnung('45', '.xml')                                     # E-Rechnung: im Fenster nur die Sichtfassung
        self.assertEqual(belege.alle(self.s, belege.RECHNUNG, e)['belege'],
                         [{'id': None, 'name': f'{enummer}.xml', 'haupt': True, 'url': f'/api/bill-file?id={e}&view=1', 'art': 'xml'}])
        ohne, _ = self.rechnung('50', None)
        self.assertEqual(belege.alle(self.s, belege.RECHNUNG, ohne)['belege'], [])
        jpg = self.anheften(ohne, 'Bon.jpeg', JPG)
        self.assertEqual([(x['id'], x['haupt'], x['art']) for x in belege.alle(self.s, belege.RECHNUNG, ohne)['belege']], [(jpg, False, 'bild')])
        for fremd in (9999, 'x', None):
            with self.assertRaises(ValueError):
                belege.alle(self.s, belege.RECHNUNG, fremd)

    def test_art_einer_anfrage(self):
        """Nur die drei Arten einer Anfrage führen zu einem Träger – alles andere ist „Ungültige Angaben.“"""
        self.assertEqual([belege.traeger(art) for art in ('umsatz', 'rechnung', 'kasse')], [belege.UMSATZ, belege.RECHNUNG, belege.KASSE])
        for art in ('Kasse', 'bill', '', None, 7, ['kasse'], {'art': 'kasse'}):
            with self.assertRaises(ValueError, msg=art) as cm:
                belege.traeger(art)
            self.assertEqual(str(cm.exception), 'Ungültige Angaben.')

    def test_belege_eines_kontoumsatzes_fuer_die_vorschau(self):
        """Ein Kontoumsatz hat keinen Hauptbeleg: Kopfzeile Buchungsdatum · Name, dann die angehefteten Belege."""
        self.s.db.execute("INSERT INTO bank(booked,amount,name,reference,fingerprint) VALUES('2026-03-01',-5000,'Saal Muster GmbH','Miete','f1')")
        self.s.db.commit()
        bid = self.s.db.execute('SELECT MAX(id) FROM bank').fetchone()[0]
        self.assertEqual(belege.alle(self.s, belege.UMSATZ, bid), {'kopf': {'titel': '01.03.2026', 'zusatz': 'Saal Muster GmbH'}, 'belege': []})
        rid = self.anheften(bid, 'Rechnung Saal.pdf', t=belege.UMSATZ)
        self.assertEqual([(x['id'], x['haupt'], x['url']) for x in belege.alle(self.s, belege.UMSATZ, bid)['belege']], [(rid, False, f'/api/beleg?art=umsatz&id={rid}')])


class KassenbelegTests(Basis):
    """Kassenbelege bekommen auf Wunsch weitere Belege neben dem Hauptbeleg `bank.attachment` (Antwort Lennert Gust 22.12.2026:
    „ja, als Option“); der Hauptbeleg wird nie entfernt."""
    def setUp(self):
        super().setUp()
        kasse.set_opening(self.s, START, '100', 'Test')

    def kassenbeleg(self, endung='.pdf', betrag='12,50', name='Kiosk Muster'):
        return kassenbeleg(self.s, self.ordner, endung, betrag, name)

    def test_anheften_ansehen_entfernen_hauptbeleg_bleibt(self):
        bid, nummer = self.kassenbeleg()
        eins = self.anheften(bid, 'Quittung.pdf', t=belege.KASSE)
        zwei = self.anheften(bid, 'Bon.png', PNG, t=belege.KASSE)
        self.assertEqual(sorted(f.name for f in self.ordner.iterdir()), sorted([f'{nummer}.pdf', f'Kasse-{bid}-{eins}.pdf', f'Kasse-{bid}-{zwei}.png']))
        ansicht = belege.alle(self.s, belege.KASSE, bid)
        for x in ansicht['belege'][1:]:
            self.assertRegex(x.pop('am'), r'^\d{4}-\d\d-\d\dT')
        self.assertEqual(ansicht, {'kopf': {'titel': nummer, 'zusatz': 'Kiosk Muster'}, 'belege': [
            {'id': None, 'name': f'{nummer}.pdf', 'haupt': True, 'url': f'/api/kasse-datei?id={bid}', 'art': 'pdf'},
            {'id': eins, 'name': 'Quittung.pdf', 'size': len(PDF), 'von': 'Lena', 'haupt': False, 'url': f'/api/beleg?art=kasse&id={eins}', 'art': 'pdf'},
            {'id': zwei, 'name': 'Bon.png', 'size': len(PNG), 'von': 'Lena', 'haupt': False, 'url': f'/api/beleg?art=kasse&id={zwei}', 'art': 'bild'}]})
        self.assertEqual(belege.beleg(self.s, belege.KASSE, zwei, self.ordner)['pfad'].read_bytes(), PNG)
        self.assertEqual([belege.entfernen(self.s, belege.KASSE, rid, self.ordner, 'Tom') for rid in (eins, zwei)], [bid, bid])
        self.assertEqual(self.protokoll('Kassenbeleg: Beleg angeheftet')[0], {'bank_id': bid, 'beleg': eins, 'datei': 'Quittung.pdf'})
        self.assertEqual(self.protokoll('Kassenbeleg: Beleg entfernt')[0], {'bank_id': bid, 'beleg': eins, 'datei': 'Quittung.pdf'})
        for haupt in (None, 0):                                                      # der Hauptbeleg hat keine Kennung eines Belegs
            with self.assertRaises(ValueError, msg=haupt):
                belege.entfernen(self.s, belege.KASSE, haupt, self.ordner, 'Tom')
        self.assertEqual([f.name for f in self.ordner.iterdir()], [f'{nummer}.pdf'])
        self.assertEqual([x['haupt'] for x in belege.alle(self.s, belege.KASSE, bid)['belege']], [True])

    def test_ohne_hauptbeleg_und_ohne_namen(self):
        bid, nummer = self.kassenbeleg(None, name='')
        self.assertEqual(belege.alle(self.s, belege.KASSE, bid), {'kopf': {'titel': nummer, 'zusatz': 'Porto'}, 'belege': []})
        rid = self.anheften(bid, 'Bon.jpg', JPG, t=belege.KASSE)
        self.assertEqual([(x['id'], x['haupt'], x['art']) for x in belege.alle(self.s, belege.KASSE, bid)['belege']], [(rid, False, 'bild')])

    def test_geparkter_kassenbeleg_kennt_seine_belege(self):
        """Prüfung 0.81: auf dem Parkkonto zeigt der Buchungsplatz „n Belege“ aus `workflow.details` – nicht „Beleg anheften“."""
        import workflow
        bid, _ = self.kassenbeleg()
        self.anheften(bid, 'Quittung.pdf', t=belege.KASSE)
        workflow.park(self.s, bid, 'Kontierung klären', 'Test')
        self.assertEqual([(b['id'], b['belege']) for b in workflow.details(self.s, 2026)['parked']], [(bid, 2)])

    def test_nur_an_kassenbelegen(self):
        bid, _ = self.kassenbeleg()
        self.s.db.execute("INSERT INTO bank(booked,amount,name,reference,fingerprint) VALUES(?,-5000,'Saal Muster GmbH','Miete','f1')", (START,))
        self.s.db.commit()
        umsatz = self.s.db.execute('SELECT MAX(id) FROM bank').fetchone()[0]
        for fremd in (umsatz, 9999, '1', None, True, 2 ** 70):                       # Kontoumsatz, unbekannt, keine Kennung
            with self.assertRaises(ValueError, msg=fremd):
                self.anheften(fremd, t=belege.KASSE)
            with self.assertRaises(ValueError, msg=fremd):
                belege.alle(self.s, belege.KASSE, fremd)
        with self.assertRaises(ValueError):
            self.anheften(bid, t=belege.UMSATZ)                                      # und umgekehrt: ein Kassenbeleg ist kein Kontoumsatz
        self.assertEqual(self.s.db.execute('SELECT (SELECT COUNT(*) FROM kasse_belege)+(SELECT COUNT(*) FROM umsatz_belege)').fetchone()[0], 0)
        self.assertEqual(len(list(self.ordner.iterdir())), 1)

    def test_beleg_fehlt_und_zahl_der_belege(self):
        """„Ohne Beleg“ ist eine Kassenausgabe erst ohne Hauptbeleg und ohne weitere; Kassenbuch und Buchungsplatz zählen alle Belege."""
        ohne, _ = self.kassenbeleg(None, '5')
        nur_weitere, _ = self.kassenbeleg(None, '6')
        self.anheften(nur_weitere, t=belege.KASSE)
        drei, _ = self.kassenbeleg('.pdf', '7')
        self.anheften(drei, t=belege.KASSE)
        self.anheften(drei, 'Foto.png', PNG, t=belege.KASSE)
        buch = kasse.book(self.s, YEAR)
        self.assertEqual(buch['missing_receipt'], 1)
        zahl = {x['bank_id']: x['belege'] for x in buch['lines'] if x['bank_id']}
        self.assertEqual([zahl[b] for b in (ohne, nur_weitere, drei)], [0, 1, 3])
        zeilen = {b['id']: b['belege'] for b in self.s.snapshot(YEAR)['bank']}
        self.assertEqual([zeilen[b] for b in (ohne, nur_weitere, drei)], [0, 1, 3])

    def test_pruefpaket(self):
        bid, nummer = self.kassenbeleg()
        self.anheften(bid, 'Quittung Kiosk.pdf', t=belege.KASSE)
        weg = self.anheften(bid, 'Bon.jpg', JPG, t=belege.KASSE)
        (self.ordner / f'Kasse-{bid}-{weg}.jpg').unlink()
        nur, nummer2 = self.kassenbeleg(None, '6')
        self.anheften(nur, 'Foto.png', PNG, t=belege.KASSE)
        self.kassenbeleg(None, '7')
        out = io.BytesIO()
        berichte.audit_package(self.s, YEAR, self.ordner.parent, out)
        z = zipfile.ZipFile(out)
        dateien = {n.split('/', 1)[1]: z.read(n) for n in z.namelist()}
        self.assertEqual(sorted(n for n in dateien if n.startswith('Kassenbelege/')),
                         sorted([f'Kassenbelege/{nummer}.pdf', f'Kassenbelege/{nummer}-2-Quittung Kiosk.pdf', f'Kassenbelege/{nummer2}-2-Foto.png']))
        self.assertEqual(dateien[f'Kassenbelege/{nummer2}-2-Foto.png'], PNG)
        _, hinweise = berichte.audit_files(self.s, YEAR, self.ordner.parent)
        self.assertEqual({h for h in hinweise if 'Kassen' in h and ('fehlt' in h or 'ohne' in h)},
                         {f'Kassenbeleg {nummer}: Belegdatei fehlt (Bon.jpg)', '1 Kassenausgaben ohne hinterlegten Beleg (Quittung/Kassenbon prüfen)'})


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
            {'art': 'eingangsrechnung', 'titel': f'Eingangsrechnung {nummer} – Quittung Taxi', 'url': f'/api/beleg?art=rechnung&id={quittung}'}])
        self.assertEqual(umsatzakte.akte(self.s, b)['verknuepft'],
                         [{'art': 'eingangsrechnung', 'titel': f'Eingangsrechnung {nummer2} – Bon', 'url': f'/api/beleg?art=rechnung&id={bon}'}])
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
    """Die einheitlichen Wege am laufenden Server: „Buchhaltung lesen“ sieht die Belege, nur „Buchhaltung schreiben“ heftet an und
    entfernt; CSRF. Kontoumsätze: test_umsatzakte.py."""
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
            kasse.set_opening(store, START, '100', 'Test')
            cls.kasse, cls.kassennummer = kassenbeleg(store, app.DATA / 'Belege')
            store.db.execute("INSERT INTO bank(booked,amount,name,reference,fingerprint) VALUES(?,-5000,'Saal Muster GmbH','Miete','f1')", (START,))
            store.db.commit()
            cls.umsatz = store.db.execute('SELECT MAX(id) FROM bank').fetchone()[0]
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
        for path, name in ((f'/api/bill-file?id={self.bill}', f'{self.nummer}.pdf'), (f'/api/kasse-datei?id={self.kasse}', f'{self.kassennummer}.pdf')):
            dokument = lesen(path).headers
            self.assertEqual((dokument['X-Frame-Options'], dokument['Content-Disposition']), ('SAMEORIGIN', f'inline; filename="{name}"'), path)
            self.assertIn("frame-ancestors 'self'", dokument['Content-Security-Policy'])
            self.assertIn("script-src 'self'", dokument['Content-Security-Policy'])
        for path in (f'/api/belege?art=rechnung&id={self.bill}', f'/api/belege?art=kasse&id={self.kasse}', '/'):
            andere = lesen(path).headers
            self.assertEqual(andere['X-Frame-Options'], 'DENY', path)
            self.assertIn("frame-ancestors 'none'", andere['Content-Security-Policy'], path)

    def test_fehler_im_vorschaufenster_lesbar(self):
        """Fehler (Beleg fehlt, abgemeldet) zeigt das Vorschaufenster als Text statt als blockierten Rahmen – nur für Anfragen eines iframe."""
        for name, path, status, text in ((None, '/api/beleg?art=rechnung&id=1', 401, 'Bitte anmelden.'),
                                         ('leser.test', '/api/beleg?art=rechnung&id=999999', 400, 'Beleg nicht gefunden.'),
                                         ('leser.test', '/api/beleg?art=kasse&id=999999', 400, 'Beleg nicht gefunden.')):
            request, _ = self.sitzung(name)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                request(path, kopf={'Sec-Fetch-Dest': 'iframe'})
            e = cm.exception
            self.assertEqual((e.code, e.headers['X-Frame-Options'], e.headers['Content-Type']), (status, 'SAMEORIGIN', 'text/html; charset=utf-8'), path)
            self.assertIn(text, e.read().decode())
            self.assertEqual(self.fehler(request, path), (status, text), path)   # ohne iframe weiter JSON (und DENY)

    def test_wege_und_rechte(self):
        gast, _ = self.sitzung()
        for path in (f'/api/belege?art=rechnung&id={self.bill}', '/api/beleg?art=rechnung&id=1'):
            self.assertEqual(self.fehler(gast, path)[0], 401, path)               # ohne Sitzung nichts
        schreiben, csrf = self.sitzung('Schatzmeisterin Test')
        lesen, csrf_lesen = self.sitzung('leser.test')
        quittung = {'name': 'Quittung Taxi.pdf', 'content': b64(PDF)}
        for path, data in (('/api/beleg', {'art': 'rechnung', 'id': self.bill, 'file': quittung}), ('/api/beleg-entfernen', {'art': 'rechnung', 'id': 1})):
            self.assertEqual(self.fehler(schreiben, path, data)[0], 403, path)    # ohne CSRF
            self.assertEqual(self.fehler(lesen, path, data, csrf_lesen)[0], 403, path)   # „Buchhaltung lesen“ heftet nichts an
        eins = json.load(schreiben('/api/beleg', {'art': 'rechnung', 'id': self.bill, 'file': quittung}, csrf))['id']
        zwei = json.load(schreiben('/api/beleg', {'art': 'rechnung', 'id': self.bill, 'file': {'name': 'Foto.png', 'content': b64(PNG)}}, csrf))['id']
        ansicht = json.load(lesen(f'/api/belege?art=rechnung&id={self.bill}'))
        self.assertEqual(ansicht['kopf'], {'titel': self.nummer, 'zusatz': 'Druckerei Muster GmbH'})
        self.assertEqual([(x['id'], x['name'], x['url']) for x in ansicht['belege']],
                         [(None, f'{self.nummer}.pdf', f'/api/bill-file?id={self.bill}'), (eins, 'Quittung Taxi.pdf', f'/api/beleg?art=rechnung&id={eins}'),
                          (zwei, 'Foto.png', f'/api/beleg?art=rechnung&id={zwei}')])
        antwort = lesen(f'/api/beleg?art=rechnung&id={eins}')
        self.assertEqual((antwort.read(), antwort.headers['Content-Type'], antwort.headers['Content-Disposition']),
                         (PDF, 'application/pdf', f'inline; filename="Eingang-{self.bill}-{eins}.pdf"'))
        self.assertEqual(lesen(f'/api/beleg?art=rechnung&id={zwei}').headers['Content-Type'], 'image/png')
        zeile = [b for b in json.load(lesen('/api/data?year=2026'))['bills'] if b['id'] == self.bill][0]
        self.assertEqual(zeile['belege'], 3)
        self.assertIn('PDF, PNG oder JPG', self.fehler(schreiben, '/api/beleg', {'art': 'rechnung', 'id': self.bill, 'file': {'name': 'r.xml', 'content': b64(XRECHNUNG)}}, csrf)[1])
        for kaputt in ('text', None, {'name': 'a.pdf'}):
            self.assertEqual(self.fehler(schreiben, '/api/beleg', {'art': 'rechnung', 'id': self.bill, 'file': kaputt}, csrf)[0], 400, kaputt)
        for fremd in (999999, 'x', None):
            self.assertEqual(self.fehler(schreiben, '/api/beleg', {'art': 'rechnung', 'id': fremd, 'file': quittung}, csrf)[0], 400, fremd)
            self.assertEqual(self.fehler(schreiben, '/api/beleg-entfernen', {'art': 'rechnung', 'id': fremd}, csrf)[0], 400, fremd)
        for adresse in ('/api/belege?art=rechnung&id=999999', '/api/belege?art=rechnung&id=abc', '/api/beleg?art=rechnung&id=999999', f'/api/beleg?art=rechnung&id={2 ** 70}'):
            self.assertEqual(self.fehler(lesen, adresse)[0], 400, adresse)
        self.assertEqual(json.load(schreiben('/api/beleg-entfernen', {'art': 'rechnung', 'id': eins}, csrf)), {'art': 'rechnung', 'id': self.bill})
        self.assertEqual(self.fehler(lesen, f'/api/beleg?art=rechnung&id={eins}'), (400, 'Beleg nicht gefunden.'))
        self.assertEqual([f.name for f in (app.DATA / 'Belege').iterdir() if f.name.startswith('Eingang-')], [f'Eingang-{self.bill}-{zwei}.png'])
        self.assertEqual(lesen(f'/api/bill-file?id={self.bill}').read(), PDF)       # der Hauptbeleg bleibt

    def test_kassenbeleg_ueber_die_wege(self):
        gast, _ = self.sitzung()
        for path in (f'/api/belege?art=kasse&id={self.kasse}', '/api/beleg?art=kasse&id=1'):
            self.assertEqual(self.fehler(gast, path)[0], 401, path)
        schreiben, csrf = self.sitzung('Schatzmeisterin Test')
        lesen, csrf_lesen = self.sitzung('leser.test')
        bon = {'name': 'Bon Kiosk.png', 'content': b64(PNG)}
        for path, data in (('/api/beleg', {'art': 'kasse', 'id': self.kasse, 'file': bon}), ('/api/beleg-entfernen', {'art': 'kasse', 'id': 1})):
            self.assertEqual(self.fehler(schreiben, path, data)[0], 403, path)
            self.assertEqual(self.fehler(lesen, path, data, csrf_lesen)[0], 403, path)
        eins = json.load(schreiben('/api/beleg', {'art': 'kasse', 'id': self.kasse, 'file': bon}, csrf))['id']
        zwei = json.load(schreiben('/api/beleg', {'art': 'kasse', 'id': self.kasse, 'file': {'name': 'Quittung.pdf', 'content': b64(PDF)}}, csrf))['id']
        ansicht = json.load(lesen(f'/api/belege?art=kasse&id={self.kasse}'))
        self.assertEqual(ansicht['kopf'], {'titel': self.kassennummer, 'zusatz': 'Kiosk Muster'})
        self.assertEqual([(x['id'], x['haupt'], x['url'], x['art']) for x in ansicht['belege']],
                         [(None, True, f'/api/kasse-datei?id={self.kasse}', 'pdf'), (eins, False, f'/api/beleg?art=kasse&id={eins}', 'bild'),
                          (zwei, False, f'/api/beleg?art=kasse&id={zwei}', 'pdf')])
        antwort = lesen(f'/api/beleg?art=kasse&id={eins}')
        self.assertEqual((antwort.read(), antwort.headers['Content-Type'], antwort.headers['Content-Disposition'], antwort.headers['X-Frame-Options']),
                         (PNG, 'image/png', f'inline; filename="Kasse-{self.kasse}-{eins}.png"', 'SAMEORIGIN'))
        zeile = [b for b in json.load(lesen(f'/api/data?year={YEAR}'))['bank'] if b['id'] == self.kasse][0]
        buch = [x for x in json.load(lesen(f'/api/kasse?year={YEAR}'))['lines'] if x['bank_id'] == self.kasse][0]
        self.assertEqual((zeile['belege'], buch['belege']), (3, 3))
        for fremd in (self.umsatz, 999999, 'x', None):                               # Kontoumsatz, unbekannt, keine Kennung
            self.assertEqual(self.fehler(schreiben, '/api/beleg', {'art': 'kasse', 'id': fremd, 'file': bon}, csrf)[0], 400, fremd)
        self.assertEqual(self.fehler(lesen, f'/api/belege?art=kasse&id={self.umsatz}'), (400, 'Kassenbeleg nicht gefunden.'))
        self.assertEqual(self.fehler(lesen, f'/api/belege?art=umsatz&id={self.kasse}'), (400, 'Kontoumsatz nicht gefunden.'))
        for haupt in (None, 0):                                                      # der Hauptbeleg hat keine Kennung eines Belegs
            self.assertEqual(self.fehler(schreiben, '/api/beleg-entfernen', {'art': 'kasse', 'id': haupt}, csrf)[0], 400, haupt)
        for art in ('Kasse', 'bill', '', None, ['kasse']):                           # unbekannte Art
            self.assertEqual(self.fehler(schreiben, '/api/beleg', {'art': art, 'id': self.kasse, 'file': bon}, csrf), (400, 'Ungültige Angaben.'), art)
            self.assertEqual(self.fehler(schreiben, '/api/beleg-entfernen', {'art': art, 'id': eins}, csrf), (400, 'Ungültige Angaben.'), art)
        for adresse in (f'/api/belege?art=x&id={self.kasse}', f'/api/belege?id={self.kasse}', f'/api/beleg?id={eins}'):
            self.assertEqual(self.fehler(lesen, adresse), (400, 'Ungültige Angaben.'), adresse)
        self.assertEqual([json.load(schreiben('/api/beleg-entfernen', {'art': 'kasse', 'id': rid}, csrf)) for rid in (eins, zwei)],
                         [{'art': 'kasse', 'id': self.kasse}] * 2)
        self.assertEqual(self.fehler(lesen, f'/api/beleg?art=kasse&id={eins}'), (400, 'Beleg nicht gefunden.'))
        self.assertEqual([f.name for f in (app.DATA / 'Belege').iterdir() if f.name.startswith(('Kasse-', self.kassennummer))], [f'{self.kassennummer}.pdf'])
        self.assertEqual(lesen(f'/api/kasse-datei?id={self.kasse}').read(), PDF)    # der Hauptbeleg bleibt

    def test_alte_wege_gibt_es_nicht(self):
        """Die Wege aus Runde 1 und die alten Wege am Kontoumsatz sind ersetzt – keine Weiterleitung, auch nicht mit allen Rechten."""
        schreiben, csrf = self.sitzung('Schatzmeisterin Test')
        for path in (f'/api/bill-belege?id={self.bill}', '/api/bill-beleg?id=1', '/api/umsatz-beleg?id=1'):
            self.assertEqual(self.fehler(schreiben, path), (404, 'Nicht gefunden.'), path)
        datei = {'name': 'Quittung.pdf', 'content': b64(PDF)}
        for path, data in (('/api/bill-beleg', {'id': self.bill, 'file': datei}), ('/api/bill-beleg-entfernen', {'id': 1}),
                           ('/api/umsatz-beleg', {'id': self.umsatz, 'file': datei}), ('/api/umsatz-beleg-entfernen', {'id': 1})):
            self.assertEqual(self.fehler(schreiben, path, data, csrf), (404, 'Nicht gefunden.'), path)


if __name__ == '__main__':
    unittest.main()
