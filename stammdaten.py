"""Stammdaten (Einstellungen): erlaubte Felder, Standardwerte und Prüfung an einer Stelle.

Gespeichert wird in der Tabelle settings (Schlüssel/Wert). Fehlende Schlüssel liefern den
Standardwert aus DEFAULTS. Passwörter werden hier nie gespeichert (siehe geheimnis.py).
"""
import re

from datetime import date

from formate import money, iban_valid, iban_pretty, email_address, euro, german_date, iso
import beitragsjahre
import lastschrift

PLACEHOLDERS = {
    'vorname': 'Vorname des Empfängers',
    'name': 'vollständiger Name',
    'nummer': 'Rechnungsnummer',
    'betrag': 'Rechnungsbetrag',
    'faellig': 'Fälligkeitsdatum',
    'datum': 'Rechnungsdatum',
    'jahr': 'Beitragsjahr',
    'leistung': 'Leistungen (Positionen)',
    'mitgliedsnummer': 'Mitgliedsnummer',
    'iban': 'IBAN des Ausstellers',
    'absender': 'Absendername',
    'offen': 'offener Betrag',
    'neue_frist': 'neue Zahlungsfrist (Erinnerung)',
    'stufe': 'Nummer der Erinnerung (1, 2, …)',
    'einzug': 'Einzugsdatum (Lastschrift)',
    'konto': 'Konto des Mitglieds, gekürzt (Lastschrift)',
    'kontohinweis': 'Satz zur hinterlegten Kontoverbindung (Hinweis an Lastschriftzahler)',
    'angaben': 'Angaben zu Mitglied, Konto und Beitrag als eigener Absatz (Hinweis an Lastschriftzahler)',
    'mandat': 'Mandatsreferenz (Lastschrift)',
    'glaeubiger': 'Gläubiger-ID (Lastschrift)',
}

DEFAULTS = {
    # Verein und Bank
    'issuer': '', 'issuer_address': '', 'iban': '', 'bic': '', 'bank_name': '',
    'contact_email': '', 'contact_phone': '', 'website': '',
    'tax_note': '', 'invoice_ready': 'no',
    # E-Rechnung (ab 0.59, zugferd.py): Schalter; Steuernummer und/oder USt-IdNr. des Ausstellers; Umsatzsteuer normaler
    # Rechnungen: O = nicht steuerbar, E = steuerbefreit, leer = noch nicht entschieden (Beitragsrechnungen sind immer O)
    'erechnung': 'no', 'tax_number': '', 'vat_id': '', 'tax_category': '',
    # Buchhaltung: Konto für Eingangsrechnungen (fachlich zu bestätigen, Standard 1600)
    'liability_account': '1600', 'liability_name': 'Verbindlichkeiten (Eingangsrechnungen)',
    # SEPA-Lastschrift: Gläubiger-ID (Bundesbank), Präfix der Mandatsreferenz, Vorabankündigung in Tagen
    'creditor_id': '', 'sepa_prefix': 'JUHH', 'sepa_prenotice': '14',
    # Freigabe von Fremdrechnungen (Finanzordnung § 7 Abs. 4): über dieser Grenze Landesvorsitz + Landesschatzmeister
    'chair_name': '', 'treasurer_name': '', 'approval_limit': '50000',
    # Finanzrahmen der Kreisverbände (Finanzordnung §§ 2, 6): Buchungen ab diesem Tag zählen (ältere Jahre ohne Anteile)
    'fo_start': '2026-01-01',
    # Schalter (Verwaltung, ab 0.31): Beitragsanteil der Kreisverbände automatisch aus den gezahlten Beiträgen ab diesem Haushaltsjahr
    'kv_share_auto': 'no', 'kv_share_auto_from': '',
    # Karte (ab 0.32): Kartenhintergrund von OpenStreetMap laden (es gehen nur Kartenausschnitte ins Netz, keine Mitgliederdaten)
    'map_tiles': 'yes',
    'kenntnis_ohne': '', 'kenntnis_hoechstfrist': '0',   # ab 0.55: davon ausgenommene Angaben (Feldnamen mit Komma); Höchstfrist in Tagen für nie Abgehaktes (0 = keine)
    'kenntnis': 'yes', 'kenntnis_eigene': 'no',   # ab 0.54: Änderungen an Stammdaten zur Kenntnis nehmen; eigene Änderungen der Mitgliederverwaltung gelten als gesehen
    # Wahlberechtigung (ab 0.37, Satzung § 37, wahlrecht.py): auswerten ab diesem Jahr (2026 wird nicht ausgewertet, Entscheidung
    # Lennert Gust 19.11.2026); Stichtage der nächsten turnusmäßigen Wahlen (JJJJ-MM-TT, leer = Vorschlag des Programms)
    'wahlrecht_ab': '2027', 'wahl_beitrittsstichtag': '', 'wahl_beitragsstichtag': '',
    # Beiträge (Satzung § 49): Staffel nach Alter, anteilig im Eintrittsjahr
    'age_basis': 'jan1', 'dues_min_age': '14',   # Altersstichtag 01.01. (Entscheidung Lennert Gust 08.11.2026)
    'dues_young_max': '18', 'dues_young': '1000',
    'dues_mid_max': '21', 'dues_mid': '2000',
    'dues_old': '3000', 'dues_prorate': 'yes',
    # Zahlungsart der Mitgliederverwaltung (Spalte Zahler_Zahlungsart, ab 0.70): Rechnungszahler bekommen eine Beitragsrechnung; fehlt die Angabe
    # oder ist sie unbekannt: keine Rechnung, klären (Entscheidung Lennert Gust 10.12.2026). Ab 0.75 zieht die JU bei SEPA-Lastschrift selbst ein:
    # Rechnung mit Vorabankündigung, nur mit gültigem Mandat (Entscheidung Lennert Gust 11.12.2026)
    'zahlart_rechnung': 'R', 'zahlart_sepa': 'L', 'beitrag_ausfall': '0',
    # Zahlungsziele in Tagen ab Rechnungsdatum
    'dues_terms': '14', 'normal_terms': '14',
    # Zahlungserinnerung: frühestens so viele Tage nach Fälligkeit, Abstand zwischen Erinnerungen, neue Frist
    'reminder_after': '14', 'reminder_gap': '21', 'reminder_terms': '14',
    # E-Mail-Versand (Strato: SSL auf Port 465 oder STARTTLS auf 587)
    'mail_from_name': 'Junge Union Hamburg', 'mail_from': '', 'smtp_host': 'smtp.strato.de',
    'smtp_port': '465', 'smtp_security': 'ssl', 'smtp_user': '', 'mail_reply_to': '', 'mail_bcc': '',
    'mail_pause': '3',
    # Vorlagen
    'tpl_dues_subject': 'Deine Beitragsrechnung {jahr} – Junge Union Hamburg',
    'tpl_dues_body': (
        'Hallo {vorname},\n\n'
        'vielen Dank, dass du Mitglied der Jungen Union Hamburg bist! Im Anhang findest du deine '
        'Beitragsrechnung {nummer} für das Jahr {jahr} über {betrag}.\n\n'
        'Bitte überweise den Betrag bis zum {faellig} und gib als Verwendungszweck {nummer} an. '
        'Am schnellsten geht es mit dem QR-Code (GiroCode) auf der Rechnung.\n\n'
        'Bei Fragen antworte einfach auf diese E-Mail.\n\n'
        'Viele Grüße\n{absender}'),
    'tpl_normal_subject': 'Rechnung {nummer} – Junge Union Hamburg',
    'tpl_normal_body': (
        'Hallo {vorname},\n\n'
        'im Anhang findest du die Rechnung {nummer} über {betrag} für: {leistung}.\n\n'
        'Bitte überweise den Betrag bis zum {faellig} und gib als Verwendungszweck {nummer} an. '
        'Am schnellsten geht es mit dem QR-Code (GiroCode) auf der Rechnung.\n\n'
        'Viele Grüße\n{absender}'),
    'tpl_debit_body': (
        'Hallo {vorname},\n\n'
        'vielen Dank, dass du Mitglied der Jungen Union Hamburg bist! Im Anhang findest du deine '
        'Beitragsrechnung {nummer} für das Jahr {jahr} über {betrag}.\n\n'
        'Du musst nichts tun: Wir ziehen den Betrag am {einzug} per SEPA-Lastschrift von deinem Konto {konto} ein '
        '(Mandatsreferenz {mandat}, Gläubiger-ID {glaeubiger}). Bitte sorge für ausreichende Deckung.\n\n'
        'Bei Fragen antworte einfach auf diese E-Mail.\n\n'
        'Viele Grüße\n{absender}'),
    'tpl_reminder_subject': 'Zahlungserinnerung zur Rechnung {nummer} – Junge Union Hamburg',
    'tpl_reminder_body': (
        'Hallo {vorname},\n\n'
        'sicher ist es im Alltag untergegangen: Für die Rechnung {nummer} vom {datum} über {betrag} ist bei uns '
        'bisher kein vollständiger Zahlungseingang verbucht. Offen sind noch {offen}.\n\n'
        'Bitte überweise den offenen Betrag bis zum {neue_frist} und gib als Verwendungszweck {nummer} an. '
        'Die Rechnung hängt zur Sicherheit noch einmal an.\n\n'
        'Falls du in den letzten Tagen schon bezahlt hast, betrachte diese Erinnerung bitte als gegenstandslos – vielen Dank! '
        'Bei Fragen antworte einfach auf diese E-Mail.\n\n'
        'Viele Grüße\n{absender}'),
    # Hinweis an Lastschriftzahler (0.77, sepahinweis.py) – Wunsch Lennert Gust 11.12.2026
    'tpl_sepa_hinweis_subject': 'Dein Mitgliedsbeitrag per SEPA-Lastschrift – Junge Union Hamburg',
    'tpl_sepa_hinweis_body': (
        'Liebes Mitglied,\n\n'
        'laut unseren Unterlagen zahlst du deinen Mitgliedsbeitrag per SEPA-Lastschrift. Künftig ziehen wir als Junge Union Hamburg '
        'den Beitrag selbst ein. Vor jedem Einzug bekommst du von uns eine Beitragsrechnung, die Betrag und Einzugsdatum nennt. '
        'Bei uns sind folgende Angaben hinterlegt:\n\n'
        '{angaben}\n\n'
        'In Kürze stellen wir dir dafür ein neues SEPA-Lastschriftmandat zur Verfügung. Das bisher bestehende SEPA-Mandat verliert '
        'somit seine Wirkung und wird durch das neue ersetzt. Dadurch kann sich die Mandatsreferenznummer ändern, die Kontoverbindung, '
        'von der eingezogen wird, bleibt aber gleich.\n\n'
        '{kontohinweis}\n\n'
        'Ist bei dir eine Lastschrift fälschlicherweise hinterlegt und möchtest du lieber überweisen, gib uns bitte ebenfalls kurz '
        'Bescheid. Du erhältst dann eine reguläre Rechnung.\n\n'
        'Herzliche Grüße\n{absender}'),
    # {kontohinweis}: mit bzw. ohne hinterlegte Kontoverbindung (Vorgabe Lennert Gust 11.12.2026)
    'tpl_sepa_hinweis_konto': (
        'Bitte prüfe die oben genannte Kontoverbindung. Sollte diese nicht korrekt sein, gib uns bitte kurzfristig eine Rückmeldung. '
        'Der Einzug wird Anfang der dritten Januarwoche vorgenommen. Sollte ein abweichender Kontoinhaber vorhanden sein, bitten wir '
        'ebenfalls um den vollständigen Namen.'),
    'tpl_sepa_hinweis_ohne_konto': (
        'Bei uns ist noch keine Kontoverbindung hinterlegt, du hattest aber den Wunsch angegeben, am SEPA-Lastschriftverfahren '
        'teilzunehmen. Bitte teile uns kurzfristig deine IBAN mit. Der Einzug wird Anfang der dritten Januarwoche vorgenommen. '
        'Sollte ein abweichender Kontoinhaber vorhanden sein, bitten wir ebenfalls um den vollständigen Namen.'),
    'pdf_dues_text': ('vielen Dank für deine Mitgliedschaft in der Jungen Union Hamburg. '
                      'Für das Jahr {jahr} stellen wir dir deinen Mitgliedsbeitrag in Rechnung:'),
    'pdf_normal_text': 'wir stellen dir folgende Leistungen in Rechnung:',
}

# Angaben für die E-Rechnung – mit jeder Rechnung festgeschrieben, auch leer (zugferd.py liest nur dieses Abbild; fehlen die Schlüssel, ist die Rechnung von vor 0.59)
ERECHNUNG = ('tax_number', 'vat_id', 'tax_category', 'creditor_id')
TEXT_KEYS = {'issuer', 'issuer_address', 'bank_name', 'liability_name', 'chair_name', 'treasurer_name', 'contact_phone', 'website', 'tax_note', 'mail_from_name',
             'tpl_dues_subject', 'tpl_dues_body', 'tpl_normal_subject', 'tpl_normal_body',
             'tpl_reminder_subject', 'tpl_reminder_body', 'tpl_debit_body', 'pdf_dues_text', 'pdf_normal_text',
             'tpl_sepa_hinweis_subject', 'tpl_sepa_hinweis_body', 'tpl_sepa_hinweis_konto', 'tpl_sepa_hinweis_ohne_konto'}
TEMPLATE_KEYS = {'tpl_dues_subject', 'tpl_dues_body', 'tpl_normal_subject', 'tpl_normal_body',
                 'tpl_reminder_subject', 'tpl_reminder_body', 'tpl_debit_body', 'pdf_dues_text', 'pdf_normal_text',
             'tpl_sepa_hinweis_subject', 'tpl_sepa_hinweis_body', 'tpl_sepa_hinweis_konto', 'tpl_sepa_hinweis_ohne_konto'}
LOCAL_HOSTS = {'127.0.0.1', 'localhost'}
LOKALE_TESTS = False   # nur Tests mit tests/fake_smtp.py (und tests/ui_start.py) setzen das: Versand an LOCAL_HOSTS, auch unverschlüsselt – im Betrieb nie


def unknown_placeholders(text):
    return sorted(set(re.findall(r'\{(\w+)\}', text)) - set(PLACEHOLDERS))


def _days(value, label):
    s = str(value).strip()
    if not s.isdigit() or not 0 <= int(s) <= 365:
        raise ValueError(f'{label}: bitte eine Zahl von 0 bis 365 Tagen.')
    return str(int(s))


def _age(value, label):
    s = str(value).strip()
    if not s.isdigit() or not 0 < int(s) < 40:
        raise ValueError(f'{label}: bitte ein Alter in Jahren.')
    return str(int(s))


def _cents(value, label):
    cents = money(value)
    if cents < 0:
        raise ValueError(f'{label}: Betrag darf nicht negativ sein.')
    return str(cents)


def clean(data, current):
    """Prüft geänderte Felder; liefert {Schlüssel: Text}. current = bisherige Stammdaten (mit Standards)."""
    out = {}
    for key, value in data.items():
        if key not in DEFAULTS:
            continue
        v = str(value if value is not None else '').strip()
        if key in TEXT_KEYS:
            if key in TEMPLATE_KEYS:
                bad = unknown_placeholders(v)
                if bad:
                    raise ValueError('Unbekannte Platzhalter: ' + ', '.join('{' + b + '}' for b in bad))
                if key.endswith('_subject') and ('\n' in v or not v):
                    raise ValueError('Der Betreff muss einzeilig sein und darf nicht leer sein.')
            out[key] = v
        elif key == 'iban':
            if v and not iban_valid(v):
                raise ValueError('IBAN ist ungültig (Prüfziffer stimmt nicht).')
            out[key] = iban_pretty(v) if v else ''
        elif key == 'bic':
            if v and not re.fullmatch(r'[A-Z]{6}[A-Z0-9]{2}([A-Z0-9]{3})?', v.upper().replace(' ', '')):
                raise ValueError('BIC ist ungültig (8 oder 11 Zeichen).')
            out[key] = v.upper().replace(' ', '')
        elif key in ('contact_email', 'mail_from', 'mail_reply_to', 'mail_bcc'):
            out[key] = email_address(v)
        elif key == 'creditor_id':
            v = re.sub(r'\s+', '', v).upper()
            if v and not lastschrift.creditor_id_valid(v):
                raise ValueError('Gläubiger-Identifikationsnummer ist ungültig (Prüfziffer oder Aufbau, z. B. DE98ZZZ09999999999).')
            out[key] = v
        elif key == 'tax_number':
            if v and not (re.fullmatch(r'[\d /]+', v) and 10 <= len(re.sub(r'\D', '', v)) <= 13):
                raise ValueError('Steuernummer: 10 bis 13 Ziffern, z. B. 22/123/45678.')
            out[key] = v
        elif key == 'vat_id':
            v = re.sub(r'\s+', '', v).upper()
            if v and not re.fullmatch(r'DE\d{9}', v):
                raise ValueError('USt-IdNr.: DE und 9 Ziffern, z. B. DE123456789.')
            out[key] = v
        elif key == 'tax_category':
            if v not in ('', 'O', 'E'):
                raise ValueError('Umsatzsteuer normaler Rechnungen: nicht steuerbar oder steuerbefreit wählen.')
            out[key] = v
        elif key == 'sepa_prefix':
            if not re.fullmatch(r'[A-Za-z0-9]{1,10}', v):
                raise ValueError('Präfix der Mandatsreferenz: 1 bis 10 Buchstaben oder Ziffern.')
            out[key] = v
        elif key == 'sepa_prenotice':
            out[key] = _days(v, 'Vorabankündigung')
            if not 1 <= int(out[key]) <= 30:
                raise ValueError('Vorabankündigung: 1 bis 30 Tage (ohne Vereinbarung im Mandat 14 Tage).')
        elif key == 'liability_account':
            if not re.fullmatch(r'\d{3,6}', v):
                raise ValueError('Verbindlichkeitenkonto: bitte eine Kontonummer mit 3 bis 6 Ziffern.')
            out[key] = v
        elif key == 'smtp_user':
            if any(c in v for c in '\r\n'):
                raise ValueError('Ungültiger Benutzername.')
            out[key] = v
        elif key == 'smtp_host':
            if v and not re.fullmatch(r'[A-Za-z0-9.-]+', v):
                raise ValueError('Ungültiger Servername.')
            out[key] = v.lower()
        elif key == 'smtp_port':
            if not v.isdigit() or not 0 < int(v) < 65536:
                raise ValueError('Ungültiger Port.')
            out[key] = str(int(v))
        elif key == 'smtp_security':
            if v not in ('ssl', 'starttls', 'none'):
                raise ValueError('Verschlüsselung: SSL/TLS oder STARTTLS wählen.')
            out[key] = v
        elif key == 'mail_pause':
            if not v.isdigit() or int(v) > 60:
                raise ValueError('Pause zwischen E-Mails: 0 bis 60 Sekunden.')
            out[key] = str(int(v))
        elif key in ('dues_terms', 'normal_terms'):
            out[key] = _days(v, 'Zahlungsziel')
        elif key == 'beitrag_ausfall':   # Haushalt: Plan Mitgliedsbeiträge = Beitragssoll abzüglich dieser Quote (0.73)
            if not v.isdigit() or int(v) > 100:
                raise ValueError('Ausfallquote Mitgliedsbeiträge: ganze Prozent von 0 bis 100.')
            out[key] = str(int(v))
        elif key in ('reminder_after', 'reminder_gap', 'reminder_terms'):
            out[key] = _days(v, 'Zahlungserinnerung')
            if key == 'reminder_after' and int(out[key]) < 1:
                raise ValueError('Zahlungserinnerung: frühestens 1 Tag nach Fälligkeit.')
            if key != 'reminder_after' and int(out[key]) < 7:
                raise ValueError('Zahlungserinnerung: Abstand und neue Frist mindestens 7 Tage.')
        elif key in ('dues_min_age', 'dues_young_max', 'dues_mid_max'):
            out[key] = _age(v, 'Altersgrenze')
        elif key in ('dues_young', 'dues_mid', 'dues_old'):
            out[key] = _cents(v, 'Beitrag')
        elif key == 'approval_limit':
            out[key] = _cents(v, 'Freigabegrenze')
            if not 0 < int(out[key]) <= 50000:  # Finanzordnung § 7 Abs. 4: höher ist nicht zulässig, niedriger strenger
                raise ValueError('Freigabegrenze: über 0 € und höchstens 500,00 € (Finanzordnung § 7 Abs. 4).')
        elif key == 'fo_start':  # Haushaltsjahr (z. B. 2026) → 1. Januar dieses Jahres
            year = v[:4] if v[:4].isdigit() else ''
            if not year or not 2020 <= int(year) <= date.today().year + 1:
                raise ValueError('Beginn des KV-Finanzrahmens: ein Haushaltsjahr zwischen 2020 und dem nächsten Jahr.')
            out[key] = f'{year}-01-01'
        elif key == 'age_basis':
            if v not in ('', 'jan1', 'dec31'):
                raise ValueError('Ungültiger Altersstichtag.')
            out[key] = v
        elif key in ('invoice_ready', 'dues_prorate', 'kv_share_auto', 'map_tiles', 'kenntnis', 'kenntnis_eigene', 'erechnung'):
            out[key] = 'yes' if v in ('yes', 'true', 'on', '1') else 'no'
        elif key == 'kenntnis_ohne':   # Angaben, die nicht zur Kenntnis genommen werden (Feldnamen mit Komma)
            import kenntnis
            felder = {f for f in v.split(',') if f}
            if felder - set(kenntnis.FELDER):
                raise ValueError('Zur Kenntnis: unbekannte Angabe.')
            out[key] = ','.join(f for f in kenntnis.FELDER if f in felder)
        elif key in ('zahlart_rechnung', 'zahlart_sepa'):
            werte = zahlarten(v)
            if not werte or any(len(w) > 20 for w in werte):
                raise ValueError('Zahlungsart: mindestens einen Wert der Mitgliederverwaltung angeben (mehrere mit Komma, z. B. R).')
            out[key] = ', '.join(werte)
        elif key == 'kenntnis_hoechstfrist':
            import kenntnis
            if v not in kenntnis.HOECHSTFRISTEN:
                raise ValueError('Zur Kenntnis: Höchstfrist bitte aus der Liste wählen.')
            out[key] = v
        elif key == 'kv_share_auto_from':
            if v and not re.fullmatch(r'20\d\d', v):
                raise ValueError('Beitragsanteil automatisch: bitte das Haushaltsjahr wählen, ab dem der Schalter gilt.')
            out[key] = v
        elif key == 'wahlrecht_ab':
            if not (re.fullmatch(r'\d{4}', v) and 2026 <= int(v) <= 2100):
                raise ValueError('Wahlberechtigung auswerten ab: bitte ein Jahr von 2026 bis 2100 angeben (z. B. 2027).')
            out[key] = v
        elif key in ('wahl_beitrittsstichtag', 'wahl_beitragsstichtag'):
            try:
                out[key] = iso(v) if v else ''
            except ValueError:
                raise ValueError('Stichtag der Wahlberechtigung: Datum nicht erkannt.') from None
    merged = {**current, **out}
    if any(key.startswith('wahl_') for key in out):
        import wahlrecht
        wahlrecht.pruefe_einstellungen(merged)   # Paarprüfung gegen den heute geltenden Stichtag (überholte Werte sperren nichts)
    if not int(merged['dues_min_age']) <= int(merged['dues_young_max']) < int(merged['dues_mid_max']):
        raise ValueError('Altersgrenzen der Beitragsstaffel: Mindestalter ≤ erste Grenze < zweite Grenze.')
    if set(zahlarten(merged['zahlart_rechnung'])) & set(zahlarten(merged['zahlart_sepa'])):
        raise ValueError('Zahlungsart: ein Wert kann nicht zugleich Rechnung und SEPA-Lastschrift bedeuten.')
    if merged['kv_share_auto'] == 'yes' and not merged['kv_share_auto_from']:
        raise ValueError('Beitragsanteil automatisch: bitte das Haushaltsjahr wählen, ab dem der Schalter gilt.')
    if merged['smtp_security'] == 'none' and not (LOKALE_TESTS and merged['smtp_host'] in LOCAL_HOSTS):
        raise ValueError('Unverschlüsselter Versand ist nur für Tests auf diesem Rechner erlaubt.')
    if any(merged[k] != current.get(k) for k in ('smtp_host', 'smtp_port', 'smtp_security', 'smtp_user')):
        import geheimnis   # das Passwort gilt nur für das Ziel, für das es eingegeben wurde – nach einer Änderung neu eingeben
        for konto in {current.get('smtp_user'), merged['smtp_user']} - {None, ''}:
            geheimnis.forget(konto)
    return out


def zahlarten(text):
    """„R, l“ → ['R', 'L']: Werte der Spalte Zahler_Zahlungsart, groß geschrieben, ohne Doppelte."""
    return list(dict.fromkeys(w.upper() for w in re.split(r'[\s,;]+', text or '') if w))


def zahlweg(cfg, wert):
    """Zahlungsart eines Mitglieds → 'rechnung', 'sepa' oder None (unbekannt). Ohne Zahlungsart: Rechnung (ab 0.76, Entscheidung
    Lennert Gust 11.12.2026: „wo keine Zahlungsart hinterlegt ist greift rechnung“)."""
    wert = (wert or '').strip().upper()
    if not wert:
        return 'rechnung'
    return 'rechnung' if wert and wert in zahlarten(cfg['zahlart_rechnung']) else 'sepa' if wert and wert in zahlarten(cfg['zahlart_sepa']) else None


def dues_scale(cfg):
    """[(bis Alter, Cent), …, (None, Cent)] – letzte Stufe ohne Obergrenze."""
    return [(int(cfg['dues_young_max']), int(cfg['dues_young'])),
            (int(cfg['dues_mid_max']), int(cfg['dues_mid'])),
            (None, int(cfg['dues_old']))]


def first_name(inv):
    """Anrede: bei Mitgliedern der Vorname, sonst der vollständige Empfängername."""
    name = (inv.get('recipient') or '').strip()
    if inv.get('snap', {}).get('member_number') and name:
        return name.split()[0]
    return name


def invoice_values(inv, sender=None):
    """Werte für die Platzhalter aus einer Rechnung (siehe rechnung_pdf.invoice_data)."""
    snap = inv.get('snap', {})
    return {
        'vorname': first_name(inv),
        'name': inv.get('recipient', ''),
        'nummer': inv.get('number', ''),
        'betrag': euro(inv.get('total', 0)),
        'faellig': german_date(lastschrift.payable_by(inv)),  # entfallene Lastschrift: neue Frist statt vergangenem Einzugsdatum
        'datum': german_date(inv.get('issued')),
        'jahr': (beitragsjahre.text(inv) if inv.get('kind') == 'dues' else '') or str(inv.get('year') or (inv.get('issued') or '')[:4]),   # 2026/2027 (0.73)
        'leistung': ', '.join(l['description'] for l in inv.get('lines', [])) or 'Mitgliedsbeitrag',
        'mitgliedsnummer': snap.get('member_number') or '',
        'iban': snap.get('iban', ''),
        'absender': sender or snap.get('mail_from_name') or snap.get('issuer', ''),
        'offen': euro(inv.get('total', 0) - (inv.get('paid') or 0)),
        'neue_frist': german_date((inv.get('reminder') or {}).get('deadline') or inv.get('due')),
        'stufe': str((inv.get('reminder') or {}).get('level', '')),
        'einzug': german_date((snap.get('debit') or {}).get('date')),
        'konto': (snap.get('debit') or {}).get('iban', ''),
        'mandat': (snap.get('debit') or {}).get('mandate', ''),
        'glaeubiger': (snap.get('debit') or {}).get('creditor_id', ''),
    }


def fill(text, values):
    """Ersetzt {platzhalter}; Unbekanntes bleibt sichtbar stehen."""
    return re.sub(r'\{(\w+)\}', lambda m: str(values.get(m.group(1), m.group(0))), text or '')
