import asyncio
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_version_file_and_manifest_agree():
    version = (ROOT / 'version.txt').read_text().strip()
    assert re.fullmatch(r'\d+\.\d+\.\d+', version)
    assert json.loads((ROOT / '.release-please-manifest.json').read_text())['.'] == version


def test_health_reports_the_version():
    import main
    body = json.loads(asyncio.run(main.health()).body)
    assert body == {'status': 'ok', 'version': (ROOT / 'version.txt').read_text().strip()}
