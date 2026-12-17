"""T9: search all local telemetry/log output for synthetic patient names, phone numbers and note text.

    python tests/security/telemetry_privacy.py .lite         (lite mode logs)
    docker compose logs > all.log && python tests/security/telemetry_privacy.py all.log
Exit code 1 if anything is found. On Azure run monitoring/queries/14_telemetry_privacy_check.kql.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "common"))
from common.synthetic import patients  # noqa: E402

target = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / ".lite")
files = [target] if target.is_file() else list(target.glob("*.log"))
needles = set()
for p in patients():
    needles.update({p["phone"], p["email"], f"{p['first_name']} {p['last_name']}"})
needles.update({"Mild pharyngeal congestion", "Improved after IV fluids"})
hits = []
for f in files:
    text = f.read_text(errors="ignore")
    for n in needles:
        if n in text:
            hits.append((f.name, n))
    for m in re.finditer(r'"(phone|email|first_name|last_name)":', text):
        hits.append((f.name, m.group(0)))
print(f"scanned {len(files)} file(s) for {len(needles)} synthetic identifiers")
if hits:
    print("PRIVACY LEAKS:", hits[:20])
    sys.exit(1)
print("OK: no personal data found in telemetry")
