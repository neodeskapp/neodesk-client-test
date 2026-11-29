# winget manifests

`make_manifests.py` writes the winget manifests of a stable client release
(package identifier NeoDesk.NeoDesk, the x64 and arm64 MSI packages). The
workflow `.github/workflows/neodesk-packages.yml` runs it for every stable
desktop-v* release and keeps the result as the artifact
`winget-manifests-<tag>`.

The same job then submits the folder to microsoft/winget-pkgs with komac
(pinned version, checked against its SHA-256). komac keeps the content and
only swaps the header comment for its own. The pull request comes from the
fork of the user whose token is in the repository secret WINGET_TOKEN (a
classic token with only public_repo; today rathlinus and
rathlinus/winget-pkgs). The job skips the submission, with a notice, when:

- WINGET_TOKEN is not set
- the run has check_only set
- winget-pkgs already has manifests/n/NeoDesk/NeoDesk/<version>
- an open pull request in winget-pkgs has NeoDesk.NeoDesk and the version
  in its title

So a rerun for a release whose pull request is still in review doesn't
open a second one. The winget-pkgs maintainers review every pull request
before it merges.

To submit by hand, for example after a failed run, download the artifact
and run on Windows:

    winget validate --manifest manifests/n/NeoDesk/NeoDesk/<version>
    komac submit manifests/n/NeoDesk/NeoDesk/<version>

The MSI installs per machine; winget passes the usual msiexec switches
(/quiet, /passive). The portable exe installs silently with
`--silent-install`, but the manifests only list the MSI.
