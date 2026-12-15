"""Rechnung korrigieren (0.79): alte stornieren, neue mit neuer Nummer, Hinweis in PDF und E-Mail – nur erfundene Testdaten."""
import io
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from pypdf import PdfReader

import beitragsjahre
import rechnung_pdf
import versand
from core import Store

IBAN = 'DE89 3704 0044 0532 0130 00'


class KorrekturTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / 'test.db')
        self.s.save_settings({'issuer': 'JU Test', 'issuer_address': 'Teststraße 1\n20000 Hamburg', 'iban': IBAN, 'age_basis': 'jan1',
                              'invoice_ready': 'yes', 'tax_note': 'Fiktiver Hinweis', 'contact_email': 'kasse@example.org'}, 'Test')
        self.bald = (date.today() + timedelta(days=30)).isoformat()

    def tearDown(self):
        self.s.db.close()
        self.tmp.cleanup()

    def rechnung(self):
        return self.s.issue_normal(dict(recipient='Test GmbH', address='Adresse 1\n20000 Hamburg', kv='LV', due=self.bald,
                                        lines=[dict(description='Teilnahme Seminar', amount='100', account='8500'),
                                               dict(description='Verpflegung', amount='20', account='8500')]), 'Test')

    def zeile(self, iid):
        return self.s.db.execute('SELECT * FROM invoices WHERE id=?', (iid,)).fetchone()

    def test_normale_rechnung_korrigieren(self):
        alt = self.rechnung()
        nummer = self.zeile(alt)['number']
        daten = self.s.korrektur(alt)
        self.assertEqual((daten['grund'], [l['description'] for l in daten['lines']]), (None, ['Teilnahme Seminar', 'Verpflegung']))
        neu = self.s.correct_invoice(alt, dict(grund='Verpflegung entfällt, Betrag angepasst', recipient='Test GmbH', address='Adresse 2\n20000 Hamburg',
                                               due=self.bald, lines=[dict(index=0, description='Teilnahme Seminar', amount='90')]), 'Test')
        a, n = self.zeile(alt), self.zeile(neu)
        self.assertEqual((a['status'], n['status'], n['total'], n['address']), ('cancelled', 'issued', 9000, 'Adresse 2\n20000 Hamburg'))
        self.assertNotEqual(n['number'], nummer)
        self.assertEqual(json.loads(n['snapshot'])['ersetzt'], {'number': nummer, 'issued': a['issued'], 'grund': 'Verpflegung entfällt, Betrag angepasst'})
        # Hauptbuch: alte Forderung storniert, neue gebucht – Saldo 1500 = nur die neue
        self.assertEqual(self.s.db.execute("SELECT SUM(debit)-SUM(credit) FROM entries WHERE account='1500'").fetchone()[0], 9000)
        inv = rechnung_pdf.invoice_data(self.s, neu)
        betreff, text = versand.texts(self.s.config(), inv)
        self.assertTrue(betreff.endswith(f'(ersetzt {nummer})'))
        self.assertIn(f'Diese Rechnung ersetzt die Rechnung {nummer} vom', text)
        self.assertIn('muss nicht mehr bezahlt werden. Geändert hat sich: Verpflegung entfällt, Betrag angepasst.', text)
        self.assertLess(text.index('Diese Rechnung ersetzt'), text.index(n['number']) if n['number'] in text else len(text))
        pdf = ''.join(p.extract_text() for p in PdfReader(io.BytesIO(rechnung_pdf.render([inv]))).pages)
        self.assertIn('Ersetzt Rechnung', pdf)
        self.assertIn(nummer, pdf)
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM audit WHERE action='Rechnung korrigiert'").fetchone()[0], 1)

    def test_beitragsrechnung_korrigieren(self):
        m = self.s.member(dict(number='M1', name='Erika Musterfrau', address='Musterweg 1\n20000 Hamburg', email='erika@example.org',
                               payment_method='R', birth='2000-02-01', joined='2024-01-01', kv='5100'), 'Test')
        alt = self.s.issue_dues([2026, 2027], [m], 'Test')[0]
        neu = self.s.correct_invoice(alt, dict(grund='Beitrag 2027 ermäßigt', recipient='Erika Musterfrau', address='Musterweg 1\n20000 Hamburg',
                                               due=self.bald, lines=[dict(index=0, description='Mitgliedsbeitrag 2026', amount='30'),
                                                                     dict(index=1, description='Mitgliedsbeitrag 2027', amount='15')]), 'Test')
        self.assertEqual([tuple(r) for r in self.s.db.execute('SELECT year,amount FROM lines WHERE invoice_id=? ORDER BY id', (neu,))],
                         [(2026, 3000), (2027, 1500)])
        self.assertEqual(self.zeile(alt)['released_year'], 2026)                                   # Platz der stornierten frei gemacht
        nummer = self.zeile(neu)['number']
        self.assertEqual(beitragsjahre.vergeben(self.s)[m], {2026: nummer, 2027: nummer})
        self.assertEqual(self.s.issue_dues([2026, 2027], [m], 'Test'), [])                          # beide Jahre belegt

    def test_erstes_jahr_entfernt_beitragslauf_bleibt_moeglich(self):
        # Befund der Durchsicht 0.80: Zeile 2026 entfernt (bar bezahlt) – die neue Rechnung darf 2026 nicht mehr belegen
        m = self.s.member(dict(number='M2', name='Max Mustermann', address='Musterweg 2\n20000 Hamburg', email='max@example.org',
                               payment_method='R', birth='2000-02-01', joined='2024-01-01', kv='5100'), 'Test')
        alt = self.s.issue_dues([2026, 2027], [m], 'Test')[0]
        neu = self.s.correct_invoice(alt, dict(grund='2026 bar bezahlt', recipient='Max Mustermann', address='Musterweg 2\n20000 Hamburg',
                                               due=self.bald, lines=[dict(index=1, description='Mitgliedsbeitrag 2027', amount='30')]), 'Test')
        self.assertEqual(self.zeile(neu)['year'], 2027)
        self.assertEqual(beitragsjahre.vergeben(self.s)[m], {2027: self.zeile(neu)['number']})
        nachher = self.s.issue_dues([2026], [m], 'Test')                                           # vorher: UNIQUE-Fehler, nichts erstellt
        self.assertEqual(len(nachher), 1)
        self.assertEqual(sorted(beitragsjahre.vergeben(self.s)[m]), [2026, 2027])

    def test_grenzen(self):
        alt = self.rechnung()
        gut = dict(grund='Anschrift', recipient='Test GmbH', address='Adresse 1', due=self.bald, lines=[dict(index=0, description='X', amount='100')])
        for falsch in ({**gut, 'grund': ' '}, {**gut, 'lines': []}, {**gut, 'lines': [dict(index=5, description='X', amount='1')]},
                       {**gut, 'lines': [dict(index=0, description='X', amount='1'), dict(index=0, description='Y', amount='1')]},
                       {**gut, 'due': '2020-01-01'}, {**gut, 'lines': [dict(index=0, description='X', amount='0')]}, {**gut, 'email': 'kein-at'}):
            with self.assertRaises(ValueError):
                self.s.correct_invoice(alt, falsch, 'Test')
        self.assertEqual(self.zeile(alt)['status'], 'issued')                                       # nichts halb erledigt
        self.s.reverse_invoice(alt, 'Test')
        self.assertEqual(self.s.korrektur(alt)['grund'], 'Rechnung ist storniert.')
        with self.assertRaises(ValueError):
            self.s.correct_invoice(alt, gut, 'Test')


if __name__ == '__main__':
    unittest.main()
