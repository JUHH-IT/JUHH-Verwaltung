"""Ämter der Mitglieder (0.71): Stammdaten, Amtszeiten, Altersgrenze mit Amt, Hinweis bei abgelaufener Amtszeit, Zugang am Amt.
Nur erfundene Personen."""
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import aemter
import auswertung
import doppelte
import mitglieder
import rollen
import zugang
from core import Store
from test_rollen import P, PASSWORT, role_id

HEUTE = date.today()


def tag(tage):
    return (HEUTE + timedelta(days=tage)).isoformat()


def geboren_vor(jahre, tage=0):
    """Geburtstag, an dem die Person heute + tage genau `jahre` alt wird."""
    d = HEUTE + timedelta(days=tage)
    return (d.replace(year=d.year - jahre) if (d.month, d.day) != (2, 29) else d.replace(year=d.year - jahre, day=28)).isoformat()


class Basis(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.s = Store(Path(self.tmp.name) / 't.db')
        self.addCleanup(self.s.db.close)
        self.amt = {r['name']: r['id'] for r in aemter.liste(self.s)}

    def mitglied(self, number, birth='2000-02-01', joined='2015-01-01'):
        return self.s.member(dict(number=number, first_name='Test', last_name=number, street='Weg 1', zip='20095', city='Hamburg',
                                  birth=birth, joined=joined, kv='5100'), 'Test')

    def eintragen(self, mid, amt, von, bis=None):
        return aemter.amtszeit_speichern(self.s, {'member_id': mid, 'amt_id': self.amt[amt], 'von': von, 'bis': bis}, 'Test')

    def zeit(self, zid):
        return self.s.db.execute('SELECT * FROM amtszeiten WHERE id=?', (zid,)).fetchone()


class StammdatenTests(Basis):
    def test_vorgabe_und_pflege(self):
        self.assertEqual(sorted(self.amt), sorted(aemter.VORGABE))
        neu = aemter.amt_speichern(self.s, {'name': '  Kreis  schatzmeister ', 'jahre': '3'}, 'Test')
        self.assertEqual([(r['name'], r['jahre']) for r in aemter.liste(self.s) if r['id'] == neu], [('Kreis schatzmeister', 3)])
        for falsch in ({'name': 'kreis schatzmeister'}, {'name': 'X', 'jahre': 0}, {'name': 'X', 'jahre': 11}, {'name': 'X', 'jahre': 'zwei'}, {'name': ''}):
            with self.assertRaises(ValueError):
                aemter.amt_speichern(self.s, falsch, 'Test')
        mid = self.mitglied('M1')
        self.eintragen(mid, 'Ortsvorsitzender', '2025-01-01')
        aemter.amt_speichern(self.s, {'id': self.amt['Ortsvorsitzender'], 'name': 'Ortsvorsitzender', 'jahre': 2, 'aktiv': False}, 'Test')
        with self.assertRaisesRegex(ValueError, 'inaktiv'):
            self.eintragen(mid, 'Ortsvorsitzender', '2026-01-01')                  # inaktiv: nicht mehr wählbar, bisherige bleiben
        with self.assertRaisesRegex(ValueError, 'zugeordnet'):
            aemter.amt_loeschen(self.s, self.amt['Ortsvorsitzender'], 'Test')
        aemter.amt_loeschen(self.s, neu, 'Test')
        self.assertNotIn(neu, [r['id'] for r in aemter.liste(self.s)])
        self.assertFalse([v for v in mitglieder.verlauf(self.s, mid) if 'Stammdaten' in v['text']])   # Stammdaten nie im Verlauf eines Mitglieds


class AmtszeitTests(Basis):
    def test_ende_aus_der_amtszeit_und_verlauf(self):
        mid = self.mitglied('M1')
        z = self.zeit(self.eintragen(mid, 'Kreisvorsitzender', '2026-03-14'))
        self.assertEqual((z['von'], z['bis']), ('2026-03-14', '2028-03-14'))                 # „bis“ leer = von + übliche Amtszeit
        self.assertEqual(aemter.plus_jahre('2024-02-29', 2), '2026-02-28')
        zid = self.eintragen(mid, 'Ortsvorsitzender', '2025-01-01', '2025-12-31')
        aemter.amtszeit_speichern(self.s, {'id': zid, 'member_id': mid, 'amt_id': self.amt['Ortsvorsitzender'], 'von': '2025-01-01', 'bis': '2026-01-31'}, 'Test')
        self.assertEqual(self.zeit(zid)['bis'], '2026-01-31')
        for von, bis in (('2026-05-01', '2026-04-30'), ('31.02.2026', None), (tag(1000), None)):
            with self.assertRaises(ValueError):
                self.eintragen(mid, 'Ortsvorsitzender', von, bis)
        mitglieder.austritt(self.s, mid, '2026-06-30', None, 'Test')
        with self.assertRaisesRegex(ValueError, 'nach dem Austritt'):
            self.eintragen(mid, 'Ortsvorsitzender', '2026-07-01')
        aemter.amtszeit_loeschen(self.s, zid, 'Test')
        texte = [v['text'] for v in mitglieder.verlauf(self.s, mid)]
        self.assertIn('Amt eingetragen: Kreisvorsitzender 14.03.2026 – 14.03.2028', texte)
        self.assertIn('Amtszeit geändert: Ortsvorsitzender 01.01.2025 – 31.01.2026', texte)
        self.assertIn('Amtszeit gelöscht: Ortsvorsitzender 01.01.2025 – 31.01.2026', texte)

    def test_mitgliedschaft_bis_mit_amt(self):
        z = lambda von, bis, amt='Kreisvorsitzender': {'von': von, 'bis': bis, 'amt': amt}
        self.assertEqual(aemter.mitgliedschaft_bis('1991-06-15', []), ('2026-06-14', None))
        amt = [z('2025-03-01', '2027-03-01')]                                          # frisch gewählt, wird während der Amtszeit 35
        self.assertEqual(aemter.mitgliedschaft_bis('1991-06-15', amt), ('2027-03-01', 'Kreisvorsitzender'))
        wieder = amt + [z('2027-03-01', '2029-03-01', 'Landesschatzmeister')]          # lückenlos wiedergewählt
        self.assertEqual(aemter.mitgliedschaft_bis('1991-06-15', wieder), ('2029-03-01', 'Landesschatzmeister'))
        self.assertEqual(aemter.mitgliedschaft_bis('1991-06-15', [z('2024-01-01', '2026-06-14')]), ('2026-06-14', None))   # endet vorher
        self.assertEqual(aemter.mitgliedschaft_bis('1991-06-15', [z('2026-06-16', '2028-06-16')]), ('2026-06-14', None))   # erst danach gewählt
        self.assertIsNone(aemter.mitgliedschaft_bis('', amt))

    def test_auswertung_rechnet_das_amt_ein(self):
        ohne, mit, spaeter = (self.mitglied(n, birth=geboren_vor(35, 60)) for n in ('A1', 'A2', 'A3'))
        self.eintragen(mit, 'Kreisvorsitzender', tag(-300), tag(200))                       # Amtsende in den nächsten 12 Monaten
        self.eintragen(spaeter, 'Landesschatzmeister', tag(-30), tag(700))                  # Amtsende später: noch nicht in der Liste
        liste = {r['number']: r for r in auswertung.report(self.s)['lists']['age_limit']}
        self.assertEqual((liste['A1']['on'], liste['A1']['amt']), (tag(60), None))
        self.assertEqual((liste['A2']['on'], liste['A2']['amt'], liste['A2']['reached']), (tag(200), 'Kreisvorsitzender', False))
        self.assertNotIn('A3', liste)


class AmtsendeTests(Basis):
    def test_wiederwahl(self):
        mid = self.mitglied('M1')
        alt = self.eintragen(mid, 'Kreisvorsitzender', tag(-740), tag(-10))
        self.eintragen(mid, 'Ortsvorsitzender', tag(-100))                                   # läuft noch: kein Hinweis
        offen = aemter.abgelaufen(self.s)
        self.assertEqual([(z['id'], z['austritt_vorschlag']) for z in offen], [(alt, False)])
        self.assertEqual((offen[0]['naechstes_von'], offen[0]['naechstes_bis']), (tag(-10), aemter.plus_jahre(tag(-10), 2)))
        aemter.abschliessen(self.s, alt, 'wiedergewaehlt', 'Test')
        self.assertEqual(self.zeit(alt)['abschluss'], 'wiedergewaehlt')
        neu = self.s.db.execute('SELECT von,bis FROM amtszeiten WHERE member_id=? AND abschluss IS NULL AND amt_id=?',
                                (mid, self.amt['Kreisvorsitzender'])).fetchone()
        self.assertEqual(tuple(neu), (tag(-10), aemter.plus_jahre(tag(-10), 2)))
        self.assertEqual(aemter.abgelaufen(self.s), [])
        with self.assertRaisesRegex(ValueError, 'nicht \\(mehr\\) abgelaufen'):
            aemter.abschliessen(self.s, alt, 'beendet', 'Test')                              # nicht zweimal
        self.assertIn('Wiedergewählt: Kreisvorsitzender', ' '.join(v['text'] for v in mitglieder.verlauf(self.s, mid)))

    def test_beendet_mit_austritt_ab_35(self):
        mid = self.mitglied('M1', birth='1980-01-01')
        zid = self.eintragen(mid, 'Stellvertretender Kreisvorsitzender', tag(-700), tag(-5))
        self.assertTrue(aemter.abgelaufen(self.s)[0]['austritt_vorschlag'])
        aemter.abschliessen(self.s, zid, 'beendet', 'Test', austritt=True)
        m = self.s.db.execute('SELECT left_on,left_reason FROM members WHERE id=?', (mid,)).fetchone()
        self.assertEqual(tuple(m), (tag(-5), aemter.AUSTRITTSGRUND))
        texte = ' '.join(v['text'] for v in mitglieder.verlauf(self.s, mid))
        self.assertIn('Amt beendet: Stellvertretender Kreisvorsitzender', texte)
        self.assertIn('(Amt beendet)', texte)

    def test_kein_austritt_unter_35_oder_mit_weiterem_amt(self):
        jung = self.mitglied('J1')
        zid = self.eintragen(jung, 'Ortsvorsitzender', tag(-700), tag(-5))
        with self.assertRaisesRegex(ValueError, 'Austritt nur'):
            aemter.abschliessen(self.s, zid, 'beendet', 'Test', austritt=True)
        self.assertIsNone(self.zeit(zid)['abschluss'])                                       # nichts halb gespeichert
        alt = self.mitglied('A1', birth='1980-01-01')
        self.eintragen(alt, 'Ortsvorsitzender', tag(-700), tag(-5))
        self.eintragen(alt, 'Landesschatzmeister', tag(-100))                                 # weiteres Amt läuft
        self.assertFalse([z for z in aemter.abgelaufen(self.s) if z['member_id'] == alt][0]['austritt_vorschlag'])
        aemter.abschliessen(self.s, zid, 'beendet', 'Test')
        self.assertIsNone(self.s.db.execute('SELECT left_on FROM members WHERE id=?', (jung,)).fetchone()[0])


class ZugangTests(Basis):
    def setUp(self):
        super().setUp()
        zugang.set_password(self.s.db, 'Erste', PASSWORT, create=True)                       # erste Person: Verwaltung
        self.mid = self.mitglied('JU-77', birth='1995-01-01')
        self.kasse = rollen.save_user(self.s.db, P('kasse', password=PASSWORT, roles=[role_id(self.s.db, 'Schatzmeister')], mitglied_nummer='JU-77'), 'Erste')

    def darf(self):
        return bool(rollen.rights_of(self.s.db, 'kasse'))

    def test_zugang_endet_mit_dem_letzten_amt(self):
        self.assertFalse(self.darf())                                                         # verknüpft, aber kein Amt: gesperrt
        zid = self.eintragen(self.mid, 'Landesschatzmeister', tag(-30))
        self.assertTrue(self.darf())
        person = [u for u in rollen.overview(self.s.db)['users'] if u['name'] == 'kasse'][0]
        self.assertEqual((person['mitglied']['number'], person['amt_bis']), ('JU-77', aemter.plus_jahre(tag(-30), 2)))
        aemter.amtszeit_speichern(self.s, {'id': zid, 'member_id': self.mid, 'amt_id': self.amt['Landesschatzmeister'], 'von': tag(-30), 'bis': tag(-1)}, 'Test')
        self.assertFalse(self.darf())                                                         # Amtsende vorbei
        self.eintragen(self.mid, 'Landesschatzmeister', tag(-1))                               # wiedergewählt
        self.assertTrue(self.darf())
        with self.s.db:
            self.s.db.execute('UPDATE users SET gueltig_bis=? WHERE name=?', (tag(-1), 'kasse'))   # „gültig bis“ bleibt Obergrenze
        self.assertFalse(self.darf())
        with self.s.db:
            self.s.db.execute('UPDATE users SET gueltig_bis=NULL WHERE name=?', ('kasse',))
        rollen.save_user(self.s.db, P('kasse', id=self.kasse, roles=[role_id(self.s.db, 'Schatzmeister')], mitglied_nummer=''), 'Erste')
        self.assertIsNone(self.s.db.execute("SELECT amt_bis FROM users WHERE name='kasse'").fetchone()[0])   # Verknüpfung gelöst
        with self.assertRaisesRegex(ValueError, 'nicht gefunden'):
            rollen.save_user(self.s.db, P('kasse', id=self.kasse, roles=[], mitglied_nummer='JU-99'), 'Erste')

    def test_austritt_beendet_zugang(self):
        # Befund der Durchsicht 0.80: der Zugang galt nach dem Austritt bis zum Amtsende weiter
        self.eintragen(self.mid, 'Landesschatzmeister', tag(-30))
        mitglieder.austritt(self.s, self.mid, tag(1), 'Austritt erklärt', 'Test')              # Austritt morgen: heute noch drin
        self.assertTrue(self.darf())
        mitglieder.austritt(self.s, self.mid, tag(0), 'Austritt erklärt', 'Test')              # Austrittstag selbst zählt noch
        self.assertTrue(self.darf())
        mitglieder.austritt(self.s, self.mid, tag(-1), 'Austritt erklärt', 'Test')             # seit gestern ausgetreten
        self.assertFalse(self.darf())
        person = [u for u in rollen.overview(self.s.db)['users'] if u['name'] == 'kasse'][0]
        self.assertEqual((person['abgelaufen'], person['mitglied']['left_on']), (True, tag(-1)))
        self.assertIsNone(zugang.check_login(self.s.db, 'kasse', PASSWORT))                    # keine Anmeldung mehr
        mitglieder.austritt(self.s, self.mid, '', None, 'Test')                                 # Austritt zurückgenommen
        self.assertTrue(self.darf())

    def test_verwaltung_haengt_nie_am_amt(self):
        with self.assertRaisesRegex(ValueError, 'Verwaltung ändern'):
            rollen.save_user(self.s.db, P('kasse', id=self.kasse, roles=[role_id(self.s.db, 'Administrator')], mitglied_nummer='JU-77'), 'Erste')
        rid = role_id(self.s.db, 'Schatzmeister')
        rechte = dict(rollen.overview(self.s.db)['roles'][[r['id'] for r in rollen.overview(self.s.db)['roles']].index(rid)]['rights'])
        with self.assertRaisesRegex(ValueError, 'Verwaltung ändern'):
            rollen.save_role(self.s.db, {'id': rid, 'name': 'Schatzmeister', 'rights': {**rechte, 'verwaltung': 'schreiben'}}, 'Erste')

    def test_loeschen_und_zusammenfuehren_sperren_nicht_auf(self):
        self.eintragen(self.mid, 'Landesschatzmeister', tag(-30))
        zweit = self.mitglied('JU-78', birth='1995-01-01')
        doppelte.zusammenfuehren(self.s, zweit, self.mid, 'Test')                                # Ämter und Verknüpfung folgen dem bleibenden
        self.assertEqual(self.s.db.execute("SELECT mitglied_id FROM users WHERE name='kasse'").fetchone()[0], zweit)
        self.assertTrue(self.darf())
        mitglieder.delete(self.s, zweit, 'Test', arrears_ok=True)                               # erfundener Rückstand: bestätigt
        self.assertEqual(self.s.db.execute("SELECT amt_bis FROM users WHERE name='kasse'").fetchone()[0], aemter.KEIN_AMT)
        self.assertFalse(self.darf())

    def test_rechte_der_adressen(self):
        for pfad in ('/api/amtszeit', '/api/amtszeit-loeschen', '/api/amtszeit-abschluss'):
            self.assertEqual(rollen.required('POST', pfad), (('mitglieder', 'schreiben'),))
        for pfad in ('/api/amt', '/api/amt-loeschen'):
            self.assertEqual(rollen.required('POST', pfad), (('einstellungen', 'schreiben'),))
        leer = rollen.filter_snapshot(self.s.snapshot(HEUTE.year), {'buchhaltung': 'lesen'})
        self.assertEqual((leer['amtszeiten'], leer['amtsende']), ([], []))                     # ohne Mitgliederrecht keine Amtszeiten


if __name__ == '__main__':
    unittest.main()
