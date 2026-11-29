#!/usr/bin/env python3
"""Checks a downloaded Companion release the way the console's import does
(neodesk-server/console/agentreleases/import.go): the tag, manifest.sig over
manifest.json with the release key, the manifest's header, and every asset's
SHA-256 and size against the manifest and SHA256SUMS; archives must not
carry a custom.txt. Prints one PASS or FAIL line per check.

    check_companion_release.py <folder> <tag> <public key base64>
"""

import base64
import hashlib
import io
import json
import re
import sys
import tarfile
import zipfile
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

folder, tag, public_key = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
failed = False


def check(name, ok, detail=""):
    global failed
    failed |= not ok
    print(f"{'PASS' if ok else 'FAIL'}\t{name}\t{detail}")


check("tag starts with companion-v (support-v before the rename)", tag.startswith(("companion-v", "support-v")), tag)
manifest_bytes = (folder / "manifest.json").read_bytes()
signature = base64.b64decode((folder / "manifest.sig").read_text().strip())
try:
    Ed25519PublicKey.from_public_bytes(base64.b64decode(public_key)).verify(signature, manifest_bytes)
    check("manifest.sig verifies with the release key", True)
except Exception as err:  # noqa: BLE001
    check("manifest.sig verifies with the release key", False, repr(err))
manifest = json.loads(manifest_bytes)
check("schema_version 1", manifest.get("schema_version") == 1)
check("sku neodesk-companion", manifest.get("sku") == "neodesk-companion", str(manifest.get("sku")))
check("generic true, external_config false", manifest.get("generic") is True and manifest.get("external_config") is False)
check("source_commit set", bool(manifest.get("source_commit")))
sums = {}
for line in (folder / "SHA256SUMS").read_text().splitlines():
    m = re.match(r"^([a-f0-9]{64})\s+\*?([A-Za-z0-9._-]+)$", line.strip())
    if m:
        sums[m.group(2)] = m.group(1)
assets = manifest.get("assets") or []
check("the manifest lists packages", len(assets) > 0, str(len(assets)))
seen = set()
for asset in assets:
    name = asset["name"]
    data = (folder / name).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    ok = digest == asset["sha256"].lower() == sums.get(name) and asset["size"] == len(data)
    check(f"{name}: SHA-256 and size", ok)
    seen.add((asset["platform"], asset["arch"], asset["format"]))
    custom = False
    if name.endswith(".dmg"):
        custom = b"custom.txt" in data
    elif name.endswith(".zip"):
        custom = any(n.lower().endswith("custom.txt") or n.endswith(".custom-txt-here") for n in zipfile.ZipFile(io.BytesIO(data)).namelist())
    elif name.endswith(".tar.gz"):
        custom = any(n.lower().endswith("custom.txt") or n.endswith(".custom-txt-here") for n in tarfile.open(fileobj=io.BytesIO(data)).getnames())
    check(f"{name}: no custom.txt", not custom)
    check(f"{name}: named NeoDesk-Companion-<version>-", name.startswith(f"NeoDesk-Companion-{tag.split('-v', 1)[1]}-"))
want = {(p, a, f) for p, a, f in [
    ("windows", "x86_64", "msi"), ("windows", "x86_64", "exe"), ("windows", "x86_64", "portable"),
    ("windows", "aarch64", "msi"), ("windows", "aarch64", "exe"), ("windows", "aarch64", "portable"),
    ("macos", "x86_64", "portable"), ("macos", "aarch64", "portable"),
    ("macos", "x86_64", "dmg"), ("macos", "aarch64", "dmg"),
    ("linux", "x86_64", "portable"), ("linux", "aarch64", "portable")]}
check("every target the console offers is in the manifest", want <= seen, str(sorted(want - seen)))
sys.exit(1 if failed else 0)
