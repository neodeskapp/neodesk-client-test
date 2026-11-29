# AUR package neodesk-bin

`make_pkgbuild.py` writes the AUR package of a stable client release:
PKGBUILD, neodesk-bin.install and .SRCINFO. The package repacks the
release's Debian packages (x86_64 and aarch64) into the same paths:
the client in /usr/share/neodesk, /usr/bin/neodesk, the neodesk systemd
service. Unlike the Debian package, it doesn't enable the service; the
install message says how.

The workflow `.github/workflows/neodesk-packages.yml` runs it for every
stable desktop-v* release, builds the package in an Arch Linux container
with `check.sh` (.SRCINFO, makepkg, namcap, install, missing libraries) and
keeps the result as the artifact `aur-neodesk-bin-<tag>`.

When the repository secret AUR_SSH_KEY is set, the workflow also pushes the
three files to ssh://aur@aur.archlinux.org/neodesk-bin.git. It needs:

- an account on aur.archlinux.org with the public half of that key under
  My Account, SSH Public Key
- the private key as the repository secret AUR_SSH_KEY (and in the vault)

The first push creates the package on the AUR, owned by that account.

By hand:

    python3 packaging/aur/make_pkgbuild.py --tag desktop-v1.5.0 --out aur
    docker run --rm -v "$PWD/packaging/aur:/aur:ro" -v "$PWD/aur/neodesk-bin:/pkg:ro" \
      archlinux:base-devel bash /aur/check.sh /pkg
