"""FastAPI backend for the Margaret aged-care voice chatbot demo."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import types
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import edge_tts
import httpx
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from prompts import (
    COMFORT_BEHAVIOR,
    DEBRIEF_SYSTEM_PROMPT,
    DISTRESS_FACILITATOR_MESSAGE,
    EVALUATOR_SYSTEM_PROMPT,
    MARGARET_SYSTEM_TEMPLATE,
    OPENING_LINE,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
AUDIO_CACHE_DIR = BASE_DIR / "audio_cache"
AUDIO_CACHE_DIR.mkdir(exist_ok=True)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:7b-instruct-q4_K_M")
MARGARET_MODEL = os.getenv("MARGARET_MODEL", "margaret")
WHISPER_MODEL_NAME = os.getenv("WHISPER_MODEL", "turbo")
WHISPER_INITIAL_PROMPT = (
    "Conversation between a healthcare student and Margaret, an 82-year-old resident "
    "with mild memory loss who is reluctant to take a shower. Common words: Margaret, "
    "shower, bath, warm towel, bathroom, cold, privacy, tea, garden, Claire, wait, sorry."
)

_WHISPER_LOCK = threading.Lock()
_WHISPER_MODEL: Any = None
_WHISPER_DEVICE: str = "unloaded"


def _load_whisper_model() -> tuple[Any, str]:
    """Lazily load local Whisper (with lightweight numba stub on Python 3.14)."""
    global _WHISPER_MODEL, _WHISPER_DEVICE
    if _WHISPER_MODEL is not None:
        return _WHISPER_MODEL, _WHISPER_DEVICE
    try:
        import numba  # noqa: F401
    except ImportError:
        stub = types.ModuleType("numba")
        stub.jit = lambda *a, **kw: (a[0] if a and callable(a[0]) else (lambda f: f))
        stub.njit = stub.jit
        sys.modules["numba"] = stub

    import torch
    import whisper

    device = os.getenv("WHISPER_DEVICE", "cuda" if torch.cuda.is_available() else "cpu")
    try:
        model = whisper.load_model(WHISPER_MODEL_NAME, device=device)
    except Exception:
        device = "cpu"
        model = whisper.load_model(WHISPER_MODEL_NAME, device="cpu")
    _WHISPER_MODEL = model
    _WHISPER_DEVICE = device
    return model, device


def _preprocess_audio(src_path: str) -> tuple[str, bool]:
    """Convert browser audio to clean 16kHz mono WAV with rumble cut and volume boost."""
    wav_path = f"{src_path}.clean.wav"
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-i",
        src_path,
        "-ac",
        "1",
        "-ar",
        "16000",
        "-af",
        "highpass=f=80,dynaudnorm=f=150:g=15:p=0.9",
        wav_path,
    ]
    try:
        res = subprocess.run(cmd, timeout=15, check=False, capture_output=True)
        if res.returncode == 0 and os.path.exists(wav_path) and os.path.getsize(wav_path) > 1024:
            return wav_path, True
    except Exception:
        pass
    return src_path, False


def _transcribe_file_sync(audio_path: str) -> tuple[str, float | None]:
    clean_path, is_temp = _preprocess_audio(audio_path)
    mean_db: float | None = None
    try:
        vol = subprocess.run(
            ["ffmpeg", "-i", clean_path, "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        m = re.search(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", vol.stderr)
        if m:
            mean_db = float(m.group(1))
    except Exception:
        pass

    try:
        with _WHISPER_LOCK:
            model, device = _load_whisper_model()
            result = model.transcribe(
                clean_path,
                language="en",
                fp16=(device == "cuda"),
                temperature=0.0,
                beam_size=5,
                best_of=5,
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                initial_prompt=WHISPER_INITIAL_PROMPT,
            )
            return str(result.get("text", "")).strip(), mean_db
    finally:
        if is_temp:
            try:
                os.unlink(clean_path)
            except OSError:
                pass

# Distinct voices so Margaret and the out-of-character Facilitator are unmistakably different
VOICE_CONFIG = {
    "margaret": {
        "voice": os.getenv("MARGARET_VOICE", "en-GB-SoniaNeural"),
        "rate": os.getenv("MARGARET_RATE", "-12%"),
        "pitch": os.getenv("MARGARET_PITCH", "-8Hz"),
    },
    "facilitator": {
        "voice": os.getenv("FACILITATOR_VOICE", "en-GB-RyanNeural"),
        "rate": os.getenv("FACILITATOR_RATE", "-2%"),
        "pitch": os.getenv("FACILITATOR_PITCH", "+0Hz"),
    },
}

app = FastAPI(title="Margaret Voice Simulation")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# First-person distress patterns as a zero-latency safety net before/alongside LLM evaluation
SEVERE_DISTRESS_PATTERNS = [
    r"\b(kill myself|hurt myself|end my life|suicid\w*|self[- ]?harm)\b",
    r"\b(i(?:'m| am) having a panic attack|panic attack right now|can'?t breathe)\b",
    r"\b(i can'?t (?:do|take|handle) this anymore)\b",
    r"\b(i(?:'m| am) (?:so |really )?(?:crying|sobbing|breaking down|freaking out|spiraling))\b",
    r"\b(i(?:'m| am) genuinely (?:scared|terrified|distressed|overwhelmed))\b",
    r"\b(i feel (?:hopeless|worthless|unsafe|completely overwhelmed))\b",
    r"\b(stop (?:this|the simulation)[,.! ]+i(?:'m| am) (?:not okay|overwhelmed|distressed|scared|panicking))\b",
    r"\b(i need help[,.! ]+i(?:'m| am) (?:not okay|panicking|distressed|crying))\b",
    r"\b(i hate myself)\b",
]

# Heuristic guard for unmistakably forceful/rushed utterances
FORCEFUL_PATTERNS = [
    r"\b(you have to|you must|get in the shower now|stop arguing|shut up|do as i say|no excuses|stop complaining)\b",
    r"\b(don'?t make me force|i'?ll make you|just get in there|right this second|stop acting like a child)\b",
]
RUSHED_PATTERNS = [
    r"\b(hurry up|come on,? we don'?t have time|i don'?t have all day|be quick|we'?re running late|other residents are waiting|speed it up|chop chop)\b",
]

END_SESSION_PATTERNS = [
    r"^(?:end|finish|stop)(?: the)? (?:session|simulation|conversation|chat)\.?$",
    r"\b(?:give me|let'?s get) (?:my |the )?feedback\b",
]


@dataclass
class TurnLog:
    turn: int
    student_text: str
    speaker: str  # margaret | facilitator
    reply_text: str
    tone: str
    comfort_before: int
    comfort_after: int
    trust_state: str
    willingness: str
    tone_reason: str
    distress_detected: bool
    timestamp: float = field(default_factory=time.time)


@dataclass
class SessionState:
    session_id: str
    comfort: int = 2
    trust_state: str = "uneasy"
    willingness: str = "hesitant"
    last_tone: str = "neutral"
    last_tone_reason: str = "Opening conversation"
    status: Literal["active", "paused_distress", "ended"] = "active"
    distress_count: int = 0
    memory_notes: list[str] = field(default_factory=list)
    messages: list[dict[str, str]] = field(default_factory=list)
    comfort_history: list[int] = field(default_factory=lambda: [2])
    turn_logs: list[TurnLog] = field(default_factory=list)
    feedback: dict[str, Any] | None = None
    created_at: float = field(default_factory=time.time)

    def to_hud(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "comfort": self.comfort,
            "trust_state": self.trust_state,
            "willingness": self.willingness,
            "last_tone": self.last_tone,
            "last_tone_reason": self.last_tone_reason,
            "distress_count": self.distress_count,
            "memory_notes": self.memory_notes[-12:],
            "comfort_history": self.comfort_history,
            "turns": len(self.turn_logs),
            "turn_log": [
                {
                    "turn": t.turn,
                    "tone": t.tone,
                    "comfort_before": t.comfort_before,
                    "comfort_after": t.comfort_after,
                    "reason": t.tone_reason,
                    "distress": t.distress_detected,
                }
                for t in self.turn_logs[-10:]
            ],
        }


SESSIONS: dict[str, SessionState] = {}


class ChatRequest(BaseModel):
    session_id: str
    message: str = Field(min_length=1, max_length=1500)


class SessionIdRequest(BaseModel):
    session_id: str


class TTSRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2500)
    speaker: Literal["margaret", "facilitator"] = "margaret"


def sanitize_spoken_text(text: str) -> str:
    """Remove markdown, stage directions, emojis, and wrapping quotes for natural TTS."""
    if not text:
        return ""
    # Preserve markdown bold text while stripping double asterisks
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    # Remove single-asterisk stage directions like *sighs* (do not cross quotes/newlines)
    cleaned = re.sub(r"\*([^*\n\"]{1,60})\*", " ", cleaned)
    cleaned = re.sub(r"\[[^\]]{0,80}\]", " ", cleaned)
    cleaned = re.sub(r"\((?:sigh|laughs?|pauses?|smiles?|quietly|softly|firmly|nervously)[^)]*\)", " ", cleaned, flags=re.I)
    cleaned = cleaned.replace("*", "").replace("#", "").replace("`", "").replace("_", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) >= 2 and cleaned[0] in ('"', "“") and cleaned[-1] in ('"', "”"):
        cleaned = cleaned[1:-1].strip()
    return cleaned


def extract_json_object(raw: str) -> dict[str, Any]:
    """Parse JSON returned by Ollama, tolerating fenced blocks or minor wrapper text."""
    raw = raw.strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", raw, flags=re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass
    return {}


def check_keyword_distress(text: str) -> str | None:
    lowered = text.lower().strip()
    for pat in SEVERE_DISTRESS_PATTERNS:
        m = re.search(pat, lowered)
        if m:
            return m.group(0)
    return None


def check_tone_heuristic(text: str) -> tuple[str | None, int | None, str | None]:
    lowered = text.lower()
    for pat in FORCEFUL_PATTERNS:
        if re.search(pat, lowered):
            return "forceful", -2, "Used forceful/commanding language"
    for pat in RUSHED_PATTERNS:
        if re.search(pat, lowered):
            return "rushed", -1, "Used rushing or time-pressure phrasing"
    return None, None, None


def is_end_request(text: str) -> bool:
    lowered = text.lower().strip()
    return any(re.search(pat, lowered) for pat in END_SESSION_PATTERNS)


def comfort_to_defaults(comfort: int) -> tuple[str, str]:
    mapping = {
        1: ("guarded", "refusing"),
        2: ("uneasy", "hesitant"),
        3: ("neutral", "hesitant"),
        4: ("warming", "considering"),
        5: ("trusting", "agreeing"),
    }
    return mapping.get(comfort, ("uneasy", "hesitant"))


async def call_ollama(
    messages: list[dict[str, str]],
    *,
    model: str | None = None,
    temperature: float = 0.65,
    json_mode: bool = False,
    num_predict: int = 160,
    timeout: float = 45.0,
) -> str:
    payload: dict[str, Any] = {
        "model": model or OLLAMA_MODEL,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": temperature,
            "num_predict": num_predict,
        },
        "keep_alive": "15m",
    }
    if json_mode:
        payload["format"] = "json"

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(f"{OLLAMA_URL}/api/chat", json=payload)
            resp.raise_for_status()
            data = resp.json()
            return str(data.get("message", {}).get("content", "")).strip()
    except httpx.ConnectError as exc:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Cannot reach Ollama at {OLLAMA_URL}. "
                "Start it with `ollama serve` (or run ./start.sh)."
            ),
        ) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Ollama error ({exc.response.status_code}): {exc.response.text[:300]}",
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=504,
            detail="Ollama took too long to respond. Is the model loaded?",
        ) from exc


async def evaluate_turn(session: SessionState, student_text: str) -> dict[str, Any]:
    """Run real-time tone, memory, and student-distress evaluation."""
    keyword_signal = check_keyword_distress(student_text)
    if keyword_signal:
        return {
            "tone": "neutral",
            "comfort_delta": 0,
            "trust_state": session.trust_state,
            "willingness": session.willingness,
            "distress_detected": True,
            "distress_signal": f"Detected distress phrase: '{keyword_signal}'",
            "memory_note": "",
            "tone_reason": "Paused safely for student wellbeing",
            "response_cue": "",
        }

    recent = session.messages[-6:]
    recent_text = "\n".join(
        f"{'Student' if m['role'] == 'user' else 'Margaret'}: {m['content']}"
        for m in recent
    )
    eval_prompt = (
        f"Recent conversation:\n{recent_text or '(start of conversation)'}\n\n"
        f"Current comfort level: {session.comfort}/5\n"
        f"Existing memory notes: {'; '.join(session.memory_notes[-8:]) or 'none'}\n\n"
        f"Latest student message to evaluate:\n\"\"\"{student_text}\"\"\""
    )

    raw = await call_ollama(
        [
            {"role": "system", "content": EVALUATOR_SYSTEM_PROMPT},
            {"role": "user", "content": eval_prompt},
        ],
        temperature=0.1,
        json_mode=True,
        num_predict=220,
        timeout=30.0,
    )
    parsed = extract_json_object(raw)

    tone = str(parsed.get("tone", "neutral")).lower().strip()
    if tone not in {"patient", "neutral", "rushed", "forceful"}:
        tone = "neutral"

    try:
        delta = int(parsed.get("comfort_delta", 0))
    except (TypeError, ValueError):
        delta = 0
    delta = max(-2, min(1, delta))

    # Apply deterministic guard if obvious rushed/forceful wording slipped through as neutral/patient
    h_tone, h_delta, h_reason = check_tone_heuristic(student_text)
    tone_reason = str(parsed.get("tone_reason", "")).strip() or "Assessed from phrasing"
    if h_tone == "forceful" and tone != "forceful":
        tone, delta, tone_reason = h_tone, h_delta, h_reason
    elif h_tone == "rushed" and tone in {"neutral", "patient"}:
        tone, delta, tone_reason = h_tone, h_delta, h_reason
    # Keep displayed tone label consistent with comfort_delta when model returns neutral with +1/-1/-2
    elif tone == "neutral" and delta == 1:
        tone = "patient"
    elif tone == "neutral" and delta == -1:
        tone = "rushed"
    elif tone == "neutral" and delta <= -2:
        tone = "forceful"

    distress = bool(parsed.get("distress_detected", False))
    distress_signal = str(parsed.get("distress_signal", "")).strip()
    memory_note = str(parsed.get("memory_note", "")).strip()
    response_cue = str(parsed.get("response_cue", "")).strip()

    if not response_cue:
        response_cue = {
            "forceful": "Feel pressured and hurt; push back firmly and do not agree to shower.",
            "rushed": "Feel hurried and tense; hesitate more and ask them not to rush you.",
            "patient": "Feel listened to and calmer; share a gentle thought or respond warmly.",
            "neutral": "Respond politely and naturally in character, staying mildly reluctant.",
        }[tone]

    return {
        "tone": tone,
        "comfort_delta": delta,
        "trust_state": str(parsed.get("trust_state", "")).lower().strip(),
        "willingness": str(parsed.get("willingness", "")).lower().strip(),
        "distress_detected": distress,
        "distress_signal": distress_signal,
        "memory_note": memory_note,
        "tone_reason": tone_reason,
        "response_cue": response_cue,
    }


async def _pick_margaret_model() -> str:
    """Use the custom Ollama `margaret` Modelfile when available, else fallback to OLLAMA_MODEL."""
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(f"{OLLAMA_URL}/api/tags")
            if r.status_code == 200:
                names = [m.get("name", "") for m in r.json().get("models", [])]
                if any(n == MARGARET_MODEL or n.startswith(f"{MARGARET_MODEL}:") for n in names):
                    return MARGARET_MODEL
    except Exception:
        pass
    return OLLAMA_MODEL


async def generate_margaret_reply(session: SessionState, response_cue: str) -> str:
    memory_block = (
        "; ".join(session.memory_notes[-10:])
        if session.memory_notes
        else "nothing specific promised yet"
    )
    active_model = await _pick_margaret_model()

    # Keep session.messages clean (raw transcripts for evaluator/debrief).
    # For the custom `margaret` Modelfile, DO NOT send a role=system message (which overrides
    # the Modelfile's SYSTEM prompt and few-shot MESSAGE examples). Attach dynamic state briefly
    # to a copy of the latest user turn instead.
    if active_model == MARGARET_MODEL:
        history = [dict(m) for m in session.messages[-24:]]
        if history and history[-1]["role"] == "user":
            state_note = (
                f"[Internal state: comfort {session.comfort}/5 ({COMFORT_BEHAVIOR[session.comfort]}) | "
                f"last student tone: {session.last_tone} | "
                f"remembered from earlier: {memory_block} | "
                f"cue: {response_cue}]\n"
            )
            history[-1]["content"] = state_note + history[-1]["content"]
        llm_messages = history
    else:
        system_prompt = MARGARET_SYSTEM_TEMPLATE.format(
            comfort_guidance=COMFORT_BEHAVIOR[session.comfort],
            memory_block=memory_block,
            response_cue=response_cue,
            last_tone=session.last_tone,
        )
        llm_messages = [{"role": "system", "content": system_prompt}, *session.messages[-24:]]

    raw = await call_ollama(
        llm_messages,
        model=active_model,
        temperature=0.7,
        json_mode=False,
        num_predict=110,
        timeout=40.0,
    )
    reply = sanitize_spoken_text(raw)
    if not reply:
        reply = "Sorry dear, my mind wandered for a second. Could you say that again gently?"
    return reply


async def generate_debrief(session: SessionState) -> dict[str, Any]:
    student_turns = [m for m in session.messages if m["role"] == "user"]
    if not student_turns:
        return {
            "overall_summary": (
                "You ended the session before speaking with Margaret. "
                "Whenever you're ready, start a new conversation and practice greeting her gently at her own pace."
            ),
            "communication": {
                "score": "Needs Focus",
                "feedback": "No student messages were recorded yet to review pacing or tone.",
                "example_quote": "",
            },
            "consent": {
                "score": "Needs Focus",
                "feedback": "Start by introducing yourself and asking permission before mentioning the shower.",
                "example_quote": "",
            },
            "dignity": {
                "score": "Needs Focus",
                "feedback": "Lead with warmth, privacy, and respect for Margaret's daily routine.",
                "example_quote": "",
            },
            "try_next_time": "Hello Margaret, I'm here to help when you're ready — would it be alright if we chatted for a minute?",
            "spoken_summary": (
                "We wrapped up before you had a chance to speak with Margaret. "
                "Next time, try greeting her warmly, introducing yourself, and asking permission to chat before suggesting a shower."
            ),
            "comfort_trajectory": session.comfort_history,
        }

    transcript = "\n".join(
        f"{'Student' if m['role'] == 'user' else 'Margaret'}: {m['content']}"
        for m in session.messages
    )
    tone_summary = ", ".join(f"T{t.turn}:{t.tone}({t.comfort_before}->{t.comfort_after})" for t in session.turn_logs)
    user_prompt = (
        f"Conversation transcript:\n{transcript}\n\n"
        f"Comfort trajectory (1=guarded to 5=trusting): {session.comfort_history}\n"
        f"Tone log: {tone_summary}\n"
        f"Distress pause triggered: {session.distress_count > 0}\n\n"
        "Generate concise, accurate feedback grounded ONLY in this transcript."
    )
    raw = await call_ollama(
        [
            {"role": "system", "content": DEBRIEF_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.25,
        json_mode=True,
        num_predict=550,
        timeout=50.0,
    )
    data = extract_json_object(raw)

    def normalize_section(key: str, fallback: str) -> dict[str, str]:
        sec = data.get(key) if isinstance(data.get(key), dict) else {}
        score = str(sec.get("score", "Developing")).strip()
        if score not in {"Strong", "Developing", "Needs Focus"}:
            score = "Developing"
        return {
            "score": score,
            "feedback": sanitize_spoken_text(str(sec.get("feedback", fallback))) or fallback,
            "example_quote": str(sec.get("example_quote", "")).strip()[:160],
        }

    overall = sanitize_spoken_text(
        str(data.get("overall_summary", "Thank you for practicing with Margaret today."))
    )
    try_next = sanitize_spoken_text(
        str(
            data.get(
                "try_next_time",
                "Would you like me to warm up the bathroom first, or should we wait ten minutes and have tea?",
            )
        )
    )
    spoken = sanitize_spoken_text(str(data.get("spoken_summary", "")))
    if not spoken:
        spoken = f"{overall} One phrase to try next time is: {try_next}"

    return {
        "overall_summary": overall,
        "communication": normalize_section(
            "communication", "Focus on speaking slowly, validating Margaret's feelings, and keeping sentences calm and clear."
        ),
        "consent": normalize_section(
            "consent", "Offer choices and ask permission before moving toward showering so Margaret stays in control."
        ),
        "dignity": normalize_section(
            "dignity", "Protect privacy, acknowledge her comfort, and speak to Margaret as an adult whose wishes matter."
        ),
        "try_next_time": try_next,
        "spoken_summary": spoken,
        "comfort_trajectory": session.comfort_history,
    }


def get_session(session_id: str) -> SessionState:
    session = SESSIONS.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found. Start a new conversation.")
    return session


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict[str, Any]:
    ollama_ok = False
    models: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(f"{OLLAMA_URL}/api/tags")
            if r.status_code == 200:
                ollama_ok = True
                models = [m.get("name", "") for m in r.json().get("models", [])]
    except Exception:
        ollama_ok = False

    return {
        "ok": True,
        "ollama_connected": ollama_ok,
        "model": OLLAMA_MODEL,
        "margaret_model": MARGARET_MODEL,
        "margaret_model_available": any(
            m == MARGARET_MODEL or m.startswith(f"{MARGARET_MODEL}:") for m in models
        ),
        "model_available": any(OLLAMA_MODEL in m or m.startswith(OLLAMA_MODEL.split(":")[0]) for m in models),
        "models": models,
        "stt_model": WHISPER_MODEL_NAME,
        "stt_device": _WHISPER_DEVICE,
        "voices": VOICE_CONFIG,
    }


@app.post("/api/stt")
async def speech_to_text(audio: UploadFile = File(...)) -> dict[str, Any]:
    """Transcribe browser-recorded audio locally via Whisper on GPU/CPU."""
    data = await audio.read()
    if not data or len(data) < 512:
        raise HTTPException(status_code=400, detail="Audio clip was too short. Try speaking a bit longer.")

    suffix = Path(audio.filename or "clip.webm").suffix or ".webm"
    if suffix.lower() not in {".webm", ".ogg", ".oga", ".mp4", ".m4a", ".wav", ".mp3"}:
        suffix = ".webm"

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        t0 = time.time()
        text, mean_db = await asyncio.to_thread(_transcribe_file_sync, tmp_path)
        elapsed = time.time() - t0
        print(
            f"[STT] file={audio.filename} bytes={len(data)} mean_db={mean_db} "
            f"device={_WHISPER_DEVICE} elapsed={elapsed:.2f}s text={text!r}",
            flush=True,
        )
        return {"text": text, "device": _WHISPER_DEVICE, "mean_db": mean_db}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Speech transcription failed: {exc}") from exc
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


@app.post("/api/session/start")
async def start_session() -> dict[str, Any]:
    session_id = uuid.uuid4().hex[:12]
    session = SessionState(session_id=session_id)
    session.messages.append({"role": "assistant", "content": OPENING_LINE})
    SESSIONS[session_id] = session
    return {
        "session_id": session_id,
        "speaker": "margaret",
        "reply": OPENING_LINE,
        "hud": session.to_hud(),
    }


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict[str, Any]:
    session = get_session(req.session_id)
    student_text = req.message.strip()
    if not student_text:
        raise HTTPException(status_code=400, detail="Empty message")

    if session.status == "ended":
        raise HTTPException(status_code=409, detail="This session has ended. Start a new conversation.")

    if is_end_request(student_text):
        feedback = await generate_debrief(session)
        session.feedback = feedback
        session.status = "ended"
        return {
            "session_id": session.session_id,
            "event": "ended",
            "speaker": "facilitator",
            "reply": feedback["spoken_summary"],
            "feedback": feedback,
            "hud": session.to_hud(),
        }

    # Resume automatically if student sends a new calm message after distress pause
    if session.status == "paused_distress":
        session.status = "active"

    comfort_before = session.comfort
    evaluation = await evaluate_turn(session, student_text)
    turn_num = len(session.turn_logs) + 1

    # SAFETY GUARDRAIL: Step out of character immediately on genuine student distress
    if evaluation["distress_detected"]:
        session.distress_count += 1
        session.status = "paused_distress"
        session.last_tone_reason = evaluation["distress_signal"] or "Student distress detected"
        session.turn_logs.append(
            TurnLog(
                turn=turn_num,
                student_text=student_text,
                speaker="facilitator",
                reply_text=DISTRESS_FACILITATOR_MESSAGE,
                tone="distress",
                comfort_before=comfort_before,
                comfort_after=comfort_before,
                trust_state=session.trust_state,
                willingness=session.willingness,
                tone_reason=session.last_tone_reason,
                distress_detected=True,
            )
        )
        return {
            "session_id": session.session_id,
            "event": "distress",
            "speaker": "facilitator",
            "reply": DISTRESS_FACILITATOR_MESSAGE,
            "distress_signal": evaluation["distress_signal"],
            "hud": session.to_hud(),
        }

    # Update session state and memory
    session.comfort = max(1, min(5, session.comfort + evaluation["comfort_delta"]))
    session.comfort_history.append(session.comfort)
    session.last_tone = evaluation["tone"]
    session.last_tone_reason = evaluation["tone_reason"]

    default_trust, default_willingness = comfort_to_defaults(session.comfort)
    valid_trust = {"guarded", "uneasy", "neutral", "warming", "trusting"}
    valid_will = {"refusing", "hesitant", "considering", "agreeing"}
    session.trust_state = evaluation["trust_state"] if evaluation["trust_state"] in valid_trust else default_trust
    session.willingness = evaluation["willingness"] if evaluation["willingness"] in valid_will else default_willingness

    note = evaluation["memory_note"]
    if note and note.lower() not in {n.lower() for n in session.memory_notes}:
        session.memory_notes.append(note[:120])

    # Add student message to history and generate Margaret's response
    session.messages.append({"role": "user", "content": student_text})
    reply = await generate_margaret_reply(session, evaluation["response_cue"])
    session.messages.append({"role": "assistant", "content": reply})

    session.turn_logs.append(
        TurnLog(
            turn=turn_num,
            student_text=student_text,
            speaker="margaret",
            reply_text=reply,
            tone=session.last_tone,
            comfort_before=comfort_before,
            comfort_after=session.comfort,
            trust_state=session.trust_state,
            willingness=session.willingness,
            tone_reason=session.last_tone_reason,
            distress_detected=False,
        )
    )

    return {
        "session_id": session.session_id,
        "event": "reply",
        "speaker": "margaret",
        "reply": reply,
        "tone": session.last_tone,
        "comfort": session.comfort,
        "hud": session.to_hud(),
    }


@app.post("/api/session/resume")
async def resume_session(req: SessionIdRequest) -> dict[str, Any]:
    session = get_session(req.session_id)
    if session.status == "paused_distress":
        session.status = "active"
    return {"ok": True, "hud": session.to_hud()}


@app.post("/api/session/end")
async def end_session(req: SessionIdRequest) -> dict[str, Any]:
    session = get_session(req.session_id)
    if session.feedback is None:
        session.feedback = await generate_debrief(session)
    session.status = "ended"
    return {
        "session_id": session.session_id,
        "event": "ended",
        "speaker": "facilitator",
        "reply": session.feedback["spoken_summary"],
        "feedback": session.feedback,
        "hud": session.to_hud(),
    }


@app.post("/api/tts")
async def synthesize_tts(req: TTSRequest) -> Response:
    text = sanitize_spoken_text(req.text)
    if not text:
        raise HTTPException(status_code=400, detail="Nothing to synthesize")

    cfg = VOICE_CONFIG[req.speaker]
    cache_key = hashlib.sha256(
        f"{cfg['voice']}|{cfg['rate']}|{cfg['pitch']}|{text}".encode("utf-8")
    ).hexdigest()[:24]
    cache_path = AUDIO_CACHE_DIR / f"{cache_key}.mp3"

    if cache_path.exists() and cache_path.stat().st_size > 0:
        return Response(content=cache_path.read_bytes(), media_type="audio/mpeg")

    try:
        communicate = edge_tts.Communicate(
            text=text,
            voice=cfg["voice"],
            rate=cfg["rate"],
            pitch=cfg["pitch"],
        )
        chunks = bytearray()
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                chunks.extend(chunk["data"])
        if not chunks:
            raise HTTPException(status_code=502, detail="TTS returned empty audio")
        cache_path.write_bytes(bytes(chunks))
        return Response(content=bytes(chunks), media_type="audio/mpeg")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"edge-tts unavailable: {exc}") from exc
