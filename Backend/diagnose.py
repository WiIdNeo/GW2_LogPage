#!/usr/bin/env python3
"""diagnose_logs.py - zeigt fuer jedes Log der letzten Tage, warum es auf der Website
erscheint oder fehlt.

    python3 diagnose_logs.py                 # letzte 2 Tage, DB/Log-Ordner aus config.toml
    python3 diagnose_logs.py --days 7
    python3 diagnose_logs.py --problems      # nur Logs mit Problem anzeigen
    python3 diagnose_logs.py --db raids.sqlite --log-dir ~/arcdps.cbtlogs

Zusaetzlich werden Log-Dateien aus dem Ordner gelistet, die gar nicht in der DB stehen
(Ordnerfilter, skip_name_patterns, doppelter Hash, EI-Fehler vor dem Eintrag ...).
Am besten aus Backend/ starten, damit relative Pfade in der config.toml stimmen.
"""
import argparse
import os
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:          # Python < 3.11
    tomllib = None

OK_TEXT = "sollte erscheinen (Whitelist pruefen)"

SQL = """
SELECT l.path, l.encounter_time, l.dps_status, l.wm_status,
  CASE
    WHEN l.dps_url IS NULL AND l.wm_url IS NULL THEN 'kein dps/wm-Link'
    WHEN l.boss_key IS NULL THEN 'boss_key fehlt (Metadaten)'
    WHEN b.key IS NULL THEN 'Boss nicht in boss-Tabelle'
    WHEN b.enabled = 0 THEN 'Boss nicht enabled'
    WHEN l.process_failed = 1 THEN 'process_failed'
    WHEN l.players_json IS NULL THEN 'players_json leer'
    WHEN a.file_hash IS NULL THEN 'in Liste, aber keine Analyse/Bewertungsseite'
    ELSE 'sollte erscheinen (Whitelist pruefen)'
  END AS grund
FROM log l
LEFT JOIN boss b ON b.key = l.boss_key
LEFT JOIN log_analysis a ON a.file_hash = l.file_hash AND a.data IS NOT NULL
WHERE l.created_at >= date('now', ?)
ORDER BY l.path;
"""

NAME_RE = re.compile(r"(\d{8})-(\d{6})")


def read_config(path):
    if tomllib is None or not Path(path).exists():
        return {}
    with open(path, "rb") as f:
        return tomllib.load(f)


def short(path, parts=2):
    return "/".join(Path(path).parts[-parts:])


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="SQLite-Datei (sonst db_path aus config.toml)")
    ap.add_argument("--log-dir", help="Log-Ordner (sonst log_dir aus config.toml)")
    ap.add_argument("--config", default="config.toml")
    ap.add_argument("--days", type=int, default=2, help="Zeitraum in Tagen (Standard 2)")
    ap.add_argument("--problems", action="store_true", help="nur Logs mit Problem anzeigen")
    args = ap.parse_args()

    cfg = read_config(args.config)
    db = args.db or cfg.get("db_path")
    log_dir = args.log_dir or cfg.get("log_dir")
    if not db:
        sys.exit("Keine DB angegeben (--db oder db_path in der config.toml).")
    db = os.path.expanduser(str(db))
    if not Path(db).exists():
        sys.exit(f"DB nicht gefunden: {db}")

    con = sqlite3.connect(db)
    try:
        rows = con.execute(SQL, (f"-{args.days} day",)).fetchall()
    except sqlite3.OperationalError as e:
        sys.exit(f"Abfrage fehlgeschlagen ({e}). Stimmen Tabellen/Spalten?")

    print(f"=== Logs in der DB (letzte {args.days} Tage): {len(rows)} ===")
    shown = [r for r in rows if not (args.problems and r[4] == OK_TEXT)]
    if shown:
        w = max(len(short(r[0])) for r in shown)
        for path, enc, dps, wm, grund in shown:
            print(f"{short(path):<{w}}  {str(enc or '-'):<20}  dps={str(dps):<8} wm={str(wm):<8}  {grund}")
    print("\nZusammenfassung:")
    for grund, n in Counter(r[4] for r in rows).most_common():
        print(f"  {n:>4}  {grund}")

    # Dateien im Ordner, die nicht in der DB stehen
    if log_dir:
        log_dir = Path(os.path.expanduser(str(log_dir)))
        if log_dir.is_dir():
            since = datetime.now() - timedelta(days=args.days)
            in_db = {Path(r[0]).name for r in rows}
            missing = []
            for p in sorted(log_dir.rglob("*")):
                if p.suffix.lower() not in (".zevtc", ".evtc") and not p.name.lower().endswith(".evtc.zip"):
                    continue
                m = NAME_RE.search(p.name)
                if not m:
                    continue
                t = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S")
                if t >= since and p.name not in in_db:
                    exists = con.execute(
                        "SELECT 1 FROM log WHERE substr(path, -length(?)) = ? LIMIT 1",
                        (p.name, p.name)).fetchone()
                    if not exists:
                        missing.append(p)
            print(f"\n=== Dateien im Ordner, aber nicht in der DB: {len(missing)} ===")
            for p in missing:
                print("  ", short(p, 3))
            if missing:
                print("Moegliche Gruende: Ordner/Boss nicht aktiviert, skip_name_patterns, "
                      "doppelter Hash, EI-/Upload-Fehler (siehe ei_output) oder noch nicht importiert.")
        else:
            print(f"\nLog-Ordner nicht gefunden: {log_dir}")
    con.close()


if __name__ == "__main__":
    main()
