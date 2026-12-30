"""Offline integrity and structure validator for the proposed architecture pack."""
from hashlib import sha256
import json
from pathlib import Path
import struct
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
for item in manifest["artifacts"]:
    data = (ROOT / item["filename"]).read_bytes()
    assert len(data) == item["bytes"], item["filename"]
    assert sha256(data).hexdigest() == item["sha256"], item["filename"]
    print("SHA-256 and byte count OK:", item["filename"])
xml = ET.parse(ROOT / "ZTIN-Autonomous-SEO-Architecture.drawio")
pages = xml.findall("diagram")
assert len(pages) == 10
for page in pages:
    cells = page.findall(".//mxCell")
    ids = [c.get("id") for c in cells]
    assert len(set(ids)) == len(ids)
    edges = [c for c in cells if c.get("edge") == "1"]
    assert edges
    for edge in edges:
        assert edge.get("source") in ids and edge.get("target") in ids
    print("Diagram OK:", page.get("name"), len(cells), "cells")
png = (ROOT / "ZTIN-Architecture-Overview.png").read_bytes()
assert png[:8] == b"\x89PNG\r\n\x1a\n"
assert png[12:16] == b"IHDR"
w,h = struct.unpack(">II", png[16:24])
assert (w,h) == (1616,2791)
print("PNG dimensions OK:", w,h)
ids = [line.split("|")[1].strip() for line in (ROOT / "seo-issue-catalogue.md").read_text().splitlines() if line.startswith("| SEO-")]
assert ids == [f"SEO-{i:02d}" for i in range(1,64)]
print("Issue catalogue OK: 63 distinct sequential entries")
graphics = sorted((ROOT / "graphics").glob("*.svg"))
assert len(graphics) == 11
for graphic in graphics:
    svg = ET.parse(graphic).getroot()
    assert svg.tag == "{http://www.w3.org/2000/svg}svg" and svg.get("viewBox")
    assert not any(e.tag.rsplit("}", 1)[-1] == "script" for e in svg.iter())
    print("SVG parsed:", graphic.name)
print("PASS: design artifacts only; no live SEO, repair or provider behavior tested.")
