# Chocolatey package neodesk

`make_package.py` writes the Chocolatey package of a stable client release:
neodesk.nuspec, tools/chocolateyinstall.ps1 and
tools/chocolateyuninstall.ps1. The install script downloads the release's
MSI (x64, or arm64 on ARM64 Windows), checks its SHA-256 and installs it
silently for all users; the uninstall script removes it through its
product code.

The workflow `.github/workflows/neodesk-packages.yml` runs it for every
stable desktop-v* release on a Windows runner, packs it, installs and
uninstalls it there, and keeps the package as the artifact
`chocolatey-neodesk-<tag>`.

When the repository secret CHOCOLATEY_API_KEY is set, the workflow also
pushes the package to community.chocolatey.org, where it goes through
automatic checks and human moderation before it is listed. It needs:

- an account on community.chocolatey.org (the first push of the id
  neodesk makes it the package's maintainer)
- its API key (My Account, API Keys) as the repository secret
  CHOCOLATEY_API_KEY (and in the vault)

By hand, on Windows:

    python packaging/chocolatey/make_package.py --tag desktop-v1.5.0 --out choco
    choco pack choco/neodesk/neodesk.nuspec --out choco
    choco push choco/neodesk.1.5.0.nupkg --source https://push.chocolatey.org/ --api-key <key>
