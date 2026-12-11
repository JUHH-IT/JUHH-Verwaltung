"""Serverbetrieb (Ubuntu hinter Tailscale): Anmeldung mit Passwort, Adressen, Sitzungen, Verwaltung – nur erfundene Daten."""
import os
import io
import json
import re
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.request
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

import app
import geheimnis
import verwaltung
import zugang

PRODUKTIV_N = zugang._N
zugang._N = 2 ** 10   # nur Tests: schnelles Hashing (die Prüfung liest N aus dem gespeicherten Hash) – spart Minuten je Lauf
from core import Store

PASSWORT = 'Testpasswort-2026!'
ADRESSE = 'https://ju-finanzen.beispiel.ts.net'


class ZugangTests(unittest.TestCase):
    def test_produktive_hash_parameter(self):
        self.assertEqual(PRODUKTIV_N, 2 ** 16)   # OWASP-Empfehlung; die Tests rechnen mit kleinerem N (oben)

    def test_hash_and_verify(self):
        h = zugang.hash_password(PASSWORT)
        self.assertTrue(h.startswith('scrypt$') and zugang.is_set(h) and PASSWORT not in h)
        self.assertTrue(zugang.verify(PASSWORT, h))
        self.assertFalse(zugang.verify(PASSWORT + 'x', h))
        self.assertNotEqual(h, zugang.hash_password(PASSWORT))                        # eigenes Salz je Hash
        for stored in ('', 'pbkdf2:sha256:abc', 'scrypt$1$1$1$00$00', 'scrypt$x$8$1$aa$bb', None):
            self.assertFalse(zugang.is_set(stored) and zugang.verify(PASSWORT, stored), stored)
        self.assertFalse(zugang.verify('', h))
        self.assertFalse(zugang.verify(None, h))

    def test_rules_for_new_passwords(self):
        for bad in ('kurz', 'a' * 20, 'x' * 300, 'gutes-passwort\n12'):
            with self.assertRaises(ValueError, msg=bad):
                zugang.hash_password(bad)

    def test_throttle_grows_and_resets(self):
        now = [1000.0]
        t = zugang.Throttle(clock=lambda: now[0])
        for _ in range(zugang.FREE_ATTEMPTS):
            self.assertEqual(t.wait(), 0)
            t.failed()
        self.assertEqual(t.wait(), 30)
        now[0] += 31
        self.assertEqual(t.wait(), 0)
        t.failed()
        self.assertEqual(t.wait(), 60)                                                # wächst
        for _ in range(10):
            t.failed()
        self.assertEqual(t.wait(), zugang.MAX_WAIT)                                    # höchstens 15 Minuten
        now[0] += zugang.WINDOW + 1
        self.assertEqual(t.wait(), 0)                                                  # alte Fehlversuche verfallen
        t.failed()
        t.succeeded()
        self.assertEqual(t.wait(), 0)

    def test_set_password_and_login_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / 't.db')
            store.db.execute("INSERT INTO users(name,password) VALUES('Lennert-Gust','')")   # Altbestand Mac (ohne Passwort)
            store.db.commit()
            self.assertIsNone(zugang.check_login(store.db, 'Lennert-Gust', ''))
            self.assertIsNone(zugang.check_login(store.db, 'Lennert-Gust', 'irgendwas'))
            self.assertEqual(zugang.set_password(store.db, ' lennert-gust ', PASSWORT), 'Lennert-Gust')
            self.assertEqual(zugang.check_login(store.db, 'LENNERT-GUST', PASSWORT), 'Lennert-Gust')
            self.assertIsNone(zugang.check_login(store.db, 'Lennert-Gust', PASSWORT.lower()))
            self.assertIsNone(zugang.check_login(store.db, 'Unbekannt', PASSWORT))
            with self.assertRaises(ValueError):
                zugang.set_password(store.db, 'Neu', PASSWORT)                         # ohne create kein neuer Benutzer
            zugang.set_password(store.db, 'Kassenprüfer', PASSWORT, actor='Lennert-Gust', create=True)
            audit = store.rows("SELECT actor,action,detail FROM audit WHERE action LIKE '%Passwort%' OR action LIKE 'Benutzer%' ORDER BY id")
            self.assertEqual([a['action'] for a in audit], ['Passwort geändert', 'Benutzer angelegt (Serverbetrieb)'])
            self.assertTrue(all(PASSWORT not in json.dumps(a) for a in audit))
            self.assertNotIn(PASSWORT, json.dumps(store.rows('SELECT * FROM users')))
            # eigener Wechsel: nur vom Stand der Sitzung aus; Rückgabe = Fingerabdruck des geschriebenen Stands
            alt = store.db.execute("SELECT password,sitzung_stand FROM users WHERE name='Kassenprüfer'").fetchone()
            with self.assertRaises(ValueError):
                zugang.set_password(store.db, 'Kassenprüfer', 'Anderes-Passwort-1', vorher=zugang.fingerprint(alt[0], alt[1] - 1))
            self.assertEqual(store.db.execute("SELECT password FROM users WHERE name='Kassenprüfer'").fetchone()[0], alt[0])
            fp = zugang.set_password(store.db, 'Kassenprüfer', 'Anderes-Passwort-1', vorher=zugang.fingerprint(*alt))
            self.assertEqual(fp, zugang.fingerprint(*store.db.execute("SELECT password,sitzung_stand FROM users WHERE name='Kassenprüfer'").fetchone()))
            self.assertNotEqual(fp, zugang.fingerprint(*alt))
            store.db.close()


class ServerHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.saved = (app.DATA, app.DB, app.BACKUPS, app.ADDRESSES, app.THROTTLE)
        app.DATA = Path(cls.tmp.name) / 'Daten'
        app.DB = app.DATA / 'finanzen.sqlite3'
        (app.DATA / 'Importe').mkdir(parents=True)
        app.BACKUPS = Path(cls.tmp.name) / 'Sicherungen'
        app.ADDRESSES = [ADRESSE]
        cls.server = app.ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.port = cls.server.server_port
        cls.url = f'http://127.0.0.1:{cls.port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        app.DATA, app.DB, app.BACKUPS, app.ADDRESSES, app.THROTTLE = cls.saved
        app.SESSIONS.clear()
        cls.tmp.cleanup()

    def setUp(self):
        app.THROTTLE = zugang.Throttle()
        app.SESSIONS.clear()

    def call(self, path, data=None, cookie=None, csrf=None, host=None, origin=ADRESSE, headers=None):
        h = {'Host': host or 'ju-finanzen.beispiel.ts.net'}
        if data is not None:
            h['Content-Type'] = 'application/json'
            if origin:
                h['Origin'] = origin
        if cookie:
            h['Cookie'] = f'__Host-ju_session={cookie}; ju_session={cookie}'   # Name je nach HTTPS bzw. HTTP
        if csrf:
            h['X-CSRF-Token'] = csrf
        h.update(headers or {})
        req = urllib.request.Request(self.url + path, json.dumps(data).encode() if data is not None else None, h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b'{}'), r.headers
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}'), e.headers

    def user(self, name='Lennert-Gust'):
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, name, PASSWORT, create=True)
        finally:
            store.db.close()

    def login(self, password=PASSWORT, **kw):
        status, body, headers = self.call('/api/login', {'name': 'Lennert-Gust', 'password': password}, **kw)
        cookie = headers.get('Set-Cookie', '')
        sid = cookie.split(';')[0].split('=', 1)[1] if status == 200 else None
        return status, body, sid, cookie

    def lokaler_server(self):
        server = app.LocalServer(('127.0.0.1', 0), app.Handler)   # wie im Betrieb: begrenzte Plätze
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    @staticmethod
    def geschlossen(sock):
        """Hat der Server die Verbindung beendet (statt sie offen zu halten)?"""
        try:
            return sock.recv(1) == b''
        except ConnectionResetError:
            return True
        except socket.timeout:
            return False

    def test_langsame_verbindungen_belegen_keine_plaetze(self):
        # Befund global-connection-slots-without-request-deadline: Kopf und Inhalt haben eine feste Frist (nicht 30 s je Byte),
        # sonst halten 48 halbe oder tröpfelnde Anfragen alle Plätze und niemand bekommt eine Antwort
        with unittest.mock.patch.object(app.Handler, 'frist_kopf', 1, create=True):
            port = self.lokaler_server().server_port
            offen = []
            self.addCleanup(lambda: [s.close() for s in offen])
            for _ in range(app.LocalServer.MAX_CONNECTIONS - 1):
                offen.append(socket.create_connection(('127.0.0.1', port)))
                offen[-1].sendall(b'GET /api/status HTTP/1.0\r\n')                  # Kopf nie fertig
            tropf = socket.create_connection(('127.0.0.1', port))
            offen.append(tropf)
            tropf.settimeout(0.2)
            start, zu = time.monotonic(), False
            while not zu and time.monotonic() - start < 15:
                try:
                    tropf.sendall(b'X')                                                    # alle 0,2 s ein Byte
                except OSError:
                    zu = True
                zu = zu or self.geschlossen(tropf)
            self.assertTrue(zu)                                                            # ohne Frist: offen, solange Bytes kommen
            self.assertLess(time.monotonic() - start, 10)
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status', timeout=10) as r:
                self.assertEqual(r.status, 200)                                            # die Plätze sind wieder frei
            login = socket.create_connection(('127.0.0.1', port))
            offen.append(login)
            login.sendall(f'POST /api/login HTTP/1.0\r\nHost: 127.0.0.1:{port}\r\nOrigin: http://127.0.0.1:{port}\r\n'
                          'Content-Type: application/json\r\nContent-Length: 200\r\n\r\n{'.encode())
            login.settimeout(0.2)
            start, antwort = time.monotonic(), b''
            while time.monotonic() - start < 15:   # Inhalt tröpfelt: Antwort nach der Frist (1 s + 200 B / Mindestrate), nicht erst nach 40 s
                try:
                    login.sendall(b' ')
                    teil = login.recv(4096)
                except socket.timeout:
                    continue
                except OSError:
                    break
                if not teil:
                    break
                antwort += teil
            self.assertTrue(antwort.startswith(b'HTTP/1.0 400'), antwort[:40])
            self.assertLess(time.monotonic() - start, 10)

    def test_je_gegenstelle_nur_ein_teil_der_plaetze(self):
        # eine Gegenstelle (außer lokal, also hinter Tailscale Serve) belegt höchstens JE_ADRESSE der MAX_CONNECTIONS Plätze
        if hasattr(app.LocalServer, 'gegenstelle'):
            self.assertEqual([app.LocalServer.gegenstelle((a, 1)) for a in ('127.0.0.1', '::1', '::ffff:127.0.0.1', '100.64.0.7', '::ffff:100.64.0.7')],
                             [None, None, None, '100.64.0.7', '100.64.0.7'])
        tailnet = staticmethod(lambda a: None if a[0] == '127.0.0.1' else '100.64.0.7')   # 127.0.0.2 steht für ein Gerät im Tailnet
        with unittest.mock.patch.object(app.LocalServer, 'gegenstelle', tailnet, create=True):
            port = self.lokaler_server().server_port
            fremd = []
            self.addCleanup(lambda: [s.close() for s in fremd])
            for _ in range(getattr(app.LocalServer, 'JE_ADRESSE', 8) + 1):
                s = socket.socket()
                fremd.append(s)
                s.settimeout(2)
                try:
                    s.bind(('127.0.0.2', 0))
                except OSError:
                    self.skipTest('127.0.0.2 ist hier keine Adresse des Rechners')
                s.connect(('127.0.0.1', port))
            self.assertTrue(self.geschlossen(fremd[-1]))                               # die neunte wird sofort geschlossen
            fremd[0].settimeout(0.3)
            self.assertFalse(self.geschlossen(fremd[0]))                               # die ersten acht bleiben bis zur Frist
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/status', timeout=10) as r:
                self.assertEqual(r.status, 200)                                        # andere bekommen weiter Antwort

    def test_status_and_unconfigured(self):
        app.DB.unlink(missing_ok=True)
        status, body, _ = self.call('/api/status')
        self.assertEqual((status, body['mode'], body['auth'], body['configured'], body['user']), (200, 'server', 'password', False, None))
        self.assertEqual(self.login()[0], 401)                                         # noch kein Benutzer
        store = Store(app.DB)
        store.db.execute("INSERT INTO users(name,password) VALUES('Lennert-Gust','')")  # aus der Mac-App übernommen
        store.db.commit()
        store.db.close()
        self.assertFalse(self.call('/api/status')[1]['configured'])
        self.assertEqual(self.login('')[0], 401)                                       # leeres Passwort öffnet nichts

    def test_login_session_logout(self):
        self.user()
        self.assertEqual(self.call('/api/data?year=2026')[0], 401)
        self.assertEqual(self.login('falsch-falsch-falsch')[0], 401)
        status, body, sid, cookie = self.login()
        self.assertEqual(status, 200)
        self.assertIn('HttpOnly', cookie)
        self.assertIn('SameSite=Strict', cookie)
        self.assertIn('Secure', cookie)                                                # Host ist die https-Adresse
        self.assertEqual(self.call('/api/status', cookie=sid)[1]['user'], 'Lennert-Gust')
        self.assertEqual(self.call('/api/data?year=2026', cookie=sid)[0], 200)
        self.assertEqual(self.call('/api/settings', {'issuer': 'X'}, cookie=sid)[0], 403)   # ohne CSRF-Token
        self.assertEqual(self.call('/api/logout', {}, cookie=sid, csrf=body['csrf'])[0], 200)
        self.assertEqual(self.call('/api/data?year=2026', cookie=sid)[0], 401)

    def test_cookie_secure_only_over_https(self):
        self.user()
        _, _, _, cookie = self.login(host=f'127.0.0.1:{self.port}', origin=self.url)
        self.assertNotIn('Secure', cookie)                                             # z. B. SSH-Tunnel auf 127.0.0.1
        _, _, _, cookie = self.login(host=f'127.0.0.1:{self.port}', origin=ADRESSE, headers={'X-Forwarded-Proto': 'https'})
        self.assertIn('Secure', cookie)                                                # Tailscale Serve schreibt Host um

    def test_hosts_and_origins(self):
        self.user()
        self.assertEqual(self.call('/api/status', host='boese.example')[0], 403)
        self.assertEqual(self.call('/api/status', host='ju-finanzen.beispiel.ts.net:443')[0], 200)
        self.assertEqual(self.login(origin='https://boese.example')[0], 403)
        self.assertEqual(self.login(origin=None)[0], 403)
        self.assertEqual(self.login(origin='http://ju-finanzen.beispiel.ts.net')[0], 403)   # falsches Schema

    def test_former_mac_paths_are_gone(self):
        """Die Wege der Mac-App (bis 0.41) gibt es nicht mehr: ohne Sitzung 401 wie jede Adresse, angemeldet 404, Server läuft weiter."""
        self.user()
        _, body, sid, _ = self.login()
        for path in ('/api/login-code', '/api/login-device', '/api/stop', '/api/shutdown'):
            self.assertEqual(self.call(path, {'token': 'x', 'code': 'x'})[0], 401, path)
            self.assertEqual(self.call(path, {'token': 'x', 'code': 'x'}, cookie=sid, csrf=body['csrf'])[0], 404, path)
        self.assertTrue(self.thread.is_alive())

    def test_throttle_blocks_after_failures(self):
        self.user()
        for _ in range(zugang.FREE_ATTEMPTS):
            self.assertEqual(self.login('falsch-falsch-falsch')[0], 401)
        status, body, _, _ = self.login()
        self.assertEqual(status, 429)                                                  # auch das richtige Passwort wartet
        self.assertIn('Sekunden', body['error'])
        later = time.time() + 3600
        app.THROTTLE.clock = lambda: later                                            # eine Stunde später
        self.assertEqual(self.login()[0], 200)

    def test_throttle_counts_parallel_attempts_and_other_devices(self):
        self.user()
        results = []
        def bad():
            results.append(self.login('falsch-falsch-falsch')[0])
        threads = [threading.Thread(target=bad) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertLessEqual(results.count(401), zugang.FREE_ATTEMPTS)                # gleichzeitige Versuche zählen mit
        self.assertEqual(results.count(429), 20 - results.count(401))
        # anderes Gerät (Tailscale-Login hinter Tailscale Serve), anderer Name: nicht vom fremden Gerät ausgesperrt
        status, _, _ = self.call('/api/login', {'name': 'Zweiter', 'password': 'falsch-falsch-falsch'}, headers={'Tailscale-User-Login': 'andere@example.org'})
        self.assertEqual(status, 401)
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, 'Zweiter', PASSWORT, create=True)
        finally:
            store.db.close()
        status, _, _ = self.call('/api/login', {'name': 'Zweiter', 'password': PASSWORT}, headers={'Tailscale-User-Login': 'andere@example.org'})
        self.assertEqual(status, 200)

    def test_throttle_survives_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = zugang.Throttle(path=Path(tmp) / '.anmeldesperre')
            for _ in range(zugang.FREE_ATTEMPTS):
                self.assertEqual(t.attempt(('geraet:x',)), 0)
            self.assertGreater(zugang.Throttle(path=Path(tmp) / '.anmeldesperre').wait(('geraet:x',)), 0)
            self.assertEqual(stat.S_IMODE((Path(tmp) / '.anmeldesperre').stat().st_mode), 0o600)

    def roh(self, path, body, sid, csrf):
        """POST mit beliebigen Bytes als Inhalt (auch kein gültiges JSON) – Status und Antwort."""
        req = urllib.request.Request(self.url + path, body, {'Host': 'ju-finanzen.beispiel.ts.net', 'Origin': ADRESSE, 'Content-Type': 'application/json',
                                                             'Cookie': f'__Host-ju_session={sid}', 'X-CSRF-Token': csrf})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b'{}')
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b'{}')

    def zwei_personen(self):
        """Lennert-Gust (alle Rechte) und eine Person ohne Rolle, beide angemeldet: [(sid, csrf), (sid, csrf)]."""
        self.user()
        self.user('Ohne-Rolle')   # nicht die erste Person: bleibt ohne Rolle
        out = []
        for name in ('Lennert-Gust', 'Ohne-Rolle'):
            status, body, headers = self.call('/api/login', {'name': name, 'password': PASSWORT})
            self.assertEqual(status, 200)
            out.append((headers['Set-Cookie'].split(';')[0].split('=', 1)[1], body['csrf']))
        return out

    # Befund json-expansion-unbounded-before-rollen.allowed: wer den Weg nicht nutzen darf, wird abgewiesen, bevor der Inhalt gelesen
    # und als JSON ausgewertet wird – ein kaputter Inhalt ergibt deshalb 403/503/428 statt 400
    def test_ohne_recht_vor_dem_lesen(self):
        (_, _), (ohne, ohne_csrf) = self.zwei_personen()
        self.assertEqual(self.roh('/api/member', b'{', ohne, ohne_csrf)[0], 403)

    def test_bestaetigung_vor_dem_lesen(self):
        (admin, admin_csrf), _ = self.zwei_personen()
        self.assertEqual(self.roh('/api/rolle', b'{', admin, admin_csrf), (428, {'error': 'Bitte zur Bestätigung dein Passwort eingeben.', 'confirm': True}))

    def test_sperre_vor_dem_lesen(self):
        (admin, admin_csrf), (ohne, ohne_csrf) = self.zwei_personen()
        store = Store(app.DB)
        try:
            app.sicherheit.notfall_an(store.db, 'Lennert-Gust', 'Erfundener Testfall')
        finally:
            store.db.close()

        def aus():
            db = Store(app.DB)
            try:
                app.sicherheit.notfall_aus(db.db, 'Lennert-Gust')
            finally:
                db.db.close()
        self.addCleanup(aus)
        status, body = self.roh('/api/password', b'{', ohne, ohne_csrf)                    # frei für alle, aber nicht im Notfall
        self.assertEqual((status, body.get('sperre')), (503, 'notfall'))
        self.assertEqual(self.roh('/api/mail-test', b'{', admin, admin_csrf)[0], 503)     # Notfall: Versand angehalten, auch für die Verwaltung
        self.assertEqual(self.roh('/api/bestaetigen', b'{', ohne, ohne_csrf)[0], 400)     # im Notfall erlaubt: der Inhalt wird gelesen

    def test_zahl_der_json_werte_begrenzt(self):
        # leere Objekte brauchen in json.loads rund 25 Byte Speicher je Byte – die Zahl der Werte ist begrenzt, nicht nur die Bytes
        (admin, admin_csrf), (ohne, ohne_csrf) = self.zwei_personen()
        flut = b'{"x":[' + b','.join([b'{}'] * 333_000) + b']}'                             # gut 1 MB, ein freier Weg ohne Recht
        self.assertEqual(self.roh('/api/bestaetigen', flut, ohne, ohne_csrf), (413, {'error': 'Zu viele Angaben in einer Anfrage.'}))
        groesste = {'token': 'abgelaufen', 'batch': 0, 'bank_id': 1,                         # größte echte Liste: 5000 Zahlungen außerhalb (sepadatei.MAX_ITEMS)
                    'choices': {str(i): {'external': {'name': 'Erika Muster', 'number': str(i), 'kv': '5100', 'reason': 'ausgetreten'}} for i in range(5000)}}
        status, body = self.roh('/api/sepa-aufteilen', json.dumps(groesste).encode(), admin, admin_csrf)
        self.assertEqual((status, body['error']), (400, 'Vorschau abgelaufen. Datei erneut auswählen.'))   # nicht 413
        csv = 'Datum;Betrag;Name;Verwendungszweck\n' + ''.join(f'0{1 + i % 9}.11.2026;-1,{i % 100:02d};Erfundener Händler {i};Probe {i}\n' for i in range(20_000))
        datei = {'filename': 'gross.csv', 'content': __import__('base64').b64encode(csv.encode()).decode()}
        status, body = self.roh('/api/preview-bank', json.dumps(datei).encode(), admin, admin_csrf)
        self.assertEqual((status, len(body.get('rows', []))), (200, 20_000))                 # ein Upload ist ein Text: zählt nicht
        app.PREVIEWS.clear()

    def test_request_limits_before_reading(self):
        self.user()
        status, body, _ = self.call('/api/login', {'name': 'x', 'password': 'y' * 9000})
        self.assertEqual(status, 413)                                                  # Anmeldung: höchstens 8 KB
        self.assertEqual(self.call('/api/settings', {'x': 'y' * 100})[0], 401)         # ohne Sitzung: gar nicht erst lesen
        req = urllib.request.Request(self.url + '/api/login', b'[1,2,3]', {'Host': 'ju-finanzen.beispiel.ts.net', 'Origin': ADRESSE, 'Content-Type': 'application/json'})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)                                       # kein Objekt → 400 statt 500
        import socket
        with socket.create_connection(('127.0.0.1', self.port)) as sock:
            sock.sendall(b'POST /api/login HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\nContent-Type: application/json\r\nContent-Length: -1\r\n\r\n' % (self.port, self.port))
            self.assertIn(b' 400 ', sock.recv(200))

    def test_cross_site_requests_and_foreign_cookies(self):
        self.user()
        _, body, sid, cookie = self.login()
        self.assertTrue(cookie.startswith('__Host-ju_session='))                       # über HTTPS mit __Host-Präfix
        site = {'Sec-Fetch-Site': 'same-site'}                                         # z. B. andere Seite im Tailnet (*.ts.net)
        self.assertEqual(self.call('/api/pruefpaket.zip?year=2026', cookie=sid, headers=site)[0], 403)
        self.assertEqual(self.call('/api/settings', {'issuer': 'X'}, cookie=sid, csrf=body['csrf'], headers=site)[0], 403)
        self.assertEqual(self.call('/api/status', cookie=sid, headers={'Sec-Fetch-Site': 'same-origin'})[1]['user'], 'Lennert-Gust')
        self.assertEqual(self.call('/api/status', cookie=sid, headers={'Sec-Fetch-Site': 'none'})[1]['user'], 'Lennert-Gust')
        # fremde Cookies (z. B. von einem anderen Rechner im Tailnet gesetzt) verhindern das Lesen der Sitzung nicht
        h = {'Host': 'ju-finanzen.beispiel.ts.net', 'Cookie': f'x=a b; ju_session=falsch; __Host-ju_session={sid}; y="'}
        with urllib.request.urlopen(urllib.request.Request(self.url + '/api/status', headers=h)) as r:
            self.assertEqual(json.load(r)['user'], 'Lennert-Gust')

    def test_password_reset_on_server_ends_sessions(self):
        self.user()
        _, _, sid, _ = self.login()
        self.assertEqual(self.call('/api/data?year=2026', cookie=sid)[0], 200)
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, 'Lennert-Gust', 'Ganz-neues-Passwort-1', actor='Serververwaltung')   # wie verwaltung.py
        finally:
            store.db.close()
        self.assertEqual(self.call('/api/data?year=2026', cookie=sid)[0], 401)

    def test_backup_zip(self):
        self.user()
        _, body, sid, _ = self.login()
        self.assertEqual(self.call('/api/backup', cookie=sid)[0], 428)                     # Sicherung nur mit Passwortbestätigung (0.35)
        self.assertEqual(self.call('/api/bestaetigen', {'password': PASSWORT}, cookie=sid, csrf=body['csrf'])[0], 200)
        (app.DATA / 'Belege').mkdir(exist_ok=True)
        (app.DATA / 'Belege' / 'ER-2026-001.pdf').write_bytes(b'%PDF-1.4 erfunden')
        req = urllib.request.Request(self.url + '/api/backup', headers={'Host': 'ju-finanzen.beispiel.ts.net', 'Cookie': f'__Host-ju_session={sid}'})
        with urllib.request.urlopen(req) as r:
            names = zipfile.ZipFile(io.BytesIO(r.read())).namelist()
        self.assertIn('Daten/finanzen.sqlite3', names)
        self.assertIn('Daten/Belege/ER-2026-001.pdf', names)

    def test_idle_and_absolute_timeout(self):
        self.user()
        _, _, sid, _ = self.login()
        app.SESSIONS[sid]['seen'] -= app.IDLE_MINUTES * 60 + 1
        self.assertEqual(self.call('/api/data?year=2026', cookie=sid)[0], 401)
        self.assertNotIn(sid, app.SESSIONS)
        _, _, sid, _ = self.login()
        app.SESSIONS[sid]['expires'] = time.time() - 1
        self.assertEqual(self.call('/api/status', cookie=sid)[1]['user'], None)

    def test_change_password(self):
        self.user()
        _, body, sid, _ = self.login()
        _, _, other, _ = self.login()
        neu = 'Neues-Passwort-2027?'
        cases = (({'current': 'falsch-falsch', 'new': neu, 'repeat': neu}, 'bisherige'),
                 ({'current': PASSWORT, 'new': neu, 'repeat': neu + 'x'}, 'stimmen nicht'),
                 ({'current': PASSWORT, 'new': 'kurz', 'repeat': 'kurz'}, '12 Zeichen'),
                 ({'current': PASSWORT, 'new': PASSWORT, 'repeat': PASSWORT}, 'anderes'))
        for data, text in cases:
            status, err, _ = self.call('/api/password', data, cookie=sid, csrf=body['csrf'])
            self.assertEqual(status, 400, text)
            self.assertIn(text, err['error'])
        app.THROTTLE = zugang.Throttle()
        self.assertEqual(self.call('/api/password', {'current': PASSWORT, 'new': neu, 'repeat': neu}, cookie=sid, csrf=body['csrf'])[0], 200)
        self.assertEqual(self.call('/api/status', cookie=sid)[1]['user'], 'Lennert-Gust')   # eigene Sitzung bleibt
        self.assertIsNone(self.call('/api/status', cookie=other)[1]['user'])               # andere Sitzungen enden
        self.assertEqual(self.login()[0], 401)
        self.assertEqual(self.login(neu)[0], 200)
        store = Store(app.DB)
        try:
            zugang.set_password(store.db, 'Lennert-Gust', PASSWORT)
        finally:
            store.db.close()

    def test_login_waehrend_passwortwechsel_ohne_sitzung(self):
        """Hat eine Anmeldung das alte Passwort vor dem Wechsel geprüft, gilt ihre Sitzung nicht: sie hängt am geprüften Stand."""
        self.user()
        _, body, sid, _ = self.login()
        pruefen, erreicht, weiter, ergebnis = zugang.verify, threading.Event(), threading.Event(), []

        def angehalten(*args):
            if not erreicht.is_set():   # nur die erste Prüfung (die Anmeldung) wartet – nach dem Lesen der Zeile
                erreicht.set()
                weiter.wait(10)
            return pruefen(*args)
        neu = 'Neues-Passwort-2027?'
        with unittest.mock.patch.object(zugang, 'verify', angehalten):
            t = threading.Thread(target=lambda: ergebnis.append(self.login()))
            t.start()
            self.assertTrue(erreicht.wait(10))
            self.assertEqual(self.call('/api/password', {'current': PASSWORT, 'new': neu, 'repeat': neu}, cookie=sid, csrf=body['csrf'])[0], 200)
            weiter.set()
            t.join(10)
        status, _, alt, _ = ergebnis[0]
        self.assertEqual(status, 200)                                                  # das alte Passwort war bei der Prüfung richtig
        self.assertIsNone(self.call('/api/status', cookie=alt)[1]['user'])
        self.assertEqual(self.call('/api/data?year=2026', cookie=alt)[0], 401)
        self.assertEqual(self.call('/api/status', cookie=sid)[1]['user'], 'Lennert-Gust')   # die eigene Sitzung bleibt

    def test_passwortwechsel_ueberschreibt_keinen_gleichzeitigen_wechsel(self):
        """Setzt die Verwaltung das Passwort, während der eigene Wechsel läuft, gilt ihr Passwort und die Sitzung endet."""
        self.user()
        _, body, sid, _ = self.login()
        hashen, einmal = zugang.hash_password, []

        def dazwischen(password):
            if not einmal:                                                             # wie verwaltung.py passwort, nach der Prüfung
                einmal.append(1)
                store = Store(app.DB)
                try:
                    zugang.set_password(store.db, 'Lennert-Gust', 'Von-der-Verwaltung-1', actor='Serververwaltung')
                finally:
                    store.db.close()
            return hashen(password)
        neu = 'Neues-Passwort-2027?'
        with unittest.mock.patch.object(zugang, 'hash_password', dazwischen):
            self.assertEqual(self.call('/api/password', {'current': PASSWORT, 'new': neu, 'repeat': neu}, cookie=sid, csrf=body['csrf'])[0], 400)
        self.assertIsNone(self.call('/api/status', cookie=sid)[1]['user'])
        self.assertEqual(self.login(neu)[0], 401)
        self.assertEqual(self.login('Von-der-Verwaltung-1')[0], 200)

    def test_fremde_fehlversuche_sperren_niemanden_aus(self):
        """Fehlversuche mit einem fremden Namen sperren nur das eigene Gerät – nie die Person auf anderen Geräten oder in ihrer Sitzung;
        die Obergrenze für alle bremst nur Geräte mit eigenen Fehlversuchen."""
        self.user()
        geraet = lambda name: {'Tailscale-User-Login': f'{name}@example.org'}
        _, body, sid, _ = self.login(headers=geraet('opfer'))
        for _ in range(zugang.FREE_ATTEMPTS):
            self.assertEqual(self.call('/api/login', {'name': '  LENNERT-gust ', 'password': 'falsch-falsch-falsch'}, headers=geraet('a'))[0], 401)
        self.assertEqual(self.login(headers=geraet('a'))[0], 429)                      # Brute Force: das Gerät wartet, auch mit richtigem Passwort
        self.assertEqual(self.login(headers=geraet('neu'))[0], 200)
        self.assertEqual(self.call('/api/bestaetigen', {'password': PASSWORT}, cookie=sid, csrf=body['csrf'], headers=geraet('opfer'))[0], 200)
        app.THROTTLE = zugang.Throttle()
        for d in range(6):                                                             # Obergrenze für alle erreicht (6 × 5 = 30)
            for i in range(zugang.FREE_ATTEMPTS):
                self.assertEqual(self.call('/api/login', {'name': f'zufall-{d}-{i}', 'password': 'falsch-falsch-falsch'}, headers=geraet(f'g{d}'))[0], 401)
        self.assertEqual(self.login(headers=geraet('frisch'))[0], 200)
        self.assertEqual(self.call('/api/bestaetigen', {'password': PASSWORT}, cookie=sid, csrf=body['csrf'], headers=geraet('opfer'))[0], 200)
        self.assertEqual(self.login('falsch-falsch-falsch', headers=geraet('g6'))[0], 401)   # ein neues Gerät: ein Versuch …
        self.assertEqual(self.login(headers=geraet('g6'))[0], 429)                            # … dann gilt die Obergrenze

    def test_gzip_for_browsers(self):
        import gzip as gz
        self.user()
        _, _, sid, _ = self.login()
        req = urllib.request.Request(self.url + '/api/data?year=2026', headers={'Host': 'ju-finanzen.beispiel.ts.net', 'Cookie': '__Host-ju_session=' + sid, 'Accept-Encoding': 'gzip, br'})
        with urllib.request.urlopen(req) as r:
            self.assertEqual(r.headers['Content-Encoding'], 'gzip')
            self.assertIn('Accept-Encoding', r.headers['Vary'])
            self.assertIn('accounts', json.loads(gz.decompress(r.read())))
        with urllib.request.urlopen(urllib.request.Request(self.url + '/api/data?year=2026', headers={'Host': 'ju-finanzen.beispiel.ts.net', 'Cookie': '__Host-ju_session=' + sid})) as r:
            self.assertIsNone(r.headers['Content-Encoding'])                           # ohne Angabe unkomprimiert
            self.assertIn('accounts', json.loads(r.read()))

    def test_internal_errors_are_logged_without_content(self):
        self.user()
        _, body, sid, _ = self.login()
        out = io.StringIO()
        with unittest.mock.patch.object(app.kontenrahmen, 'accounts', side_effect=RuntimeError('Geheime Mitgliedsdaten Max Muster')), redirect_stdout(out):
            status, err, _ = self.call('/api/konten?year=2026', cookie=sid)
        self.assertEqual(status, 500)
        self.assertNotIn('Max Muster', err['error'])
        self.assertIn('RuntimeError', out.getvalue())
        self.assertNotIn('Max Muster', out.getvalue())

    # Befund core.py:Store.issue_series:unbounded-lines-times-recipients-in-one-write-transaction: eine Serie hielt die Schreibsperre
    # beliebig lange; wer dann anfragte, verlor seine Sitzung („database is locked“ = ungültige Person), Anmeldungen scheiterten
    def test_serie_mit_zu_vielen_positionen_400(self):
        self.user()
        store = Store(app.DB)
        try:
            store.save_settings({'issuer': 'JU Test', 'issuer_address': 'Teststraße 1\n20000 Hamburg', 'iban': 'DE89 3704 0044 0532 0130 00',
                                 'invoice_ready': 'yes', 'tax_note': 'Fiktiver Hinweis'}, 'Test')
        finally:
            store.db.close()
        _, body, sid, _ = self.login()
        posten = lambda n: [{'description': f'Posten {i}', 'amount': '1', 'account': '8504'} for i in range(n)]   # noqa: E731
        gast = lambda n: [{'name': f'Gast {i}', 'address': 'Weg 1', 'email': ''} for i in range(n)]               # noqa: E731
        for empfaenger, zeilen, fehler in ((1, 51, 'Höchstens 50 Positionen je Rechnung'), (201, 50, 'Rechnungen × Positionen')):
            status, antwort, _ = self.call('/api/series-preview', {'kv': 'LV', 'due': '', 'member_ids': [], 'recipients': gast(empfaenger),
                                                                   'lines': posten(zeilen)}, cookie=sid, csrf=body['csrf'])
            self.assertEqual(status, 400)
            self.assertIn(fehler, antwort['error'])
        status, antwort, _ = self.call('/api/series-preview', {'kv': 'LV', 'due': '', 'member_ids': [], 'recipients': gast(200),
                                                               'lines': posten(50)}, cookie=sid, csrf=body['csrf'])
        self.assertEqual((status, len(antwort['recipients'])), (200, 200))                     # genau an der Grenze: erlaubt

    def test_belegte_datenbank_beendet_keine_sitzung(self):
        self.user()
        _, body, sid, _ = self.login()
        sperre, out = sqlite3.connect(app.DB, isolation_level=None), io.StringIO()
        self.addCleanup(sperre.close)
        with unittest.mock.patch.object(Store, 'WARTEN_MS', 200), redirect_stdout(out):
            sperre.execute('BEGIN IMMEDIATE')                                                  # andere Verbindung schreibt: lesen geht
            sperre.execute("INSERT INTO settings VALUES('test-sperre','1')")
            try:
                anmeldung, _, zweite, _ = self.login()                                         # Sicherheitsereignis wartet vergeblich
            finally:
                sperre.execute('ROLLBACK')
            sperre.execute('BEGIN IMMEDIATE')                                                  # länger als busy_timeout:
            sperre.execute("INSERT INTO settings VALUES('test-sperre','1')")
            try:
                lesen = self.call('/api/status', cookie=sid)                                   # lesen geht weiter (WAL, 0.69) …
                schreiben = self.call('/api/member', {'number': 'B1', 'first_name': 'Erika', 'last_name': 'Belegt', 'street': 'Weg 1',
                                                      'zip': '20095', 'city': 'Hamburg', 'birth': '2000-01-01', 'joined': '2024-01-01',
                                                      'kv': '5100'}, cookie=sid, csrf=body['csrf'])   # … schreiben wartet vergeblich
            finally:
                sperre.execute('ROLLBACK')
        # Meldet schon die Sitzungsprüfung „belegt“ (im WAL nur noch in Randfällen, etwa bei der Wiederherstellung nach einem Absturz):
        # 503, die Sitzung bleibt
        busy = sqlite3.OperationalError('database is locked')
        busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
        with unittest.mock.patch.object(app, 'user_fingerprint', side_effect=busy):
            mit = self.call('/api/status', cookie=sid)
        self.assertEqual(anmeldung, 200)
        self.assertIn('Sicherheitsereignis „anmeldung“ nicht gespeichert', out.getvalue())
        self.assertEqual((lesen[0], lesen[1]['user']), (200, 'Lennert-Gust'))
        self.assertEqual((schreiben[0], mit[0]), (503, 503))
        self.assertIn('belegt', schreiben[1]['error'])
        self.assertIn('belegt', mit[1]['error'])
        for s in (sid, zweite):
            status, antwort, _ = self.call('/api/status', cookie=s)
            self.assertEqual((status, antwort['user']), (200, 'Lennert-Gust'))                # beide Sitzungen gelten weiter


class StartTests(unittest.TestCase):
    def test_warteschlange_fuer_mehrere_personen(self):
        # 0.69: Python nimmt sonst nur 5 Verbindungen vorab an – ein Seitenaufbau mehrerer Personen wartete dann 1 s auf Wiederholung
        self.assertGreaterEqual(app.LocalServer.request_queue_size, 64)
        self.assertLess(app.LocalServer.request_queue_size, 4096)   # Obergrenze des Systems (somaxconn)

    def test_addresses_and_bind_rules(self):
        self.assertEqual(app.clean_address(' HTTPS://Ju.Beispiel.ts.net/ '), 'https://ju.beispiel.ts.net')
        self.assertEqual(app.clean_address('http://100.64.0.7:8769'), 'http://100.64.0.7:8769')
        for bad in ('ju.beispiel.ts.net', 'ftp://x', 'https://x/pfad', 'https://a:b@x', ''):
            with self.assertRaises(ValueError, msg=bad):
                app.clean_address(bad)
        self.assertEqual(app.check_bind('127.0.0.1'), '127.0.0.1')
        self.assertEqual(app.check_bind('100.64.0.7'), '100.64.0.7')
        self.assertEqual(app.check_bind('fd7a:115c:a1e0::1'), 'fd7a:115c:a1e0::1')
        for bad in ('0.0.0.0', '::', 'localhost', '203.0.113.5', '192.168.1.10'):
            with self.assertRaises(SystemExit, msg=bad):
                app.check_bind(bad)
        saved = app.ADDRESSES
        try:
            app.ADDRESSES = ['https://ju.beispiel.ts.net', 'http://100.64.0.7:8769']
            self.assertEqual(app.allowed_hosts(8769), {'127.0.0.1:8769', 'localhost:8769', 'ju.beispiel.ts.net', 'ju.beispiel.ts.net:443', '100.64.0.7:8769'})
        finally:
            app.ADDRESSES = saved

    def start_like_systemd(self, tmp, env_extra=None, args_extra=(), unit_args=True):
        """Start genau wie die Unit server/ju-finanzen.service: Argumente aus ExecStart, Umgebung aus der Einstellungsdatei
        (Vorlage server/ju-finanzen.env.beispiel – so steht sie auf bestehenden Servern) mit Testordnern und freiem Port."""
        repo = Path(app.__file__).parent
        unit = (repo / 'server' / 'ju-finanzen.service').read_text(encoding='utf-8')
        exec_start = re.search(r'^ExecStart=(.*)$', unit, re.M).group(1).split()
        self.assertEqual(exec_start[:2], ['/opt/ju-finanzen/current/venv/bin/python', '/opt/ju-finanzen/current/app.py'])
        settings = dict(line.split('=', 1) for line in (repo / 'server' / 'ju-finanzen.env.beispiel').read_text(encoding='utf-8').splitlines()
                        if line and not line.startswith('#'))
        port = 18000 + os.getpid() % 1000
        settings.update(JU_FINANZEN_DATEN=f'{tmp}/Daten', JU_FINANZEN_SICHERUNGEN=f'{tmp}/Sicherungen', JU_FINANZEN_PORT=str(port),
                        JU_FINANZEN_ADRESSEN=ADRESSE, JU_FINANZEN_GEHEIMNISSE=f'{tmp}/geheim', **(env_extra or {}))
        env = {'PATH': os.environ.get('PATH', ''), 'LANG': 'C.UTF-8', 'TZ': 'Europe/Berlin', 'PYTHONUNBUFFERED': '1', 'PYTHONDONTWRITEBYTECODE': '1',
               'HOME': tmp, **settings}
        proc = subprocess.Popen([sys.executable, str(repo / 'app.py'), *(exec_start[2:] if unit_args else ()), *args_extra], env=env, cwd=tmp,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return proc, port

    def test_server_start_as_process(self):
        """Start wie unter systemd mit den Einstellungen bestehender Server (JU_FINANZEN_MODUS=server) – auch mit den Argumenten der
        Unit bis 0.41 (--no-browser) und --modus server: kein Browser, keine Steuerdateien, SIGTERM beendet sauber. Die Unit
        übergibt --modus server selbst – auch eine Einstellungsdatei mit anderem Wert startet den Serverbetrieb."""
        unit = (Path(app.__file__).parent / 'server' / 'ju-finanzen.service').read_text(encoding='utf-8')
        self.assertRegex(unit, r'(?m)^ExecStart=\S+ \S+/app\.py --modus server$')
        for env_extra, args in ((None, ()), (None, ('--no-browser',)), (None, ('--no-browser', '--modus', 'server')),
                                ({'JU_FINANZEN_MODUS': 'mac'}, ())):
            with self.subTest(env=env_extra, args=args), tempfile.TemporaryDirectory() as tmp:
                proc, port = self.start_like_systemd(tmp, env_extra, args)
                try:
                    for _ in range(100):
                        try:
                            with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{port}/api/status', headers={'Host': 'ju-finanzen.beispiel.ts.net'})) as r:
                                status = json.load(r)
                            break
                        except OSError:
                            time.sleep(0.1)
                    else:
                        self.fail('Server startet nicht: ' + proc.communicate(timeout=5)[0])
                    self.assertEqual((status['mode'], status['auth'], status['configured']), ('server', 'password', False))   # install.sh prüft mode
                    self.assertFalse((Path(tmp) / 'Daten' / '.steuerung').exists())
                    self.assertFalse((Path(tmp) / 'Daten' / '.start-url').exists())
                    proc.terminate()                                                           # SIGTERM wie systemctl stop
                    out, _ = proc.communicate(timeout=10)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.communicate()
                self.assertEqual(proc.returncode, 0, out)
                self.assertIn('Serverbetrieb', out)
                self.assertIn('passwort', out)
                self.assertIn('Beendet', out)
                self.assertTrue((Path(tmp) / 'Daten' / 'finanzen.sqlite3').exists())

    def test_mac_mode_is_refused(self):
        """Betriebsart „mac“ (Einstellung oder Argument) bricht mit deutscher Meldung ab, statt still etwas anderes zu starten.
        Die Einstellung allein prüft ein Start ohne die Argumente der Unit – deren --modus server ginge ihr vor (siehe unten)."""
        for env_extra, args, unit_args in (({'JU_FINANZEN_MODUS': 'mac'}, (), False), ({}, ('--modus', 'mac'), True)):
            with self.subTest(env=env_extra, args=args), tempfile.TemporaryDirectory() as tmp:
                proc, _ = self.start_like_systemd(tmp, env_extra, args, unit_args)
                try:
                    out, _ = proc.communicate(timeout=20)
                finally:
                    proc.kill()
                self.assertEqual(proc.returncode, 6, out)
                self.assertIn('Start abgebrochen: Betriebsart „mac“ gibt es nicht mehr', out)
                self.assertFalse((Path(tmp) / 'Daten').exists())                            # nichts angelegt

    def test_refuses_all_interfaces(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()):
            saved = (app.DATA, app.DB, app.BACKUPS, app.ADDRESSES)
            try:
                with self.assertRaises(SystemExit):
                    app.main(['--modus', 'server', '--host', '0.0.0.0', '--data', f'{tmp}/D', '--no-browser'])
                self.assertEqual(app.main(['--modus', 'server', '--adresse', 'keine-adresse', '--data', f'{tmp}/D', '--no-browser']), 4)
            finally:
                app.DATA, app.DB, app.BACKUPS, app.ADDRESSES = saved


class GeheimnisDateiTests(unittest.TestCase):
    def test_mail_password_in_private_file(self):
        with tempfile.TemporaryDirectory() as tmp, unittest.mock.patch.dict(os.environ, {'JU_FINANZEN_GEHEIMNISSE': f'{tmp}/geheim'}):
            geheimnis._cache.clear()
            try:
                self.assertTrue(geheimnis.available())
                self.assertEqual(geheimnis.save('kasse@example.org', 'smtp-test-passwort'), 'datei')
                f = Path(tmp) / 'geheim' / 'e-mail-passwort.json'
                self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(f.parent.stat().st_mode), 0o700)
                geheimnis._cache.clear()                                                   # wie nach einem Neustart
                self.assertEqual((geheimnis.load('kasse@example.org'), geheimnis.where('kasse@example.org')), ('smtp-test-passwort', 'datei'))
                self.assertEqual(geheimnis.save('kasse@example.org', 'nur-jetzt', remember=False), 'sitzung')
                geheimnis._cache.clear()
                self.assertIsNone(geheimnis.load('kasse@example.org'))                     # Datei-Eintrag entfernt
                geheimnis.save('kasse@example.org', 'smtp-test-passwort')
                geheimnis.forget('kasse@example.org')
                geheimnis._cache.clear()
                self.assertIsNone(geheimnis.load('kasse@example.org'))
                self.assertEqual(json.loads(f.read_text()), {})
            finally:
                geheimnis._cache.clear()


class VerwaltungTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.args = ['--data', str(self.base / 'Daten'), '--backups', str(self.base / 'Sicherungen'), '--port', '1']

    def tearDown(self):
        self.tmp.cleanup()

    def run_cmd(self, *argv, stdin=''):
        out = io.StringIO()
        with unittest.mock.patch('sys.stdin', io.StringIO(stdin)), redirect_stdout(out):
            try:
                code = verwaltung.main([*self.args, *argv])
            except SystemExit as e:                                                       # Fehlermeldung wie auf der Konsole
                return (e.code, out.getvalue() + e.code) if isinstance(e.code, str) else (e.code, out.getvalue())
        return code, out.getvalue()

    def mac_data(self, folder, entries=True):
        """Datenordner wie aus der Mac-App: Benutzer ohne Passwort, eine Buchung, ein Beleg."""
        folder.mkdir(parents=True)
        store = Store(folder / 'finanzen.sqlite3')
        store.db.execute("INSERT INTO users(name,password) VALUES('Lennert-Gust','')")
        if entries:
            store.db.execute("INSERT INTO members(number,name,address,birth,joined,kv) VALUES('T1','Test Person','Weg 1','2000-01-01','2024-01-01','5100')")
        store.db.commit()
        store.db.close()
        (folder / 'Belege').mkdir()
        (folder / 'Belege' / 'ER-2026-001.pdf').write_bytes(b'%PDF-1.4 Test')
        (folder / 'Importe').mkdir()

    def backup_zip(self, folder, extra=()):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            z.write(folder / 'finanzen.sqlite3', 'Daten/finanzen.sqlite3')
            z.write(folder / 'Belege' / 'ER-2026-001.pdf', 'Daten/Belege/ER-2026-001.pdf')
            for name, content in extra:
                z.writestr(name, content)
        target = self.base / 'JU-Sicherung.zip'
        target.write_bytes(buf.getvalue())
        return target

    def test_password_users_check_backup(self):
        code, out = self.run_cmd('passwort', 'Lennert-Gust', stdin=f'{PASSWORT}\n{PASSWORT}\n')
        self.assertEqual(code, 0, out)
        self.assertIn('angelegt', out)
        self.assertNotIn(PASSWORT, out)
        code, out = self.run_cmd('passwort', 'Zweiter', stdin=f'{PASSWORT}\n{PASSWORT}\n')
        self.assertIn('--neu', out)                                                       # Tippfehler legt keinen Benutzer an
        code, out = self.run_cmd('passwort', 'Lennert-Gust', stdin=f'{PASSWORT}\nanders-anders-anders\n')
        self.assertIn('stimmen nicht', out)
        code, out = self.run_cmd('passwort', 'Lennert-Gust', stdin='kurz\nkurz\n')
        self.assertIn('Nichts geändert', out)
        code, out = self.run_cmd('benutzer')
        self.assertIn('Lennert-Gust: Passwort gesetzt', out)
        code, out = self.run_cmd('pruefen')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['integritaet'], 'ok')
        code, out = self.run_cmd('sicherung')
        self.assertEqual(code, 0, out)
        self.assertEqual(len(list((self.base / 'Sicherungen' / 'Manuell').glob('sicherung-*.sqlite3'))), 1)

    def test_take_over_mac_backup_zip(self):
        self.mac_data(self.base / 'Mac')
        source = self.backup_zip(self.base / 'Mac', extra=[('Daten/../boese.txt', 'x'), ('Daten/Belege/.versteckt', 'x'), ('anderes.txt', 'x')])
        (self.base / 'Daten').mkdir()
        Store(self.base / 'Daten' / 'finanzen.sqlite3').db.close()                     # Neuinstallation: Dienst lief schon einmal
        code, out = self.run_cmd('uebernehmen', str(source))
        self.assertEqual(code, 0, out)
        self.assertIn('1 Mitglieder', out)
        self.assertIn('Soll = Haben: ja', out)
        self.assertIn('passwort "Lennert-Gust"', out)
        self.assertFalse((self.base / 'boese.txt').exists())
        self.assertFalse((self.base / 'Daten' / 'Belege' / '.versteckt').exists())
        self.assertTrue((self.base / 'Daten' / 'Belege' / 'ER-2026-001.pdf').is_file())
        self.assertEqual(stat.S_IMODE((self.base / 'Daten' / 'finanzen.sqlite3').stat().st_mode), 0o600)
        self.assertEqual(len(list((self.base / 'Sicherungen' / 'Vor Änderungen').glob('vor-uebernahme-*'))), 1)   # leere Neuinstallation zur Seite
        # vorhandene Daten nur mit --ersetzen; vorher gesichert, nichts gelöscht
        code, out = self.run_cmd('uebernehmen', str(source))
        self.assertIn('--ersetzen', out)
        code, out = self.run_cmd('uebernehmen', str(source), '--ersetzen')
        self.assertEqual(code, 0, out)
        kept = list((self.base / 'Sicherungen' / 'Vor Änderungen').glob('vor-uebernahme-*/Belege/ER-2026-001.pdf'))
        self.assertEqual(len(kept), 1)

    def test_take_over_refuses_bad_files_and_running_server(self):
        bad = self.base / 'kaputt.zip'
        with zipfile.ZipFile(bad, 'w') as z:
            z.writestr('Daten/Belege/x.pdf', b'%PDF')
        self.assertIn('fehlt Daten/finanzen.sqlite3', self.run_cmd('uebernehmen', str(bad))[1])
        other = self.base / 'fremd.sqlite3'
        con = sqlite3.connect(other)
        con.execute('CREATE TABLE x(y)')
        con.commit()
        con.close()
        self.assertIn('keine Datenbank von JU', self.run_cmd('uebernehmen', str(other))[1])
        text = self.base / 'text.txt'
        text.write_text('hallo')
        self.assertIn('weder', self.run_cmd('uebernehmen', str(text))[1])
        self.assertFalse((self.base / 'Daten').exists())                                 # nichts angelegt
        self.mac_data(self.base / 'Mac')
        with unittest.mock.patch.object(verwaltung, 'server_running', return_value=True):
            self.assertIn('Dienst läuft', self.run_cmd('uebernehmen', str(self.backup_zip(self.base / 'Mac')))[1])

    def test_take_over_single_database_file(self):
        self.mac_data(self.base / 'Mac')
        code, out = self.run_cmd('uebernehmen', str(self.base / 'Mac' / 'finanzen.sqlite3'))
        self.assertEqual(code, 0, out)
        self.assertIn('1 Mitglieder', out)
        # Rücksicherung einer Tagessicherung: Belege des laufenden Datenordners bleiben erhalten
        (self.base / 'Daten' / 'Belege' / 'ER-2026-002.pdf').write_bytes(b'%PDF-1.4 neu')
        code, out = self.run_cmd('uebernehmen', str(self.base / 'Mac' / 'finanzen.sqlite3'), '--ersetzen')
        self.assertEqual(code, 0, out)
        self.assertTrue((self.base / 'Daten' / 'Belege' / 'ER-2026-002.pdf').is_file())

    def test_take_over_confirms_access_changes_and_never_opens_emergency_access(self):
        import rollen
        import sicherheit
        for args in (('passwort', 'chef.test'), ('passwort', 'kasse.test', '--neu')):
            self.assertEqual(self.run_cmd(*args, stdin=f'{PASSWORT}\n{PASSWORT}\n')[0], 0)
        self.assertEqual(self.run_cmd('rolle', 'kasse.test', 'Schatzmeister')[0], 0)
        live = self.base / 'Daten' / 'finanzen.sqlite3'
        copy = self.base / 'kopie.sqlite3'
        src, con = sqlite3.connect(live), sqlite3.connect(copy)
        src.backup(con)
        src.close()
        with con:                                                                        # Sicherung vor der Rücksicherung verändert
            con.execute("INSERT INTO user_roles(user_id,role_id) SELECT u.id,r.id FROM users u, roles r WHERE u.name='kasse.test' AND r.name='Administrator'")
            con.execute('CREATE TABLE IF NOT EXISTS sicherheit_zustand(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            con.execute("INSERT INTO sicherheit_zustand VALUES('notzugang','{\"bis\": \"2099-01-01T00:00:00\", \"von\": \"x\"}')")
        con.close()
        source = self.base / 'JU-Sicherung.zip'
        with zipfile.ZipFile(source, 'w') as z:
            z.write(copy, 'Daten/finanzen.sqlite3')

        def rechte():
            con = sqlite3.connect(live)
            try:
                return rollen.rights_of(con, 'kasse.test')
            finally:
                con.close()
        vorher = rechte()
        code, out = self.run_cmd('uebernehmen', str(source), '--ersetzen')
        self.assertNotEqual(code, 0)
        self.assertIn('weichen vom jetzigen Stand ab: kasse.test\n', out)                 # nur die geänderte Person
        self.assertIn('--zugaenge', out)
        self.assertEqual(rechte(), vorher)                                                # nichts übernommen, nichts zur Seite gelegt
        self.assertFalse((self.base / 'Sicherungen' / 'Vor Änderungen').exists())
        code, out = self.run_cmd('uebernehmen', str(source), '--ersetzen', '--zugaenge')
        self.assertEqual(code, 0, out)
        self.assertIn('kasse.test', out)
        self.assertEqual(rechte().get('verwaltung'), 'schreiben')                         # bewusst bestätigt
        con = sqlite3.connect(live)
        try:
            self.assertIsNone(sicherheit.notzugang_offen(con))                            # Freischaltung kommt nie aus einer Sicherung
        finally:
            con.close()


class UebernehmenBefehlTests(unittest.TestCase):
    """server/ju-finanzen uebernehmen: root legt im Ordner des Dienstbenutzers nichts an und folgt dort keinem Verweis.

    Läuft gegen eine Kopie des Befehls mit Testpfaden; id, systemctl und runuser sind Attrappen (runuser hält jeden Aufruf fest
    und führt ihn als derselbe Benutzer aus), das Programm ist eine Attrappe, die die übergebene Datei festhält."""
    SCRIPT = Path(__file__).resolve().parent / 'server' / 'ju-finanzen'

    def setUp(self):
        import shlex
        import shutil
        if sys.platform == 'win32' or not shutil.which('bash') or not shutil.which('realpath'):
            self.skipTest('braucht bash und realpath')
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = w = Path(tmp.name)
        q = shlex.quote(str(w))
        self.lib = w / 'var' / 'lib' / 'ju-finanzen'
        (self.lib / 'Sicherungen' / 'Automatisch').mkdir(parents=True)
        (w / 'etc').mkdir()
        (w / 'etc' / 'ju-finanzen.env').write_text(f'JU_FINANZEN_DATEN={self.lib}/Daten\nJU_FINANZEN_SICHERUNGEN={self.lib}/Sicherungen\n', encoding='utf-8')
        for name, text in (('stub/id', 'echo 0\n'), ('stub/systemctl', '[ "$1" != is-active ] || exit 3\n'),
                           ('stub/runuser', f'[ "$1" = -u ] && [ "$3" = -- ] || exit 2\nprintf "%s\\n" "$*" >> {q}/runuser.log\nshift 3\nexec "$@"\n'),
                           ('app/venv/bin/python', f'cp "$3" {q}/uebergeben\nprintf "%s\\n" "$3" "$4" > {q}/aufruf\n')):
            (w / name).parent.mkdir(parents=True, exist_ok=True)
            (w / name).write_text('#!/bin/sh\n' + text, encoding='utf-8')
            (w / name).chmod(0o755)
        script = self.SCRIPT.read_text(encoding='utf-8')
        for alt, neu in (('ENV_FILE=/etc/ju-finanzen/ju-finanzen.env', f'ENV_FILE={q}/etc/ju-finanzen.env'), ('APP=/opt/ju-finanzen/current', f'APP={q}/app')):
            self.assertEqual(script.count(alt), 1, alt)
            script = script.replace(alt, neu)
        (w / 'ju-finanzen').write_text(script, encoding='utf-8')

    def lauf(self, quelle, ordner):
        """Wie „sudo ju-finanzen uebernehmen <quelle> --ersetzen“ aus `ordner`; liefert (Ergebnis, Aufrufe von runuser, übergebene Datei)."""
        r = subprocess.run(['bash', str(self.w / 'ju-finanzen'), 'uebernehmen', quelle, '--ersetzen'], cwd=ordner, capture_output=True, text=True,
                           timeout=60, env={**os.environ, 'PATH': f"{self.w / 'stub'}:{os.environ.get('PATH', '/usr/bin:/bin')}"})
        self.assertEqual(r.returncode, 0, r.stderr)
        tmp, weiter = (self.w / 'aufruf').read_text(encoding='utf-8').splitlines()
        self.assertEqual((Path(tmp).parent, weiter), (self.lib, '--ersetzen'))
        self.assertFalse(Path(tmp).exists())                                              # danach weggeräumt
        log = (self.w / 'runuser.log').read_text(encoding='utf-8')
        self.assertIn(f'-u jufinanzen -- mktemp {self.lib}/.uebernahme-XXXXXX\n', log)   # die Zwischendatei legt der Dienstbenutzer an, nicht root
        return log, tmp, (self.w / 'uebergeben').read_bytes()

    def test_sicherung_im_datenordner_liest_der_dienstbenutzer_selbst(self):
        geheim = self.w / 'nur-root'
        geheim.write_bytes(b'GEHEIM-NUR-ROOT')
        verweis = self.lib / 'Sicherungen' / 'Automatisch' / 'finanzen-2026-01-01.sqlite3'
        verweis.symlink_to(geheim)                                                        # vom Dienstbenutzer ersetzte Tagessicherung
        log, tmp, _ = self.lauf('Automatisch/finanzen-2026-01-01.sqlite3', self.lib / 'Sicherungen')   # relativ: vor cd / absolut gemacht
        self.assertIn(f'-u jufinanzen -- cp -- {verweis} {tmp}\n', log)                   # Pfad unverändert (Verweis nicht aufgelöst) an den Dienstbenutzer
        self.assertNotIn(str(geheim), log)

    def test_datei_ausserhalb_oeffnet_root_und_gibt_sie_ueber_stdin(self):
        heim = self.w / 'home' / 'admin'
        heim.mkdir(parents=True)
        (heim / 'JU-Sicherung.zip').write_bytes(b'PK-Testinhalt')
        log, tmp, inhalt = self.lauf('JU-Sicherung.zip', heim)
        self.assertEqual(inhalt, b'PK-Testinhalt')
        self.assertIn(f'-u jufinanzen -- sh -c cat > "$1" sh {tmp}\n', log)
        self.assertNotIn('JU-Sicherung.zip', log)                                         # der Dienstbenutzer bekommt den Pfad nie


class AktualisierenTests(unittest.TestCase):
    """server/aktualisieren.sh: Update aus dem Git-Repository – nur freigegebene Versionen (Tag v<Version>), nie rückwärts.

    Das „Repository bei GitHub“ ist hier ein Ordner im Temp-Verzeichnis; install.sh ist eine Attrappe."""
    SCRIPT = Path(__file__).resolve().parent / 'server' / 'aktualisieren.sh'

    @classmethod
    def setUpClass(cls):
        import shutil
        if sys.platform == 'win32' or not shutil.which('git') or not shutil.which('bash'):
            raise unittest.SkipTest('braucht git und bash')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        # ohne GIT_*-Variablen der Umgebung: in einem Git-Hook zeigt GIT_DIR sonst auf das echte Repository
        base = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        self.env = {**base, 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'LC_ALL': 'C.UTF-8',
                    'GIT_AUTHOR_NAME': 'Test', 'GIT_AUTHOR_EMAIL': 'test@example.org',
                    'GIT_COMMITTER_NAME': 'Test', 'GIT_COMMITTER_EMAIL': 'test@example.org'}
        self.origin = self.base / 'origin'
        (self.origin / 'server').mkdir(parents=True)
        self.git(self.origin, 'init', '--quiet', '--initial-branch', 'main')
        for version in ('0.2', '0.9', '0.10'):
            self.release(version)
        self.source = self.base / 'opt' / 'quelle'
        self.source.parent.mkdir()
        self.git(self.base, 'clone', '--quiet', '--branch', 'v0.9', str(self.origin), str(self.source))

    def git(self, folder, *args):
        return subprocess.run(['git', '-C', str(folder), *args], env=self.env, capture_output=True, text=True, check=True).stdout.strip()

    def release(self, version, tag=None, installer='#!/bin/sh\necho installiert > "$(dirname "$0")/../../installiert"\n', dateien=None):
        (self.origin / 'app.py').write_text(f"VERSION='{version}'\n", encoding='utf-8')
        for name, text in (dateien or {}).items():
            (self.origin / name).write_text(text, encoding='utf-8')
        script = self.origin / 'server' / 'install.sh'
        script.write_text(installer, encoding='utf-8')
        script.chmod(0o755)
        self.git(self.origin, 'add', '-A')
        self.git(self.origin, 'commit', '--quiet', '--allow-empty', '-m', f'Version {version}')
        self.git(self.origin, 'tag', tag or f'v{version}')

    def run_script(self, *args):
        return subprocess.run(['bash', str(self.SCRIPT), '--quelle', str(self.source), *args], env=self.env,
                              capture_output=True, text=True, timeout=60)

    def head(self):
        return self.git(self.source, 'rev-parse', 'HEAD')

    def version(self):
        return (self.source / 'app.py').read_text(encoding='utf-8').strip()

    def test_check_only_shows_newest_release(self):
        before = self.head()
        self.release('0.11', tag='vorschau')                 # kein Versions-Tag: zählt nicht
        self.git(self.origin, 'tag', 'v0.99-test')           # ebenso
        result = self.run_script('--pruefen')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('installiert: 0.9', result.stdout)
        self.assertIn('neu: 0.10', result.stdout)            # 0.10 ist neuer als 0.9 (nicht alphabetisch)
        self.assertEqual(self.head(), before)

    def test_update_to_newest_and_idempotent(self):
        result = self.run_script('--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.10'")
        self.assertEqual(self.head(), self.git(self.origin, 'rev-parse', 'v0.10^{commit}'))
        self.assertFalse((self.base / 'opt' / 'installiert').exists())
        (self.base / 'opt' / 'current').mkdir()              # installiert ist jetzt 0.10
        (self.base / 'opt' / 'current' / 'app.py').write_text("VERSION='0.10'\n", encoding='utf-8')
        again = self.run_script('--ohne-installation')
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn('bereits aktiv', again.stdout)

    def test_installed_version_counts_not_the_checkout(self):
        (self.base / 'opt' / 'current').mkdir()
        (self.base / 'opt' / 'current' / 'app.py').write_text("VERSION='0.10'\n", encoding='utf-8')
        result = self.run_script('--pruefen')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('installiert: 0.10', result.stdout)
        self.assertIn('bereits aktiv', result.stdout)

    def test_refuses_older_unknown_and_malformed_versions(self):
        self.run_script('--ohne-installation')
        before = self.head()
        for args, text in ((['0.2'], 'älter'), (['9.9'], 'gibt es nicht'), (['0.9; rm -rf x'], 'Ungültige Version'),
                           (['--unsinn'], 'Unbekannte Option'), (['0.9', '0.10'], 'nur eine Version')):
            with self.subTest(args=args):
                result = self.run_script('--ohne-installation', *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(text, result.stderr)
                self.assertEqual(self.head(), before)

    def test_tag_must_match_program_version(self):
        self.release('0.12', tag='v0.11')                    # Tag und Programmversion passen nicht zusammen
        before = self.head()
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('passt nicht zusammen', result.stderr)
        self.assertEqual(self.head(), before)

    def test_moved_tag_is_an_error(self):
        self.run_script('--ohne-installation')
        before = self.head()
        self.release('0.10', tag='zwischenstand')
        self.git(self.origin, 'tag', '--force', 'v0.10')     # freigegebene Version nachträglich versetzt
        self.release('0.11')
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nachträglich verändert', result.stderr)
        self.assertEqual(self.head(), before)

    def test_tag_outside_main_is_refused(self):
        self.git(self.origin, 'checkout', '--quiet', '-b', 'nebenzweig')
        self.release('0.11')                                 # Tag auf einem Zweig, der nie nach main kam
        self.git(self.origin, 'checkout', '--quiet', 'main')
        before = self.head()
        result = self.run_script('--ohne-installation', '0.11')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nicht auf dem Zweig main', result.stderr)
        self.assertEqual(self.head(), before)

    def test_tag_on_intermediate_commit_of_merged_branch_is_refused(self):
        self.git(self.origin, 'checkout', '--quiet', '-b', 'pr-zweig')
        self.release('0.11', installer='#!/bin/sh\necho zwischenstand\n')   # Zwischenstand des Zweigs, nie selbst ein Stand von main
        self.release('0.10', tag='zurueckgenommen')
        self.git(self.origin, 'checkout', '--quiet', 'main')
        self.git(self.origin, 'merge', '--quiet', '--no-ff', '-m', 'Merge pull request', 'pr-zweig')
        before = self.head()
        result = self.run_script('--ohne-installation', '0.11')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nicht auf dem Zweig main', result.stderr)
        self.assertEqual(self.head(), before)

    def test_branch_named_like_a_tag_is_ignored(self):
        self.git(self.origin, 'checkout', '--quiet', '-b', 'v0.10', 'v0.2')   # Zweig „v0.10“ mit altem Inhalt
        self.git(self.origin, 'checkout', '--quiet', 'main')
        result = self.run_script('--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.head(), self.git(self.origin, 'rev-parse', 'refs/tags/v0.10^{commit}'))
        self.assertEqual(self.version(), "VERSION='0.10'")

    def test_annotated_tag_works(self):
        self.release('0.11', tag='zwischen')
        self.git(self.origin, 'tag', '-a', 'v0.11', '-m', 'Freigabe 0.11')
        result = self.run_script('--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.11'")

    def test_withdrawn_release_is_not_installed(self):
        self.release('0.11')
        self.assertEqual(self.run_script('--pruefen').returncode, 0)          # Tag v0.11 ist jetzt lokal bekannt
        self.git(self.origin, 'tag', '-d', 'v0.11')                           # Freigabe im Repository zurückgezogen
        result = self.run_script('--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.10'")
        explicit = self.run_script('--ohne-installation', '0.11')
        self.assertNotEqual(explicit.returncode, 0)
        self.assertIn('gibt es nicht', explicit.stderr)

    def test_extra_files_and_missing_origin_stop(self):
        (self.source / 'sitecustomize.py').write_text('print(1)\n', encoding='utf-8')   # würde mitkopiert
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('hinzugefügt', result.stderr)
        (self.source / 'sitecustomize.py').unlink()
        self.git(self.source, 'remote', 'remove', 'origin')
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('origin', result.stderr)

    def ergebnis(self):
        """Ergebnis des letzten Laufs für den Statusbericht (/opt/ju-finanzen/update-ergebnis) ohne die Zeit."""
        werte = dict(z.split('=', 1) for z in (self.base / 'opt' / 'update-ergebnis').read_text(encoding='utf-8').splitlines())
        self.assertRegex(werte.pop('zeit'), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$')
        return werte

    def aktiv(self, version):
        (self.base / 'opt' / 'current').mkdir(exist_ok=True)
        (self.base / 'opt' / 'current' / 'app.py').write_text(f"VERSION='{version}'\n", encoding='utf-8')

    def test_nachts_haelt_das_ergebnis_fest(self):
        self.aktiv('0.10')
        result = self.run_script('--nachts', '--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.ergebnis(), {'art': 'nachts', 'ergebnis': 'aktuell', 'von': '0.10', 'auf': '0.10', 'grund': ''})
        self.assertEqual(self.run_script('--pruefen').returncode, 0)          # eine Prüfung hält nichts fest
        self.assertEqual(self.ergebnis()['art'], 'nachts')
        self.origin.rename(self.base / 'weg')                                 # GitHub nicht erreichbar
        result = self.run_script('--nachts', '--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ergebnis()['ergebnis'], 'abruf')
        (self.base / 'weg').rename(self.origin)
        self.release('0.10', tag='zwischenstand')
        self.git(self.origin, 'tag', '--force', 'v0.10')                     # freigegebene Version nachträglich versetzt
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.ergebnis(), {'art': 'hand', 'ergebnis': 'gestoppt', 'von': '0.10', 'auf': '', 'grund': ''})
        self.assertIn('Ungültige Version', self.run_script('--nachts', 'x').stderr)
        self.assertIn('ohne Versionsangabe', self.run_script('--nachts', '0.10').stderr)

    def test_nachts_bleibt_eine_version_mit_handarbeit_liegen(self):
        self.aktiv('0.10')
        liste = '# Kommentar\n0.11 sudo ju-finanzen haerten\nkaputt Zeile\n'
        self.release('0.11', dateien={'server/HANDARBEIT': liste})
        self.release('0.12', dateien={'server/HANDARBEIT': liste})            # 0.11 wird übersprungen – ihre Zeile zählt trotzdem
        before = self.head()
        result = self.run_script('--nachts', '--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('0.11: sudo ju-finanzen haerten', result.stdout)
        self.assertIn('Handarbeit', result.stdout)
        self.assertEqual(self.head(), before)
        self.assertEqual(self.ergebnis(), {'art': 'nachts', 'ergebnis': 'handarbeit', 'von': '0.10', 'auf': '0.12', 'grund': ''})
        self.assertIn('0.11: sudo ju-finanzen haerten', self.run_script('--pruefen').stdout)
        result = self.run_script('--ohne-installation')                       # von Hand: wird installiert, die Zeile steht da
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.12'")
        self.aktiv('0.11')                                                    # ist 0.11 schon aktiv, zählt ihre Zeile nicht mehr
        self.assertNotIn('Handarbeit', self.run_script('--nachts', '--ohne-installation').stdout)

    def test_nachts_angehalten_bis_eine_neuere_version_kommt(self):
        for grund in ('zurueck', 'fehlgeschlagen'):
            with self.subTest(grund=grund):
                (self.base / 'opt' / 'nachts-angehalten').write_text(f'0.10 {grund}\n', encoding='utf-8')
                before = self.head()
                result = self.run_script('--nachts', '--ohne-installation')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Nachts angehalten bei 0.10', result.stdout)
                self.assertEqual(self.head(), before)
                self.assertEqual(self.ergebnis(), {'art': 'nachts', 'ergebnis': 'angehalten', 'von': '0.9', 'auf': '0.10', 'grund': grund})
        result = self.run_script('--ohne-installation')                       # von Hand gilt die Sperre nicht
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.10'")
        self.git(self.source, 'checkout', '--quiet', '--detach', 'v0.9')
        self.release('0.11')                                                  # eine neuere Version: nachts wieder
        result = self.run_script('--nachts', '--ohne-installation')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.11'")

    @unittest.skipUnless(hasattr(os, 'geteuid') and os.geteuid() == 0 and sys.platform == 'linux', 'Installation nur als root')
    def test_installation_haelt_fehlschlag_und_erfolg_fest(self):
        # wie auf dem Server: root ruft install.sh der neuen Version auf (hier eine Attrappe)
        self.release('0.11', installer='#!/bin/sh\nexit 1\n')
        before = self.head()
        result = self.run_script('--nachts')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('nicht noch einmal versucht', result.stderr)
        self.assertEqual(self.head(), before)                                 # Quelle wieder auf dem alten Stand
        self.assertEqual((self.base / 'opt' / 'nachts-angehalten').read_text(encoding='utf-8'), '0.11 fehlgeschlagen\n')
        self.assertEqual(self.ergebnis(), {'art': 'nachts', 'ergebnis': 'fehlgeschlagen', 'von': '0.9', 'auf': '0.11', 'grund': ''})
        self.assertEqual(self.run_script('--nachts').returncode, 0)          # nachts kein zweiter Versuch
        self.assertEqual(self.ergebnis()['grund'], 'fehlgeschlagen')
        self.release('0.12', dateien={'server/HANDARBEIT': '0.12 sudo ju-finanzen keycloak-einrichten\n'})
        result = self.run_script()                                            # von Hand: neue Version, Handarbeit wird genannt
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / 'opt' / 'installiert').exists())
        self.assertIn('0.12: sudo ju-finanzen keycloak-einrichten', result.stdout.split('Jetzt noch von Hand')[1])
        self.assertFalse((self.base / 'opt' / 'nachts-angehalten').exists())
        self.assertEqual(self.ergebnis(), {'art': 'hand', 'ergebnis': 'installiert', 'von': '0.9', 'auf': '0.12', 'grund': ''})

    def test_help_and_dotted_version(self):
        text = self.run_script('--help').stdout
        self.assertIn('aktualisieren', text)
        self.assertNotIn('pipefail', text)
        self.release('1.203')
        result = self.run_script('--ohne-installation', '1.2.3')              # Punkt ist kein Platzhalter
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('gibt es nicht', result.stderr)

    def test_local_changes_and_wrong_folder_stop(self):
        (self.source / 'app.py').write_text("VERSION='0.9'\nprint('von Hand')\n", encoding='utf-8')
        result = self.run_script('--ohne-installation')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('von Hand geändert', result.stderr)
        other = subprocess.run(['bash', str(self.SCRIPT), '--quelle', str(self.base), '--pruefen'], env=self.env,
                               capture_output=True, text=True, timeout=60)
        self.assertNotEqual(other.returncode, 0)
        self.assertIn('kein Checkout', other.stderr)

    def test_install_step(self):
        if os.geteuid() != 0:                                # ohne root: klare Meldung, nichts verändert
            before = self.head()
            result = self.run_script()
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('sudo', result.stderr)
            self.assertEqual(self.head(), before)
            return
        result = self.run_script()                            # als root (Testumgebung): die Attrappe wird aufgerufen
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.version(), "VERSION='0.10'")
        self.assertTrue((self.base / 'opt' / 'installiert').is_file())
        (self.base / 'opt' / 'current').mkdir()
        (self.base / 'opt' / 'current' / 'app.py').write_text("VERSION='0.10'\n", encoding='utf-8')
        before = self.head()
        self.release('0.11', installer='#!/bin/sh\nexit 3\n')   # Installation scheitert: Quelle zurück auf den alten Stand
        failed = self.run_script()
        self.assertNotEqual(failed.returncode, 0)
        self.assertIn('läuft weiter', failed.stderr)
        self.assertEqual(self.head(), before)


if __name__ == '__main__':
    unittest.main()
