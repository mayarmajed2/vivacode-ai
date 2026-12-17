"""SQLite persistence and SHA-256 verifiable Oral Tech Passport store."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from typing import Any


def _canonical_json(obj: Any) -> str:
  return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_passport_hash(
    code_text: str,
    transcript: list[dict[str, Any]],
    rubric: dict[str, Any],
    telemetry: dict[str, Any],
) -> str:
  """Computes a tamper-evident SHA-256 hash over code + transcript + rubric + telemetry."""
  payload = _canonical_json({
      "code_sha256": hashlib.sha256(code_text.encode("utf-8")).hexdigest(),
      "transcript": transcript,
      "rubric": rubric,
      "telemetry": telemetry,
  })
  return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class VivaStore:
  """Lightweight SQLite store for live viva sessions and verifiable passports."""

  def __init__(self, db_path: str | None = None):
    self.db_path = db_path or os.environ.get("VIVACODE_DB_PATH", "vivacode.db")
    self._init_db()

  def _conn(self) -> sqlite3.Connection:
    conn = sqlite3.connect(self.db_path)
    conn.row_factory = sqlite3.Row
    return conn

  def _init_db(self) -> None:
    with self._conn() as conn:
      conn.execute(
          """
          CREATE TABLE IF NOT EXISTS sessions (
            session_id TEXT PRIMARY KEY,
            call_sid TEXT,
            candidate_name TEXT NOT NULL,
            challenge_id TEXT NOT NULL,
            custom_code TEXT,
            status TEXT NOT NULL,
            language_mode TEXT NOT NULL DEFAULT 'en-US',
            created_at REAL NOT NULL,
            ended_at REAL,
            transcript_json TEXT NOT NULL DEFAULT '[]',
            telemetry_json TEXT NOT NULL DEFAULT '{}'
          )
          """
      )
      conn.execute(
          """
          CREATE TABLE IF NOT EXISTS passports (
            passport_id TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            candidate_name TEXT NOT NULL,
            challenge_id TEXT NOT NULL,
            challenge_title TEXT NOT NULL,
            code_text TEXT NOT NULL,
            transcript_json TEXT NOT NULL,
            rubric_json TEXT NOT NULL,
            telemetry_json TEXT NOT NULL,
            verification_hash TEXT NOT NULL,
            created_at REAL NOT NULL
          )
          """
      )

  def create_session(
      self,
      *,
      candidate_name: str,
      challenge_id: str,
      custom_code: str | None = None,
      call_sid: str | None = None,
      session_id: str | None = None,
  ) -> dict[str, Any]:
    sid = session_id or f"vc_{secrets.token_hex(3)}"
    now = time.time()
    with self._conn() as conn:
      conn.execute(
          """
          INSERT INTO sessions (session_id, call_sid, candidate_name, challenge_id, custom_code, status, created_at)
          VALUES (?, ?, ?, ?, ?, 'pending', ?)
          """,
          (sid, call_sid, candidate_name or "Candidate", challenge_id, custom_code, now),
      )
    return self.get_session(sid)  # type: ignore[return-value]

  def get_session(self, session_id: str) -> dict[str, Any] | None:
    with self._conn() as conn:
      row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
    if not row:
      return None
    d = dict(row)
    d["transcript"] = json.loads(d.pop("transcript_json") or "[]")
    d["telemetry"] = json.loads(d.pop("telemetry_json") or "{}")
    return d

  def update_session(
      self,
      session_id: str,
      *,
      call_sid: str | None = None,
      challenge_id: str | None = None,
      status: str | None = None,
      language_mode: str | None = None,
      transcript: list[dict[str, Any]] | None = None,
      telemetry: dict[str, Any] | None = None,
      ended_at: float | None = None,
  ) -> None:
    fields: list[str] = []
    values: list[Any] = []
    if call_sid is not None:
      fields.append("call_sid = ?")
      values.append(call_sid)
    if challenge_id is not None:
      fields.append("challenge_id = ?")
      values.append(challenge_id)
    if status is not None:
      fields.append("status = ?")
      values.append(status)
    if language_mode is not None:
      fields.append("language_mode = ?")
      values.append(language_mode)
    if transcript is not None:
      fields.append("transcript_json = ?")
      values.append(json.dumps(transcript, ensure_ascii=False))
    if telemetry is not None:
      fields.append("telemetry_json = ?")
      values.append(json.dumps(telemetry, ensure_ascii=False))
    if ended_at is not None:
      fields.append("ended_at = ?")
      values.append(ended_at)
    if not fields:
      return
    values.append(session_id)
    with self._conn() as conn:
      conn.execute(f"UPDATE sessions SET {', '.join(fields)} WHERE session_id = ?", values)

  def list_recent_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
    with self._conn() as conn:
      rows = conn.execute(
          "SELECT session_id, call_sid, candidate_name, challenge_id, status, language_mode, created_at, ended_at "
          "FROM sessions ORDER BY created_at DESC LIMIT ?",
          (limit,),
      ).fetchall()
    return [dict(r) for r in rows]

  def save_passport(
      self,
      *,
      session_id: str,
      candidate_name: str,
      challenge_id: str,
      challenge_title: str,
      code_text: str,
      transcript: list[dict[str, Any]],
      rubric: dict[str, Any],
      telemetry: dict[str, Any],
  ) -> dict[str, Any]:
    pid = f"OTP-{secrets.token_hex(4).upper()}"
    vhash = compute_passport_hash(code_text, transcript, rubric, telemetry)
    now = time.time()
    with self._conn() as conn:
      conn.execute(
          """
          INSERT INTO passports (
            passport_id, session_id, candidate_name, challenge_id, challenge_title,
            code_text, transcript_json, rubric_json, telemetry_json, verification_hash, created_at
          ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
          """,
          (
              pid,
              session_id,
              candidate_name,
              challenge_id,
              challenge_title,
              code_text,
              json.dumps(transcript, ensure_ascii=False),
              json.dumps(rubric, ensure_ascii=False),
              json.dumps(telemetry, ensure_ascii=False),
              vhash,
              now,
          ),
      )
    return self.get_passport(pid)  # type: ignore[return-value]

  def get_passport(self, passport_id: str) -> dict[str, Any] | None:
    with self._conn() as conn:
      row = conn.execute("SELECT * FROM passports WHERE passport_id = ?", (passport_id,)).fetchone()
    if not row:
      return None
    d = dict(row)
    d["transcript"] = json.loads(d.pop("transcript_json") or "[]")
    d["rubric"] = json.loads(d.pop("rubric_json") or "{}")
    d["telemetry"] = json.loads(d.pop("telemetry_json") or "{}")
    expected = compute_passport_hash(d["code_text"], d["transcript"], d["rubric"], d["telemetry"])
    d["hash_verified"] = expected == d["verification_hash"]
    return d
