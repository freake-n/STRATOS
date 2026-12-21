<p align="center">
  <img src="assets/stratos.png" alt="STRATOS" width="112" />
</p>

<h1 align="center">STRATOS</h1>

<p align="center">
  <b>Voice-driven, Jarvis-style desktop AI agent for any OpenAI-compatible LLM.</b><br/>
  Floating top-center pill overlay • Skydive-style screen annotations • 0 ms local commands • Windows desktop app
</p>

---

**STRATOS** watches your active window (via Windows UI Automation and/or screenshots), listens to your voice offline via `faster-whisper`, and operates your desktop with mouse, keyboard, app launching, window tiling, voice macros, and on-screen visual guidance. Works with local **Gemini Web2API** (`http://localhost:8081/v1`), **Ollama**, **LM Studio**, the official **Gemini API**, **OpenRouter**, or any OpenAI-compatible endpoint.

## Highlights

| Capability | How it works |
|---|---|
| **Top-Center Floating Pill HUD** | Borderless, draggable Obsidian Aurora pill at top-center (`Ctrl+Alt+Space` to summon) with a live mic-reactive waveform orb, collapsible log drawer, and Windows system tray integration. |
| **3 Operating Modes** | Switch live on the pill (`DRIVE` / `GUIDE` / `DRY`): **Drive** acts on your desktop, **Guide** draws highlights/circles/arrows/steps/answer cards without ever clicking, **Dry-run** previews plans safely. |
| **Skydive-Style Visual Overlay** | Transparent click-through full-screen overlay (`WS_EX_TRANSPARENT`) flashes click reticles and renders boxes, circles, arrows, numbered step badges, and floating answer cards. |
| **0–1 ms Instant Command Grammar** | Common commands (`scroll down`, `page down`, `again`, `next tab`, `zoom in`, `find`, `click`, `snap left`, `side by side chrome and notepad`, `open downloads`, `open github.com`) run locally with zero LLM calls. |
| **Teachable Voice Macros** | Say `"teach macro morning: open chrome, snap left, open downloads"` and trigger it anytime with `"morning"`. |
| **Selection & Clipboard Lens** | Say `"read this aloud"` (offline TTS, zero LLM call) or `"summarize what I selected"` / `"fix grammar on this"` to inject selected text straight into one fast turn without clobbering your clipboard. |
| **Ambient Timers & Focus Sprints** | `"remind me in 10 minutes to check the build"`, `"start focus mode"`, `"timers"`, `"cancel timers"` with spoken alerts and floating notification cards. |
| **Offline Voice & Adaptive VAD** | Push-to-talk (`F9`, 300 ms pre-roll + 120 ms post-roll) or always-on adaptive noise-floor VAD with steady-noise escape; normalizes quiet mics and resamples non-16 kHz devices automatically. |
| **Smart Windows App Launcher** | Launches `.exe` binaries, Registry `App Paths`, Windows folders (`downloads`, `documents`, ...), URI schemes (`ms-settings:`), and installed Win32/Store/Electron apps via `Get-StartApps`. |
| **Human-First Safety** | Yields immediately if you move your physical mouse (`> 75 px`), aborts on **double-tap `Esc`**, `Ctrl+Alt+Q`, `"stop"`, or corner failsafe; blocks password fields and confirms risky/close shortcuts. |
| **Per-App Notes & Telemetry** | Save per-app preferences (`~/.stratos/app-notes.json`), inspect six-clock run latency with `--replay`, and scrub API keys/tokens automatically. |
| **MCP Server** | Expose `stratos_observe`, `stratos_act`, `stratos_run`, and `stratos_highlight` to external agents over stdio (`--mcp`). |

---

## Project Structure

```text
stratos/
├── stratos/                # Core Python package
│   ├── main.py             # CLI entry point, hotkeys, tray, and agent wiring
│   ├── agent.py            # Streaming NDJSON agent loop, mouse takeover, instant dispatch
│   ├── actions.py          # Mouse, keyboard, Windows app/folder launcher, overlay actions
│   ├── instant.py          # ~1 ms local command & window choreography grammar
│   ├── macros.py           # Teachable multi-step macros (~/.stratos/macros.json)
│   ├── timers.py           # Ambient timers, focus sprints, and spoken reminders
│   ├── selection.py        # Clipboard-safe selection lens & read-aloud
│   ├── ui.py               # Top-center Obsidian Aurora pill HUD
│   ├── overlay.py          # Transparent click-through full-screen annotation overlay
│   ├── tray.py             # Windows system tray menu (pystray)
│   ├── voice.py            # Offline STT (faster-whisper), AdaptiveVAD, TTS (pyttsx3)
│   ├── uia.py              # Windows UI Automation element tree & Z-order focus handoff
│   ├── screen.py           # Screen capture (mss), settle detection, 0-1000 grid mapping
│   ├── safety.py           # Mode gate, credential/URL/shell/hotkey safety checks
│   ├── confirm.py          # Voice/UI human-in-the-loop confirmation gate
│   ├── controller.py       # Barge-in command queue & stop-word routing
│   ├── app_notes.py        # Per-app user instructions (~/.stratos/app-notes.json)
│   ├── telemetry.py        # Six-clock JSONL logger & --replay formatter
│   ├── redact.py           # Secret & API key scrubbing
│   ├── mcp_server.py       # JSON-RPC 2.0 stdio MCP server
│   ├── llm.py              # OpenAI-compatible SSE streaming & chat client
│   ├── prompts.py          # System prompt & dynamic context builder
│   └── config.py           # Config resolution (cwd, exe dir, ~/.stratos, env overrides)
├── packaging/
│   ├── STRATOS.spec        # PyInstaller Windows app spec
│   └── stratos_app.py      # Frozen Windows app entry wrapper
├── tests/
│   ├── conftest.py         # Headless test fixtures & fakes
│   └── test_stratos.py     # Unit test suite
├── assets/
│   ├── stratos.ico         # Multi-resolution Windows icon
│   └── stratos.png         # App & tray icon
├── config.yaml             # Default runtime configuration
├── requirements.txt        # Runtime dependencies
├── requirements-dev.txt    # Dev/test dependencies
├── setup.bat               # Create .venv and install dependencies (Windows)
├── run.bat                 # Run STRATOS from .venv (Windows)
├── run.sh                  # Run STRATOS on macOS/Linux
└── build_app.bat           # Build dist\STRATOS\STRATOS.exe & Desktop/Start Menu shortcuts
```

---

## Quick Start (Windows)

### Run from source
```bat
setup.bat
run.bat --check
run.bat
```

### Build standalone Windows app (`STRATOS.exe`)
```bat
build_app.bat
```
This builds `dist\STRATOS\STRATOS.exe` (windowed, no console window), copies `config.yaml` next to it, and creates **STRATOS** shortcuts on your Desktop and Start Menu.

### macOS / Linux
```bash
chmod +x run.sh
./run.sh
```
*(UI Automation is Windows-only; on macOS/Linux keep `llm.vision: true` with a vision-capable model.)*

---

## Switching API Providers or Models

You can switch endpoints or models anytime without rebuilding:

1. **Edit `config.yaml`** (or click **Open config.yaml** in the STRATOS system tray menu when running `STRATOS.exe`):
   ```yaml
   llm:
     base_url: http://localhost:8081/v1   # or OpenAI / Gemini / OpenRouter / Ollama / LM Studio
     api_key: not-needed
     model: gemini-3.7-flash
     vision: false                       # set true for vision-capable endpoints
     stream: true
   ```
2. **Or override via environment variables**:
   - `STRATOS_BASE_URL`
   - `STRATOS_API_KEY`
   - `STRATOS_MODEL`
3. **Verify**:
   ```bat
   run.bat --check
   ```

> **Note on `gemini-web2api` anonymous mode:** When running `gemini-web2api` without cookies, image payloads return empty replies. Keep `llm.vision: false` in `config.yaml` so STRATOS uses Windows UI Automation + active window context. Set `vision: true` if you configure cookies or switch to an authenticated vision API.

---

## Usage & Controls

- **Voice**: Hold **`F9`** to speak and release, or click **`F9`** on the pill to cycle between **`F9`** (push-to-talk), **`AUTO`** (always-on adaptive VAD), and **`MUTE`**.
- **Type**: Click the pill input box or press **`Ctrl+Alt+Space`** from anywhere, type a command, and press **`Enter`**.
- **Abort / Takeover**:
  - **Double-tap `Esc`** anywhere (within 0.45 s)
  - **Move your mouse** (`> 75 px` during an active `DRIVE` run)
  - Press **`Ctrl+Alt+Q`**, click **`■`**, say **`"stop"`**, or slam the cursor into a screen corner.

### CLI Options

```text
python -m stratos --check                        # Check LLM, screen, UIA, mic, mouse/keyboard, hotkeys
python -m stratos --mode drive|guide|dry-run     # Start in a specific operating mode
python -m stratos --no-voice                     # Top pill with text input only
python -m stratos --no-hud                       # Console mode
python -m stratos --goal "open calculator"       # Run one goal and exit
python -m stratos --replay                       # Show six-clock latency breakdown of latest run
python -m stratos --notes                        # List per-app notes
python -m stratos --note-add "Notepad" "Be brief"# Add a per-app preference
python -m stratos --macros                       # List saved voice/text macros
python -m stratos --mcp                          # Run stdio MCP server
```

---

## Tests

```bat
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```
