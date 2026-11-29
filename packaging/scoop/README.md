# Scoop manifest neodesk

`make_manifest.py` writes the Scoop manifest neodesk.json of a stable
client release. It installs the portable Windows build (the release's
windows-<arch>.tar.gz, x64 and arm64) with a Start menu shortcut. That
NeoDesk runs without the NeoDesk service, so unattended access needs the
MSI; the manifest's notes say so.

checkver finds the newest stable desktop-v* release through the GitHub API
and autoupdate takes the hashes from its SHA256SUMS, so a bucket keeps the
manifest current by itself (Scoop's Excavator in the official buckets).

The workflow `.github/workflows/neodesk-packages.yml` runs it for every
stable desktop-v* release on a Windows runner, checks that Scoop's
checkver and autoupdate arrive at the same manifest, installs and
uninstalls it there, and keeps it as the artifact `scoop-neodesk-<tag>`.

The manifest isn't in a public bucket yet. The Extras bucket takes new apps
only after a package request issue that meets its criteria, among them at
least 100 stars or 50 forks on GitHub. Until then it can go into a bucket
of our own (a repository with the manifest under bucket/).

Check by hand on Windows:

    python packaging/scoop/make_manifest.py --tag desktop-v1.5.0 --out scoop
    & "$(scoop prefix scoop)\bin\checkver.ps1" -Dir scoop\bucket -App neodesk
    & "$(scoop prefix scoop)\bin\formatjson.ps1" -Dir scoop\bucket -App neodesk
