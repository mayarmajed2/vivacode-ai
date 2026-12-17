"""End-to-end tests for VivaCode AI v2 (TwiML, ConversationRelay WS, DTMF, Interrupt, SHA-256 Passport)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["VIVACODE_DB_PATH"] = os.path.join(tempfile.gettempdir(), "test_vivacode.db")
if os.path.exists(os.environ["VIVACODE_DB_PATH"]):
  os.remove(os.environ["VIVACODE_DB_PATH"])

import app as vivacode_app  # noqa: E402


class TestVivaCodeEndToEnd(unittest.TestCase):
  def setUp(self):
    self.client = TestClient(vivacode_app.app)

  def test_twiml_predeclares_en_and_ar_languages(self):
    res = self.client.post("/twiml/voice?session_id=vc_demo&challenge_id=ai-rag-pipeline")
    self.assertEqual(res.status_code, 200)
    self.assertIn("application/xml", res.headers["content-type"])
    xml = res.text
    self.assertIn("<ConversationRelay", xml)
    self.assertIn('interruptible="any"', xml)
    self.assertIn('dtmfDetection="true"', xml)
    self.assertIn('<Language code="en-US"', xml)
    self.assertIn('<Language code="ar"', xml)
    self.assertIn('name="session_id" value="vc_demo"', xml)

  def test_conversation_relay_full_lifecycle_dtmf_interrupt_and_passport(self):
    # 1. Create a session via API
    s_res = self.client.post(
        "/api/sessions",
        json={"candidate_name": "Sara Ahmed", "challenge_id": "python-bsearch"},
    )
    self.assertEqual(s_res.status_code, 200)
    sid = s_res.json()["session"]["session_id"]

    # 2. Connect War-Room + ConversationRelay WebSockets
    with self.client.websocket_connect(f"/ws/war-room/{sid}") as war_ws:
      with self.client.websocket_connect("/ws/conversation-relay") as relay_ws:
        relay_ws.send_text(
            json.dumps({
                "type": "setup",
                "callSid": "CA_TEST_123",
                "customParameters": {"session_id": sid, "challenge_id": "python-bsearch"},
            })
        )
        # Drain opening tokens until last=True
        tokens = []
        while True:
          pkt = json.loads(relay_ws.receive_text())
          self.assertEqual(pkt["type"], "text")
          tokens.append(pkt["token"])
          if pkt.get("last"):
            break
        self.assertIn("VivaCode AI", "".join(tokens))

        # Trigger DTMF 2 (Egyptian Arabic hint)
        relay_ws.send_text(json.dumps({"type": "dtmf", "digit": "2"}))
        lang_ar = json.loads(relay_ws.receive_text())
        self.assertEqual(lang_ar["type"], "language")
        self.assertEqual(lang_ar["ttsLanguage"], "ar")
        ar_tokens = []
        while True:
          pkt = json.loads(relay_ws.receive_text())
          if pkt["type"] == "text":
            ar_tokens.append(pkt["token"])
            if pkt.get("last"):
              break
        lang_en = json.loads(relay_ws.receive_text())
        self.assertEqual(lang_en["type"], "language")
        self.assertEqual(lang_en["ttsLanguage"], "en-US")

        # Send barge-in interrupt
        relay_ws.send_text(json.dumps({"type": "interrupt", "utteranceUntilInterrupt": "Welcome to VivaCode"}))

        # Send a strong spoken technical answer
        relay_ws.send_text(
            json.dumps({
                "type": "prompt",
                "voicePrompt": (
                    "If we change line 3 to left <= right with right = mid, it causes an infinite loop "
                    "when left equals right. Setting right = mid preserves the lower bound candidate in O(log n) time."
                ),
                "lang": "en-US",
            })
        )
        reply_tokens = []
        while True:
          pkt = json.loads(relay_ws.receive_text())
          if pkt["type"] == "text":
            reply_tokens.append(pkt["token"])
            if pkt.get("last"):
              break
        self.assertTrue(len("".join(reply_tokens)) > 10)

        # End call -> triggers verifiable SHA-256 Oral Tech Passport
        relay_ws.send_text(json.dumps({"type": "end"}))

      # Read War-Room events until passport_ready
      passport = None
      for _ in range(20):
        ev = json.loads(war_ws.receive_text())
        if ev["type"] == "passport_ready":
          passport = ev["data"]
          break
      self.assertIsNotNone(passport)
      self.assertTrue(passport["hash_verified"])
      self.assertEqual(passport["telemetry"]["arabic_hints_used"], 1)
      self.assertEqual(passport["telemetry"]["barge_in_count"], 1)

      # Verify public Passport API + HTML page
      p_api = self.client.get(f"/api/passports/{passport['passport_id']}")
      self.assertEqual(p_api.status_code, 200)
      self.assertTrue(p_api.json()["passport"]["hash_verified"])

      p_html = self.client.get(f"/passport/{passport['passport_id']}")
      self.assertEqual(p_html.status_code, 200)


if __name__ == "__main__":
  unittest.main()
