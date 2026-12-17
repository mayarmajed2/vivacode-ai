"""Twilio ConversationRelay WebSocket engine, DTMF bilingual scaffolding, and Passport grader."""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

from fastapi import WebSocket
from openai import AsyncOpenAI

from challenges import Challenge, get_challenge, get_challenge_by_dtmf
from db import VivaStore


class WarRoomHub:
  """In-memory pub/sub hub pushing live call events & passports to Proctor War-Room clients."""

  def __init__(self) -> None:
    self._subscribers: dict[str, set[WebSocket]] = {}
    self._global_subscribers: set[WebSocket] = set()

  async def subscribe(self, session_id: str, ws: WebSocket) -> None:
    await ws.accept()
    if session_id == "*":
      self._global_subscribers.add(ws)
    else:
      self._subscribers.setdefault(session_id, set()).add(ws)

  def unsubscribe(self, session_id: str, ws: WebSocket) -> None:
    if session_id == "*":
      self._global_subscribers.discard(ws)
    elif session_id in self._subscribers:
      self._subscribers[session_id].discard(ws)

  async def broadcast(self, session_id: str, event: dict[str, Any]) -> None:
    payload = json.dumps({"session_id": session_id, **event}, ensure_ascii=False)
    targets = list(self._subscribers.get(session_id, ())) + list(self._global_subscribers)
    dead: list[tuple[str, WebSocket]] = []
    for ws in targets:
      try:
        await ws.send_text(payload)
      except Exception:  # pylint: disable=broad-exception-caught
        dead.append((session_id, ws))
    for sid, ws in dead:
      self.unsubscribe(sid, ws)
      self.unsubscribe("*", ws)


def _make_llm_client() -> AsyncOpenAI | None:
  api_key = os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
  if not api_key:
    return None
  base_url = os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1"
  return AsyncOpenAI(api_key=api_key, base_url=base_url)


def _examiner_system_prompt(challenge: Challenge, code_text: str) -> str:
  probes_txt = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(challenge.probes))
  return (
      "You are VivaCode AI, a crisp, encouraging senior engineering oral examiner.\n"
      "You are speaking over a live phone call (Twilio ConversationRelay).\n"
      "RULES:\n"
      "- Keep EVERY spoken reply concise (2 to 3 short sentences, under 45 words) for low-latency phone audio.\n"
      "- Ask ONE line-anchored Socratic question at a time. Never read raw symbols awkwardly.\n"
      "- Probe for genuine understanding (edge cases, complexity, failure modes)—never accept vague buzzwords.\n"
      "- Conduct the exam in clear English unless explicitly instructed to give a 1-turn Egyptian Arabic hint.\n"
      "- After 3 substantive student answers, thank the candidate briefly and tell them their Oral Tech Passport is ready.\n\n"
      f"CHALLENGE: {challenge.title}\n"
      f"CODE UNDER DEFENSE:\n{code_text}\n\n"
      f"LINE-ANCHORED PROBES TO COVER:\n{probes_txt}\n"
  )


def _heuristic_rubric(
    transcript: list[dict[str, Any]],
    challenge: Challenge,
    telemetry: dict[str, Any],
) -> dict[str, Any]:
  """Deterministic fallback rubric when running offline/local demo without an LLM API key."""
  user_turns = [t["text"] for t in transcript if t.get("role") == "user"]
  joined = " ".join(user_turns).lower()
  word_count = len(joined.split())

  concept_hits = 0
  for concept in challenge.expected_concepts:
    keywords = [w for w in concept.lower().replace("/", " ").split() if len(w) >= 3]
    if any(k in joined for k in keywords):
      concept_hits += 1

  tech_auth = min(96, 48 + concept_hits * 15 + min(15, word_count // 6))
  complexity = min(95, 45 + (25 if any(k in joined for k in ("o(", "log", "linear", "redis", "hnsw", "faiss", "loop", "memory")) else 8) + concept_hits * 8)
  english = min(94, 55 + min(28, word_count // 3) - min(10, telemetry.get("arabic_hints_used", 0) * 3))
  overall = round((tech_auth * 0.45 + complexity * 0.30 + english * 0.25))

  cefr = "C1" if english >= 86 else ("B2" if english >= 74 else ("B1" if english >= 60 else "A2"))
  suspicious = int(telemetry.get("suspicious_pauses", 0))
  anti_cheat = "CLEAR" if suspicious == 0 else ("REVIEW_LATENCY" if suspicious == 1 else "FLAGGED_HIGH_LATENCY")

  return {
      "overall_score": overall,
      "technical_authenticity": tech_auth,
      "complexity_reasoning": complexity,
      "spoken_english_score": english,
      "cefr_level": cefr,
      "verdict": "VERIFIED PASS" if overall >= 70 and anti_cheat != "FLAGGED_HIGH_LATENCY" else "NEEDS COACHING",
      "anti_cheating_status": anti_cheat,
      "strengths": [
          f"Addressed {concept_hits}/{len(challenge.expected_concepts)} core line-anchored engineering concepts.",
          f"Completed {len(user_turns)} live oral defense turns with avg response latency {telemetry.get('avg_latency_ms', 0)} ms.",
      ],
      "phrasing_upgrades": [
          "State exact invariant & Big-O first: 'Because right = mid preserves the lower-bound candidate, changing to <= causes an infinite loop when left == right.'",
          "Explicitly mention failure modes and production trade-offs before proposing optimizations.",
      ],
  }


async def grade_oral_passport(
    transcript: list[dict[str, Any]],
    challenge: Challenge,
    code_text: str,
    telemetry: dict[str, Any],
) -> dict[str, Any]:
  """Produces structured dual-track rubric JSON (LLM-powered with deterministic fallback)."""
  client = _make_llm_client()
  if client is None or not any(t.get("role") == "user" for t in transcript):
    return _heuristic_rubric(transcript, challenge, telemetry)

  model = os.environ.get("LLM_GRADER_MODEL") or "gpt-4o"
  prompt = (
      "Grade this live oral technical defense transcript strictly and return ONLY valid JSON with keys:\n"
      "overall_score (0-100 int), technical_authenticity (0-100 int), complexity_reasoning (0-100 int), "
      "spoken_english_score (0-100 int), cefr_level (A2/B1/B2/C1/C2), verdict ('VERIFIED PASS' or 'NEEDS COACHING'), "
      "anti_cheating_status ('CLEAR', 'REVIEW_LATENCY', or 'FLAGGED_HIGH_LATENCY'), "
      "strengths (list of 2 concise strings), phrasing_upgrades (list of 2 concrete English technical phrasing upgrades).\n\n"
      f"Challenge: {challenge.title}\nCode:\n{code_text}\n"
      f"Expected concepts: {challenge.expected_concepts}\n"
      f"Telemetry: {json.dumps(telemetry)}\n"
      f"Transcript: {json.dumps(transcript, ensure_ascii=False)}"
  )
  try:
    resp = await client.chat.completions.create(
        model=model,
        response_format={"type": "json_object"},
        messages=[
            {"role": "system", "content": "You are a strict technical & English oral exam grader. Output JSON only."},
            {"role": "user", "content": prompt},
        ],
        temperature=0.2,
    )
    data = json.loads(resp.choices[0].message.content or "{}")
    if "overall_score" in data and "cefr_level" in data:
      return data
  except Exception:  # pylint: disable=broad-exception-caught
    pass
  return _heuristic_rubric(transcript, challenge, telemetry)


class ConversationRelaySession:
  """Handles one live Twilio ConversationRelay WebSocket call."""

  def __init__(self, ws: WebSocket, store: VivaStore, hub: WarRoomHub):
    self.ws = ws
    self.store = store
    self.hub = hub
    self.llm = _make_llm_client()
    self.chat_model = os.environ.get("LLM_CHAT_MODEL") or "gpt-4o-mini"

    self.session_id: str = ""
    self.call_sid: str = ""
    self.candidate_name: str = "Live Caller"
    self.challenge: Challenge = get_challenge("python-bsearch")
    self.code_text: str = self.challenge.code
    self.language_mode: str = "en-US"

    self.history: list[dict[str, str]] = []
    self.transcript: list[dict[str, Any]] = []
    self.active_task: asyncio.Task[None] | None = None
    self.last_assistant_done_ts: float | None = None
    self.latencies_ms: list[int] = []
    self.suspicious_pauses: int = 0
    self.barge_in_count: int = 0
    self.arabic_hints_used: int = 0
    self.probe_index: int = 0

  def _telemetry(self) -> dict[str, Any]:
    avg_ms = int(sum(self.latencies_ms) / len(self.latencies_ms)) if self.latencies_ms else 0
    return {
        "turns_completed": sum(1 for t in self.transcript if t.get("role") == "user"),
        "avg_latency_ms": avg_ms,
        "max_latency_ms": max(self.latencies_ms) if self.latencies_ms else 0,
        "suspicious_pauses": self.suspicious_pauses,
        "barge_in_count": self.barge_in_count,
        "arabic_hints_used": self.arabic_hints_used,
    }

  async def _send_text_turn(self, text: str, *, lang: str = "en-US") -> None:
    """Streams a text turn to ConversationRelay and ALWAYS ends with last: true."""
    words = text.split(" ")
    for i, w in enumerate(words):
      token = w + (" " if i < len(words) - 1 else "")
      await self.ws.send_text(json.dumps({"type": "text", "token": token, "last": False}, ensure_ascii=False))
    await self.ws.send_text(json.dumps({"type": "text", "token": "", "last": True}))
    self.last_assistant_done_ts = time.monotonic()

    self.history.append({"role": "assistant", "content": text})
    self.transcript.append({"role": "assistant", "text": text, "lang": lang, "ts": time.time()})
    await self._sync_war_room("transcript", {"role": "assistant", "text": text, "lang": lang})

  async def _set_relay_language(self, tts_lang: str, stt_lang: str = "en-US") -> None:
    """Sends Twilio ConversationRelay mid-call language switch message."""
    self.language_mode = tts_lang
    await self.ws.send_text(
        json.dumps({
            "type": "language",
            "ttsLanguage": tts_lang,
            "transcriptionLanguage": stt_lang,
        })
    )
    if self.session_id:
      self.store.update_session(self.session_id, language_mode=tts_lang)
      await self._sync_war_room("language", {"ttsLanguage": tts_lang, "transcriptionLanguage": stt_lang})

  async def _sync_war_room(self, event_type: str, data: dict[str, Any]) -> None:
    if not self.session_id:
      return
    self.store.update_session(
        self.session_id,
        transcript=self.transcript,
        telemetry=self._telemetry(),
    )
    await self.hub.broadcast(
        self.session_id,
        {"type": event_type, "data": data, "telemetry": self._telemetry()},
    )

  async def _generate_and_stream_reply(self, user_text: str) -> None:
    """Streams LLM tokens directly to Twilio ConversationRelay with offline fallback."""
    if self.llm is None:
      # Offline/local simulation response so the full WebSocket + War-Room works without API keys.
      if self.probe_index < len(self.challenge.probes):
        reply = f"Good point. Next question: {self.challenge.probes[self.probe_index]}"
        self.probe_index += 1
      else:
        reply = (
            "Great job defending your solution! I have scored your technical authenticity "
            "and spoken English fluency. Your verifiable Oral Tech Passport is ready now."
        )
      await self._send_text_turn(reply, lang="en-US")
      return

    messages = [{"role": "system", "content": _examiner_system_prompt(self.challenge, self.code_text)}] + self.history
    full_chunks: list[str] = []
    try:
      stream = await self.llm.chat.completions.create(
          model=self.chat_model,
          messages=messages,
          stream=True,
          max_tokens=160,
          temperature=0.4,
      )
      async for chunk in stream:
        delta = chunk.choices[0].delta.content if chunk.choices else None
        if delta:
          full_chunks.append(delta)
          await self.ws.send_text(json.dumps({"type": "text", "token": delta, "last": False}, ensure_ascii=False))
      await self.ws.send_text(json.dumps({"type": "text", "token": "", "last": True}))
      self.last_assistant_done_ts = time.monotonic()

      reply_text = "".join(full_chunks).strip()
      if reply_text:
        self.history.append({"role": "assistant", "content": reply_text})
        self.transcript.append({"role": "assistant", "text": reply_text, "lang": "en-US", "ts": time.time()})
        await self._sync_war_room("transcript", {"role": "assistant", "text": reply_text, "lang": "en-US"})
    except asyncio.CancelledError:
      # Aborted cleanly by barge-in interrupt; do not append unsent tail.
      raise

  async def _handle_setup(self, msg: dict[str, Any]) -> None:
    self.call_sid = str(msg.get("callSid") or "")
    params = msg.get("customParameters") if isinstance(msg.get("customParameters"), dict) else {}
    requested_sid = str(params.get("session_id") or "").strip()
    requested_ch = str(params.get("challenge_id") or "").strip()

    existing = self.store.get_session(requested_sid) if requested_sid else None
    if existing:
      self.session_id = existing["session_id"]
      self.candidate_name = existing["candidate_name"]
      self.challenge = get_challenge(existing["challenge_id"])
      self.code_text = existing.get("custom_code") or self.challenge.code
      self.store.update_session(self.session_id, call_sid=self.call_sid, status="live")
    else:
      # Cold-dial judge orphan fix: bind every unassigned inbound CallSid automatically.
      self.challenge = get_challenge(requested_ch or "python-bsearch")
      self.code_text = self.challenge.code
      created = self.store.create_session(
          candidate_name=str(params.get("candidate_name") or "Live Judge Caller"),
          challenge_id=self.challenge.id,
          call_sid=self.call_sid,
      )
      self.session_id = created["session_id"]
      self.store.update_session(self.session_id, status="live")

    await self.hub.broadcast(
        self.session_id,
        {
            "type": "session_started",
            "data": {
                "session_id": self.session_id,
                "call_sid": self.call_sid,
                "candidate_name": self.candidate_name,
                "challenge": self.challenge.to_dict(),
                "code_text": self.code_text,
            },
            "telemetry": self._telemetry(),
        },
    )

    first_q = self.challenge.probes[0]
    self.probe_index = 1
    opening = (
        f"Welcome to VivaCode AI! We are defending {self.challenge.title}. "
        f"Press 2 anytime for an Egyptian Arabic hint, or 1 for English. "
        f"First question: {first_q}"
    )
    await self._send_text_turn(opening, lang="en-US")

  async def _handle_interrupt(self, msg: dict[str, Any]) -> None:
    """Aborts active LLM stream and slices last assistant message to utteranceUntilInterrupt."""
    self.barge_in_count += 1
    if self.active_task and not self.active_task.done():
      self.active_task.cancel()
    heard = str(msg.get("utteranceUntilInterrupt") or "").strip()
    if self.history and self.history[-1]["role"] == "assistant" and heard:
      self.history[-1]["content"] = f"{heard} [interrupted]"
    await self._sync_war_room("interrupt", {"utteranceUntilInterrupt": heard})

  async def _handle_dtmf(self, msg: dict[str, Any]) -> None:
    digit = str(msg.get("digit") or "").strip()
    if self.active_task and not self.active_task.done():
      self.active_task.cancel()

    if digit == "2":
      # Deterministic Egyptian Arabic 1-turn hint without flaky auto-detect.
      self.arabic_hints_used += 1
      await self._set_relay_language(tts_lang="ar", stt_lang="en-US")
      await self._send_text_turn(self.challenge.arabic_hint, lang="ar")
      await self._set_relay_language(tts_lang="en-US", stt_lang="en-US")
      return

    if digit == "1":
      await self._set_relay_language(tts_lang="en-US", stt_lang="en-US")
      await self._send_text_turn("Switched back to English oral defense. Please continue your explanation.", lang="en-US")
      return

    # Optional challenge switch on digit 3 if called cold.
    alt = get_challenge_by_dtmf(digit)
    if alt and alt.id != self.challenge.id:
      self.challenge = alt
      self.code_text = alt.code
      self.probe_index = 1
      self.store.update_session(self.session_id, challenge_id=alt.id)
      await self._send_text_turn(f"Switched to {alt.title}. {alt.probes[0]}", lang="en-US")

  async def _handle_prompt(self, msg: dict[str, Any]) -> None:
    text = str(msg.get("voicePrompt") or "").strip()
    if not text:
      return

    latency_ms = 0
    if self.last_assistant_done_ts is not None:
      latency_ms = int((time.monotonic() - self.last_assistant_done_ts) * 1000)
      self.latencies_ms.append(latency_ms)
      if latency_ms > 9000:
        self.suspicious_pauses += 1

    self.history.append({"role": "user", "content": text})
    self.transcript.append({
        "role": "user",
        "text": text,
        "lang": str(msg.get("lang") or "en-US"),
        "latency_ms": latency_ms,
        "ts": time.time(),
    })
    await self._sync_war_room("transcript", {"role": "user", "text": text, "latency_ms": latency_ms})

    if self.active_task and not self.active_task.done():
      self.active_task.cancel()
    self.active_task = asyncio.create_task(self._generate_and_stream_reply(text))

  async def finalize_passport(self) -> dict[str, Any] | None:
    """Grades the completed session and pushes the verifiable Oral Tech Passport live."""
    if not self.session_id:
      return None
    telemetry = self._telemetry()
    rubric = await grade_oral_passport(self.transcript, self.challenge, self.code_text, telemetry)
    passport = self.store.save_passport(
        session_id=self.session_id,
        candidate_name=self.candidate_name,
        challenge_id=self.challenge.id,
        challenge_title=self.challenge.title,
        code_text=self.code_text,
        transcript=self.transcript,
        rubric=rubric,
        telemetry=telemetry,
    )
    self.store.update_session(
        self.session_id,
        status="completed",
        transcript=self.transcript,
        telemetry=telemetry,
        ended_at=time.time(),
    )
    await self.hub.broadcast(
        self.session_id,
        {"type": "passport_ready", "data": passport, "telemetry": telemetry},
    )
    return passport

  async def run(self) -> None:
    await self.ws.accept()
    try:
      while True:
        raw = await self.ws.receive_text()
        msg = json.loads(raw)
        mtype = msg.get("type")
        if mtype == "setup":
          await self._handle_setup(msg)
        elif mtype == "prompt":
          await self._handle_prompt(msg)
        elif mtype == "interrupt":
          await self._handle_interrupt(msg)
        elif mtype == "dtmf":
          await self._handle_dtmf(msg)
        elif mtype == "end":
          break
    except Exception:  # pylint: disable=broad-exception-caught
      pass
    finally:
      if self.active_task and not self.active_task.done():
        self.active_task.cancel()
      await self.finalize_passport()
