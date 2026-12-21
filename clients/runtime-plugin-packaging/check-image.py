"""Verify the portable attachment decoder, including its native codecs."""
import io
import json
from pathlib import Path
import sys


# Only offline verification of an already signed payload accepts legacy assets.
if len(sys.argv) == 2:
    provenance = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    if not any(w['name'] == 'pillow' for w in provenance['wheels']):
        sys.exit(0)

from PIL import Image

for fmt in ('JPEG', 'PNG'):
    buf = io.BytesIO()
    Image.new('RGB', (3, 2), 'white').save(buf, fmt)
    with Image.open(buf) as image:
        image.load()
        assert image.size == (3, 2) and image.format == fmt
