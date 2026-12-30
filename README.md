# Gideon

A desktop assistant for Linux that lives in a notch at the top of your screen. Say its name or click it, ask by voice or by typing, and it answers in the notch and out loud.

Reminders, calendar and financial tools are planned and not built yet.

---

## How it works

```mermaid
flowchart LR
    Wake[Wake word daemon] -->|starts| Mic[voice_route.sh]
    Mic --> STT[Transcription]
    STT -->|prompt| Bridge[Agent bridge]
    Notch[Notch app] -->|typed prompt| Bridge
    Bridge <--> AGY[agy CLI]
    Bridge --> TTS[Speech]
    Wake & STT & Bridge & TTS -->|events| Notch
```

- **Notch app** (`src/`, `src-tauri/`): the Tauri and React interface. On Hyprland, Sway and KDE it is a layer-shell surface; on X11 and GNOME it is an always-on-top window.
- **Wake word** (`daemon/wake_word_daemon.py`): listens offline for "Gideon" or "Hey Gideon" with Vosk.
- **Transcription** (`daemon/transcription_service.py`): turns speech into text offline and hands the prompt over after 0.9s of silence.
- **Agent bridge** (`daemon/agy_bridge.py`): the only place prompts are run. Sends them to `agy` and streams progress back.
- **Speech** (`daemon/tts_service.py`): reads replies aloud with Piper, or ElevenLabs if a key is set.

---

## Prerequisites & Dependencies

### 1. System Packages (Linux / Debian / Ubuntu)

Install these, plus [Rust](https://rustup.rs) and Node.js:

```bash
sudo apt update
sudo apt install -y \
  build-essential \
  libwebkit2gtk-4.1-dev \
  libgtk-layer-shell-dev \
  librsvg2-dev \
  pipewire \
  pipewire-pulse \
  pulseaudio-utils \
  alsa-utils
```

### 2. Build the notch app

```bash
npm install
npm run tauri build -- --no-bundle
```

### 3. Python Virtual Environment

Set up the dedicated Python environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install vosk sounddevice piper-tts
```

### 4. Acoustic & Voice Models

Place the required offline models in your user cache:

- **Vosk STT Model:**
  ```bash
  mkdir -p ~/.cache/vosk
  cd ~/.cache/vosk
  wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
  unzip vosk-model-small-en-us-0.15.zip
  ```
  Expected path: `~/.cache/vosk/vosk-model-small-en-us-0.15`

- **Piper TTS British Voice Model:**
  ```bash
  mkdir -p ~/.cache/piper
  cd ~/.cache/piper
  wget https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx
  wget https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_GB/alan/medium/en_GB-alan-medium.onnx.json
  ```
  Expected path: `~/.cache/piper/en_GB-alan-medium.onnx`

---

## Running

```bash
./scripts/start_all.sh   # notch, agent bridge and wake word daemon
./scripts/stop_all.sh
```

To start Gideon with Hyprland, add this to `hyprland.conf` with your own path:

```
exec-once = ~/projects/gideon/scripts/start_all.sh
```

To run the two daemons as systemd services instead, with the project in `~/projects/gideon`:

```bash
mkdir -p ~/.config/systemd/user
cp daemon/gideon-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gideon-wake.service gideon-agy.service
```

For development, `npm run tauri dev` runs the notch with live reload. Start the daemons separately.

---

## Using Gideon

- **By voice:** say "Gideon", then ask. The notch opens and shows what it hears.
- **By typing:** click the notch, type and press Enter.
- **To stop:** press Stop or Escape, or say "Gideon stop".

The notch closes 4 seconds after it finishes, unless your pointer is over it or you're typing.

### Text-to-Speech Invocation

To test or trigger voice synthesis manually from the command line:

```bash
# Default status diagnostic
./scripts/speak.sh

# Custom phrase
./scripts/speak.sh "Diagnostics confirm all systems are operating within optimal parameters, Sir."
```

### Manual Microphone Routing

To test the microphone capture and STT pipeline independently:

```bash
# Start capture and real-time STT
./scripts/voice_route.sh start

# Check recorder and STT status
./scripts/voice_route.sh status

# Stop capture
./scripts/voice_route.sh stop
```

### Emergency Halt

To immediately abort speech synthesis, stop audio recording, cancel active agent executions, and reset IPC state:

```bash
./scripts/emergency_stop.sh
```

Alternatively, say **"Gideon, stop"**, **"Cancel"**, or **"Quiet"** at any time.

---

## Configuration & Environment Variables

| Variable | Description | Default |
|---|---|---|
| `ELEVENLABS_API_KEY` | Optional API key for cloud ElevenLabs TTS | *None (uses local Piper)* |
| `ELEVENLABS_VOICE_ID` | Preferred ElevenLabs voice ID | `JBFqnCBsd6RMkjVDRZzb` (British) |
| `GIDEON_HOME` | Project folder the notch runs scripts from | The folder it was built in |
| `XDG_RUNTIME_DIR` | Directory used for audio FIFOs and PID tracking | `/tmp` |

### IPC Sockets & Runtime Files

- `/tmp/gideon.sock`: events from the daemons to the notch, one JSON object per line.
- `/tmp/gideon_agent.sock`: prompts and stop requests to the agent bridge.
- `/tmp/gideon_is_speaking`: Ephemeral lockfile used to suppress microphone acoustic feedback while TTS is speaking.
- `/tmp/gideon_app.log`: Diagnostic log for the notch.
- `/tmp/gideon_wake_daemon.log`: Diagnostic log for wake word detection.
- `/tmp/gideon_agy_bridge.log`: Diagnostic log for the agent bridge.
