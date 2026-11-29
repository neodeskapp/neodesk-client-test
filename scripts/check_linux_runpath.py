#!/usr/bin/env python3
"""Check that no ELF file in a NeoDesk Linux package searches a path of the build machine.

    check_linux_runpath.py PACKAGE.deb|PACKAGE.rpm|ARCHIVE.tar.gz|DIRECTORY ...

Every RUNPATH and RPATH entry of every ELF file must start with $ORIGIN and name a folder
the package itself holds, so the bundled libraries find each other next to themselves. An
absolute entry such as /workspace/flutter/linux/flutter/ephemeral, or one that climbs out of
the package like $ORIGIN/../../../../usr/local/lib/rustlib/..., would make the loader look for
libraries in a folder of the build machine, which on the user's computer belongs to whoever
creates it.

Prints the RUNPATH/RPATH of each ELF file and exits 1 when any entry breaks the rule.

Runs in the ubuntu 18.04 build container, so Python 3.6 and no third-party modules. Needs
readelf, plus dpkg-deb for a .deb and rpm2cpio and cpio for an .rpm.
"""

import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

ELF_MAGIC = b'\x7fELF'
DYNAMIC_LINE = re.compile(r'\((RUNPATH|RPATH)\)\s+Library r(?:un)?path: \[(.*)\]')


def is_elf(path):
    try:
        with open(path, 'rb') as f:
            return f.read(4) == ELF_MAGIC
    except OSError:
        return False


def search_paths(path):
    """[(kind, value)] of the RUNPATH and RPATH entries of one ELF file."""
    out = subprocess.check_output(['readelf', '-d', '-W', path],
                                  env=dict(os.environ, LC_ALL='C'),
                                  stderr=subprocess.STDOUT).decode('utf-8', 'replace')
    return [(m.group(1), m.group(2)) for m in DYNAMIC_LINE.finditer(out)]


def bad_entries(value, origin, root):
    """The colon-separated entries of a search path that are not a folder of the package.

    origin is the folder of the ELF file, root the folder the package was unpacked to."""
    bad = []
    root = os.path.realpath(root)
    for entry in value.split(':'):
        rest = None
        for prefix in ('$ORIGIN', '${ORIGIN}'):
            if entry == prefix or entry.startswith(prefix + '/'):
                rest = entry[len(prefix):].lstrip('/')
        if rest is None:
            bad.append(entry)
            continue
        target = os.path.realpath(os.path.join(origin, rest))
        if not (target == root or target.startswith(root + os.sep)) or not os.path.isdir(target):
            bad.append(entry)
    return bad


def check_tree(root):
    """(report lines, problems) for every ELF file below root."""
    report, problems = [], []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames):
            path = os.path.join(dirpath, name)
            if os.path.islink(path) or not os.path.isfile(path) or not is_elf(path):
                continue
            rel = os.path.relpath(path, root)
            paths = search_paths(path)
            if not paths:
                report.append('  {}: none'.format(rel))
            for kind, value in paths:
                report.append('  {}: {} {}'.format(rel, kind, value))
                for entry in bad_entries(value, dirpath, root):
                    problems.append('{} has {} entry {}'.format(rel, kind, entry))
    return report, problems


def unpack(package, dest):
    if os.path.isdir(package):
        return package
    if package.endswith('.deb'):
        subprocess.check_call(['dpkg-deb', '-x', package, dest])
    elif package.endswith('.rpm'):
        rpm = subprocess.Popen(['rpm2cpio', os.path.abspath(package)], stdout=subprocess.PIPE)
        subprocess.check_call(['cpio', '-idm', '--quiet'], cwd=dest, stdin=rpm.stdout)
        rpm.stdout.close()
        if rpm.wait() != 0:
            raise subprocess.CalledProcessError(rpm.returncode, 'rpm2cpio')
    elif package.endswith(('.tar.gz', '.tgz', '.tar.xz', '.tar')):
        with tarfile.open(package) as tar:
            for member in tar.getmembers():
                # Regular files and folders only; a release archive needs nothing else.
                if not (member.isfile() or member.isdir()) or member.name.startswith('/') \
                        or '..' in member.name.split('/'):
                    continue
                tar.extract(member, dest)
    else:
        raise ValueError('{}: not a .deb, .rpm, tar archive or directory'.format(package))
    return dest


def main(argv):
    if not argv or argv[0] in ('-h', '--help'):
        print(__doc__.strip())
        return 0 if argv else 2
    failed = False
    for package in argv:
        tmp = tempfile.mkdtemp(prefix='runpath-')
        try:
            report, problems = check_tree(unpack(package, tmp))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        print('{}:'.format(package))
        print('\n'.join(report) if report else '  no ELF files')
        if not report:
            print('error: {} holds no ELF files'.format(package), file=sys.stderr)
            failed = True
        for problem in problems:
            print('error: {}: {}'.format(package, problem), file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
