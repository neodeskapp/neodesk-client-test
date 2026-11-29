#!/usr/bin/env python3
"""Makes a Companion release bundle of a build run into a release the
stand-in for GitHub serves (fake_github.py), test repo only.

    stand_in_release.py <bundle> <root> <owner/repo>

<bundle> is the folder of a Companion release run's artifact
neodesk-companion-generic-<sha>: the release's files with manifest.json and
manifest.sig, signed by the run. The files move to <root>/<tag>/ and
<root>/<tag>.json answers as GitHub's release of <tag> in <owner/repo>.
Prints the tag (companion-v<version>, from the files' names).
"""

import datetime
import json
import re
import shutil
import sys
from pathlib import Path


def main(bundle: Path, root: Path, repo: str) -> str:
    files = sorted(p for p in bundle.rglob("*") if p.is_file())
    versions = {m.group(1) for p in files if (m := re.match(r"^NeoDesk-Companion-(.+)-x64\.msi$", p.name))}
    if len(versions) != 1 or not (bundle / "manifest.json").is_file() or not (bundle / "manifest.sig").is_file():
        sys.exit(f"{bundle}: no Companion release bundle ({[p.name for p in files]})")
    version = versions.pop()
    tag = f"companion-v{version}"
    target = root / tag
    target.mkdir(parents=True, exist_ok=True)
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    commit = json.loads((bundle / "manifest.json").read_text(encoding="utf-8")).get("source_commit", "")
    assets = []
    for n, p in enumerate(files, 1):
        shutil.move(str(p), target / p.name)
        assets.append({
            "id": n,
            "name": p.name,
            "size": (target / p.name).stat().st_size,
            "state": "uploaded",
            "content_type": "application/octet-stream",
            "browser_download_url": f"https://github.com/{repo}/releases/download/{tag}/{p.name}",
        })
    release = {
        "id": 1,
        "tag_name": tag,
        "name": f"NeoDesk Companion {version}",
        "target_commitish": commit,
        "draft": False,
        "prerelease": False,
        "created_at": now,
        "published_at": now,
        "html_url": f"https://github.com/{repo}/releases/tag/{tag}",
        "body": "",
        "assets": assets,
    }
    (root / f"{tag}.json").write_text(json.dumps(release, indent=1), encoding="utf-8")
    return tag


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    print(main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]))
