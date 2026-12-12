from __future__ import annotations

import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import _support
from replay_scratch import ARCHIVES, SCRATCH, configure


# The frozen reader does exactly this after checking the archive's SHA.
LINK = """
import errno, os, pathlib, sys, tempfile
with tempfile.TemporaryDirectory() as directory:
    try:
        dest = pathlib.Path(directory) / 'input.bin'
        os.link(sys.argv[1], dest)
        print(dest.read_bytes().decode())
    except OSError as error:
        sys.exit(18 if error.errno == errno.EXDEV else 1)
"""


class ReplayScratchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.archives = self.root / ARCHIVES
        self.archives.mkdir(parents=True)
        self.source = self.archives / 'original.bin'
        self.source.write_bytes(b'verified bytes')

    def link(self, environment):
        return subprocess.run([sys.executable, '-I', '-c', LINK, str(self.source)],
                              env=environment, text=True, capture_output=True, timeout=10)

    def test_separate_default_volume_selects_private_archive_volume_for_child(self):
        default = self.root / 'simulated-other-volume'
        default.mkdir()
        env = {**os.environ, 'TMPDIR': str(default)}
        real_stat = Path.stat
        def simulated_stat(path, *args, **kwargs):
            info = real_stat(path, *args, **kwargs)
            if path != default:
                return info
            values = list(info)
            values[2] += 1  # st_dev
            return os.stat_result(values)
        with patch.object(Path, 'stat', simulated_stat):
            configure(self.root, env)
        self.assertEqual(Path(env['TMPDIR']), self.root / SCRATCH)
        self.assertEqual((self.root / SCRATCH).stat().st_mode & 0o777, 0o700)
        child = self.link(env)
        self.assertEqual((child.returncode, child.stdout.strip()), (0, 'verified bytes'))
        self.assertEqual(self.source.read_bytes(), b'verified bytes')
        self.assertEqual(list((self.root / SCRATCH).iterdir()), [])

    def test_existing_same_volume_default_stays_selected(self):
        env = {'TMPDIR': str(self.root)}
        configure(self.root, env)
        self.assertEqual(env['TMPDIR'], str(self.root))
        self.assertFalse((self.root / SCRATCH).exists())

    def test_untrusted_fallback_permissions_are_rejected(self):
        path = self.root / SCRATCH
        path.mkdir(mode=0o700); path.chmod(0o750)
        with self.assertRaisesRegex(ValueError, 'permissions_or_device'):
            configure(self.root, {'TMPDIR': str(self.root / 'gone')})
        self.assertEqual(path.stat().st_mode & 0o777, 0o750)

    def test_real_cross_device_link_and_configured_child_when_two_test_volumes_are_available(self):
        other = Path(os.environ.get('EQUITY_TEST_SECOND_VOLUME') or '/dev/shm')
        if not other.is_dir() or not os.access(other, os.W_OK) or other.stat().st_dev == self.root.stat().st_dev:
            self.skipTest('a separate writable test volume is required for a real EXDEV')
        with tempfile.TemporaryDirectory(dir=other) as external:
            env = {**os.environ, 'TMPDIR': external}
            self.assertEqual(self.link(env).returncode, errno.EXDEV)
            configure(self.root, env)
            child = self.link(env)
            self.assertEqual((child.returncode, child.stdout.strip()), (0, 'verified bytes'))
