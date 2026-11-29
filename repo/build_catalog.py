#!/usr/bin/env python3
"""Build the Kodi addon catalog from the central GitHub Pages repository."""

from pathlib import Path
from zipfile import ZipFile
import hashlib
import re
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent / "neonlightning.github.io" / "repo"
if not REPO.is_dir():
    REPO = ROOT / "dist" / "repo"

def version_key(version):
    return tuple((0, int(part)) if part.isdigit() else (1, part)
                 for part in re.findall(r"\d+|[^\d]+", version))

addons = {}
for folder in sorted(path for path in REPO.iterdir() if path.is_dir()):
    manifest_path = folder / "addon.xml"
    if not manifest_path.is_file():
        continue
    for package in sorted(folder.glob("*.zip")):
        with ZipFile(package) as archive:
            member = f"{folder.name}/addon.xml"
            if member not in archive.namelist():
                continue
            addon = ET.fromstring(archive.read(member))
        addon_id, version = addon.get("id"), addon.get("version")
        if addon_id != folder.name or package.name != f"{addon_id}-{version}.zip":
            continue
        previous = addons.get(addon_id)
        if previous is None or version_key(version) > version_key(previous.get("version")):
            addons[addon_id] = addon

if not addons:
    raise SystemExit(f"No valid addon packages found in {REPO}")

root = ET.Element("addons")
for addon_id, addon in sorted(addons.items()):
    root.append(addon)
    print(f"Indexed {addon_id} v{addon.get('version')}")
ET.indent(root, space="    ")
data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
(REPO / "addons.xml").write_bytes(data)
(REPO / "addons.xml.md5").write_text(hashlib.md5(data).hexdigest(), encoding="ascii")
print("Wrote the central addons.xml and checksum.")
