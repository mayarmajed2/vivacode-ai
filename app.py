"""FastAPI server for VivaCode AI v2 (Twilio ConversationRelay + Voice SDK + War-Room)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from challenges import get_challenge, list_challenges
from conversation_relay import ConversationRelaySession, WarRoomHub
from db import VivaStore

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="VivaCode AI v2", version="2.0.0")
store = VivaStore()
hub = WarRoomHub()


class CreateSessionReq(BaseModel):
  candidate_name: str = "Student"
  challenge_id: str = "python-bsearch"
  custom_code: str | None = None


class OutboundCallReq(BaseModel):
  to_phone: str
  session_id: str | None = None
  candidate_name: str = "Twilio Judge"
  challenge_id: str = "python-bsearch"


class VoiceTokenReq(BaseModel):
  identity: str = "student_pilot"
  session_id: str | None = None


def _public_base_url(request: Request) -> str:
  env_url = (os.environ.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
  if env_url:
    return env_url
  return str(request.base_url).rstrip("/")


def _ws_url_from_http(base_url: str, path: str) -> str:
  if base_url.startswith("https://"):
    return "wss://" + base_url[len("https://") :] + path
  if base_url.startswith("http://"):
    return "ws://" + base_url[len("http://") :] + path
  return base_url + path


def build_conversation_relay_twiml(
    ws_url: str,
    *,
    session_id: str = "",
    challenge_id: str = "python-bsearch",
    candidate_name: str = "",
) -> str:
  """Builds TwiML <Connect><ConversationRelay> with pre-declared EN + AR languages."""
  tts_provider = os.environ.get("TTS_PROVIDER", "ElevenLabs")
  stt_provider = os.environ.get("STT_PROVIDER", "Deepgram")
  en_voice = os.environ.get("EN_VOICE_ID", "UgBBYS2sOqTuMpoF3BR0")
  ar_voice = os.environ.get("AR_VOICE_ID", "EXAVITQu4vr4xnSDxMaL")

  params_xml = ""
  if session_id:
    params_xml += f'      <Parameter name="session_id" value="{escape(session_id)}" />\n'
  if challenge_id:
    params_xml += f'      <Parameter name="challenge_id" value="{escape(challenge_id)}" />\n'
  if candidate_name:
    params_xml += f'      <Parameter name="candidate_name" value="{escape(candidate_name)}" />\n'

  return (
      '<?xml version="1.0" encoding="UTF-8"?>\n'
      "<Response>\n"
      "  <Connect>\n"
      f'    <ConversationRelay url="{escape(ws_url)}" '
      f'ttsProvider="{escape(tts_provider)}" '
      f'transcriptionProvider="{escape(stt_provider)}" '
      'language="en-US" '
      f'voice="{escape(en_voice)}" '
      'interruptible="any" '
      'dtmfDetection="true">\n'
      f'      <Language code="en-US" ttsProvider="{escape(tts_provider)}" voice="{escape(en_voice)}" '
      f'transcriptionProvider="{escape(stt_provider)}" />\n'
      f'      <Language code="ar" ttsProvider="{escape(tts_provider)}" voice="{escape(ar_voice)}" '
      f'transcriptionProvider="{escape(stt_provider)}" />\n'
      f"{params_xml}"
      "    </ConversationRelay>\n"
      "  </Connect>\n"
      "</Response>\n"
  )


@app.get("/", response_class=HTMLResponse)
async def war_room_page() -> FileResponse:
  return FileResponse(STATIC_DIR / "index.html")


@app.get("/passport/{passport_id}", response_class=HTMLResponse)
async def passport_page(passport_id: str) -> FileResponse:
  if not store.get_passport(passport_id):
    raise HTTPException(status_code=404, detail="Oral Tech Passport not found")
  return FileResponse(STATIC_DIR / "passport.html")


@app.get("/health")
async def health() -> dict[str, Any]:
  return {
      "ok": True,
      "twilio_configured": bool(os.environ.get("TWILIO_ACCOUNT_SID") and os.environ.get("TWILIO_AUTH_TOKEN")),
      "llm_configured": bool(os.environ.get("LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")),
      "twilio_phone": os.environ.get("TWILIO_PHONE_NUMBER") or "",
  }


@app.get("/api/challenges")
async def api_challenges() -> dict[str, Any]:
  return {"challenges": list_challenges()}


@app.post("/api/sessions")
async def api_create_session(req: CreateSessionReq) -> dict[str, Any]:
  ch = get_challenge(req.challenge_id)
  sess = store.create_session(
      candidate_name=req.candidate_name.strip() or "Candidate",
      challenge_id=ch.id,
      custom_code=req.custom_code.strip() if req.custom_code else None,
  )
  return {"session": sess, "challenge": ch.to_dict()}


@app.get("/api/sessions")
async def api_list_sessions() -> dict[str, Any]:
  return {"sessions": store.list_recent_sessions(limit=25)}


@app.get("/api/sessions/{session_id}")
async def api_get_session(session_id: str) -> dict[str, Any]:
  sess = store.get_session(session_id)
  if not sess:
    raise HTTPException(status_code=404, detail="Session not found")
  return {"session": sess, "challenge": get_challenge(sess["challenge_id"]).to_dict()}


@app.get("/api/passports/{passport_id}")
async def api_get_passport(passport_id: str) -> dict[str, Any]:
  passport = store.get_passport(passport_id)
  if not passport:
    raise HTTPException(status_code=404, detail="Passport not found")
  return {"passport": passport}


@app.api_route("/twiml/voice", methods=["GET", "POST"])
async def twiml_voice(
    request: Request,
    session_id: str = Query(default=""),
    challenge_id: str = Query(default="python-bsearch"),
    candidate_name: str = Query(default=""),
) -> Response:
  """TwiML webhook for BOTH inbound PSTN calls and Browser WebRTC Voice SDK calls."""
  if request.method == "POST":
    try:
      form = await request.form()
      session_id = session_id or str(form.get("session_id") or "")
      challenge_id = str(form.get("challenge_id") or challenge_id or "python-bsearch")
      candidate_name = candidate_name or str(form.get("candidate_name") or "")
    except Exception:  # pylint: disable=broad-exception-caught
      pass

  base = _public_base_url(request)
  ws_url = _ws_url_from_http(base, "/ws/conversation-relay")
  xml = build_conversation_relay_twiml(
      ws_url,
      session_id=session_id,
      challenge_id=challenge_id,
      candidate_name=candidate_name,
  )
  return Response(content=xml, media_type="application/xml")


@app.post("/api/call/outbound")
async def api_outbound_call(req: OutboundCallReq, request: Request) -> dict[str, Any]:
  """Triggers a live Twilio PSTN outbound call to a judge or candidate phone."""
  sid = os.environ.get("TWILIO_ACCOUNT_SID")
  token = os.environ.get("TWILIO_AUTH_TOKEN")
  from_num = os.environ.get("TWILIO_PHONE_NUMBER")
  if not (sid and token and from_num):
    raise HTTPException(
        status_code=400,
        detail="Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_PHONE_NUMBER in .env for live PSTN calls.",
    )

  session_id = req.session_id
  if not session_id:
    created = store.create_session(candidate_name=req.candidate_name, challenge_id=req.challenge_id)
    session_id = created["session_id"]

  base = _public_base_url(request)
  qs = urlencode({"session_id": session_id, "challenge_id": req.challenge_id, "candidate_name": req.candidate_name})
  twiml_url = f"{base}/twiml/voice?{qs}"

  from twilio.rest import Client  # lazy import

  client = Client(sid, token)
  call = client.calls.create(to=req.to_phone, from_=from_num, url=twiml_url)
  store.update_session(session_id, call_sid=call.sid, status="ringing")
  return {"ok": True, "call_sid": call.sid, "session_id": session_id}


@app.post("/api/voice-token")
async def api_voice_token(req: VoiceTokenReq) -> dict[str, Any]:
  """Mints a Twilio Voice JS SDK AccessToken for $0.004/min WebRTC student pilot calls."""
  acc_sid = os.environ.get("TWILIO_ACCOUNT_SID")
  api_key = os.environ.get("TWILIO_API_KEY_SID")
  api_secret = os.environ.get("TWILIO_API_KEY_SECRET")
  app_sid = os.environ.get("TWILIO_TWIML_APP_SID")
  if not (acc_sid and api_key and api_secret and app_sid):
    raise HTTPException(
        status_code=400,
        detail="Set TWILIO_ACCOUNT_SID, TWILIO_API_KEY_SID, TWILIO_API_KEY_SECRET, and TWILIO_TWIML_APP_SID for WebRTC browser calls.",
    )

  from twilio.jwt.access_token import AccessToken
  from twilio.jwt.access_token.grants import VoiceGrant

  access_token = AccessToken(acc_sid, api_key, api_secret, identity=req.identity, ttl=3600)
  access_token.add_grant(VoiceGrant(outgoing_application_sid=app_sid, incoming_allow=False))
  jwt_str = access_token.to_jwt()
  if isinstance(jwt_str, bytes):
    jwt_str = jwt_str.decode("utf-8")
  return {"token": jwt_str, "identity": req.identity, "session_id": req.session_id}


@app.websocket("/ws/conversation-relay")
async def ws_conversation_relay(ws: WebSocket) -> None:
  session = ConversationRelaySession(ws, store, hub)
  await session.run()


@app.websocket("/ws/war-room/{session_id}")
async def ws_war_room(ws: WebSocket, session_id: str) -> None:
  await hub.subscribe(session_id, ws)
  try:
    while True:
      await ws.receive_text()
  except WebSocketDisconnect:
    hub.unsubscribe(session_id, ws)
