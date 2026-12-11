#!/usr/bin/env bash
# JU Hamburg Finanzen – Update des Servers aus dem Git-Repository (z. B. privates Repository bei GitHub).
#
# Aufruf über den Verwaltungsbefehl:
#   sudo ju-finanzen aktualisieren              neueste freigegebene Version holen und installieren
#   sudo ju-finanzen aktualisieren 0.34         genau diese Version
#   sudo ju-finanzen aktualisieren --pruefen    nur zeigen, welche Version es gäbe (installiert nichts)
# Nachts um 04:00 (ab 0.72, Zeitgeber ju-finanzen-aktualisieren.timer, Schalter PROGRAMM_UPDATES in haertung.conf):
#   aktualisieren.sh --nachts                   wie ohne Angabe, lässt aber liegen: Versionen mit Handarbeit (server/HANDARBEIT),
#                                               eine Version, von der „install.sh --zurueck“ zurückschaltete, und eine,
#                                               deren Installation scheiterte – bis eine neuere freigegeben ist
#
# Die Quelle ist ein Git-Checkout unter /opt/ju-finanzen/quelle (Einrichtung: SERVER.md, „Direkt aus GitHub“).
# Installiert werden nur freigegebene Versionen: ein Tag „v<Version>“ auf dem Zweig main, der genauso im Repository
# steht und dessen app.py genau diese Version nennt – nie der bloße Entwicklungsstand. Installation, Selbsttest und
# automatisches Zurückschalten übernimmt server/install.sh der neuen Version; die Daten bleiben unverändert.
# Jeder Lauf hält sein Ergebnis für den Statusbericht fest: /opt/ju-finanzen/update-ergebnis (nur Wörter und Versionen).
set -euo pipefail

SOURCE=/opt/ju-finanzen/quelle
CHECK=0; INSTALL=1; WANT=""; ART=hand
APP_ROOT=""; CURRENT=""; TARGET=""
PHASE=""   # Art eines Fehlers fürs Ergebnis: gestoppt, abruf, fehlgeschlagen – leer: nichts festhalten

say()  { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
die()  { printf '\nFEHLER: %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --pruefen) CHECK=1 ;;
    --quelle) shift; SOURCE="${1:-}"; [ -n "$SOURCE" ] || die "--quelle braucht einen Ordner" ;;
    --ohne-installation) INSTALL=0 ;;   # nur für Tests: Stand holen und prüfen, install.sh nicht aufrufen
    --nachts) ART=nachts ;;
    -h|--help) sed -n '2,17p' "$0"; exit 0 ;;
    -*) die "Unbekannte Option: $1 (Hilfe: --help)" ;;
    *) [ -z "$WANT" ] || die "Bitte nur eine Version angeben."
       WANT="${1#v}"; [[ "$WANT" =~ ^[0-9]+(\.[0-9]+)+$ ]] || die "Ungültige Version: $1 (Beispiel: 0.34)" ;;
  esac
  shift
done
[ -z "$WANT" ] || [ "$ART" = hand ] || die "--nachts installiert immer die neueste freigegebene Version – ohne Versionsangabe."

# Ergebnis für den Statusbericht (server/haertung/serverschutz.py) – ein Lauf mit --pruefen hält nichts fest
ergebnis() {   # ERGEBNIS [GRUND]
  if [ "$CHECK" -eq 1 ] || [ -z "$APP_ROOT" ]; then return 0; fi
  { printf 'zeit=%s\nart=%s\nergebnis=%s\nvon=%s\nauf=%s\ngrund=%s\n' "$(date -Is)" "$ART" "$1" "$CURRENT" "$TARGET" "${2:-}" \
      > "$APP_ROOT/update-ergebnis.neu" && mv -f "$APP_ROOT/update-ergebnis.neu" "$APP_ROOT/update-ergebnis"; } 2>/dev/null || true
}
am_ende() { local rc=$?; if [ "$rc" -ne 0 ] && [ -n "$PHASE" ]; then ergebnis "$PHASE"; fi; }
trap am_ende EXIT

command -v git >/dev/null 2>&1 || die "git fehlt (sudo apt install git)."
SOURCE="$(cd "$SOURCE" 2>/dev/null && pwd)" || die "Ordner der Quelle nicht gefunden. Einrichtung: SERVER.md, Abschnitt „Direkt aus GitHub“."
APP_ROOT="$(dirname "$SOURCE")"   # die Quelle liegt neben der Installation: /opt/ju-finanzen/quelle und /opt/ju-finanzen/current
[ -d "$SOURCE/.git" ] && [ -f "$SOURCE/app.py" ] && [ -f "$SOURCE/server/install.sh" ] \
  || die "$SOURCE ist kein Checkout des Programms. Einrichtung: SERVER.md, Abschnitt „Direkt aus GitHub“."
if [ "$CHECK" -eq 0 ] && [ "$INSTALL" -eq 1 ]; then [ "$(id -u)" -eq 0 ] || die "Bitte mit sudo ausführen: sudo ju-finanzen aktualisieren"; fi
PHASE=gestoppt
if [ "$CHECK" -eq 0 ] && [ "$INSTALL" -eq 1 ]; then
  # root führt gleich install.sh aus diesem Ordner aus – nichts darin darf jemand anderem gehören oder für andere schreibbar sein
  [ -z "$(find "$SOURCE" \( ! -user root -o -perm /022 \) ! -type l -print -quit)" ] \
    || die "In $SOURCE gehört etwas nicht root oder ist für andere schreibbar – abgebrochen. Ansehen: sudo find $SOURCE \\( ! -user root -o -perm /022 \\) ! -type l"
  # nie zwei Updates zugleich (nachts und von Hand) – die Sperrdatei liegt in /run (nur root)
  exec 9> /run/ju-finanzen-aktualisieren.lock
  flock -n 9 || { PHASE=""; die "Ein anderes Update läuft gerade – bitte warten und dann erneut aufrufen."; }
fi

# keine Hooks aus dem Checkout ausführen; Meldungen von git immer englisch (werden unten ausgewertet)
g() { LC_ALL=C git -C "$SOURCE" -c core.hooksPath=/dev/null "$@"; }
version_in() { [ -f "$1" ] || return 0; sed -n "s/^VERSION='\(.*\)'.*/\1/p" "$1" | head -n 1; }
newer() { [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n 1)" = "$2" ]; }   # ist $2 neuer als $1?
# Handarbeit nach einem Update: server/HANDARBEIT im freigegebenen Stand, Zeilen „<Version> <was zu tun ist>“. Es zählen alle
# Versionen nach der aktiven bis zur neuen – auch die, die ein Update überspringt.
handarbeit() {
  local v text
  { g show "$COMMIT:server/HANDARBEIT" 2>/dev/null || true; } | while read -r v text; do
    [[ "$v" =~ ^[0-9]+(\.[0-9]+)+$ ]] || continue
    if newer "$CURRENT" "$v" && ! newer "$TARGET" "$v"; then printf '%s %s\n' "$v" "$text"; fi
  done
}

# auch zusätzliche (unversionierte oder ignorierte) Dateien zählen: install.sh würde sie mitkopieren
[ -z "$(g status --porcelain --ignored)" ] \
  || die "In $SOURCE wurden Dateien von Hand geändert oder hinzugefügt – abgebrochen. Ansehen: git -C $SOURCE status --ignored"

INSTALLED="$(version_in "$APP_ROOT/current/app.py")"
CURRENT="${INSTALLED:-$(version_in "$SOURCE/app.py")}"
[ -n "$CURRENT" ] || die "Aktuelle Version nicht gefunden."

say "Freigegebene Versionen holen"
g remote get-url origin >/dev/null 2>&1 || die "In $SOURCE ist kein Repository als „origin“ eingetragen. Einrichtung: SERVER.md, Abschnitt „Direkt aus GitHub“."
PHASE=abruf
# ohne --force: ein nachträglich versetzter Tag ist ein Fehler, kein Update
if ! FETCH_ERROR="$(g fetch --tags origin 2>&1)"; then   # ohne --quiet: sonst fehlt der Grund
  case "$FETCH_ERROR" in
    *"would clobber existing tag"*)
      PHASE=gestoppt
      die "Eine freigegebene Version (Tag) wurde im Repository nachträglich verändert – nichts installiert. Bitte klären, wer den Tag versetzt hat; im Repository den Tag auf den alten Stand zurücksetzen (nie mit --force holen). Ansehen: git -C $SOURCE fetch --tags origin" ;;
    *) die "Abruf fehlgeschlagen: Das Repository ist nicht erreichbar (Netz oder Zugangsschlüssel). Ansehen: git -C $SOURCE fetch --tags origin" ;;
  esac
fi

# Es zählen nur Tags, die jetzt im Repository stehen – eine dort zurückgezogene Freigabe gilt nicht mehr
REMOTE="$(g ls-remote --tags origin 'v*')" || die "Abruf der freigegebenen Versionen fehlgeschlagen (Netz oder Zugangsschlüssel)."
PHASE=gestoppt
TAGS="$(printf '%s\n' "$REMOTE" | sed -n 's#^[0-9a-f]*[[:space:]]*refs/tags/v\([0-9][0-9.]*\)$#\1#p' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V || true)"
[ -n "$TAGS" ] || die "Im Repository gibt es keine freigegebene Version (Tag v<Version>)."
LATEST="$(printf '%s\n' "$TAGS" | tail -n 1)"
TARGET="${WANT:-$LATEST}"
printf '%s\n' "$TAGS" | grep -qxF -- "$TARGET" || die "Version $TARGET gibt es nicht. Neueste freigegebene Version: $LATEST"

info "installiert: $CURRENT      neueste freigegebene Version: $LATEST"
if [ "$TARGET" = "$CURRENT" ]; then
  info "Version $CURRENT ist bereits aktiv – nichts zu tun."
  PHASE=""; ergebnis aktuell
  exit 0
fi
newer "$CURRENT" "$TARGET" \
  || die "Version $TARGET ist älter als die aktive $CURRENT. Zurück zur vorherigen Version: sudo $APP_ROOT/current/server/install.sh --zurueck"

COMMIT="$(g rev-parse --verify --quiet "refs/tags/v$TARGET^{commit}")" || die "Tag v$TARGET lässt sich nicht lesen."
# der geholte Tag muss derselbe sein wie im Repository (bei Tags mit Beschreibung zählt der Commit dahinter)
REMOTE_COMMIT="$(printf '%s\n' "$REMOTE" | awk -v tag="refs/tags/v$TARGET" '$2 == tag "^{}" { peeled = $1 } $2 == tag { plain = $1 } END { print (peeled != "" ? peeled : plain) }')"
[ "$REMOTE_COMMIT" = "$COMMIT" ] || die "Tag v$TARGET stimmt nicht mit dem Repository überein – nichts installiert."
# freigegeben wird nur, was auf main liegt (dort gelten Pull Request und Tests): ein Stand von main selbst (erste Eltern),
# kein Zwischenstand eines zusammengeführten Zweigs. grep ohne -q: sonst bricht rev-list unter pipefail ab (SIGPIPE)
g rev-parse --verify --quiet refs/remotes/origin/main >/dev/null || die "Im Repository fehlt der Zweig main."
g rev-list --first-parent refs/remotes/origin/main | grep -xF -- "$COMMIT" >/dev/null \
  || die "Tag v$TARGET liegt nicht auf dem Zweig main – nichts installiert."
info "neu: $TARGET (Stand ${COMMIT:0:12})"
HAND="$(handarbeit)"
if [ -n "$HAND" ]; then
  info "Nach dem Update von Hand nötig (server/HANDARBEIT):"
  while read -r v text; do info "  $v: $text"; done <<< "$HAND"
fi
if [ "$CHECK" -eq 1 ]; then
  info "Nur Prüfung (--pruefen): nichts installiert. Installieren: sudo ju-finanzen aktualisieren"
  exit 0
fi
if [ "$ART" = nachts ]; then
  # angehalten nach „install.sh --zurueck“ oder einer gescheiterten Installation: erst eine neuere Version wieder nachts
  HALT=""; HALT_GRUND=""
  if [ -f "$APP_ROOT/nachts-angehalten" ]; then read -r HALT HALT_GRUND < "$APP_ROOT/nachts-angehalten" || true; fi
  if [[ "$HALT" =~ ^[0-9]+(\.[0-9]+)+$ ]] && ! newer "$HALT" "$TARGET"; then
    [ "$HALT_GRUND" = fehlgeschlagen ] || HALT_GRUND=zurueck
    info "Nachts angehalten bei $HALT ($HALT_GRUND) – erst eine neuere Version wird nachts installiert. Von Hand: sudo ju-finanzen aktualisieren"
    PHASE=""; TARGET="$HALT"; ergebnis angehalten "$HALT_GRUND"
    exit 0
  fi
  if [ -n "$HAND" ]; then
    info "Nachts nicht installiert, weil Handarbeit nötig ist. Von Hand: sudo ju-finanzen aktualisieren"
    PHASE=""; ergebnis handarbeit
    exit 0
  fi
fi

PREVIOUS="$(g rev-parse HEAD)"
back() { g checkout --quiet --detach "$PREVIOUS" 2>/dev/null || true; }
g checkout --quiet --detach "$COMMIT" || die "Stand $TARGET lässt sich nicht bereitstellen."
FOUND="$(version_in "$SOURCE/app.py")"
if [ "$FOUND" != "$TARGET" ]; then
  back
  die "Tag v$TARGET enthält Programmversion „${FOUND:-unbekannt}“ – passt nicht zusammen, nichts installiert."
fi
if [ "$INSTALL" -eq 0 ]; then
  info "Stand $TARGET bereitgestellt (ohne Installation)."
  exit 0
fi

say "Version $TARGET installieren"
PHASE=fehlgeschlagen
if ! "$SOURCE/server/install.sh"; then
  back
  printf '%s fehlgeschlagen\n' "$TARGET" > "$APP_ROOT/nachts-angehalten" 2>/dev/null || true
  die "Installation von $TARGET fehlgeschlagen – die bisherige Version $CURRENT läuft weiter. Nachts wird $TARGET nicht noch einmal versucht."
fi
PHASE=""
rm -f "$APP_ROOT/nachts-angehalten"
ergebnis installiert
if [ -n "$HAND" ]; then
  say "Jetzt noch von Hand (server/HANDARBEIT)"
  while read -r v text; do info "$v: $text"; done <<< "$HAND"
fi
