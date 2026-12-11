"""Hinweis-E-Mail an Lastschriftzahler (0.77) – nur erfundene Testdaten, Versand nur an einen lokalen Testserver."""
import email
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from email import policy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / 'tests'))

import geheimnis
import rechnung_pdf
import sepahinweis
import stammdaten
import versand
from core import Store
from fake_smtp import FakeSMTP

IBAN = 'DE89 3704 0044 0532 0130 00'


def setUpModule():   # Testserver tests/fake_smtp.py auf 127.0.0.1 ohne Verschlüsselung – nur mit diesem Schalter (im Betrieb nie)
    stammdaten.LOKALE_TESTS = True
    unittest.addModuleCleanup(setattr, stammdaten, 'LOKALE_TESTS', False)


class HinweisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / 'test.db'
        self.s = Store(self.db)
        self.smtp = FakeSMTP(user='kasse@example.org', password='geheim').start()
        self.s.save_settings({'issuer': 'JU Test', 'issuer_address': 'Teststraße 1\n20000 Hamburg', 'iban': IBAN, 'age_basis': 'jan1',
                              'mail_from': 'kasse@example.org', 'mail_from_name': 'JU Test', 'smtp_user': 'kasse@example.org', 'smtp_host': '127.0.0.1',
                              'smtp_port': str(self.smtp.port), 'smtp_security': 'none', 'mail_pause': '0',
                              'zahlart_rechnung': 'R, U, B', 'zahlart_sepa': 'L, C'}, 'Test')
        geheimnis.save('kasse@example.org', 'geheim')
        self.ids = {n: self.person(n, *rest) for n, *rest in (
            ('Anna Lastschrift', 'L', 'anna@example.org'), ('Bernd Clearing', 'C', 'bernd@example.org'), ('Clara Rechnung', 'R', 'clara@example.org'),
            ('Dora Ohnemail', 'L', ''), ('Emil Ausgetreten', 'C', 'emil@example.org', (date.today() - timedelta(days=1)).isoformat()))}
        with self.s.db:
            self.s.db.execute("UPDATE members SET iban='DE02120300000000202051' WHERE id=?", (self.ids['Anna Lastschrift'],))

    def tearDown(self):
        geheimnis.forget('kasse@example.org')
        self.smtp.stop()
        self.s.db.close()
        self.tmp.cleanup()

    def person(self, name, zahlart, mail, left=None):
        return self.s.member(dict(number='M-' + name[:4], name=name, address='Musterweg 1\n20000 Hamburg', email=mail, payment_method=zahlart,
                                  birth='2000-02-01', joined='2024-01-01', left_on=left, kv='5100'), 'Test')

    def wait(self):
        for _ in range(200):
            if versand.status()['state'] != 'running':
                return versand.status()
            time.sleep(0.05)
        self.fail('Versand endet nicht')

    def test_empfaenger_text_und_versand(self):
        liste = sepahinweis.empfaenger(self.s)
        self.assertEqual([(r['name'], r['reason']) for r in liste],
                         [('Anna Lastschrift', None), ('Bernd Clearing', None), ('Dora Ohnemail', 'keine E-Mail')])   # ohne R, ohne Ausgetretene
        self.assertEqual((liste[0]['konto'], liste[1]['konto'], liste[0]['beitrag']), ('DE02 •••• 2051', 'noch keine hinterlegt', '30,00 € im Jahr'))
        betreff, text = sepahinweis.texts(self.s.config(), liste[0])
        self.assertIn('SEPA-Lastschrift', betreff)
        self.assertTrue(text.startswith('Liebes Mitglied,'))
        for teil in ('Mitglied: Anna Lastschrift\nMitgliedsnummer: M-Anna\nZahlungsart: SEPA-Lastschrift\nKontoverbindung: DE02 •••• 2051\n'
                     'Mitgliedsbeitrag: 30,00 € im Jahr\n\n',                                                # Angaben als eigener Absatz
                     'neues SEPA-Lastschriftmandat', 'verliert somit seine Wirkung', 'Mandatsreferenznummer', 'bleibt aber gleich',
                     'Bitte prüfe die oben genannte Kontoverbindung. Sollte diese nicht korrekt sein, gib uns bitte kurzfristig eine Rückmeldung.',
                     'Anfang der dritten Januarwoche', 'abweichender Kontoinhaber', 'vollständigen Namen', 'reguläre Rechnung', 'Herzliche Grüße\nJU Test'):
            self.assertIn(teil, text)
        ohne = sepahinweis.texts(self.s.config(), liste[1])[1]                                                  # Bernd: kein Konto hinterlegt
        self.assertIn('Kontoverbindung: noch keine hinterlegt', ohne)
        self.assertIn('noch keine Kontoverbindung hinterlegt, du hattest aber den Wunsch angegeben, am SEPA-Lastschriftverfahren', ohne)
        self.assertIn('Anfang der dritten Januarwoche', ohne)
        self.assertNotIn('oben genannte Kontoverbindung', ohne)
        self.assertNotIn('{', ohne)
        brief = sepahinweis.html(self.s.config(), liste[0], 'cid:logo')                                        # Briefform: Logo, Ort/Datum, Kasten
        for teil in ('src="cid:logo"', 'Hamburg, ', 'Kontoverbindung</td>', 'DE02\xa0••••\xa02051', '>' + liste[0]['beitrag'] + '<', 'Teststraße 1'):
            self.assertIn(teil, brief)
        self.assertNotIn('{angaben}', brief)
        versand.start(self.db, [r['id'] for r in liste] + [self.ids['Clara Rechnung']], 'Test', kind=sepahinweis.KIND)
        job = self.wait()
        self.assertEqual((job['state'], job['sent'], job['failed'], len(job['skipped'])), ('done', 2, 0, 1))   # Dora: keine E-Mail; Clara zahlt per Rechnung: gar nicht dabei
        self.assertEqual(sorted(m['to'][0] for m in self.smtp.messages), ['anna@example.org', 'bernd@example.org'])
        nachricht = email.message_from_bytes(self.smtp.messages[0]['data'], policy=policy.default)
        self.assertEqual(nachricht.get_content_type(), 'multipart/alternative')                                  # kein Anhang
        self.assertIn('Liebes Mitglied', nachricht.get_body(('plain',)).get_content())
        if rechnung_pdf.LOGO.exists():                                                                          # Logo in der Nachricht, kein Anhang
            self.assertIn('cid:', nachricht.get_body(('html',)).get_content())
            self.assertEqual([t.get_content_type() for t in nachricht.iter_attachments()], [])
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM member_mailings WHERE status='sent'").fetchone()[0], 2)
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM mailings").fetchone()[0], 0)                   # Rechnungsprotokoll unberührt
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM audit WHERE action='Hinweis an Lastschriftzahler versendet'").fetchone()[0], 1)
        with self.assertRaises(ValueError):                                                                     # schon versendet: nicht noch einmal
            versand.start(self.db, [r['id'] for r in liste], 'Test', kind=sepahinweis.KIND)
        versand.start(self.db, [r['id'] for r in liste], 'Test', resend=True, kind=sepahinweis.KIND)           # nur auf ausdrücklichen Wunsch
        self.assertEqual(self.wait()['sent'], 2)

    def test_versandlimit_haelt_an_und_der_rest_geht_spaeter(self):
        """STRATO „450 4.7.0 Transmit rate limit exceeded (ACC)“ (Rückmeldung Lennert Gust 11.12.2026): anhalten mit klarer Meldung,
        nichts als versendet zählen, später nur die übrigen senden."""
        ids = [r['id'] for r in sepahinweis.empfaenger(self.s)]
        self.smtp.limit = 1
        versand.start(self.db, ids, 'Test', kind=sepahinweis.KIND)
        job = self.wait()
        self.assertEqual((job['state'], job['sent'], job['failed']), ('aborted', 1, 1))
        self.assertIn('Versandlimit', job['errors'][0]['error'])
        self.assertEqual(sorted(r[0] for r in self.s.db.execute('SELECT status FROM member_mailings')), ['failed', 'sent'])
        self.smtp.limit = None
        versand.start(self.db, ids, 'Test', kind=sepahinweis.KIND)                                        # später: nur die übrigen
        self.assertEqual((self.wait()['sent'], len(self.smtp.messages)), (1, 2))
        self.assertEqual(sorted(m['to'][0] for m in self.smtp.messages), ['anna@example.org', 'bernd@example.org'])

    def test_testmail_und_vorlage(self):
        self.assertEqual(sepahinweis.send_test(self.s), 'kasse@example.org')
        nachricht = email.message_from_bytes(self.smtp.messages[0]['data'], policy=policy.default)
        self.assertEqual((self.smtp.messages[0]['to'], nachricht['Subject'].startswith('[TEST]')), (['kasse@example.org'], True))
        self.assertEqual(self.s.db.execute('SELECT COUNT(*) FROM member_mailings').fetchone()[0], 0)            # Test zählt nicht als versendet
        with self.assertRaises(ValueError):
            self.s.save_settings({'tpl_sepa_hinweis_body': 'Hallo {unbekannt}'}, 'Test')
        self.s.save_settings({'tpl_sepa_hinweis_body': 'Hallo {vorname}, Konto {konto}.'}, 'Test')
        self.assertEqual(sepahinweis.texts(self.s.config(), sepahinweis.empfaenger(self.s)[0])[1], 'Hallo Anna, Konto DE02 •••• 2051.')


if __name__ == '__main__':
    unittest.main()
