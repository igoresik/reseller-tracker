import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import launcher


class RunningPortTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.port_file = Path(self.folder.name) / "app.port"

    def test_finds_the_app_on_the_usual_port(self):
        with patch("launcher.is_running", return_value=True):
            self.assertEqual(launcher.running_port(self.port_file), launcher.PORT)

    def test_finds_the_app_on_the_port_it_was_moved_to(self):
        self.port_file.write_text("50123")
        with patch("launcher.is_running", side_effect=lambda port: port == 50123):
            self.assertEqual(launcher.running_port(self.port_file), 50123)

    def test_nothing_running_or_a_stale_file_means_none(self):
        with patch("launcher.is_running", return_value=False):
            self.assertIsNone(launcher.running_port(self.port_file))
            self.port_file.write_text("50123")
            self.assertIsNone(launcher.running_port(self.port_file))
            self.port_file.write_text("junk")
            self.assertIsNone(launcher.running_port(self.port_file))


class OpenLogTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.log = Path(self.folder.name) / "app.log"

    def write(self, text, limit=100):
        with launcher.open_log(self.log, limit) as f:
            f.write(text)

    def read(self, path):
        return path.read_text(encoding="utf-8")

    def test_a_new_start_adds_to_the_old_log(self):
        self.write("crash ")
        self.write("second run")
        self.assertEqual(self.read(self.log), "crash second run")

    def test_a_log_over_the_limit_moves_to_dot_1_and_starts_fresh(self):
        self.write("a" * 101)
        self.write("new")
        self.assertEqual(self.read(self.log), "new")
        self.assertEqual(self.read(self.log.with_name("app.log.1")), "a" * 101)

    def test_only_one_old_log_is_kept(self):
        self.write("a" * 101)
        self.write("b" * 101)
        self.write("c")
        self.assertEqual(self.read(self.log.with_name("app.log.1")), "b" * 101)
        self.assertEqual(self.read(self.log), "c")

    def test_a_log_exactly_at_the_limit_stays(self):
        self.write("a" * 100)
        self.write("b")
        self.assertFalse(self.log.with_name("app.log.1").exists())


class ShowWindowTest(unittest.TestCase):
    def test_gives_up_with_a_message_when_the_server_never_starts(self):
        with patch.object(launcher, "is_running", return_value=False), patch.object(
            launcher.time, "monotonic", side_effect=[0, 1, launcher.START_TIMEOUT + 1]
        ), patch.object(launcher.time, "sleep"), patch.object(launcher, "ctypes") as ctypes, patch.object(
            launcher.os, "_exit", side_effect=SystemExit
        ) as exit_, patch.object(launcher.subprocess, "run") as run:

            with self.assertRaises(SystemExit):
                launcher.show_window("browser", 1234)
        self.assertIn("app.log", ctypes.windll.user32.MessageBoxW.call_args.args[1])
        exit_.assert_called_once_with(1)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
