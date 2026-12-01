"""Download and convert the IEEE OUI database to JSON.

Run from the stagebox root to refresh web/services/scout/data/oui.json
from the live IEEE registry. The database is bundled with the Scout
module and shipped to all units via the regular OTA update mechanism
(create_release.sh copies web/ wholesale, so the new oui.json travels
along automatically with the next Stagebox release).

Usage:
    python3 scripts/update_oui.py

The IEEE source is updated periodically. Re-run this script every few
months (or whenever a fresh database is desired) to refresh the data.
"""

import csv
import io
import json
import sys
from pathlib import Path
from urllib.request import urlopen


IEEE_OUI_URL = "https://standards-oui.ieee.org/oui/oui.csv"

# Output path is the Scout package's bundled data folder. This path is
# relative to the stagebox root (one level above scripts/).
OUTPUT_FILE = (
    Path(__file__).parent.parent
    / "web" / "services" / "scout" / "data" / "oui.json"
)


def download_csv() -> str:
    """Download the IEEE OUI CSV file as text."""
    print(f"Downloading {IEEE_OUI_URL} ...")
    with urlopen(IEEE_OUI_URL, timeout=30) as response:
        data = response.read().decode("utf-8")
    print(f"  Got {len(data):,} bytes.")
    return data


def parse_csv(csv_text: str) -> dict:
    """Parse the IEEE CSV into an OUI -> vendor name mapping.

    The IEEE CSV format has these columns:
        Registry, Assignment, Organization Name, Organization Address

    Only entries with a valid 6-hex-digit Assignment and a non-empty
    Organization Name are included.
    """
    reader = csv.DictReader(io.StringIO(csv_text))
    db: dict[str, str] = {}
    for row in reader:
        oui_hex = row.get("Assignment", "").strip().upper()
        vendor = row.get("Organization Name", "").strip()
        if len(oui_hex) == 6 and vendor:
            db[oui_hex] = vendor
    return db


def main() -> int:
    try:
        csv_text = download_csv()
    except Exception as e:
        print(f"Download failed: {e}", file=sys.stderr)
        return 1

    db = parse_csv(csv_text)
    print(f"Parsed {len(db):,} OUI entries.")

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    # indent=0 keeps one entry per line (good for git diffs) without
    # adding wasteful indentation on every key.
    with OUTPUT_FILE.open("w", encoding="utf-8") as f:
        json.dump(db, f, indent=0, sort_keys=True, ensure_ascii=False)

    size_kb = OUTPUT_FILE.stat().st_size / 1024
    print(f"Wrote {OUTPUT_FILE} ({size_kb:.0f} KB).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
