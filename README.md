# Gideon

An assistant that lives in a notch at the top of your screen. Say "Gideon", press a shortcut or click the notch, and ask.

He can set reminders, read your Google Calendar, answer questions about your spending and use a web browser. He's casual and a bit sarcastic.

| | Works? |
|---|---|
| **Linux** | Yes. Tested from setup to talking, on Ubuntu. |
| **Windows 10 and 11** | Should. It's new and nobody has run the whole thing on a real Windows computer yet. |
| **Mac** | Should. It's new and nobody has run it on a real Mac yet. |

## Set up

Pick your system and follow the steps in order. It takes about 15 minutes, mostly waiting.

- [Linux](#linux)
- [Windows](#windows)
- [Mac](#mac)

You also need a Claude API key, which you create at [platform.claude.com](https://platform.claude.com). You pay Anthropic for what you use. Without a key, Gideon can use a smaller [offline model](#work-without-internet).

### Linux

1. Install [Node.js](https://nodejs.org) 22 or newer and [Rust](https://rustup.rs).
2. Install the system packages. On Ubuntu or Debian:

   ```bash
   sudo apt install git build-essential pkg-config libwebkit2gtk-4.1-dev libgtk-layer-shell-dev librsvg2-dev libportaudio2 pipewire-alsa python3-venv
   ```

   On Arch or Fedora, skip this. Step 4 tells you what to install.
3. Download Gideon:

   ```bash
   git clone -b claude/rename-to-gideon https://github.com/urex014/jarvis.git gideon
   cd gideon
   ```
4. Set him up. Paste your Claude key when he asks:

   ```bash
   python3 gideon.py setup
   ```
5. Start him:

   ```bash
   python3 gideon.py start
   ```

Say "Gideon", or click the notch.

**Shortcut:** on Hyprland, Super+G works by itself. On other desktops, open the keyboard settings and add a shortcut that runs `python3 /full/path/to/gideon/gideon.py shortcut`.

### Windows

1. Open **PowerShell** and install the tools, one line at a time. Say yes when Windows asks:

   ```powershell
   winget install Git.Git
   winget install Python.Python.3.12
   winget install OpenJS.NodeJS.LTS
   winget install Microsoft.VisualStudio.2022.BuildTools --override "--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended"
   winget install Rustlang.Rustup
   ```
2. Close PowerShell and open it again, so it finds them.
3. Download Gideon:

   ```powershell
   git clone -b claude/rename-to-gideon https://github.com/urex014/jarvis.git gideon
   cd gideon
   ```
4. Set him up. Paste your Claude key when he asks:

   ```powershell
   py gideon.py setup
   ```
5. Start him:

   ```powershell
   py gideon.py start
   ```

Say "Gideon", press **Ctrl+Alt+G**, or click the notch.

**If he can't hear you:** open Settings > Privacy & security > Microphone, and turn on **Let desktop apps access your microphone**.

Wherever this guide says `python3`, type `py` instead.

### Mac

1. Open **Terminal** and install Apple's developer tools:

   ```bash
   xcode-select --install
   ```
2. Install [Python](https://www.python.org/downloads) 3.12 or newer, [Node.js](https://nodejs.org) 22 or newer, and [Rust](https://rustup.rs). The Python that comes with a Mac is too old.
3. Close Terminal and open it again, so it finds them.
4. Download Gideon:

   ```bash
   git clone -b claude/rename-to-gideon https://github.com/urex014/jarvis.git gideon
   cd gideon
   ```
5. Set him up. Paste your Claude key when he asks:

   ```bash
   python3 gideon.py setup
   ```
6. Start him. When the Mac asks if Terminal can use the microphone, choose **Allow**:

   ```bash
   python3 gideon.py start
   ```

Say "Gideon", press **Control+Option+G**, or click the notch. It isn't Cmd+G, because most apps use that to find the next match.

**If he can't hear you:** open System Settings > Privacy & Security > Microphone, turn on Terminal, and restart Gideon.

On a MacBook with a camera notch, Gideon sits just below it.

## Everyday commands

Run these in the `gideon` folder. In this guide, `~` means your home folder.

| Command | What it does |
|---|---|
| `python3 gideon.py start` | Starts Gideon |
| `python3 gideon.py stop` | Stops him |
| `python3 gideon.py restart` | Restarts him, for example after changing a setting |
| `python3 gideon.py status` | Shows what works and what's missing |
| `python3 gideon.py login on` | Starts him when you log in. `login off` undoes it |
| `python3 gideon.py key` | Changes your Claude key |
| `python3 gideon.py say "Hello"` | Tests his voice |

**To update:** run `git pull`, then `python3 gideon.py stop`, `setup` and `start`.

## If something's wrong

Run `python3 gideon.py status` first. It says what's missing and how to fix it.

- **He doesn't react to his name:** "Hey Gideon" is easier for him to catch. Check that the right microphone is chosen in your sound settings, then restart him.
- **He can't think:** check your key with `python3 gideon.py key`, and that your Anthropic account has credit.
- **Setup stops:** fix what it says and run it again. It carries on where it stopped.
- **Something else:** look at the end of `.local/share/gideon/run/agent.log` in your home folder.

## Extras

### Work without internet

Install [Ollama](https://ollama.com/download) and open it, then run `python3 gideon.py offline`. It's a download of a few GB. Gideon uses this smaller model when he can't reach Claude. It's slow without a good graphics card.

### Google Calendar

Google only lets registered apps read a calendar, so you register your own copy of Gideon once. It's free.

1. In the [Google Cloud Console](https://console.cloud.google.com), create a project called Gideon.
2. Search for **Google Calendar API** and turn it on.
3. Open **Google Auth Platform**, press **Get started**, and choose **External** as the audience.
4. Under **Audience**, press **Publish app**. If you leave it in testing, Google signs Gideon out every 7 days.
5. Under **Clients**, create a client of the type **Desktop app** and download its JSON file.
6. Rename the file to `google_client.json` and move it to the `.config/gideon` folder in your home folder. Create the folder if it isn't there.
7. Run `python3 gideon.py connect calendar` and sign in.

Google will warn that it hasn't verified the app. That's expected, because the app is your own: choose **Advanced**, then continue. Tick both permissions. Gideon asks only to see your events and your list of calendars.

It reads the calendars that are ticked in Google Calendar. To disconnect, delete `~/.config/gideon/google_token.json` and remove Gideon from your [Google connections](https://myaccount.google.com/connections).

### GTBank alerts from Gmail

Gideon can read GTBank's alert emails, so he knows what you spent without waiting for a statement.

1. Do the calendar steps above first, if you haven't. It's the same Google project and client file.
2. In the same project, search for **Gmail API** and turn it on.
3. Run `python3 gideon.py connect gmail` and sign in with the Google account that gets the alerts.

Google has no permission for one sender only, so its page says Gideon can read all your email. Gideon only asks Gmail for messages from `GeNS@gtbank.com`, and he can't send, change or delete anything. He skips messages that Google couldn't confirm came from the bank, and tells you.

The first time, he reads the last 90 days. After that he checks every 2 minutes. Payments are kept in `~/.local/share/gideon/money.db`, and the access is kept in `~/.config/gideon/gmail_token.json`. Don't share that file.

If Google signs him out, he tells you once and you run that command again. To disconnect, delete `gmail_token.json` and remove Gideon from your [Google connections](https://myaccount.google.com/connections). That also disconnects the calendar.

## Using Gideon

- **By voice:** say "Gideon" and ask, in one go or after the chime. He answers when you pause.
- **By shortcut:** press it and talk. Press it again to send him away.
- **By typing:** click the notch, type and press Enter.
- **To stop him:** press Stop or Escape, or say "Gideon stop".

The notch closes 4 seconds after he finishes, unless your pointer is over it or you're typing. While it's small, his eyes follow your cursor. On Linux, that needs Hyprland or X11.

To change how he talks, edit `SYSTEM` in `daemon/models.py`.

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
- **Password-protected PDFs:** add `STATEMENT_PASSWORD=...` to the [settings](#settings) and restart Gideon. Scanned statements can't be read.
- **Out loud:** replies about money always use the voice on this computer, even if you've set an ElevenLabs key.
- **Starting over:** delete `~/.local/share/gideon/money.db`. Gideon reads the folder again, but forgets your budgets and category corrections.

### Browser

Ask "open YouTube", "search for flights to Accra" or "find the bakery's opening hours on their website". Gideon uses Chrome, Chromium, Brave, Edge or Vivaldi, in a window of its own.

- **It asks first:** opening pages, searching, and following ordinary links happen straight away. Pressing buttons, sending forms, and typing words you didn't say wait for **Allow** in the notch. No answer within 2 minutes means no.
- **It never types** passwords, security codes or card details. Do that yourself in the window, then ask Gideon to carry on.
- **Its own profile:** it isn't signed in to your accounts. If you sign in to a site in its window, Gideon can use that account from then on. To sign it out of everything, close the window and delete `~/.local/share/gideon/browser`.
- **Some sites won't work:** a few, including Google's sign-in, may refuse a browser that a program controls. Files it downloads aren't kept.

When online, the text of pages Gideon reads is sent to Anthropic. The offline model can only open pages and search.

## Settings

Put these in the file `.config/gideon/env` in your home folder, one `NAME=value` per line, and restart Gideon.

| Variable | Description | Default |
|---|---|---|
| `ELEVENLABS_API_KEY` | Optional key for an ElevenLabs voice | *None (uses the voice on your computer)* |
| `ELEVENLABS_VOICE_ID` | Preferred ElevenLabs voice ID | `JBFqnCBsd6RMkjVDRZzb` (British) |
| `ANTHROPIC_API_KEY` | Key for the online model | *None (uses the offline model)* |
| `GIDEON_ONLINE_MODEL` | Claude model to use | `claude-haiku-5-5` |
| `GIDEON_OFFLINE_MODEL` | Ollama model to use | `qwen3.5:4b` |
| `STATEMENT_PASSWORD` | Password for your PDF bank statements | *None* |
| `GIDEON_STATEMENTS` | Folder to read statements from | `~/Gideon/Statements` |
| `GIDEON_BROWSER` | Browser to use, as a command or path | The first one found |
| `GIDEON_SEARCH_URL` | Search engine address, ending where the search words go | `https://duckduckgo.com/?q=` |

## Privacy

- **Your voice** is turned into text on your computer. Nothing he hears is saved.
- **Online**, the text of your requests goes to Anthropic, with what Gideon needs to answer: reminders, calendar events he looks up, money totals and payments, and the text of web pages he reads. Long account numbers are hidden first.
- **With the offline model**, none of that goes to an AI company.
- **His voice** is made on your computer, unless you set an ElevenLabs key. Then his replies go to ElevenLabs, except ones about money.
- **Your data** is in `.local/share/gideon` in your home folder, and your keys are in `.config/gideon`. Don't share either.

## How it works

```mermaid
graph LR
    Mic((Microphone)) --> Ears[ears.py<br/>wake word and speech to text, offline]
    Ears --> Agent[agent.py]
    Notch[The notch<br/>Tauri and React] <--> Agent
    Agent <-->|online| Claude
    Agent <-.->|if unreachable| Ollama
    Agent --> Voice[tts_service.py<br/>Piper, offline]
```

- `gideon.py` sets up, starts and stops everything.
- `daemon/` is the agent and what it can do: `reminders.py`, `google_calendar.py`, `money.py` with `statements.py` and `alerts.py`, and `browser.py`. `tools.py` is how the models use them.
- `src/` is what you see in the notch. `src-tauri/` is its window: `notch.rs` on Linux and `notch_desktop.rs` on Mac and Windows.
- The notch and the agent talk over a connection that stays on your computer and needs a secret, so other programs and websites can't use it.

To work on the notch with live reload, run `npm run tauri dev` instead of starting it with `gideon.py`. To run the tests:

```bash
.venv/bin/python -m unittest discover tests
```

GitHub also sets Gideon up and starts him on Linux, Mac and Windows after every push.
