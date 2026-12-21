"""Exercise the shared account with a fake vault and a local Unix socket."""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

import cli
import engine
import network
import soulseek
import tui
from net import Problem, Stalled


class AccountTests(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory(dir="/tmp")))
        self.enterContext(patch.object(soulseek, "ENABLED", home / "soulseek.on"))
        self.enterContext(patch("preferences.settings", return_value={"sharing": True, "share": str(home)}))
        self.enterContext(patch("soulseek.completed", return_value=[1, 2]))
        self.index = self.enterContext(patch("soulseek.index_audio"))
        self.vault = self.enterContext(patch("keyring.backends.macOS.Keyring")).return_value
        self.saved = {soulseek.APP_SERVICE: json.dumps(dict(username="original", password="previous")),
                      soulseek.LEGACY_SERVICE: json.dumps(dict(username="older", password="old"))}
        self.vault.get_password.side_effect = lambda service, _: self.saved.get(service)
        self.vault.set_password.side_effect = lambda service, _, value: self.saved.update({service: value})
        self.vault.delete_password.side_effect = lambda service, _: self.saved.pop(service)
        self.client = Obj(session=Mock(), start=AsyncMock(), stop=AsyncMock(), login=AsyncMock(),
                          execute=AsyncMock(), shares=Obj(shared_directories=[Obj(items=[1, 2])]),
                          network=Obj(server_connection=Obj(state=Obj(name="CONNECTED"))))
        self.enterContext(patch("soulseek.make_client", return_value=self.client))

    def test_local_status_and_nonsharing_test(self):
        profile = soulseek.account()
        self.assertEqual(profile["username"], "original")
        self.assertEqual(profile["scope"], "Shared")
        self.assertEqual(profile["eligible"], 2)
        self.assertFalse(profile["enabled"])
        self.assertIn("signed out", profile["session"])
        self.client.start.assert_not_awaited()
        self.assertIn("closed", soulseek.account("test")["note"])
        self.client.stop.assert_awaited_once()
        self.client.execute.assert_awaited_once()
        self.index.assert_not_called()
        self.vault.set_password.assert_not_called()

    def test_replace_forget_and_no_password_in_reply(self):
        older = self.saved[soulseek.LEGACY_SERVICE]
        soulseek.ENABLED.touch()
        result = engine.run(dict(action="account", command="login", username=" updated ", password="private value"))
        self.assertNotIn("private value", json.dumps(result))
        self.assertNotIn("password", json.dumps(result))
        self.assertEqual(result["account"]["username"], "updated")
        self.assertEqual(soulseek.credentials()["password"], "private value")
        self.index.assert_not_called()
        self.assertTrue(result["enabled"])
        with soulseek.login_lock(), self.assertRaises(soulseek.Busy):
            soulseek.account("forget")
        self.assertTrue(soulseek.ENABLED.is_file())
        result = engine.run(dict(action="account", command="forget"))
        self.assertEqual(result["account"]["username"], "")
        self.assertFalse(result["enabled"])
        self.assertEqual(self.saved, {soulseek.LEGACY_SERVICE: older})

    def test_terminal_and_packaged_app_read_same_verified_login(self):
        with patch("sys.frozen", True, create=True):
            self.assertEqual(soulseek.account()["username"], "original")
            soulseek.account("login", "shared", "fixture")
        self.assertEqual(soulseek.account()["username"], "shared")
        soulseek.account("login", "another", "fixture")
        with patch("sys.frozen", True, create=True):
            self.assertEqual(soulseek.account()["username"], "another")
            soulseek.account("forget")
        self.assertIsNone(soulseek.credentials(optional=True))

    def test_legacy_import_requires_empty_shared_item_and_server_reply(self):
        before = self.saved.copy()
        with self.assertRaisesRegex(Problem, "already exists"):
            soulseek.account("import")
        self.client.start.assert_not_called()
        self.assertEqual(self.saved, before)
        del self.saved[soulseek.APP_SERVICE]
        self.client.execute.side_effect = TimeoutError
        self.assertRaises(Stalled, soulseek.account, "import")
        self.vault.set_password.assert_not_called()
        self.client.execute.side_effect = None
        profile = soulseek.account("import")
        self.assertEqual(profile["username"], "older")
        self.assertNotIn("password", json.dumps(profile))
        self.assertEqual(self.saved[soulseek.LEGACY_SERVICE], before[soulseek.LEGACY_SERVICE])
        self.assertEqual(self.saved[soulseek.APP_SERVICE], before[soulseek.LEGACY_SERVICE])
        self.index.assert_not_called()

    def test_timeout_rejection_and_bad_input_preserve_previous_login(self):
        for name, password in [("", "fake"), ("reader", ""), ("bad\nname", "fake")]:
            self.assertRaises(Problem, soulseek.account, "login", name, password)
        self.client.execute.side_effect = TimeoutError
        self.assertRaises(Stalled, soulseek.account, "login", "new", "fake")
        self.client.login.side_effect = type("AuthenticationError", (Exception,), {})("fake")
        with self.assertRaisesRegex(Problem, "^The Soulseek login was rejected"):
            soulseek.account("login", "new", "fake")
        self.vault.set_password.assert_not_called()
        self.assertEqual(soulseek.credentials()["username"], "original")
        self.assertFalse(soulseek.ENABLED.exists())

    def test_failed_keychain_readback_restores_previous_value(self):
        before = self.saved.copy()
        self.vault.get_password.side_effect = [self.saved[soulseek.APP_SERVICE], None]
        self.assertRaises(Problem, soulseek.account, "login", "new", "fake")
        self.assertEqual(before, self.saved)

    def test_status_checks_live_session_and_current_index(self):
        async def check():
            with soulseek.login_lock():
                self.assertIn("unconfirmed", await soulseek.session_status())
                async with soulseek.share_searches(self.client):
                    self.assertIn("signed in · 2 M4Bs", await soulseek.session_status())
                    self.client.execute.assert_not_called()
                    soulseek.ENABLED.touch()
                    self.client.execute.return_value = Obj(shared_file_count=1)
                    row = await asyncio.to_thread(network.probe, "Soulseek")
                    self.assertEqual(row["state"], "Reachable")
                    self.assertIn("2 M4Bs indexed", row["detail"])
                    self.assertIn("server reports 1 shared", row["detail"])
                    self.client.execute.side_effect = TimeoutError
                    row = await asyncio.to_thread(network.probe, "Soulseek")
                    self.assertNotEqual(row["state"], "Reachable")
                    self.assertIn("unconfirmed", row["detail"])
                    self.client.network.server_connection.state.name = "CLOSED"
                    self.assertIn("Disconnected", await soulseek.session_status())
            self.assertIn("signed out", await soulseek.session_status())
        asyncio.run(check())

    def test_home_k_opens_account_instead_of_moving_up(self):
        win = Mock()
        win.getmaxyx.return_value = (20, 90)
        win.get_wch.side_effect = ["K", "q"]
        with patch("tui.curses.curs_set"), patch("tui.curses.has_colors", return_value=False), \
             patch("tui.screen"), patch("tui.draw"), patch("tui.soulseek_screen") as account:
            tui.main(win)
        account.assert_called_once_with(win)

    def test_terminal_guards(self):
        with patch("sys.stdin.isatty", return_value=False):
            self.assertRaises(Problem, cli.manage_account, Obj(action="login"))
        self.assertRaises(Problem, cli.manage_account, Obj(action="forget", yes=False))
        self.vault.delete_password.assert_not_called()
        win = Mock()
        win.getmaxyx.return_value = (20, 80)
        win.get_wch.side_effect = list(" test \n")
        with patch("tui.screen"), patch("tui.draw") as draw:
            self.assertEqual(tui.prompt(win, "Password", secret=True), " test ")
            self.assertNotIn("test", str(draw.call_args_list))
            self.assertIn("••••••", str(draw.call_args_list))
