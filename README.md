# Gideon

A desktop assistant for Linux that lives in a notch at the top of your screen. Say its name or click it, ask by voice or by typing, and it answers in the notch and out loud.

It can set reminders, read your Google Calendar, answer questions about your spending and use a web browser. Adding calendar events is planned and not built yet.

---

## How it works

```mermaid
flowchart LR
    Wake[Wake word daemon] -->|starts| Mic[voice_route.sh]
    Mic --> STT[Transcription]
    STT -->|prompt| Agent[Agent]
    Notch[Notch app] -->|typed prompt| Agent
    Agent <--> Claude[Claude, online]
    Agent <-.->|if unreachable| Local[Ollama, offline]
    Agent --> TTS[Speech]
    Wake & STT & Agent & TTS -->|events| Notch
```

- **Notch app** (`src/`, `src-tauri/`): the Tauri and React interface. On Hyprland, Sway and KDE it is a layer-shell surface; on X11 and GNOME it is an always-on-top window.
- **Wake word** (`daemon/wake_word_daemon.py`): listens offline for "Gideon" or "Hey Gideon" with Vosk.
- **Transcription** (`daemon/transcription_service.py`): turns speech into text offline and hands the prompt over after 0.9s of silence.
- **Agent** (`daemon/agent.py`, `daemon/models.py`): asks Claude Haiku 5.5, or a local Qwen model if Claude can't be reached. Besides talking, it can only use the tools in `daemon/tools.py`; it has no access to your files or commands.
- **Browser** (`daemon/browser.py`): opens pages, searches, reads, clicks and types in its own browser window, and asks you before it sends or presses anything.
- **Reminders** (`daemon/reminders.py`): kept in `~/.local/share/gideon/gideon.db`, on this computer only. When online, reminder text is sent to Anthropic if Gideon needs it to answer you.
- **Calendar** (`daemon/google_calendar.py`): reads your Google Calendar when you ask, and can't change it. Nothing from it is saved on your computer. When online, the titles, times and places of the events it looks up are sent to Anthropic so it can answer.
- **Money** (`daemon/statements.py`, `daemon/money.py`): reads PDF bank statements you put in a folder and adds them up on this computer, in `~/.local/share/gideon/money.db`. It never connects to your bank. If you connect Gmail, it also reads GTBank's alert emails (`daemon/alerts.py`). When online, the totals and payments needed for an answer are sent to Anthropic, without account, card or phone numbers.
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
pip install -r requirements.txt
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

### 5. Connect the models

**Online:** create an API key in the [Claude Console](https://platform.claude.com) and save it where only you can read it:

```bash
mkdir -p ~/.config/gideon
(umask 077; echo 'ANTHROPIC_API_KEY=your-key' > ~/.config/gideon/env)
```

**Offline (optional):** install [Ollama](https://ollama.com/download), then download the local model once:

```bash
./scripts/setup_offline.sh
```

Your voice is always transcribed on your computer. When online, the text of your requests is sent to Anthropic.

### 6. Connect Google Calendar (optional)

Google only lets registered apps read a calendar, so you register your own copy of Gideon once. It's free.

1. In the [Google Cloud Console](https://console.cloud.google.com), create a project called Gideon.
2. Search for **Google Calendar API** and turn it on.
3. Open **Google Auth Platform**, press **Get started**, and choose **External** as the audience.
4. Under **Audience**, press **Publish app**. If you leave it in testing, Google signs Gideon out every 7 days.
5. Under **Clients**, create a client of the type **Desktop app** and download its JSON file.
6. Move that file into place and sign in:

   ```bash
   mkdir -p ~/.config/gideon
   mv ~/Downloads/client_secret_*.json ~/.config/gideon/google_client.json
   chmod 600 ~/.config/gideon/google_client.json
   ./scripts/connect_calendar.sh
   ```

Google will warn that it hasn't verified the app. That's expected, because the app is your own: choose **Advanced**, then continue. Tick both permissions. Gideon asks only to see your events and your list of calendars.

It reads the calendars that are ticked in Google Calendar. To disconnect, delete `~/.config/gideon/google_token.json` and remove Gideon from your [Google connections](https://myaccount.google.com/connections).

### 7. Connect Gmail for GTBank alerts (optional)

Gideon can read GTBank's alert emails, so he knows what you spent without waiting for a statement.

1. Do steps 1 to 6 above first, if you haven't. It's the same Google project and client file.
2. In the same project, search for **Gmail API** and turn it on.
3. Sign in with the Google account that gets the alerts:

   ```bash
   ./scripts/connect_gmail.sh
   ```

Google has no permission for one sender only, so its page says Gideon can read all your email. Gideon only asks Gmail for messages from `GeNS@gtbank.com`, and he can't send, change or delete anything. He skips messages that Google couldn't confirm came from the bank, and tells you.

The first time, he reads the last 90 days. After that he checks every 2 minutes. Payments are kept in `~/.local/share/gideon/money.db`, and the access is kept in `~/.config/gideon/gmail_token.json`. Don't share that file.

If Google signs him out, he tells you once and you run the script again. To disconnect, delete `gmail_token.json` and remove Gideon from your [Google connections](https://myaccount.google.com/connections). That also disconnects the calendar.

---

## Running

```bash
./scripts/start_all.sh   # notch, agent and wake word daemon
./scripts/stop_all.sh
```

To start Gideon with Hyprland, add this to `hyprland.conf` with your own path:

```
exec-once = ~/projects/gideon/scripts/start_all.sh
```

Super+G wakes Gideon. On Hyprland, `start_all.sh` sets it up if that shortcut is free, until you reload Hyprland's config. To keep it for good, or to use another key, add this with your own path:

```
bind = SUPER, G, exec, ~/projects/gideon/scripts/wake.sh
```

On other desktops, make a shortcut for `scripts/wake.sh` in the keyboard settings.

To run the two daemons as systemd services instead, with the project in `~/projects/gideon`:

```bash
mkdir -p ~/.config/systemd/user
cp daemon/gideon-*.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now gideon-wake.service gideon-agent.service
```

If Gideon then can't open its browser, run `systemctl --user import-environment DISPLAY WAYLAND_DISPLAY` when your desktop starts.

For development, `npm run tauri dev` runs the notch with live reload. Start the daemons separately.

---

## Using Gideon

Gideon is casual and sarcastic. To change how he talks, edit `SYSTEM` in `daemon/models.py`.

- **By voice:** say "Gideon" or "Hey Gideon", then ask. The notch opens and shows what it hears. If he misses "Gideon", "Hey Gideon" is easier for him to catch.
- **By shortcut:** press Super+G and talk. Press it again to send him away.
- **By typing:** click the notch, type and press Enter.
- **To stop:** press Stop or Escape, or say "Gideon stop".

While the notch is small, Gideon's eyes follow your cursor. This works on Hyprland and X11, because other Wayland desktops don't tell apps where the cursor is.

The notch closes 4 seconds after it finishes, unless your pointer is over it or you're typing.

### Reminders

Ask in your own words: "remind me to call mum at five", "remind me every weekday at eight to take my pills", "what reminders do I have?" or "cancel the dentist one".

When one is due, the notch opens and Gideon says it aloud. It stays in the notch until you press **Done** or **In 10 min**. If the computer was off or asleep, it comes up when Gideon is next running.

### Calendar

Ask "what's on tomorrow?", "when is my dentist appointment?" or "am I free on Friday at three?". Declined invitations are left out. Gideon can't add or change events yet.

Reading the calendar needs the internet. The offline model only sees the next two weeks.

### Money

Download statements from your bank as PDFs and put them in `~/Gideon/Statements`. Gideon reads them within a few seconds and tells you if something's wrong. Then try:

- "How much did I spend on food in December?"
- "What was my biggest expense last month?"
- "What subscriptions am I paying for?"
- "Am I spending more than last month?"
- "Chowdeck is groceries", to correct a category. He remembers.
- "Transfers to my savings are between my accounts", so they don't count as spending.
- "Keep me under 50k a month on eating out", or "set a budget of 200k for everything".
- "How am I doing on my budget?" or "drop the eating out budget".

When a new statement shows you've used 80% of a budget, and again when you go over, Gideon says so and it stays in the notch until you press **Done**. He only finds out from statements and alert emails. Without Gmail connected, download a statement every week or so if you want the warning in time.

Good to know:

- **Wrong figures are refused.** Gideon follows the running balance down the statement. If a line doesn't add up, he doesn't use that file and tells you why. Statements without a running balance can't be checked this way, and he says so.
- **He only knows what the bank sent.** Overlapping statements and alerts are fine: nothing counts twice. Alerts can miss some charges, so add a statement now and then. It replaces the alerts for the same days.
- **Password-protected PDFs:** add `STATEMENT_PASSWORD=...` to `~/.config/gideon/env` and restart Gideon. Scanned statements can't be read.
- **Out loud:** replies about money always use the voice on this computer, even if you've set an ElevenLabs key.
- **Starting over:** delete `~/.local/share/gideon/money.db`. Gideon reads the folder again, but forgets your budgets and category corrections.

### Browser

Ask "open YouTube", "search for flights to Accra" or "find the bakery's opening hours on their website". Gideon uses Chrome, Chromium, Brave, Edge or Vivaldi, in a window of its own.

- **It asks first:** opening pages, searching, and following ordinary links happen straight away. Pressing buttons, sending forms, and typing words you didn't say wait for **Allow** in the notch. No answer within 2 minutes means no.
- **It never types** passwords, security codes or card details. Do that yourself in the window, then ask Gideon to carry on.
- **Its own profile:** it isn't signed in to your accounts. If you sign in to a site in its window, Gideon can use that account from then on. To sign it out of everything, close the window and delete `~/.local/share/gideon/browser`.
- **Some sites won't work:** a few, including Google's sign-in, may refuse a browser that a program controls. Files it downloads aren't kept.

When online, the text of pages Gideon reads is sent to Anthropic. The offline model can only open pages and search.

### Text-to-Speech Invocation

To test or trigger voice synthesis manually from the command line:

```bash
# A test line
./scripts/speak.sh

# Custom phrase
./scripts/speak.sh "Say something nice about me."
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

Put these in `~/.config/gideon/env`, one `NAME=value` per line.

| Variable | Description | Default |
|---|---|---|
| `ELEVENLABS_API_KEY` | Optional API key for cloud ElevenLabs TTS | *None (uses local Piper)* |
| `ELEVENLABS_VOICE_ID` | Preferred ElevenLabs voice ID | `JBFqnCBsd6RMkjVDRZzb` (British) |
| `ANTHROPIC_API_KEY` | Key for the online model | *None (uses the offline model)* |
| `GIDEON_ONLINE_MODEL` | Claude model to use | `claude-haiku-5-5` |
| `GIDEON_OFFLINE_MODEL` | Ollama model to use | `qwen3.5:4b` |
| `STATEMENT_PASSWORD` | Password for your PDF bank statements | *None* |
| `GIDEON_STATEMENTS` | Folder to read statements from | `~/Gideon/Statements` |
| `GIDEON_BROWSER` | Browser to use, as a command or path | The first one found |
| `GIDEON_SEARCH_URL` | Search engine address, ending where the search words go | `https://duckduckgo.com/?q=` |
| `GIDEON_HOME` | Project folder the notch runs scripts from | The folder it was built in |
| `XDG_RUNTIME_DIR` | Directory used for audio FIFOs and PID tracking | `/tmp` |

### IPC Sockets & Runtime Files

- `/tmp/gideon.sock`: events from the daemons to the notch, one JSON object per line.
- `/tmp/gideon_agent.sock`: prompts and stop requests to the agent.
- `/tmp/gideon_is_speaking`: Ephemeral lockfile used to suppress microphone acoustic feedback while TTS is speaking.
- `/tmp/gideon_app.log`: Diagnostic log for the notch.
- `/tmp/gideon_wake_daemon.log`: Diagnostic log for wake word detection.
- `/tmp/gideon_agent.log`: Diagnostic log for the agent.
