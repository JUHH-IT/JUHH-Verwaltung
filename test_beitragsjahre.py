"""Beitragsrechnungen über mehrere Jahre, Buchung bei Zahlung und Abgrenzung je Jahr (0.73) – nur erfundene Testdaten."""
import json
import tempfile
import unittest
from pathlib import Path

import beitragsjahre
import haushalt
import kontenrahmen
import kvbudget
import mitgliederkonto as mk
import rechnung_pdf
from core import Store

IBAN = 'DE89 3704 0044 0532 0130 00'


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.s = Store(Path(self.tmp.name) / 't.db')
        self.s.save_settings({'issuer': 'JU Test', 'issuer_address': 'Teststraße 1\n20000 Hamburg', 'iban': IBAN, 'age_basis': 'jan1',
                              'contact_email': 'kasse@example.org', 'fo_start': '2025'}, 'Test')
        with self.s.db:
            self.s.db.execute("INSERT INTO settings VALUES('data_start','2026-01-01')")
        self.n = 0
        self.erika = self.s.member({'number': 'JU-1001', 'first_name': 'Erika', 'last_name': 'Muster', 'kv': '5100', 'payment_method': 'R',
                                    'birth': '1995-03-01', 'joined': '2020-01-01', 'street': 'Musterweg 1', 'zip': '20095', 'city': 'Hamburg'}, 'Test')

    def tearDown(self):
        self.s.db.close()
        self.tmp.cleanup()

    def bank(self, amount, day):
        self.n += 1
        raw = f'Datum;Betrag;Name;Verwendungszweck;Bankreferenz\n{day};{amount};Erika Muster;Beitrag;k{self.n}\n'.encode()
        self.s.import_bank(self.s.preview_bank(raw, f'k{self.n}.csv'), [2], 'Test')
        return self.s.db.execute('SELECT MAX(id) FROM bank').fetchone()[0]

    def zahlen(self, iid, amount, day):
        bid = self.bank(amount, day)
        self.s.book(bid, [{'invoice_id': iid, 'amount': amount}], 'Test')
        return bid

    def saldo(self, konto, jahr):
        return kontenrahmen.ledger(self.s, konto, jahr)['closing']

    def rechnung(self):
        iid = self.s.issue_dues([2026, 2027], [self.erika], 'Test')[0]
        return iid


class RechnungTests(Base):
    def test_eine_rechnung_zwei_jahre_ohne_sollbuchung(self):
        iid = self.rechnung()
        inv = rechnung_pdf.invoice_data(self.s, iid)
        self.assertEqual((inv['year'], inv['total'], [(l['year'], l['amount']) for l in inv['lines']]), (2026, 6000, [(2026, 3000), (2027, 3000)]))
        self.assertEqual(rechnung_pdf.title_of(inv), 'Beitragsrechnung 2026/2027')
        self.assertEqual(json.loads(self.s.db.execute('SELECT snapshot FROM invoices WHERE id=?', (iid,)).fetchone()[0])['buchung'], 'zahlung')
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM journals').fetchone()[0], 0)        # gebucht wird erst die Zahlung
        self.assertTrue(rechnung_pdf.render([inv]).startswith(b'%PDF'))
        # schon berechnete Jahre bekommen keine zweite Rechnung – weder einzeln noch zusammen
        self.assertEqual(self.s.issue_dues(2027, [self.erika], 'Test'), [])
        neu = self.s.issue_dues([2027, 2028], [self.erika], 'Test')[0]
        self.assertEqual([r[0] for r in self.s.db.execute('SELECT year FROM lines WHERE invoice_id=?', (neu,))], [2028])
        vorschau = {r['id']: r for r in self.s.dues_preview('2026,2027')}[self.erika]
        self.assertTrue(vorschau['existing'] and vorschau['taken'] == {'2026': inv['number'], '2027': inv['number']})
        konto = {y['year']: y for y in mk.account(self.s, self.erika, '2026-12-11')['years']}
        self.assertEqual((konto[2026]['soll'], konto[2027]['soll']), (3000, 3000))
        with self.assertRaises(ValueError):
            self.s.dues_years([2025, 2026])                                                         # Satzung nicht rückwirkend

    def test_vorauszahlung_wird_abgegrenzt_und_am_1_januar_aufgeloest(self):
        iid = self.rechnung()
        self.zahlen(iid, '60', '2026-12-20')                                                       # beide Jahre im Dezember
        self.assertEqual(haushalt.actuals(self.s, 2026)[0]['H4'], 3000)
        self.assertEqual(haushalt.actuals(self.s, 2027)[0]['H4'], 3000)                           # Vorauszahlung im Beitragsjahr
        self.assertEqual((self.saldo('2325', 2026), self.saldo('2325', 2027)), (-3000, 0))         # passive Rechnungsabgrenzung zum 31.12.
        self.assertEqual(self.saldo('1500', 2026), 0)
        aufl = self.s.db.execute("SELECT day,year FROM journals WHERE source LIKE 'abgrenzung:%'").fetchall()
        self.assertEqual([tuple(r) for r in aufl], [('2027-01-01', 2027)])
        konto = {y['year']: y for y in mk.account(self.s, self.erika, '2027-02-01')['years']}
        self.assertEqual((konto[2026]['paid'], konto[2027]['paid'], konto[2027]['open']), (3000, 3000, 0))
        self.assertEqual(kvbudget.dues_paid(self.s, '5100').get(2027), 3000)                    # 25-%-Anteil 2027 zählt sie
        self.assertEqual(self.s.snapshot(2026)['unallocated_dues'], [])                          # kein „abweichendes Jahr“ mehr

    def test_teilzahlung_ruecklastschrift_und_storno(self):
        iid = self.rechnung()
        erste = self.zahlen(iid, '30', '2026-12-15')                                               # deckt das ältere Jahr
        self.assertEqual(self.s.rows('SELECT year,amount FROM payment_years'), [{'year': 2026, 'amount': 3000}])
        zweite = self.zahlen(iid, '30', '2026-12-20')                                              # dann 2027 (abgegrenzt)
        self.assertEqual(haushalt.actuals(self.s, 2027)[0]['H4'], 3000)
        self.s.book(self.bank('-30', '2026-12-28'), [{'invoice_id': iid, 'amount': '-30'}], 'Test')   # Rücklastschrift: vom jüngsten Jahr zurück
        self.assertEqual((haushalt.actuals(self.s, 2026)[0]['H4'], haushalt.actuals(self.s, 2027)[0]['H4']), (3000, 0))
        self.assertEqual(self.saldo('2325', 2026), 0)
        self.s.reverse_bank(erste, 'Test')                                                        # Storno: die Aufteilung der anderen bleibt
        self.assertEqual(self.s.rows('SELECT bank_id,year,amount FROM payment_years ORDER BY bank_id,year')[:1], [{'bank_id': zweite, 'year': 2027, 'amount': 3000}])
        self.assertEqual(haushalt.actuals(self.s, 2026)[0]['H4'], 0)
        self.s.reverse_bank(zweite, 'Test')
        self.assertEqual(haushalt.actuals(self.s, 2027)[0]['H4'], -3000)                         # nur noch die Rücklastschrift
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM journals WHERE source LIKE 'abgrenzung:%/storno'").fetchone()[0], 1)

    def test_aeltere_rechnung_bleibt_bei_1500(self):
        iid = self.s.issue_dues(2026, [self.erika], 'Test')[0]
        with self.s.db:   # Rechnung wie vor 0.73: Forderung beim Erstellen, ohne Jahr an der Zeile
            self.s.db.execute("UPDATE invoices SET snapshot=json_remove(snapshot,'$.buchung') WHERE id=?", (iid,))
            self.s.db.execute('UPDATE lines SET year=NULL WHERE invoice_id=?', (iid,))
            self.s.journal('2026-03-01', 'B', f'invoice:{iid}', [{'account': '1500', 'kv': '5100', 'debit': 3000, 'credit': 0},
                                                                 {'account': '8100', 'kv': '5100', 'debit': 0, 'credit': 3000, 'title': 'H4'}], year=2026)
        self.zahlen(iid, '30', '2026-04-01')
        self.assertEqual((self.saldo('1500', 2026), haushalt.actuals(self.s, 2026)[0]['H4']), (0, 3000))
        self.assertEqual(self.s.rows('SELECT year,amount FROM payment_years'), [{'year': 2026, 'amount': 3000}])


class NeuAbrechnenTests(Base):
    """Stornierte Beitragsrechnungen belegen kein Jahr mehr (0.74) – Wunsch Lennert Gust 11.12.2026: storniert, „nun kann ich die im
    Beitragslauf nicht mehr neu schreiben“."""

    def test_storniert_wird_im_beitragslauf_neu_abgerechnet(self):
        alt = self.rechnung()
        self.s.reverse_invoice(alt, 'Test')
        vorschau = {r['id']: r for r in self.s.dues_preview('2026,2027')}[self.erika]
        self.assertEqual((vorschau['existing'], vorschau['taken']), (None, {}))
        neu = self.s.issue_dues([2026, 2027], [self.erika], 'Test')[0]
        self.assertEqual([r[0] for r in self.s.db.execute('SELECT year FROM lines WHERE invoice_id=?', (neu,))], [2026, 2027])
        self.assertEqual(self.s.issue_dues([2026, 2027], [self.erika], 'Test'), [])                # die neue belegt beide Jahre
        alte = rechnung_pdf.invoice_data(self.s, alt)                                              # die alte bleibt, wie sie war
        self.assertEqual((alte['status'], alte['year'], rechnung_pdf.title_of(alte)), ('cancelled', 2026, 'Storniert: Beitragsrechnung 2026/2027'))
        self.assertTrue(rechnung_pdf.render([alte]).startswith(b'%PDF'))
        self.assertEqual({i['id']: i['jahre'] for i in self.s.invoices()}, {alt: '2026/2027', neu: '2026/2027'})
        konto = mk.account(self.s, self.erika, '2026-12-11')
        self.assertEqual(({y['year']: y['soll'] for y in konto['years']}, konto['issues']), ({2026: 3000, 2027: 3000}, []))
        self.zahlen(neu, '60', '2026-12-20')
        self.assertEqual((haushalt.actuals(self.s, 2026)[0]['H4'], haushalt.actuals(self.s, 2027)[0]['H4']), (3000, 3000))
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM audit WHERE action='Stornierte Beitragsrechnung neu abgerechnet'").fetchone()[0], 1)
        self.s.reverse_invoice(self.s.issue_dues(2028, [self.erika], 'Test')[0], 'Test')            # zweimal storniert, zweimal neu
        self.s.reverse_invoice(self.s.issue_dues(2028, [self.erika], 'Test')[0], 'Test')
        self.assertEqual(len(self.s.issue_dues(2028, [self.erika], 'Test')), 1)

    def test_festgelegtes_soll_nach_storno_gilt_im_beitragslauf(self):
        self.s.reverse_invoice(self.rechnung(), 'Test')
        mk.set_target(self.s, self.erika, 2026, '0', 'Befreiung (Beschluss)', 'Test')
        neu = self.s.issue_dues([2026, 2027], [self.erika], 'Test')[0]
        self.assertEqual([r[0] for r in self.s.db.execute('SELECT year FROM lines WHERE invoice_id=?', (neu,))], [2027])

    def test_stornierte_rechnung_von_vor_073(self):
        alt = self.s.issue_dues(2027, [self.erika], 'Test')[0]
        with self.s.db:   # wie vor 0.73: ohne Jahr an der Zeile
            self.s.db.execute("UPDATE invoices SET snapshot=json_remove(snapshot,'$.buchung') WHERE id=?", (alt,))
            self.s.db.execute('UPDATE lines SET year=NULL WHERE invoice_id=?', (alt,))
        self.s.reverse_invoice(alt, 'Test')
        neu = self.s.issue_dues([2027, 2028], [self.erika], 'Test')[0]
        self.assertEqual(self.s.rows('SELECT year,released_year FROM invoices WHERE id=?', (alt,)), [{'year': None, 'released_year': 2027}])
        self.assertEqual({i['id']: i['jahre'] for i in self.s.invoices()}, {alt: '2027', neu: '2027/2028'})
        self.assertEqual(rechnung_pdf.title_of(rechnung_pdf.invoice_data(self.s, alt)), 'Storniert: Beitragsrechnung 2027')
        self.assertEqual(beitragsjahre.vergeben(self.s)[self.erika], {2027: self.s.rows('SELECT number FROM invoices WHERE id=?', (neu,))[0]['number'],
                                                                      2028: self.s.rows('SELECT number FROM invoices WHERE id=?', (neu,))[0]['number']})


class VerteilenTests(unittest.TestCase):
    def test_aelteste_zuerst_rueck_vom_juengsten(self):
        teile = [(2026, 3000), (2027, 3000)]
        self.assertEqual(beitragsjahre.verteilen(teile, {}, 4000), [(2026, 3000), (2027, 1000)])
        self.assertEqual(beitragsjahre.verteilen(teile, {2026: 3000, 2027: 1000}, -2000), [(2026, -1000), (2027, -1000)])
        with self.assertRaises(ValueError):
            beitragsjahre.verteilen(teile, {2026: 3000, 2027: 3000}, 100)


class HaushaltTests(Base):
    def test_plan_mitgliedsbeitraege_aus_dem_soll_mit_ausfallquote(self):
        self.s.save_settings({'beitrag_ausfall': '10'}, 'Test')
        report = haushalt.report(self.s, 2027)
        zeile = next(r for r in report['rows'] if r.get('id') == 'H4')
        self.assertEqual((zeile['values'][2], zeile['auto']), (2700, [True, True]))              # 30 € Staffel − 10 %
        with self.assertRaises(ValueError):
            haushalt.save_plan(self.s, 2027, 'H4', '500', 'Test')
        with self.assertRaises(ValueError):
            self.s.save_settings({'beitrag_ausfall': '120'}, 'Test')


if __name__ == '__main__':
    unittest.main()
