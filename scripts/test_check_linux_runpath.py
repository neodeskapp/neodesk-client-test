#!/usr/bin/env python3
"""Tests for check_linux_runpath.py. Needs gcc and readelf; builds small shared libraries."""

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_linux_runpath as crp  # noqa: E402


def build_so(path, rpath=None, new_dtags=True):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    src = path + '.c'
    with open(src, 'w') as f:
        f.write('int f(void) { return 1; }\n')
    cmd = ['gcc', '-shared', '-fPIC', '-o', path, src]
    if rpath is not None:
        cmd.append('-Wl,-rpath,' + rpath)
        cmd.append('-Wl,--enable-new-dtags' if new_dtags else '-Wl,--disable-new-dtags')
    subprocess.check_call(cmd)
    os.unlink(src)


class CheckTree(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.lib = os.path.join(self.root, 'usr', 'share', 'neodesk', 'lib')
        os.makedirs(self.lib)

    def tearDown(self):
        shutil.rmtree(self.root)

    def problems(self):
        return crp.check_tree(self.root)[1]

    def test_origin_and_no_runpath_pass(self):
        build_so(os.path.join(self.lib, 'libplugin.so'), '$ORIGIN')
        build_so(os.path.join(self.lib, 'libapp.so'))
        build_so(os.path.join(self.root, 'usr', 'share', 'neodesk', 'neodesk'), '$ORIGIN/lib')
        report, problems = crp.check_tree(self.root)
        self.assertEqual(problems, [])
        self.assertIn('  usr/share/neodesk/lib/libplugin.so: RUNPATH $ORIGIN', report)
        self.assertIn('  usr/share/neodesk/lib/libapp.so: none', report)

    def test_build_machine_runpath_fails(self):
        build_so(os.path.join(self.lib, 'libplugin.so'),
                 '/workspace/flutter/linux/flutter/ephemeral')
        self.assertEqual(self.problems(), [
            'usr/share/neodesk/lib/libplugin.so has RUNPATH entry '
            '/workspace/flutter/linux/flutter/ephemeral'])

    def test_old_style_rpath_fails(self):
        build_so(os.path.join(self.lib, 'libplugin.so'), '/opt/build', new_dtags=False)
        self.assertEqual(self.problems(),
                         ['usr/share/neodesk/lib/libplugin.so has RPATH entry /opt/build'])

    def test_one_bad_entry_among_good_ones_fails(self):
        build_so(os.path.join(self.lib, 'libplugin.so'), '$ORIGIN:/workspace/x')
        self.assertEqual(self.problems(),
                         ['usr/share/neodesk/lib/libplugin.so has RUNPATH entry /workspace/x'])

    def test_origin_climbing_out_of_the_package_fails(self):
        entry = '$ORIGIN/../../../../usr/local/lib/rustlib/x86_64-unknown-linux-gnu/lib'
        build_so(os.path.join(self.lib, 'librustdesk.so'), entry)
        self.assertEqual(self.problems(),
                         ['usr/share/neodesk/lib/librustdesk.so has RUNPATH entry ' + entry])

    def test_origin_folder_missing_from_the_package_fails(self):
        build_so(os.path.join(self.root, 'usr', 'share', 'neodesk', 'neodesk'), '$ORIGIN/plugins')
        self.assertEqual(self.problems(),
                         ['usr/share/neodesk/neodesk has RUNPATH entry $ORIGIN/plugins'])

    def test_main_on_archive(self):
        build_so(os.path.join(self.lib, 'libgood.so'), '$ORIGIN')
        good = os.path.join(self.root, 'good.tar.gz')
        with tarfile.open(good, 'w:gz') as tar:
            tar.add(self.lib, arcname='lib')
        self.assertEqual(crp.main([good]), 0)
        build_so(os.path.join(self.lib, 'libbad.so'), '/workspace/ephemeral')
        bad = os.path.join(self.root, 'bad.tar.gz')
        with tarfile.open(bad, 'w:gz') as tar:
            tar.add(self.lib, arcname='lib')
        self.assertEqual(crp.main([bad]), 1)

    def test_main_fails_without_elf_files(self):
        empty = os.path.join(self.root, 'empty')
        os.makedirs(empty)
        self.assertEqual(crp.main([empty]), 1)


if __name__ == '__main__':
    unittest.main()
