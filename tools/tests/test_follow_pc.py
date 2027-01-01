# SPDX-License-Identifier: MIT
"""Target host "auto": follow the PC the headset is streaming from."""
import contextlib
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "headset"))
import frameeye_osc as sender
import frameeye_overlay as overlay
from test_osc_smoothing import V5, memory, record

HEADER = "   sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
LISTENING = " 1114: 00000000:28A0 00000000:0000 07 00000000:00000000 00:00000000 00000000  1000        0 1\n"
OTHER_APP = " 1181: 014E230A:88E3 1C4E230A:6CDE 01 00000000:00000000 00:00000000 00000000  1000        0 2\n"
LOOPBACK = " 1182: 0100007F:28A0 0100007F:6CDE 01 00000000:00000000 00:00000000 00000000  1000        0 3\n"


def link(address):
    """Steam Link's connected socket as /proc/net/udp prints it on the (little-endian) headset."""
    return (" 1114: CB0200C0:28A0 %s:28A0 01 00001B00:00000000 00:00000000 00000000  1000        0 4\n"
            % socket.inet_aton(address)[::-1].hex().upper())


class StreamingPc(unittest.TestCase):
    def find(self, *rows):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "udp"
            path.write_text(HEADER + "".join(rows))
            return sender.streaming_pc(str(path))

    def test_finds_only_the_connected_steam_link_peer(self):
        self.assertEqual(self.find(LISTENING, OTHER_APP, LOOPBACK, link("192.0.2.29")), "192.0.2.29")
        self.assertIsNone(self.find(LISTENING, OTHER_APP, LOOPBACK))

    def test_unreadable_or_odd_table_is_no_pc(self):
        self.assertIsNone(sender.streaming_pc("/nonexistent/udp"))
        self.assertIsNone(self.find("garbage\n", " 1: x:y z 01\n"))


class AutoTarget(unittest.TestCase):
    def runtime(self, *argv):
        runtime = sender.SenderRuntime(sender.build_parser().parse_args(argv))
        self.addCleanup(runtime.sock.close)
        runtime.layout = V5
        return runtime

    def send(self, runtime, pc):
        """Destinations of one sample while streaming from pc."""
        runtime._next_pc_check = 0.0
        with patch.object(sender, "streaming_pc", return_value=pc), patch.object(runtime, "sock") as sock:
            _, _, errors = runtime.send_record(memory(record(1)), 1)
        self.assertEqual(errors, 0)
        return {call.args[1] for call in sock.sendto.call_args_list}

    def test_follows_a_new_address_and_keeps_the_last_one(self):
        runtime = self.runtime("--raw", "auto:9021", "--target", "auto:9000")
        self.assertEqual(self.send(runtime, None), set())
        self.assertEqual(self.send(runtime, "192.0.2.31"), {("192.0.2.31", 9021), ("192.0.2.31", 9000)})
        self.assertEqual(self.send(runtime, "192.0.2.29"), {("192.0.2.29", 9021), ("192.0.2.29", 9000)})
        self.assertEqual(self.send(runtime, None), {("192.0.2.29", 9021), ("192.0.2.29", 9000)})
        self.assertEqual(runtime.snapshot()["pc"], "192.0.2.29")

    def test_fixed_address_is_not_overridden(self):
        runtime = self.runtime("--raw", "192.0.2.10:9021")
        self.assertEqual(self.send(runtime, "192.0.2.29"), {("192.0.2.10", 9021)})


class AutoSetting(unittest.TestCase):
    def install(self, config, *argv):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "frameeye.conf.json"
            path.write_text(json.dumps(config))
            with patch.multiple(overlay, CONFIG=str(path), MANIFEST=str(Path(d) / "m"),
                                register_files=lambda enable: ("a", "b"), register_live=lambda *a, **k: ""), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(overlay.main(["--install", "--log-file", "", *argv]), 0)
            return json.loads(path.read_text())

    def test_address_field_accepts_auto(self):
        self.assertEqual(overlay.normalize_address("auto", 9021), "auto:9021")

    def test_reinstall_moves_direct_osc_to_the_new_address(self):
        old = {"raw": ["192.0.2.31:9021"], "target": "192.0.2.31:9000", "wink_detection": False}
        self.assertEqual(self.install(old, "--raw", "auto:9021"),
                         {"raw": ["auto:9021"], "target": "auto:9000", "wink_detection": False, "enabled": True})
        self.assertIsNone(self.install({**old, "target": None}, "--raw", "auto:9021")["target"])


if __name__ == "__main__":
    unittest.main()
