"""Exercise the release installer without network or elevated privileges."""
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]


class QuickInstall(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.tools = self.root / 'tools'
        self.tools.mkdir()
        self.command('uname', 'echo x86_64')
        self.command('curl', """
            for arg do
                case "$arg" in
                    https://github.com/deathrashed/QuickView/releases/download/v0.1.0-rc.1/*)
                        cat "$FIXTURES/${arg##*/}"
                        exit $? ;;
                esac
            done
            exit 1
        """)
        self.command('sudo', 'exec "$@"')
        for manager in ('dnf', 'pacman', 'apt'):
            self.command(manager, """
                echo "${0##*/} $*" > "$FIXTURES/called"
                for arg do last=$arg; done
                test "$(cat "$last")" = package
            """)

    def command(self, name, body):
        tool = self.tools / name
        tool.write_text('#!/bin/sh\n' + body + '\n')
        tool.chmod(0o755)

    def install(self, distro):
        script = (ROOT / 'packaging/install-quickview.sh').read_text()
        (self.root / 'os-release').write_text(f'ID={distro}\n')
        script = script.replace('/etc/os-release', str(self.root / 'os-release'))
        return subprocess.run(['bash'], input=script, cwd=self.root, text=True, capture_output=True,
                              env=dict(PATH=f'{self.tools}:/usr/bin', FIXTURES=str(self.root),
                                       HOME=str(self.root), TMPDIR=str(self.root)))

    def package(self, name):
        asset = self.root / name
        asset.write_text('package')
        checksums = subprocess.check_output(['sha256sum', name], cwd=self.root)
        (self.root / 'SHA256SUMS').write_bytes(checksums)
        return asset

    def test_verified_native_install(self):
        for distro, manager, name in [('fedora', 'dnf install', 'quickview.rpm'),
                                      ('debian', 'apt install', 'quickview.deb'),
                                      ('ubuntu', 'apt install', 'quickview.deb'),
                                      ('arch', 'pacman -U', 'quickview.pkg.tar.zst')]:
            (self.root / 'called').unlink(missing_ok=True)
            with self.subTest(distro=distro):
                self.package(name)
                result = self.install(distro)
                self.assertEqual(result.returncode, 0, result.stderr)
                command = (self.root / 'called').read_text().strip()
                self.assertTrue(command.startswith(manager + ' '), command)
                self.assertEqual(Path(command.split()[-1]).name, name)
                self.assertFalse(Path(command.split()[-1]).exists())

    def test_bad_download_never_reaches_manager(self):
        target = self.package('quickview.rpm')
        target.write_text('corrupted')
        self.assertNotEqual(self.install('fedora').returncode, 0)
        target.unlink()
        self.assertNotEqual(self.install('fedora').returncode, 0)
        target.write_text('package')
        (self.root / 'SHA256SUMS').write_text('bad manifest')
        self.assertNotEqual(self.install('fedora').returncode, 0)
        self.assertFalse((self.root / 'called').exists())

    def test_rejects_unknown_platforms(self):
        self.package('quickview.deb')
        self.assertNotEqual(self.install('unknown').returncode, 0)
        self.command('uname', 'echo aarch64')
        self.assertNotEqual(self.install('debian').returncode, 0)
        self.assertFalse((self.root / 'called').exists())
