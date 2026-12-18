"""Exercise the scripts in a disposable checkout without installing packages or services."""
import os
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path


class Install(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.repo = self.home / "Quick View (copy)+"
        self.link = self.home / ".local/bin/quickview"
        self.link.parent.mkdir(parents=True)
        source = Path(__file__).resolve().parents[2]
        for name in ("install.sh", "uninstall.sh", "bin/quickview", "src/qv/desktop/integrations.py",
                     "resources/desktop/quickview-servicemenu.desktop", "resources/icons/quickview.png",
                     "resources/icons/quickview-symbolic.svg",
                     *(f"resources/icons/web/favicon-{n}.png" for n in (16, 32, 48))):
            (self.repo / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(source / name, self.repo / name)
        tools = self.repo / ".venv/bin"
        tools.mkdir(parents=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_RUNTIME_DIR": str(self.home),
            "PATH": str(tools) + os.pathsep + os.defpath,
        }
        for name, script in {
            "python": """case "$1" in
                */integrations.py) exec python3 "$@" ;;
                -c) case "$2" in
                        *"markdown as m"*) echo "$HOME/.local/lib/markdown" ;;
                        *) echo /usr/lib/python3/site-packages ;;
                    esac ;;
                -m) echo "$*" >> "$HOME/packages" ;;
                -) if [ "$BROKEN_QT" = yes ]; then
                       echo 'ImportError: libgssapi_krb5.so.2' >&2
                       exit 1
                   fi ;;
            esac""",
            "bwrap": "exit 0", "pkill": 'echo "$2" > "$HOME/pattern"',
            "rustc": "exit 1", "setsid": "exit 0",
            "systemctl": ('echo "$*" >> "$HOME/calls"\n'
                          'if [ "$NO_BUS" = yes ]; then exit 1; fi\n'
                          'if [ "$2" = is-enabled ]; then echo disabled; exit 1; fi'),
        }.items():
            (tools / name).write_text("#!/bin/sh\n" + script + "\n")
            (tools / name).chmod(0o755)

    def script(self, name, *args, check=True):
        return subprocess.run([self.repo / name, *args], env=self.env,
                              capture_output=True, text=True, check=check)

    def test_existing_unrelated_command_is_kept(self):
        self.link.write_text("my command")
        result = self.script("install.sh", check=False)
        self.assertEqual(self.link.read_text(), "my command")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(str(self.link), result.stderr)
        self.assertFalse((self.home / "calls").exists())

    def test_pip_success_with_missing_qt_library_cannot_install_a_broken_launcher(self):
        self.env["BROKEN_QT"] = "yes"
        for flags in ([], ["--pip-qt"]):
            with self.subTest(flags=flags):
                result = self.script("install.sh", *flags, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("libgssapi_krb5.so.2", result.stderr)
                self.assertFalse(self.link.is_symlink())
                self.assertFalse((self.home / "calls").exists())

    def test_install_and_uninstall_follow_config_home(self):
        config = self.home / "user settings"
        self.env["XDG_CONFIG_HOME"] = str(config)
        result = self.script("install.sh")
        self.assertIn("Quick View Settings", result.stdout)
        service = config / "systemd/user/quickview.service"
        self.assertIn("Description=Quick View resident previewer", service.read_text())
        for size in (16, 32, 48, 512):
            self.assertTrue((self.home / f".local/share/icons/hicolor/{size}x{size}/apps/quickviewowl.png").is_file())
        self.assertTrue(self.link.samefile(self.repo / "bin/quickview"))
        self.assertIn("--user enable quickview.service", (self.home / "calls").read_text())
        self.script("uninstall.sh")
        self.assertFalse(service.exists())
        self.assertFalse(self.link.is_symlink())

    def test_scratchpad_is_a_visible_shortcut_target_and_removed_on_uninstall(self):
        self.script("install.sh")
        launcher = self.home / ".local/share/applications/quickview-scratchpad.desktop"
        lines = launcher.read_text().splitlines()
        self.assertIn("Type=Application", lines)
        self.assertIn("Name=Quick View Scratchpad", lines)
        self.assertIn(f'Exec="{self.repo}/bin/quickview" --scratchpad', lines)
        self.assertNotIn("NoDisplay=true", lines)
        self.script("uninstall.sh")
        self.assertFalse(launcher.exists())

    def test_upgrade_keeps_autostart_disabled(self):
        self.script("install.sh")
        calls = self.home / "calls"
        calls.unlink()
        self.script("install.sh")
        self.assertNotIn("--user enable quickview.service", calls.read_text())
        self.assertIn("--user try-restart quickview.service", calls.read_text())

    def test_disabled_desktop_autostart_survives_upgrade_and_service_migration(self):
        self.env["NO_BUS"] = "yes"
        self.script("install.sh")
        desktop = self.home / ".config/autostart/quickview-daemon.desktop"
        base = desktop.read_text()
        for flag in ("Hidden=true", "X-GNOME-Autostart-enabled=false"):
            with self.subTest(flag=flag):
                desktop.write_text(base + flag + "\n")
                self.script("install.sh")
                self.assertIn(flag, desktop.read_text())
        del self.env["NO_BUS"]
        self.script("install.sh")
        self.assertFalse(desktop.exists())
        self.assertNotIn("--user enable quickview.service", (self.home / "calls").read_text())

    def test_symlinked_checkout_upgrade_and_removal(self):
        alias = self.home / "Shortcut"
        alias.symlink_to(self.repo, target_is_directory=True)
        self.script(alias / "install.sh")
        self.script(alias / "install.sh")
        self.script(alias / "uninstall.sh")
        self.assertFalse(self.link.is_symlink())
        self.assertFalse((self.home / ".config/systemd/user/quickview.service").exists())
        self.assertRegex(f"{self.repo}/.venv/bin/python {self.repo}/quickview.py --daemon",
                         (self.home / "pattern").read_text().strip())

    def test_upgrade_from_legacy_alias_then_remove_via_alias(self):
        alias = self.home / "Shortcut"
        alias.symlink_to(self.repo, target_is_directory=True)
        self.link.symlink_to(alias / "bin/quickview")
        desktop = self.home / ".config/autostart/quickview-daemon.desktop"
        desktop.parent.mkdir(parents=True)
        desktop.write_text(f'Exec="{alias}/bin/quickview" --daemon\n')
        self.env["NO_BUS"] = "yes"
        self.script("install.sh")
        self.script(alias / "uninstall.sh")
        self.assertFalse(desktop.exists())
        self.assertFalse(self.link.is_symlink())

    def test_uninstall_legacy_alias_service_via_physical_checkout(self):
        alias = self.home / "Shortcut"
        alias.symlink_to(self.repo, target_is_directory=True)
        self.link.symlink_to(alias / "bin/quickview")
        service = self.home / ".config/systemd/user/quickview.service"
        service.parent.mkdir(parents=True)
        service.write_text(f'ExecStart="{alias}/bin/quickview" --daemon\n')
        self.script("uninstall.sh")
        self.assertFalse(service.exists())
        self.assertFalse(self.link.is_symlink())

    def test_uninstall_preserves_another_checkout_launcher_and_service(self):
        other = self.home / "Another Checkout/bin/quickview"
        other.parent.mkdir(parents=True)
        other.write_text("another command")
        self.link.symlink_to(other)
        service = self.home / ".config/systemd/user/quickview.service"
        service.parent.mkdir(parents=True)
        service.write_text(f'ExecStart="{other}" --daemon\n')
        self.script("uninstall.sh")
        self.assertTrue(service.exists())
        self.assertTrue(self.link.samefile(other))
        self.assertFalse((self.home / "calls").exists())

    def test_uninstall_from_old_checkout_leaves_active_setup_and_socket_alone(self):
        self.check_old_checkout()

    def test_uninstall_from_old_checkout_preserves_xdg_setup(self):
        self.env["NO_BUS"] = "yes"
        self.check_old_checkout()

    def check_old_checkout(self):
        self.script("install.sh")
        subprocess.run(["python3", "-c", "from qv.desktop import integrations as m; m.apply({'Dolphin'}, 'Space')"],
                       cwd=self.repo / "src", env=self.env, check=True)
        backup = self.home / ".config/quickview/integrations.json"
        original = backup.read_bytes()
        shortcut = self.home / ".local/share/kxmlgui5/dolphin/dolphinui.rc"
        socket_path = self.home / f"quickview-{os.getuid()}"
        stale = self.home / "Previous"
        shutil.copytree(self.repo, stale)
        with socket.socket(socket.AF_UNIX) as daemon:
            daemon.bind(str(socket_path))
            self.script(stale / "uninstall.sh", "--purge")
            self.assertTrue(socket_path.is_socket())
            self.assertTrue(self.link.samefile(self.repo / "bin/quickview"))
            self.link.unlink()
            self.script(stale / "uninstall.sh", "--purge")
            self.assertTrue(socket_path.is_socket())
        self.assertEqual(backup.read_bytes(), original)
        self.assertIn("Space", shortcut.read_text())

    def test_install_provides_markdown_when_user_site_is_outside_sandbox(self):
        self.script("install.sh")
        self.assertIn("Markdown", (self.home / "packages").read_text().split())

    def test_uninstall_only_removes_logs_from_data_even_on_purge(self):
        self.env["XDG_DATA_HOME"] = str(self.home / "user data")
        data = self.home / "user data/quickview"
        for flags in ([], ["--purge"]):
            with self.subTest(flags=flags):
                data.mkdir(parents=True, exist_ok=True)
                logs = ("quickview.log", "quickview.log.1", "quickview.log.20", "crash.log")
                keep = ("scratchpad.txt", "notes.txt", "quickview.log.1.bak")
                for name in logs + keep:
                    (data / name).write_text(name)
                if flags:
                    self.env["XDG_CACHE_HOME"] = self.env["XDG_DATA_HOME"]
                    self.env["XDG_CONFIG_HOME"] = self.env["XDG_DATA_HOME"]
                self.script("uninstall.sh", *flags)
                for name in keep:
                    self.assertEqual((data / name).read_text(), name)
                for name in logs:
                    self.assertFalse((data / name).exists())

    def test_purge_leaves_symlinked_data_directory_alone(self):
        data = self.home / ".local/share/quickview"
        data.parent.mkdir(parents=True)
        data.symlink_to(self.home, target_is_directory=True)
        (self.home / "quickview.log").write_text("unrelated")
        self.script("uninstall.sh", "--purge")
        self.assertTrue(data.is_symlink())
        self.assertEqual((self.home / "quickview.log").read_text(), "unrelated")

    def test_uninstall_targets_only_checkout_daemon_and_socket(self):
        self.script("install.sh")
        unrelated = self.home / f"quickview-{os.getuid()}"
        unrelated.write_text("unrelated")
        self.script("uninstall.sh")
        pattern = (self.home / "pattern").read_text().strip()
        daemon = f"{self.repo}/.venv/bin/python {self.repo}/quickview.py"
        self.assertRegex(daemon + " --daemon", pattern)
        self.assertRegex(f"{self.repo}/.venv/bin/python {self.repo}/src/quickview.py --daemon", pattern)
        self.assertRegex(f"{self.repo}/.venv/bin/python {self.repo}/src/qv/__main__.py --daemon", pattern)
        self.assertNotRegex(f"{self.repo}/.venv/bin/python {self.repo}/other/quickview.py", pattern)
        self.assertNotRegex(daemon + ".backup", pattern)
        self.assertNotRegex(daemon.replace(".venv", "xvenv"), pattern)
        self.assertEqual(unrelated.read_text(), "unrelated")
        unrelated.unlink()
        with socket.socket(socket.AF_UNIX) as daemon_socket:
            daemon_socket.bind(str(unrelated))
        self.script("uninstall.sh")
        self.assertFalse(unrelated.exists())

    def test_startup_symlinks_are_not_followed_or_deleted(self):
        service = self.home / ".config/systemd/user/quickview.service"
        service.parent.mkdir(parents=True)
        target = self.home / "other.service"
        target.write_text("another unit")
        service.symlink_to(target)
        result = self.script("install.sh", check=False)
        self.assertEqual(target.read_text(), "another unit")
        self.assertNotEqual(result.returncode, 0)
        self.script("uninstall.sh")
        self.assertTrue(service.is_symlink())
        self.assertFalse((self.home / "calls").exists())

    def test_no_user_service_manager_uses_xdg_autostart(self):
        self.env["NO_BUS"] = "yes"
        self.script("install.sh")
        desktop = self.home / ".config/autostart/quickview-daemon.desktop"
        self.assertIn("Name=Quick View Daemon", desktop.read_text().splitlines())
        self.assertIn(f'Exec="{self.repo}/bin/quickview" --daemon', desktop.read_text())
        self.assertFalse((self.home / ".config/systemd/user/quickview.service").exists())
        self.script("uninstall.sh")
        self.assertFalse(desktop.exists())

    def test_uninstall_keeps_damaged_integration_backups_for_recovery(self):
        self.script("install.sh")
        backup = self.home / ".config/quickview/integrations.json"
        backup.parent.mkdir()
        for content in ("{", "{}", '{"managers": [], "shortcut": "", "files": []}'):
            with self.subTest(content=content):
                backup.write_text(content)
                result = self.script("uninstall.sh", "--purge", check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("integrations.json", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(backup.read_text(), content)
                self.assertTrue(self.link.is_symlink())

    def test_optional_node_update_keeps_working_modules_on_failure(self):
        project = self.repo / "src/shiki"
        modules = project / "node_modules"
        modules.mkdir(parents=True)
        (modules / "old").touch()
        for name in ("package.json", "package-lock.json"):
            (project / name).write_text("{}")
        npm = self.repo / ".venv/bin/npm"
        npm.write_text("""#!/bin/sh
[ "$1" = ci ] && [ -f package-lock.json ] && [ -f package.json ] || exit 2
mkdir -p node_modules
touch node_modules/new
[ "$UPDATE" = yes ]
""")
        npm.chmod(0o755)
        self.script("install.sh")
        self.assertEqual(list(modules.iterdir()), [modules / "old"])
        self.env["UPDATE"] = "yes"
        self.script("install.sh")
        self.assertEqual(list(modules.iterdir()), [modules / "new"])
