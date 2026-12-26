"""E-Mail-Versand von Rechnungen über SMTP (z. B. Strato) – Nachricht, Verbindung, Versandauftrag.

Ablauf: Vorschau → Testmail an die eigene Adresse → Versandauftrag im Hintergrund. Jede versendete
oder fehlgeschlagene Nachricht wird in der Tabelle mailings protokolliert (kind: Rechnung oder
Zahlungserinnerung); dort steht ab 0.82 auch der Postversand (kanal 'post', druck.py). Bereits versendete Rechnungen –
per E-Mail oder Post – werden nur auf ausdrücklichen Wunsch erneut verschickt.
Zahlungserinnerungen nur für überfällige, offene Rechnungen ohne Zahlungseingang im Kontoauszug und mit
Abstand zur letzten Erinnerung (Stammdaten).
"""
import base64
import ipaddress
import json
import smtplib
import socket
import ssl
import threading
import time
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from html import escape

import geheimnis
import lastschrift
import rechnung_pdf
import sepahinweis
import sicherheit
import stammdaten
import zugferd
from formate import email_address, euro, german_date, iban_pretty

STATES = ('idle', 'running', 'done', 'cancelled', 'aborted')
_job = {'state': 'idle'}
_job_lock = threading.Lock()
_cancel = threading.Event()
_thread = None


# ---------------------------------------------------------------- Nachricht

def _clean_header(text):
    return ' '.join(str(text or '').split())


def texts(cfg, inv, test=False):
    """Betreff und Text aus der Vorlage für die Rechnungsart (oder die Zahlungserinnerung, wenn inv['reminder'])."""
    kind = 'reminder' if inv.get('reminder') else 'dues' if inv['kind'] == 'dues' else 'normal'
    values = stammdaten.invoice_values(inv, sender=cfg.get('mail_from_name'))
    subject = _clean_header(stammdaten.fill(cfg[f'tpl_{kind}_subject'], values))
    debit = kind == 'dues' and rechnung_pdf.debit_of(inv)  # Beitrag per Lastschrift: Text mit Vorabankündigung
    body = stammdaten.fill(cfg['tpl_debit_body' if debit else f'tpl_{kind}_body'], values).replace('\r\n', '\n').strip()
    ersetzt = kind != 'reminder' and (inv.get('snap') or {}).get('ersetzt')
    if ersetzt:   # Rechnungskorrektur (0.79): nach der Anrede sagen, welche Rechnung ersetzt wird und was sich geändert hat
        teile = body.split('\n\n')
        hinweis = (f"Diese Rechnung ersetzt die Rechnung {ersetzt['number']} vom {german_date(ersetzt['issued'])}. Die bisherige Rechnung "
                   f"ist storniert und muss nicht mehr bezahlt werden. Geändert hat sich: {ersetzt['grund'].rstrip('.')}.")
        body = '\n\n'.join(teile[:1] + [hinweis] + teile[1:])
        subject = _clean_header(f"{subject} (ersetzt {ersetzt['number']})")
    if test:
        subject = '[TEST] ' + subject
        body = ('Testnachricht – so sieht die E-Mail für den Empfänger aus. Sie wurde nur an dich gesendet; '
                'die Rechnung gilt dadurch nicht als versendet.\n\n') + body
    return subject, body


NAVY, INK, MUTED, LINE = '#043770', '#1f2a37', '#667385', '#e2e7ee'
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
BODY = '<body style="margin:0;padding:0;background:#f3f5f8">'


def html_body(cfg, inv, body, logo='cid:logo'):
    """Schlichte HTML-Fassung (Inline-Stile, ohne externe Bilder oder Skripte). Ab 0.67 feiner gesetzt, Aufbau wie bisher (Wunsch Lennert
    Gust 10.12.2026: „das bisherige Mail-Design behalten, nur etwas edler“, dann „der blaue Balken weg, eher ein Strich oder Logo – unten“):
    kein Kopfbalken, unten eine feine blaue Linie mit Logo und Anschrift; Systemschrift, Haarlinien statt Fettdruck, der zu zahlende Betrag
    als einzige Hervorhebung, IBAN ohne Umbruch in einer Vierergruppe. `logo` ist die Bildquelle (Nachricht `cid:`, Vorschau `data:`);
    ohne Logo-Datei fehlt das Bild wie auf der PDF."""
    snap = inv['snap']
    paragraphs = ''.join(
        f'<p style="margin:0 0 16px">{"<br>".join(escape(line) for line in block.splitlines())}</p>'
        for block in body.split('\n\n') if block.strip())
    reminder = inv.get('reminder')
    rows = [('Rechnungsnummer', inv['number'])] + ([('Rechnungsdatum', german_date(inv['issued']))] if reminder else []) + [('Betrag', euro(inv['total']))]
    if inv.get('paid'):
        rows += [('Bereits bezahlt', euro(inv['paid'])), ('Noch offen', euro(inv['total'] - inv['paid']))]
    elif reminder:
        rows += [('Noch offen', euro(inv['total']))]
    debit = not reminder and rechnung_pdf.debit_of(inv)
    if inv['total'] > 0 and inv['status'] == 'issued' and debit:
        rows += [('Zahlungsart', 'SEPA-Lastschrift'), ('Einzug am', german_date(debit['date'])), ('Von Konto', debit['iban']),
                 ('Mandatsreferenz', debit['mandate']), ('Gläubiger-ID', debit['creditor_id'])]
    elif inv['total'] > 0 and inv['status'] == 'issued':
        rows += [('Bitte zahlen bis' if reminder else 'Zahlbar bis', german_date(reminder['deadline'] if reminder else lastschrift.payable_by(inv))),
                 ('IBAN', iban_pretty(snap.get('iban', ''))), ('Verwendungszweck', inv['number'])]
    betrag = 'Noch offen' if any(k == 'Noch offen' for k, _ in rows) else 'Betrag'   # was zu zahlen ist, steht hervorgehoben
    facts = ''.join(
        f'<tr><td valign="top" style="padding:9px 16px 9px 0;{"border-top:1px solid " + LINE + ";" if i else ""}color:{MUTED};font-size:13px;'
        f'line-height:20px;white-space:nowrap">{escape(k)}</td><td valign="top" style="padding:9px 0;{"border-top:1px solid " + LINE + ";" if i else ""}'
        f'font-size:14px;line-height:20px;{"font-weight:600;font-variant-numeric:tabular-nums;color:" + NAVY if k == betrag else "color:" + INK}">'
        f"{escape(v.replace(' ', chr(160)) if k in ('IBAN', 'Von Konto') else v)}</td></tr>"   # IBAN nie mitten in einer Gruppe umbrechen
        for i, (k, v) in enumerate(rows))
    address = ' · '.join([snap.get('issuer', '')] + [l.strip() for l in snap.get('issuer_address', '').splitlines() if l.strip()])
    contact = ' · '.join(v for v in (snap.get('contact_email'), snap.get('website')) if v)
    bild = (f'<img src="{escape(logo)}" width="140" alt="{escape(snap.get("issuer") or "Logo")}" '
            'style="display:block;width:140px;height:auto;border:0;margin:0 0 12px">') if rechnung_pdf.LOGO.exists() else ''
    return f'''<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light"></head>
{BODY}
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="background:#f3f5f8"><tr><td align="center" style="padding:32px 12px">
<table role="presentation" width="600" cellspacing="0" cellpadding="0" style="max-width:600px;width:100%;background:#ffffff;border:1px solid {LINE};border-radius:10px;font-family:{SANS};color:{INK}">
<tr><td style="padding:36px 32px 8px;font-size:15px;line-height:24px">{paragraphs}</td></tr>
<tr><td style="padding:0 32px 28px"><table role="presentation" cellspacing="0" cellpadding="0" width="100%" style="background:#f6f8fb;border:1px solid {LINE};border-radius:8px"><tr><td style="padding:6px 20px">
<table role="presentation" cellspacing="0" cellpadding="0" width="100%">{facts}</table></td></tr></table>
<p style="margin:14px 0 0;font-size:12px;line-height:18px;color:{MUTED}">{'Die Rechnung hängt als PDF an; der Betrag wird per Lastschrift eingezogen.' if debit else ('Die ursprüngliche Rechnung hängt als PDF an.' if reminder else 'Die Rechnung hängt als PDF an.') + ' Mit dem QR-Code (GiroCode) auf der Rechnung kannst du direkt in deiner Banking-App überweisen.'}</p></td></tr>
<tr><td style="padding:0 32px 28px"><div style="border-top:2px solid {NAVY};padding-top:18px;font-size:12px;line-height:18px;color:{MUTED}">{bild}{escape(address)}{'<br>' + escape(contact) if contact else ''}</div></td></tr>
</table></td></tr></table></body></html>'''


def message(cfg, inv, pdf, to, test=False):
    if not cfg.get('mail_from'):
        raise ValueError('Absenderadresse in den Stammdaten (E-Mail-Versand) hinterlegen.')
    subject, body = texts(cfg, inv, test)
    msg = EmailMessage()
    msg['Subject'] = subject
    msg['From'] = formataddr((_clean_header(cfg.get('mail_from_name')), cfg['mail_from']))
    msg['To'] = formataddr((_clean_header(inv['recipient']) if not test else '', to))
    if cfg.get('mail_reply_to'):
        msg['Reply-To'] = cfg['mail_reply_to']
    if cfg.get('mail_bcc') and not test:
        msg['Bcc'] = cfg['mail_bcc']
    msg['Date'] = formatdate(localtime=True)
    msg['Message-ID'] = make_msgid(domain=cfg['mail_from'].rsplit('@', 1)[1])
    msg.set_content(body + '\n')
    cid = make_msgid('logo', domain=cfg['mail_from'].rsplit('@', 1)[1])
    msg.add_alternative(html_body(cfg, inv, body, 'cid:' + cid[1:-1]), subtype='html')
    if rechnung_pdf.LOGO.exists():   # Logo steckt in der Nachricht (multipart/related, kein Anhang) – nichts wird aus dem Internet geladen
        msg.get_payload()[1].add_related(rechnung_pdf.LOGO.read_bytes(), 'image', 'png', cid=cid, disposition='inline', filename='logo.png')
    msg.add_attachment(pdf, maintype='application', subtype='pdf', filename=rechnung_pdf.filename(inv))
    return msg


def recipient_address(store, inv):
    """Versandadresse: an der Rechnung hinterlegt, sonst die aktuelle E-Mail des Mitglieds."""
    if inv.get('email'):
        return inv['email']
    if inv.get('member_id'):
        row = store.db.execute('SELECT email FROM members WHERE id=?', (inv['member_id'],)).fetchone()
        return (row['email'] or '') if row else ''
    return ''


# ---------------------------------------------------------------- Verbindung

def tls_context():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


class _Tracking:
    """Merkt sich, ob die Nachricht schon übertragen wurde (DATA begonnen)."""
    data_started = False

    def data(self, msg):
        self.data_started = True
        return super().data(msg)


MAIL_PORTS = (25, 465, 587, 2525)


def _oeffentlich(addr):
    try:
        ip = ipaddress.ip_address(addr.split('%', 1)[0])
    except ValueError:
        return False
    return (getattr(ip, 'ipv4_mapped', None) or ip).is_global   # ::ffff:127.0.0.1 zählt als 127.0.0.1


class _Ziel(smtplib.SMTP):
    """Nur öffentliche Adressen auf Mail-Ports: geprüft nach der Namensauflösung, verbunden genau zur geprüften Adresse."""

    def _get_socket(self, host, port, timeout):
        if stammdaten.LOKALE_TESTS and host in stammdaten.LOCAL_HOSTS:
            return super()._get_socket(host, port, timeout)
        if port not in MAIL_PORTS:
            raise ValueError('Port des Mailservers: 465 (SSL/TLS), 587 (STARTTLS), 25 oder 2525.')
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not all(_oeffentlich(info[4][0]) for info in infos):
            raise ValueError('Mailserver im eigenen Netz oder auf diesem Rechner sind nicht erlaubt – nur öffentliche Server.')
        error = OSError('keine Adresse')
        for *_, addr in infos:
            try:
                return socket.create_connection(addr[:2], timeout, self.source_address)
            except OSError as e:
                error = e
        raise error


class _SMTP(_Tracking, _Ziel):
    pass


class _SMTP_SSL(_Tracking, smtplib.SMTP_SSL, _Ziel):   # SMTP_SSL verschlüsselt die Verbindung, die _Ziel geöffnet hat
    pass


class RecipientRefused(Exception):
    """Der Hauptempfänger wurde abgelehnt (eine angenommene Bcc-Kopie zählt nicht als Zustellung)."""


class Uncertain(Exception):
    """Verbindung brach nach der Übertragung ab – ob die E-Mail angekommen ist, ist unklar."""


class ConnectionLost(Exception):
    """Verbindung vor der Übertragung verloren – die E-Mail wurde nicht versendet."""


def vorlaeufig(error):
    """Vorübergehende Ablehnung (4xx) – z. B. Versandlimit des Postfachs bei STRATO: „450 4.7.0 Transmit rate limit exceeded (ACC)“."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        codes = [c for c, _ in error.recipients.values()]
        return bool(codes) and all(400 <= c < 500 for c in codes)
    return (isinstance(error, smtplib.SMTPResponseException) and not isinstance(error, smtplib.SMTPAuthenticationError)
            and 400 <= error.smtp_code < 500)


LIMIT = ('Der Mailserver nimmt vorübergehend keine E-Mails an (Versandlimit erreicht) – Versand angehalten. Diese und die übrigen '
         'E-Mails sind nicht versendet; in einigen Stunden erneut senden (bereits versendete gehen nicht doppelt hinaus).')


def friendly(error):
    if isinstance(error, ValueError) and not isinstance(error, UnicodeError):
        return str(error)
    if vorlaeufig(error):   # vor der Absender-/Empfängermeldung: STRATO lehnt beim Limit schon den Absender ab
        return LIMIT
    if isinstance(error, Uncertain):
        return 'Verbindung brach während der Übertragung ab – Zustellung unklar. Bitte im Postfach (Bcc/Gesendet) prüfen, bevor erneut gesendet wird.'
    if isinstance(error, smtplib.SMTPAuthenticationError):
        return 'Anmeldung beim Mailserver fehlgeschlagen – Benutzername und Passwort prüfen.'
    if isinstance(error, (smtplib.SMTPRecipientsRefused, RecipientRefused)):
        return 'Empfängeradresse wurde vom Mailserver abgelehnt.'
    if isinstance(error, smtplib.SMTPSenderRefused):
        return 'Absenderadresse wurde vom Mailserver abgelehnt (muss zum E-Mail-Konto passen).'
    if isinstance(error, ssl.SSLError):
        return 'Sichere Verbindung zum Mailserver fehlgeschlagen – Port und Verschlüsselung prüfen.'
    if isinstance(error, (socket.timeout, TimeoutError)):
        return 'Zeitüberschreitung – Mailserver antwortet nicht.'
    if isinstance(error, (ConnectionLost, smtplib.SMTPServerDisconnected)):
        return 'Verbindung zum Mailserver verloren – E-Mail nicht versendet.'
    if isinstance(error, smtplib.SMTPNotSupportedError):
        return 'Mailserver unterstützt die gewählte Verschlüsselung oder Anmeldung nicht – Port und Verschlüsselung prüfen.'
    if isinstance(error, smtplib.SMTPResponseException):   # nie Text der Gegenstelle zeigen
        return f'Mailserver meldet einen Fehler (Code {error.smtp_code}).'
    if isinstance(error, smtplib.SMTPException):
        return 'Mailserver meldet einen Fehler.'
    if isinstance(error, OSError):
        return 'Mailserver nicht erreichbar – Servername, Port und Internetverbindung prüfen.'
    if isinstance(error, UnicodeError):
        return 'Ungültige Zeichen in Adresse oder Text.'
    return 'Unerwarteter Fehler beim Versand.'


def _login(smtp, user, password):
    """AUTH PLAIN mit UTF-8 (smtplib selbst kann nur ASCII-Passwörter); sonst Standardverfahren."""
    smtp.ehlo_or_helo_if_needed()
    if 'PLAIN' in smtp.esmtp_features.get('auth', '').upper().split():
        token = base64.b64encode(b'\0' + user.encode('utf-8') + b'\0' + password.encode('utf-8')).decode('ascii')
        code, resp = smtp.docmd('AUTH', 'PLAIN ' + token)
        if code != 235:
            raise smtplib.SMTPAuthenticationError(code, resp)
        return
    smtp.login(user, password)


def connect(cfg, password, timeout=30):
    host, port, security = cfg.get('smtp_host'), int(cfg.get('smtp_port') or 0), cfg.get('smtp_security')
    if not host or not port or not cfg.get('smtp_user'):
        raise ValueError('E-Mail-Konto in den Stammdaten vervollständigen (Server, Port, Benutzername).')
    if not password:
        raise ValueError('Passwort des E-Mail-Kontos fehlt – in den Stammdaten unter „E-Mail-Versand“ eingeben.')
    if security == 'ssl':
        smtp = _SMTP_SSL(host, port, timeout=timeout, context=tls_context())
    elif security == 'starttls':
        smtp = _SMTP(host, port, timeout=timeout)
        smtp.ehlo()
        smtp.starttls(context=tls_context())
        smtp.ehlo()
    elif security == 'none' and stammdaten.LOKALE_TESTS and host in stammdaten.LOCAL_HOSTS:
        smtp = _SMTP(host, port, timeout=timeout)
    else:
        raise ValueError('Unverschlüsselte Verbindung ist nicht erlaubt.')
    try:
        _login(smtp, cfg['smtp_user'], password)
    except Exception:
        smtp.close()
        raise
    return smtp


def password_for(cfg):
    return geheimnis.load(cfg.get('smtp_user'))


def check(cfg):
    """Nur anmelden und wieder abmelden – es wird nichts versendet."""
    try:
        smtp = connect(cfg, password_for(cfg), timeout=20)
        smtp.quit()
    except Exception as e:
        raise ValueError(friendly(e))


def deliver(smtp, msg, to):
    """Genau ein Übertragungsversuch – nie automatisch wiederholen (sonst Gefahr doppelter E-Mails)."""
    smtp.data_started = False
    try:
        refused = smtp.send_message(msg) or {}
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError):
        raise  # vom Server eindeutig abgelehnt → nicht zugestellt
    except (smtplib.SMTPServerDisconnected, OSError) as e:
        if getattr(smtp, 'data_started', False):
            raise Uncertain(str(e)) from e
        raise ConnectionLost(str(e)) from e
    if to.lower() in {r.lower() for r in refused}:
        raise RecipientRefused(to)


def alive(smtp):
    try:
        return smtp is not None and smtp.noop()[0] == 250
    except (smtplib.SMTPException, OSError):
        return False


def send_one(cfg, msg):
    smtp = connect(cfg, password_for(cfg))
    try:
        deliver(smtp, msg, msg['To'].addresses[0].addr_spec)
    finally:
        try:
            smtp.quit()
        except Exception:
            pass


def sample_invoice(cfg, kind):
    """Erfundene Beispielrechnung für die Vorschau der Vorlagen (kind 'reminder': Erinnerung zur Beispielrechnung)."""
    today = date.today().isoformat()
    if kind == 'reminder':
        inv = rechnung_pdf.draft('normal', cfg, 'Max Mustermann', 'Musterweg 1\n20000 Hamburg',
                                 [{'description': 'Teilnahme Sommerfest', 'amount': 2500}],
                                 (date.today() - timedelta(days=30)).isoformat(), (date.today() - timedelta(days=44)).isoformat(),
                                 member_number='M-0001', number='R-0000-00000')
        inv['reminder'] = reminder_terms(cfg, 1)
        return inv
    if kind == 'dues':
        return rechnung_pdf.draft('dues', cfg, 'Max Mustermann', 'Musterweg 1\n20000 Hamburg',
                                  [{'description': f'Mitgliedsbeitrag {date.today().year + 1}', 'amount': 3000}],
                                  f'{date.today().year + 1}-01-15', today, year=date.today().year + 1,
                                  member_number='M-0001', number='B-0000-00000')
    return rechnung_pdf.draft('normal', cfg, 'Max Mustermann', 'Musterweg 1\n20000 Hamburg',
                              [{'description': 'Teilnahme Sommerfest', 'amount': 2500}], today, today,
                              member_number='M-0001', number='R-0000-00000')


def send_test(cfg, inv):
    """Schickt die Nachricht zu einer Rechnung als Test an die eigene Absenderadresse."""
    try:
        msg = message(cfg, inv, zugferd.pdf(inv)[0], cfg['mail_from'], test=True)   # wie im Versand: E-Rechnung, wenn möglich
        send_one(cfg, msg)
    except Exception as e:
        raise ValueError(friendly(e))
    return cfg['mail_from']


# ---------------------------------------------------------------- Versandauftrag

def status():
    with _job_lock:
        job = dict(_job)
        job['errors'] = list(_job.get('errors', []))
        job['einfach'] = dict(_job.get('einfach', {}))
        return job


def busy():
    with _job_lock:
        return _job.get('state') == 'running'


def paid_amount(store, iid):
    return store.db.execute("SELECT COALESCE(SUM(p.amount),0) FROM payments p JOIN bank b ON b.id=p.bank_id "
                            "WHERE p.invoice_id=? AND b.state='booked'", (iid,)).fetchone()[0]


def rechnung_datei(store, iid):
    """Eine Rechnung als PDF wie beim Download (E-Rechnung, wenn vollständig; mit offenem Betrag) → (PDF, Dateiname).
    Einziger Weg für `/api/invoice.pdf` und den Beleg am Kontoumsatz (ab 0.66)."""
    inv = rechnung_pdf.invoice_data(store, iid)
    inv['paid'] = paid_amount(store, iid)
    return zugferd.pdf(inv)[0], rechnung_pdf.filename(inv)


def plan(store, ids, resend=False):
    """Welche Rechnungen werden versendet, welche übersprungen (mit Grund).

    resend=True erlaubt nur erneutes Senden bereits versendeter (oder unklar zugestellter) Rechnungen;
    stornierte, bezahlte, beitragsfreie und Pilotrechnungen werden nie per E-Mail verschickt."""
    send, skipped = [], []
    for iid in dict.fromkeys(int(i) for i in ids):
        inv = store.db.execute('SELECT * FROM invoices WHERE id=?', (iid,)).fetchone()
        if not inv:
            raise ValueError('Rechnung nicht gefunden.')
        inv = dict(inv)
        try:
            to = email_address(recipient_address(store, inv))
            invalid = False
        except ValueError:
            to, invalid = '', True
        last = store.db.execute("SELECT status FROM mailings WHERE invoice_id=? AND kind='invoice' ORDER BY time DESC,id DESC LIMIT 1", (iid,)).fetchone()
        sent = store.db.execute("SELECT 1 FROM mailings WHERE invoice_id=? AND kind='invoice' AND status='sent'", (iid,)).fetchone()
        pilot = json.loads(inv['snapshot']).get('pilot')
        paid = paid_amount(store, iid)
        reason = ('storniert' if inv['status'] != 'issued'
                  else 'Pilotrechnung aus einer Vorversion' if pilot
                  else 'Betrag 0 €' if inv['total'] <= 0
                  else 'bereits bezahlt' if paid >= inv['total']
                  else 'ungültige E-Mail-Adresse' if invalid
                  else 'keine E-Mail-Adresse' if not to
                  else 'Zustellung unklar – erst im Postfach prüfen' if last and last['status'] == 'unknown' and not resend
                  else 'bereits versendet' if sent and not resend
                  else None)
        if reason:
            skipped.append({'id': iid, 'number': inv['number'], 'reason': reason})
        else:
            send.append({'id': iid, 'number': inv['number'], 'to': to, 'paid': paid})
    return send, skipped


def reminder_terms(cfg, level, today=None):
    """Angaben einer Zahlungserinnerung: laufende Nummer und neue Frist (heute + Frist laut Stammdaten)."""
    today = date.fromisoformat(today) if today else date.today()
    return {'level': level, 'deadline': (today + timedelta(days=int(cfg['reminder_terms']))).isoformat()}


def reminders(store, ids=None, resend=False, today=None):
    """Überfällige offene Rechnungen mit Erinnerungsstand; reason None = Erinnerung kann jetzt raus.

    ids=None: alle überfälligen offenen Rechnungen (Übersicht). resend=True übergeht nur „letzte Erinnerung zu
    kurz her“, „Zustellung unklar“ und „Rechnung nie versendet“ – nie bezahlte, stornierte oder im
    Kontoauszug vermutlich schon bezahlte Rechnungen. Als Versuch zählt auch eine unklar zugestellte Nachricht."""
    import lastschrift
    import verbindlichkeiten
    cfg, today = store.config(), today or date.today().isoformat()
    after, gap = int(cfg['reminder_after']), int(cfg['reminder_gap'])
    incoming = verbindlichkeiten.incoming_hint(store)
    if ids is None:
        rows = store.rows("SELECT * FROM invoices WHERE status='issued' AND total>0 AND due<? ORDER BY due,id", (today,))
    else:
        rows = []
        for iid in dict.fromkeys(int(i) for i in ids):
            row = store.db.execute('SELECT * FROM invoices WHERE id=?', (iid,)).fetchone()
            if not row:
                raise ValueError('Rechnung nicht gefunden.')
            rows.append(dict(row))
    out = []
    for inv in rows:
        paid = paid_amount(store, inv['id'])
        if ids is None and paid >= inv['total']:
            continue
        try:
            to, invalid = email_address(recipient_address(store, inv)), False
        except ValueError:
            to, invalid = '', True
        tried = store.rows("SELECT time,status FROM mailings WHERE invoice_id=? AND kind='reminder' AND status IN ('sent','unknown') ORDER BY id", (inv['id'],))
        last_sent = tried[-1]['time'][:10] if tried else None
        mailed = store.db.execute("SELECT MAX(time) FROM mailings WHERE invoice_id=? AND kind='invoice' AND status IN ('sent','unknown')",
                                  (inv['id'],)).fetchone()[0]
        debit = lastschrift.info(store, inv, today)  # gilt die Lastschrift nicht mehr, wird normal erinnert (Überweisung, neue Frist)
        due = (debit or {}).get('pay_by') or inv['due']
        # frühestens nach Fälligkeit bzw. nach (verspätetem) Rechnungsversand + Wartezeit
        start = max(due, mailed[:10]) if mailed else due
        earliest = (date.fromisoformat(start) + timedelta(days=after)).isoformat()
        next_after_gap = (date.fromisoformat(last_sent) + timedelta(days=gap)).isoformat() if last_sent else None
        open_ = inv['total'] - paid
        reason = ('storniert' if inv['status'] != 'issued'
                  else 'Pilotrechnung aus einer Vorversion' if json.loads(inv['snapshot']).get('pilot')
                  else 'Betrag 0 €' if inv['total'] <= 0
                  else 'bereits bezahlt' if paid >= inv['total']
                  else f"wird per SEPA-Lastschrift eingezogen (angekündigt zum {german_date(debit['announced'])})" if debit and debit['state'] == 'pending'
                  else ('Lastschrift noch nicht eingereicht – erst die Lastschriftdatei erstellen' if debit['state'] == 'ready' else debit['reason'])
                  if debit and debit['active']
                  else incoming(inv, open_) if incoming(inv, open_)
                  else f'noch nicht lange genug überfällig (Erinnerung ab {german_date(earliest)})' if today < earliest
                  else 'ungültige E-Mail-Adresse' if invalid
                  else 'keine E-Mail-Adresse – Erinnerung per Post' if not to
                  else 'Rechnung wurde nie versendet – erst die Rechnung senden' if not mailed and not resend
                  else 'Zustellung der letzten Erinnerung unklar – erst im Postfach prüfen' if tried and tried[-1]['status'] == 'unknown' and not resend
                  else f'letzte Erinnerung am {german_date(last_sent)} (nächste ab {german_date(next_after_gap)})' if next_after_gap and today < next_after_gap and not resend
                  else None)
        out.append({'id': inv['id'], 'number': inv['number'], 'recipient': inv['recipient'], 'to': to, 'kind': inv['kind'],
                    'total': inv['total'], 'paid': paid, 'open': open_, 'due': due, 'mailed': mailed[:10] if mailed else None,
                    'overdue': (date.fromisoformat(today) - date.fromisoformat(due)).days,
                    'level': len(tried) + 1, 'last_reminder': last_sent, 'reason': reason})
    return out


def start(db_path, ids, actor, resend=False, kind='invoice'):
    from core import Store
    if kind not in ('invoice', 'reminder', sepahinweis.KIND):
        raise ValueError('Unbekannte Versandart.')
    store = Store(db_path)
    try:
        cfg = store.config()
        if not cfg.get('mail_from'):
            raise ValueError('Absenderadresse in den Stammdaten (E-Mail-Versand) hinterlegen.')
        password = password_for(cfg)
        if not password:
            raise ValueError('Passwort des E-Mail-Kontos fehlt – in den Stammdaten unter „E-Mail-Versand“ eingeben.')
        if kind == 'reminder':
            checked = reminders(store, ids, resend)
            items = [{'id': r['id'], 'number': r['number'], 'to': r['to'], 'paid': r['paid'], 'level': r['level']} for r in checked if not r['reason']]
            skipped = [{'id': r['id'], 'number': r['number'], 'reason': r['reason']} for r in checked if r['reason']]
        elif kind == sepahinweis.KIND:   # Hinweis an Lastschriftzahler (0.77): ids sind Mitglieder
            checked = sepahinweis.empfaenger(store, [int(i) for i in ids], resend)
            items = [{'id': r['id'], 'number': f"{r['name']} ({r['number']})", 'to': r['to']} for r in checked if not r['reason']]
            skipped = [{'id': r['id'], 'number': f"{r['name']} ({r['number']})", 'reason': r['reason']} for r in checked if r['reason']]
        else:
            items, skipped = plan(store, ids, resend)
    finally:
        store.db.close()
    if not items:
        reasons = sorted({s['reason'] for s in skipped})
        what = {'reminder': 'Zahlungserinnerungen', sepahinweis.KIND: 'Empfänger'}.get(kind, 'Rechnungen')
        raise ValueError(f'Keine versendbaren {what} ausgewählt' + (' (' + ', '.join(reasons) + ').' if reasons else '.'))
    global _thread
    with _job_lock:
        if _job.get('state') == 'running':
            raise ValueError('Es läuft bereits ein Versand.')
        store = Store(db_path)   # Notfall frisch lesen: ein cancel() während der Vorbereitung ginge mit _cancel.clear() verloren
        try:
            if _notfall(store.db):
                raise ValueError('Notfallmodus: Der E-Mail-Versand ist angehalten.')
        finally:
            store.db.close()
        _cancel.clear()
        _job.clear()
        _job.update(state='running', kind=kind, total=len(items), done=0, sent=0, failed=0, unknown=0, current='', errors=[], einfach={},
                    skipped=skipped, started=datetime.now().isoformat(timespec='seconds'), finished=None, actor=actor)
        _thread = threading.Thread(target=_run, args=(db_path, items, cfg, password, actor, kind, resend), daemon=True)
        _thread.start()
    return status()


def cancel():
    _cancel.set()


def _notfall(db):
    return (sicherheit.sperre(db) or {}).get('art') == 'notfall'


def _log(store, iid, to, subject, outcome, error, message_id, actor, kind='invoice', erechnung=None):
    """Protokolliert eine Nachricht; bei gesperrter Datenbank einige Male erneut versuchen.
    erechnung: '' = Anhang war eine E-Rechnung, sonst der Grund für die normale PDF (None = nicht erfasst, z. B. Erinnerung)."""
    for attempt in range(6):
        try:
            if kind == sepahinweis.KIND:   # iid ist hier das Mitglied
                sepahinweis.log(store, iid, to, subject, outcome, error, message_id, actor)
                return True
            with store.db:
                store.db.execute('INSERT INTO mailings(invoice_id,time,recipient,subject,status,error,message_id,actor,kind,erechnung) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                 (iid, datetime.now().isoformat(timespec='seconds'), to, subject, outcome, error, message_id, actor, kind, erechnung))
            return True
        except Exception:
            time.sleep(1 + attempt)
    return False


def _recheck(store, item, kind, resend):
    """Unmittelbar vor dem Senden erneut prüfen (Zahlung verbucht, storniert, Zahlungseingang importiert …).
    Liefert den Grund zum Überspringen oder None; Empfänger und Betrag (bei Erinnerungen auch die Stufe) aus dieser Prüfung."""
    if kind == sepahinweis.KIND:
        r = sepahinweis.empfaenger(store, [item['id']], resend)
        if r:
            item.update(to=r[0]['to'], member=r[0])
        return r[0]['reason'] if r else 'zahlt nicht mehr per Lastschrift'
    if kind == 'reminder':
        r = reminders(store, [item['id']], resend)[0]
        item.update(level=r['level'], paid=r['paid'], to=r['to'])
        return r['reason']
    send, skipped = plan(store, [item['id']], resend)
    if send:
        item.update(paid=send[0]['paid'], to=send[0]['to'])
    return skipped[0]['reason'] if skipped else None


def _run(db_path, items, cfg, password, actor, kind='invoice', resend=False):
    from core import Store
    store, smtp, final, lost = None, None, 'done', 0
    pause = int(cfg.get('mail_pause') or 0)
    try:
        store = Store(db_path)
        for n, item in enumerate(items):
            if _cancel.is_set():
                final = 'cancelled'
                break
            with _job_lock:
                _job['current'] = f"{item['number']} an {item['to']}"
            subject, outcome, error, msgid, stop, einfach, erechnung = item['number'], 'failed', None, None, False, None, None
            try:
                if _notfall(store.db):   # der gespeicherte Notfall entscheidet, nicht nur _cancel (start() setzt es zurück)
                    final = 'cancelled'
                    break
                reason = _recheck(store, item, kind, resend)
                cfg = {**cfg, **{k: v for k, v in store.config().items() if k in ('mail_bcc', 'mail_reply_to', 'mail_from_name')}}   # wie jetzt eingestellt
            except Exception:
                reason = 'konnte vor dem Senden nicht geprüft werden'
            if reason:
                with _job_lock:
                    _job['done'] += 1
                    _job['skipped'].append({'id': item['id'], 'number': item['number'], 'reason': reason})
                continue
            try:
                if kind == sepahinweis.KIND:   # Hinweis an Lastschriftzahler: ohne Rechnung und Anhang
                    msg = sepahinweis.message(cfg, item['member'], item['to'])
                else:
                    inv = rechnung_pdf.invoice_data(store, item['id'])
                    inv['email'], inv['paid'] = item['to'], item['paid']
                    if kind == 'reminder':
                        inv['reminder'] = reminder_terms(cfg, item['level'])
                    # Rechnung mit offenem Betrag und Frist – als E-Rechnung, sonst die bisherige PDF mit Grund; Erinnerungen bleiben normale PDF
                    datei, einfach = (rechnung_pdf.render([inv]), None) if kind == 'reminder' else zugferd.pdf(inv)
                    erechnung = None if kind == 'reminder' else einfach or ''   # je Nachricht festhalten (mailings.erechnung)
                    msg = message(cfg, inv, datei, item['to'])
                subject, msgid = msg['Subject'], msg['Message-ID']
            except Exception as e:  # Fehler beim Erstellen betreffen nur diese Rechnung
                error = friendly(e)
            if error is None:
                try:
                    if not alive(smtp):
                        smtp = connect(cfg, password)
                    deliver(smtp, msg, item['to'])
                    outcome, lost = 'sent', 0
                except Uncertain as e:
                    outcome, error, smtp = 'unknown', friendly(e), None
                except (smtplib.SMTPAuthenticationError, smtplib.SMTPSenderRefused, ssl.SSLError, ValueError) as e:
                    error, stop = friendly(e), True  # Konto- oder Einstellungsfehler: jede weitere E-Mail scheitert ebenso
                except (ConnectionLost, smtplib.SMTPServerDisconnected, OSError) as e:
                    error, smtp, lost = friendly(e), None, lost + 1
                    stop = lost >= 2  # zweimal hintereinander keine Verbindung → anhalten
                except Exception as e:
                    error, stop = friendly(e), vorlaeufig(e)   # Versandlimit: anhalten statt jede weitere E-Mail scheitern zu lassen
            logged = _log(store, item['id'], item['to'], subject, outcome, error, msgid, actor, kind, erechnung)
            with _job_lock:
                _job['done'] += 1
                _job[{'sent': 'sent', 'unknown': 'unknown'}.get(outcome, 'failed')] += 1
                if error:
                    _job['errors'].append({'id': item['id'], 'number': item['number'], 'to': item['to'], 'error': error})
                if einfach and outcome == 'sent' and cfg.get('erechnung') == 'yes':   # ungewollt ohne E-Rechnung versendet: Grund → Anzahl
                    _job['einfach'][einfach] = _job['einfach'].get(einfach, 0) + 1
                if not logged:
                    _job['errors'].append({'id': item['id'], 'number': item['number'], 'to': item['to'],
                                           'error': f"Ergebnis ({'versendet' if outcome == 'sent' else outcome}) konnte nicht protokolliert werden – nicht erneut senden, erst prüfen."})
            if stop or not logged:
                final = 'aborted'
                break
            if n < len(items) - 1 and pause:
                _cancel.wait(pause)
    except Exception:
        final = 'aborted'
        with _job_lock:
            _job['errors'].append({'id': None, 'number': '–', 'to': '', 'error': 'Unerwarteter Fehler – Versand angehalten.'})
    finally:
        if smtp is not None:
            try:
                smtp.quit()
            except Exception:
                pass
        with _job_lock:
            _job.update(state=final, current='', finished=datetime.now().isoformat(timespec='seconds'))
            summary = {k: _job[k] for k in ('total', 'sent', 'failed', 'unknown')}
        if store is not None:
            try:
                with store.db:
                    store.audit(actor, {'reminder': 'Zahlungserinnerungen per E-Mail versendet', sepahinweis.KIND: 'Hinweis an Lastschriftzahler versendet'}
                                .get(kind, 'Rechnungen per E-Mail versendet'),
                                {**summary, 'state': final})
            except Exception:
                pass
            store.db.close()


def stop_and_wait(seconds=40):
    """Beim Beenden: laufenden Versand abbrechen und auf die aktuelle E-Mail warten."""
    cancel()
    thread = _thread
    if thread is not None:
        thread.join(seconds)
    return not busy()
