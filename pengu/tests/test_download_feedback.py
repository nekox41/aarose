import json
import threading
import unittest
from unittest.mock import MagicMock, patch

from pengu.communication.broadcaster import Broadcaster
from pengu.communication.message_handler import MessageHandler


class DownloadFeedbackTests(unittest.TestCase):
    def test_broadcaster_skin_download_status_json(self):
        ws = MagicMock()
        broadcaster = Broadcaster(ws, MagicMock(), MagicMock())
        with patch.object(broadcaster, "_send_message") as send:
            broadcaster.broadcast_skin_download_status(
                status="downloaded",
                skin_id="1001",
                skin_name="Yasuo",
                elapsed_s=1.25,
                node="fastly.jsdelivr.net",
            )
        payload = json.loads(send.call_args.args[0])
        self.assertEqual(payload["type"], "skin-download-status")
        self.assertEqual(payload["status"], "downloaded")
        self.assertEqual(payload["skinId"], "1001")
        self.assertEqual(payload["skinName"], "Yasuo")
        self.assertEqual(payload["elapsedSeconds"], 1.25)
        self.assertEqual(payload["node"], "fastly.jsdelivr.net")

    def test_message_handler_speed_test_emits_busy_and_result(self):
        done = threading.Event()
        sent = []

        handler = MessageHandler.__new__(MessageHandler)
        handler._speed_test_lock = threading.Lock()
        handler._send_response = lambda msg: (
            sent.append(json.loads(msg)),
            done.set() if not json.loads(msg).get("busy") else None,
        )

        with patch("utils.download.skin_cache.cache.speed_test", return_value={"ok": True, "rateBytesPerSec": 1024, "node": "a.example", "sampleSeconds": 1.0, "estimateSeconds": 2.0, "waitSeconds": 15, "withinLimit": True}):
            handler._route("download-speed-test", {"type": "download-speed-test"})
            self.assertTrue(done.wait(2))

        self.assertEqual(sent[0]["type"], "download-speed-test-result")
        self.assertTrue(sent[0]["busy"])
        self.assertEqual(sent[1]["type"], "download-speed-test-result")
        self.assertFalse(sent[1]["busy"])
        self.assertTrue(sent[1]["ok"])


if __name__ == "__main__":
    unittest.main()
