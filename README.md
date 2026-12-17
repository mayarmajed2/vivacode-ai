# VivaCode AI — Anti-Cheating Oral Tech Verification & Bilingual Interview Readiness

Built for **Twilio Voice AI Hackathon (Track 1: The Voice AI Agent)** and **Africa AiPreneur Prize**.

## What It Does
**VivaCode AI** turns any phone call (PSTN or `$0.004/min` Twilio Voice JS SDK WebRTC) into an **anti-cheating oral code defense and spoken technical English examiner** powered by **Twilio ConversationRelay**:
- **Line-Anchored Code Probes:** Asks targeted Socratic questions tied to exact line numbers and edge-case mutations (impossible to bluff or copy-paste).
- **DTMF-Controlled Arabic↔English Scaffolding:** English-first STT (`Deepgram`) for technical accuracy; press **`2`** anytime for a deterministic **Egyptian Arabic** conceptual hint (`ElevenLabs Multilingual`), then auto-returns to English (`1`).
- **Live Proctor War-Room (`/`):** Real-time WebSocket dashboard showing live transcript, response-latency anti-cheating telemetry, barge-in tracking, and 1-click **"Call My Phone"** + **"Live WS Simulator"**.
- **Tamper-Evident Oral Tech Passport (`/passport/{id}`):** Public employer/university verification page with 3-axis rubric (Technical Authenticity, Complexity Reasoning, Spoken Tech English CEFR), WhatsApp share link, and a **SHA-256 verification hash** over `(code + transcript + rubric + telemetry)`.

## Quick Start (Local)
```bash
cp .env.example .env
uv run --with-requirements requirements.txt uvicorn app:app --reload --port 8000
```
Open `http://localhost:8000` and click **Start Live WS Simulator** to test the full ConversationRelay WebSocket + DTMF Arabic Hint + War-Room + SHA-256 Passport flow immediately (works even before adding Twilio/LLM keys!).

## Deploy to Railway / Fly.io (1-Click Persistent WebSockets)
1. Deploy this repo using the included `Dockerfile`.
2. Set `PUBLIC_BASE_URL=https://<your-app-domain>`, `LLM_API_KEY`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_PHONE_NUMBER`.
3. Point your Twilio Phone Number's **Voice Webhook** to `https://<your-app-domain>/twiml/voice` (HTTP POST).

## Tests
```bash
uv run --with-requirements requirements.txt python -m unittest discover -s tests -v
```
