"""Writes the self-contained dashboard (docs/index.html): data is embedded as JSON."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "dashboard_template.html"
OUT = ROOT / "docs" / "index.html"


def write(data, out=None):
    out = Path(out or OUT)
    out.parent.mkdir(parents=True, exist_ok=True)
    blob = json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/")
    out.write_text(TEMPLATE.read_text().replace("/*__DATA__*/null", blob))
    return out
