"""Use a fake server and real private sockets. Never touch Keychain or a user's share."""
import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

import soulseek
import soulseek_pool as pool
from net import Problem
from select_books import Book


class AppSessionTests(IsolatedAsyncioTestCase):
    def test_search_socket_capacity_respects_process_limits(self):
        import resource
        for soft, hard, expected in [(256, resource.RLIM_INFINITY, 8192), (256, 512, 512),
                                     (256, 256, None), (16384, 32768, None)]:
            with self.subTest(soft=soft, hard=hard), \
                    patch("resource.getrlimit", return_value=(soft, hard)), patch("resource.setrlimit") as limit:
                soulseek.allow_peer_connections()
                if expected is None:
                    limit.assert_not_called()
                else:
                    limit.assert_called_once_with(resource.RLIMIT_NOFILE, (expected, hard))

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(dir="/tmp")))
        self.enterContext(patch.object(soulseek, "ENABLED", self.root / "soulseek.on"))
        soulseek.ENABLED.touch()
        self.prefs = dict(stayConnected=True, sharing=False, share=str(self.root), download=str(self.root))
        self.enterContext(patch("preferences.settings", return_value=self.prefs))
        self.enterContext(patch("soulseek.credentials", return_value=dict(username="fixture", password="fixture")))
        self.client = Obj(session=Mock(), start=AsyncMock(), login=AsyncMock(), stop=AsyncMock(),
                          execute=AsyncMock(), shares=Mock(shared_directories=[], report_shares=AsyncMock()),
                          network=Obj(server_connection=Obj(state=Obj(name="CONNECTED"))))
        self.enterContext(patch("soulseek.make_client", return_value=self.client))
        self.scan = self.enterContext(patch("soulseek.completed", return_value=[]))
        self.spawn = self.enterContext(patch("soulseek_pool.subprocess.Popen"))
        self.events = asyncio.Queue()

    async def start_session(self):
        task = asyncio.create_task(pool.maintain(os.getppid(), self.events.put_nowait))
        self.addAsyncCleanup(pool.cancel, task)
        await self.expect("Connecting")
        await self.expect("signed in")
        return task

    async def expect(self, text):
        self.assertIn(text, await asyncio.wait_for(self.events.get(), 3))

    async def test_no_login_without_opt_in_provider_and_parent(self):
        await pool.maintain(1, Mock())
        self.prefs["stayConnected"] = False
        await pool.maintain(os.getppid(), Mock())
        self.prefs["stayConnected"] = True
        soulseek.configure("off")
        await pool.maintain(os.getppid(), Mock())
        self.client.start.assert_not_called()

    async def test_idle_session_serves_search_and_terminal_download_then_stops(self):
        task = await self.start_session()
        self.assertIn("signed in", await soulseek.session_status())
        with patch("soulseek.search", new_callable=AsyncMock, return_value=[]):
            self.assertEqual(await soulseek.collect("A", "B"), [])
        book = Book("One", soul="reader", path="one.m4b", size=6)
        output = self.root / "custom"
        output.mkdir()
        target = output / "audio.part"

        async def receive(client, selection, partial, progress):
            self.assertIs(client, self.client)
            self.assertEqual(partial, soulseek.partial_path(book, self.root))
            partial.write_bytes(b"sample")

        with patch("soulseek.receive", receive):
            await asyncio.to_thread(soulseek.download, book, target, Mock(), output)
        self.assertEqual(target.read_bytes(), b"sample")
        self.spawn.assert_not_called()
        self.client.login.assert_awaited_once()
        self.client.stop.assert_not_called()
        self.scan.assert_not_called()
        soulseek.configure("off")
        await asyncio.wait_for(task, 3)
        self.client.stop.assert_awaited_once()
        self.assertFalse(list(self.root.glob("*.sock")))
        self.assertIn("signed out", await soulseek.session_status())

    async def test_refusal_survives_the_pool_without_echoing_peer_text(self):
        await self.start_session()
        book = Book("One", soul="reader", path="one.m4b", size=6)
        partial = soulseek.partial_path(book, self.root)
        partial.write_bytes(b"abc")
        item = Obj(state=Obj(VALUE=Obj(name="FAILED"), queue=AsyncMock()), bytes_transferred=3,
                   fail_reason="private peer message", filesize=6, is_finalized=lambda: True)
        self.client.transfers = Obj(download=AsyncMock(return_value=item))
        with self.assertRaises(soulseek.Refused) as error:
            await pool.request(book, Mock())
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(partial.read_bytes(), b"abc")
        item.state.queue.assert_awaited_once()

    async def test_parent_exit_and_sharing_changes_close_previous_session(self):
        with patch("os.getppid", return_value=123) as parent:
            task = await self.start_session()
            self.prefs["sharing"] = True
            await self.expect("Connecting")
            await self.expect("signed in")
            self.scan.assert_called_once_with(self.root)
            self.client.stop.assert_awaited_once()
            self.prefs["sharing"] = False
            await self.expect("Connecting")
            await self.expect("signed in")
            self.assertEqual(self.client.stop.await_count, 2)
            parent.return_value = 1
            await asyncio.wait_for(task, 3)
            self.assertEqual(self.client.stop.await_count, 3)
            self.assertTrue(soulseek.ENABLED.is_file())
            self.assertFalse(list(self.root.glob("*.sock")))

    async def test_network_loss_reconnects_but_rejection_stops(self):
        changed = asyncio.Event()
        task = asyncio.create_task(pool.reconnect(self.events.put_nowait, changed))
        self.addAsyncCleanup(pool.cancel, task)
        await self.expect("Connecting")
        await self.expect("signed in")
        self.client.network.server_connection.state.name = "CLOSED"
        self.client.login.side_effect = type("AuthenticationError", (Exception,), {})("private")
        await self.expect("retrying in 10s")
        changed.set()
        await self.expect("Connecting")
        with self.assertRaisesRegex(Problem, "^The Soulseek login was rejected"):
            await asyncio.wait_for(task, 3)
        self.assertEqual(self.client.login.await_count, 2)
        self.assertEqual(self.client.stop.await_count, 2)
        self.assertFalse(list(self.root.glob("*.sock")))

    async def test_route_change_wakes_retry_and_leaves_healthy_session_alone(self):
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        self.addCleanup(os.close, write)
        self.client.execute.side_effect = [TimeoutError, None]
        task = asyncio.create_task(pool.maintain(os.getppid(), self.events.put_nowait, route_fd=read))
        self.addAsyncCleanup(pool.cancel, task)
        await self.expect("Connecting")
        await self.expect("login accepted, server replies timed out · retrying in 10s")
        os.write(write, b"\n")
        await self.expect("Connecting")
        await self.expect("signed in")
        os.write(write, b"\n")
        await asyncio.sleep(.1)
        self.assertIn("signed in", await soulseek.session_status())
        self.assertEqual(self.client.login.await_count, 2)
        self.client.stop.assert_awaited_once()

    async def test_missed_heartbeat_confirms_with_same_session(self):
        self.client.execute.side_effect = [TimeoutError, None]
        with patch.object(pool, "time", Mock(monotonic=Mock(side_effect=[0, 61, 62]))), \
             patch("asyncio.sleep", AsyncMock(side_effect=[None, asyncio.CancelledError])):
            with self.assertRaises(asyncio.CancelledError):
                await pool.monitor(self.client, self.events.put_nowait)
        await self.expect("signed in")
        await self.expect("unconfirmed")
        await self.expect("signed in")
        self.assertEqual(self.client.execute.await_count, 2)
        self.client.stop.assert_not_called()
        self.client.login.assert_not_called()

    async def test_two_missed_heartbeats_still_report_a_stall(self):
        self.client.execute.side_effect = TimeoutError
        with patch.object(pool, "time", Mock(monotonic=Mock(side_effect=[0, 61]))), \
             patch("asyncio.sleep", AsyncMock()):
            with self.assertRaises(soulseek.ReplyTimeout):
                await pool.monitor(self.client, self.events.put_nowait)
        await self.expect("signed in")
        await self.expect("unconfirmed")
        self.assertTrue(self.events.empty())

    async def test_health_check_refreshes_shares_without_another_login(self):
        self.prefs["sharing"] = True
        self.client.shares.get_stats.side_effect = [(0, 0), (1, 1)]
        notify = Mock()
        with patch.object(pool, "time", Mock(monotonic=Mock(side_effect=[0, 61, 62]))), \
             patch("asyncio.sleep", AsyncMock(side_effect=[None, asyncio.CancelledError])), \
             patch("soulseek.refresh_audio", new_callable=AsyncMock) as refresh:
            with self.assertRaises(asyncio.CancelledError):
                await pool.monitor(self.client, notify)
            self.client.execute.assert_awaited_once()
            refresh.assert_awaited_once_with(self.client, self.root)
            self.client.shares.report_shares.assert_awaited_once()
            self.client.login.assert_not_called()

    async def test_turning_off_while_connecting_cancels_login(self):
        started = asyncio.Event()
        async def pending():
            started.set()
            await asyncio.Event().wait()
        self.client.login.side_effect = pending
        task = asyncio.create_task(pool.maintain(os.getppid(), self.events.put_nowait))
        self.addAsyncCleanup(pool.cancel, task)
        await asyncio.wait_for(started.wait(), 2)
        self.prefs["stayConnected"] = False
        await asyncio.wait_for(task, 3)
        self.client.stop.assert_awaited_once()
        self.assertFalse(list(self.root.glob("*.sock")))
