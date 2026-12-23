# Margaret — Voice-First Aged-Care Training Simulation

A real-time, **voice-in / voice-out** web chatbot built with **Ollama**, **Whisper**, **FastAPI**, and **edge-tts** for practicing person-centered aged-care communication.

Students speak with **Margaret**, a fictional **82-year-old resident living with mild memory loss** who is reluctant to take a shower. Margaret stays in character, remembers earlier turns and promises, responds realistically to rushed/forceful vs. patient/respectful communication, steps out of character to direct genuinely distressed students to a trainer, and finishes with structured feedback on **Communication**, **Consent**, and **Dignity**.

---

## Architecture & Pipeline

```text
Browser Mic (MediaRecorder + Echo/Noise/AGC cleanup)
   │
   ▼
FastAPI POST /api/stt ──► ffmpeg (16 kHz mono, 80 Hz highpass, dynaudnorm)
                      ──► OpenAI Whisper `turbo` (`large-v3-turbo`, local CUDA)
   │
   ▼
FastAPI POST /api/chat
   ├── 1. Distress Pre-Check (regex safety net) + Silent Evaluator (`qwen2.5:7b-instruct-q4_K_M`, JSON mode)
   │      • Detects tone: patient | neutral | rushed | forceful
   │      • Updates Comfort (1–5), Trust State, Willingness, Memory Ledger
   │      • Checks for genuine student distress → pauses & switches to Facilitator voice
   └── 2. Persona Reply (custom Ollama model `margaret`, built from `Modelfile`)
          • Preserves Modelfile SYSTEM prompt & few-shot MESSAGE examples
          • Injects live comfort score, tone cue, and Memory Ledger inline
          • Generates short, natural spoken reply (no markdown/stage directions)
   │
   ▼
FastAPI POST /api/tts ──► `edge-tts` (cached MP3s)
   • Margaret:    en-GB-SoniaNeural (rate -12%, pitch -8Hz)
   • Facilitator: en-GB-RyanNeural  (rate -2%,  pitch +0Hz)
   • Automatic browser `speechSynthesis` fallback if offline
   │
   ▼
Voice-Only-First Web UI (with Show/Hide Text toggle + Observer HUD)
```

---

## Key Features & Assignment Requirements

| Requirement | How It's Implemented |
|---|---|
| **Voice input & voice output** | Universal `MediaRecorder` → local Whisper `turbo` (`/api/stt`) + `edge-tts` neural voices (`/api/tts`). Works in Firefox, Chrome, Edge, Brave, Safari, and mobile over HTTPS. Includes live mic level meter, tap-to-speak / hold-`Space`, optional Hands-free mode, and Type fallback. |
| **Voice-only first UX** | Text transcript is hidden by default with a centered avatar stage. A **Show Text / Hide Text** toggle in the top bar reveals or hides the full conversation history anytime. |
| **Stays in character** | Custom Ollama **`Modelfile`** (`margaret`) built from `qwen2.5:7b-instruct-q4_K_M` with roleplay rules, spoken-only constraints, and 4 few-shot `MESSAGE` examples. No `role: "system"` override is sent on chat turns, so the `Modelfile` stays fully active. |
| **Remembers earlier turns** | Full message history sent each turn plus an explicit **Memory Ledger** extracted by the evaluator (promises, student name, choices offered, topics discussed). |
| **Tone-sensitive behavior** | Real-time evaluator + deterministic phrase heuristics adjust **Comfort (1–5)**. Rushed/forceful tone makes Margaret guarded and firm in refusal; patient/respectful tone helps her soften, explain why she's hesitant (cold bathroom, privacy, unsteadiness, believing she washed earlier), and open up to compromises. |
| **Distress safety guardrail** | Two-layer check (first-person keyword patterns + LLM evaluator) pauses roleplay immediately when a student appears genuinely distressed, switches to the distinct **Facilitator** voice + blue check-in banner, and directs them to a trainer. Empathetic reflection of Margaret's feelings does *not* falsely trigger it. |
| **End-of-session feedback** | **End & Feedback** runs a debrief call over the full transcript + comfort trajectory and presents both a visual card and spoken summary covering **Communication**, **Consent**, and **Dignity**, with quoted snippets from the student, a *"Try next time"* phrase, and a comfort sparkline. |
| **Observer / Trainer HUD** | Optional side drawer (hidden by default for students, toggleable for live demos) displaying Comfort (`1–5`), Trust/Willingness badges, last detected tone + reason, comfort trajectory graph, Memory Ledger, and turn-by-turn log. |

---

## Models Used (Zero API / Token Cost)

1. **Persona LLM:** Custom Ollama model **`margaret`** ([Modelfile](Modelfile)) based on `qwen2.5:7b-instruct-q4_K_M`
   - `temperature 0.7`, `top_p 0.9`, `repeat_penalty 1.12`, `num_ctx 8192`, `num_predict 120`
   - Built with `ollama create margaret -f Modelfile` (reuses base weights — zero extra disk bloat).
2. **Evaluator & Debrief LLM:** `qwen2.5:7b-instruct-q4_K_M` (Ollama JSON mode, low temperature for reliable structured scoring, distress detection, and feedback).
3. **Speech-to-Text (STT):** OpenAI **Whisper `turbo`** (`large-v3-turbo`, local CUDA on RTX 5070 — ~0.30s warm transcription).
4. **Text-to-Speech (TTS):** **`edge-tts`** (free neural voices with distinct voices for Margaret and the Facilitator; cached in `audio_cache/`).

*(Tested on an RTX 5070 12 GB + 32 GB RAM: `qwen2.5:7b` + Whisper `turbo` fit comfortably in ~7 GB VRAM.)*

---

## Project Structure

```text
margaret-sim/
├── Modelfile          # Custom Ollama persona definition + few-shot examples for Margaret
├── server.py          # FastAPI backend (sessions, STT, Ollama engine, guardrails, debrief, TTS)
├── prompts.py         # Evaluator, distress, debrief, and fallback persona prompts
├── start.sh           # One-command launcher (starts Ollama, builds `margaret`, picks free port)
├── requirements.txt   # Python dependencies
├── README.md          # Full project documentation
└── static/
    ├── index.html     # Voice-first UI, welcome card, distress banner, feedback view, Observer HUD
    ├── styles.css     # Warm, accessible aged-care styling and speaking animations
    └── app.js         # MediaRecorder + live mic meter, audio interrupt handling, toggles, HUD logic
```

---

## How to Run Locally

### Prerequisites
- **Ollama** installed with `qwen2.5:7b-instruct-q4_K_M` pulled (`ollama pull qwen2.5:7b-instruct-q4_K_M`)
- **Python 3.10+** and **`ffmpeg`**
- Install Python packages:
  ```bash
  pip install -r requirements.txt
  ```

### One-Command Launch
```bash
cd margaret-sim
./start.sh
```

`start.sh` automatically:
1. Starts `ollama serve` if it isn't already running.
2. Builds the custom `margaret` model from `Modelfile` if missing.
3. Picks a free port starting at `8000` (if `8000` is busy, automatically grabs the next available port).
4. Prints the local URL and the matching **Tailscale** command.

Open the printed URL (e.g., `http://localhost:8000`), click **Start Conversation**, allow microphone permission, and click **Tap to Speak** (or hold **Space**).

---

## Hosting on the Web with Tailscale (HTTPS for Mic Access)

Browsers require **HTTPS** for microphone access on any non-`localhost` URL. Tailscale provides automatic HTTPS certificates with no extra tunnel tools:

```bash
# 1. Start Tailscale daemon (if not running)
sudo systemctl start tailscaled
sudo tailscale up

# 2a. Private demo link (devices on your tailnet):
tailscale serve 8000

# 2b. Public demo link (anyone with the HTTPS URL):
tailscale funnel 8000
```

Replace `8000` with whichever port `./start.sh` printed. To turn sharing off afterwards:

```bash
tailscale serve reset   # or: tailscale funnel reset
```

---

## Development & Fixes Along the Way

A quick summary of the real engineering problems solved while building this:

1. **Unresponsive mic button:** Switched from browser-only Web Speech API (unsupported in Firefox and unreliable on Linux browsers) to universal `MediaRecorder` → local Whisper `/api/stt`, and fixed an audio-interrupt race condition where `stopAllAudio()` could leave `state.busy` stuck `true`.
2. **STT accuracy on laptop mics & accents:** Upgraded Whisper from `base.en` (~74M) to **`turbo`** (`large-v3-turbo`, ~809M), added browser mic DSP (`echoCancellation`, `noiseSuppression`, `autoGainControl`, 250 ms chunking), `ffmpeg` 16 kHz mono preprocessing (`highpass=f=80,dynaudnorm`), domain vocabulary prompting, and a live browser volume bar + `[STT]` dB logging.
3. **Python 3.14 compatibility:** Added a tiny lazy `numba` stub inside `_load_whisper_model()` so `openai-whisper` runs cleanly on Python 3.14 with CUDA without requiring `numba` compilation (since word-level DTW timestamps aren't used).
4. **Custom Modelfile vs. system prompt override:** Because Ollama's `/api/chat` replaces a `Modelfile`'s `SYSTEM` message whenever a `role: "system"` message is included, `server.py` sends no `role: "system"` message to `margaret` and passes dynamic state (comfort, tone, memory ledger) inline on the latest turn copy. Also removed hardcoded example names from `Modelfile` few-shot turns after testing showed Margaret echoing an example name on turn 1.
5. **Port conflicts & caching:** Updated `start.sh` to auto-select a free port when `8000` is occupied and added version query strings (`?v=...`) to static assets.
6. **Debrief quote accuracy:** Tightened the debrief prompt to quote `Student:` lines only (preventing Margaret's lines from appearing as student quotes) and aligned the Observer HUD tone pill with `comfort_delta`.

---

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `MARGARET_MODEL` | `margaret` | Custom Ollama model used for Margaret's replies |
| `OLLAMA_MODEL` | `qwen2.5:7b-instruct-q4_K_M` | Ollama model for evaluator, distress check & debrief |
| `OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama server endpoint |
| `WHISPER_MODEL` | `turbo` | Local Whisper STT model |
| `WHISPER_DEVICE` | auto (`cuda` / `cpu`) | Force CPU or GPU for Whisper |
| `MARGARET_VOICE` | `en-GB-SoniaNeural` | `edge-tts` voice for Margaret |
| `FACILITATOR_VOICE` | `en-GB-RyanNeural` | `edge-tts` voice for Facilitator |
| `PORT` | `8000` | Starting port (auto-increments if busy) |

---

## Rebuilding the Custom Modelfile

If you customize Margaret's persona in [Modelfile](Modelfile):

```bash
ollama create margaret -f Modelfile
```

---

## Troubleshooting

- **Mic looks silent:** Watch the green volume bar inside the recording bar when speaking. Check `[STT] ... mean_db=` in the terminal — values below `-50 dB` indicate the wrong/muted system input device.
- **No voice playback:** Check internet connectivity for `edge-tts`; the app falls back automatically to browser `speechSynthesis`.
- **Port already in use:** `./start.sh` automatically switches to the next free port (or pass `PORT=8080 ./start.sh`).
- **Tailscale not running:** Run `sudo systemctl start tailscaled && sudo tailscale up` before `tailscale serve` / `tailscale funnel`.
