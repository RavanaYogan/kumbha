# Kumbha (Kumbhakarna)

A personal voice assistant for Windows, in the spirit of Siri or Bixby, built only from free tools.
It is named after Kumbhakarna, Ravana's giant brother from the Ramayana, who slept until someone woke him.
Say "Hey Kumbha" or "Wake up, Kumbhakarna" (or press a hotkey) and give a command: Kumbha carries it out and confirms out loud. It works your PC (apps, volume,
windows, timers, phone calls and more), remembers what you ask it to, and shows itself as a hologram on a
full-screen card. Kumbha is the commander. A second character, **Ravana**, is a calm, human-like chat assistant
with a man's voice: switch to him for questions, doubts and conversation. He can carry out commands too.

Kumbha runs fully offline on a local model (Qwen3 4B through Ollama); without it he uses Google's Gemini on its free tier.
Ravana talks through Gemini with his own free key. Speech recognition, voices and memory always run on your own PC.

<p align="center">
  <img src="docs/kumbha-demo.webp" width="640" alt="Kumbha demo: typing Wake up, Kumbhakarna wakes the orange orb into the red Kumbhakarna hologram face, Switch to Ravana turns it into the blue Ravana face with a white crown and earrings, and Go to sleep folds it back into the orb">
</p>

---

## What's done so far

**Voice assistant (Phase 1)**
- ✅ **Active when you open him.** Click Kumbha's icon and, once he's loaded, he listens quietly for "Hey Kumbha"; he shows up
  when you say it. A click also turns him back on when he's switched off. He only runs, and only uses the microphone,
  after you open him.
- ✅ **Wake word.** In standby, "Hey Kumbha" or "Wake up, Kumbhakarna" wakes him with a spoken greeting ("Welcome back, Master.
  Good evening. Ready when you are."). "Hey Kumbha, open Notepad" wakes him and does it in one go. What the mic hears in
  standby is checked for the wake phrase only, never kept or logged.
- ✅ **Hotkey on and off.** `Ctrl+Alt+K` wakes him too, and the same key ends the conversation: pressed while he's
  listening, thinking or talking, he stops, says "Thank you. Bye, Master." and goes back to standby.
- ✅ **Voice commands.** Speech recognition on your GPU (faster-whisper); replies are spoken sentence by sentence as they stream in.
- ✅ **Command assistant.** A local model (Qwen3 4B Instruct through Ollama, offline) or Gemini decides what to do and calls
  the right actions. Kumbha answers quick questions (time, date, sums, a one-line fact, your saved notes) in one
  sentence and hands open conversation to Ravana. On Gemini the card shows what it's thinking ("Thought for 3 s").
- ✅ **Gemini for hard questions.** A long "why" or an "explain ..." question goes to Gemini, which explains better
  than a small local model (first words in under 2 seconds). Commands, quick questions and lookups stay local, and if
  Gemini is out of quota or offline the local model answers instead. `GEMINI_HARD=off` keeps everything local.
- ✅ **Never stuck on quota.** Gemini's free tier limits each model separately (about 20 requests a day for 2.5 Flash),
  so each character has a chain of models and moves to the next when one runs out or is overloaded.

**Two characters**
- ✅ **Kumbhakarna, "Kumbha" for short (commander):** the red hologram face; works the PC.
- ✅ **Ravana (chat):** brief, calm, human-like replies in a man's voice; clears up doubts, explains things and remembers
  what you tell him in his own memory. He can work the PC too, when you ask him. He shows as the blue hologram face with a white crown and small white earrings.
- ✅ **Switching** by voice or typing: "switch to Ravana", "to Ravana", "Ravana", "conversation mode", "chat mode" → Ravana;
  "hey Kumbha", "wake up, Kumbhakarna", "switch back" → Kumbha; "switch" swaps. "Hey Kumbha, open Notepad" switches and does it in one go.
- ✅ **Follow-ups.** After an answer Kumbha keeps listening for a few seconds, so you can give the next command.
- ✅ **Interrupting.** Talk over Kumbha (or press X) and it stops at once and listens again. The words
  you said while cutting in become the start of your next command, so nothing is lost.
- ✅ **Back to standby.** It sleeps again on silence or when you say "that's all", "go to sleep", "thanks Kumbha" or "goodbye".
- ✅ **Typing works too.** Type in the card instead of talking.

**Memory**
- ✅ **Long-term memory.** Every conversation is kept in a local SQLite database.
- ✅ **Remembers what matters.** Plans, events, deadlines, people and preferences are saved as facts automatically.
- ✅ **Recall (RAG).** Related old conversations are found by meaning (local embeddings, no API) and given to the brain, so it can bring things up later.

**Computer actions**
- ✅ Open apps (everything in your Start menu), websites, and Google or YouTube searches.
- ✅ Volume, screen brightness, play/pause, next and previous track.
- ✅ Minimize, maximize, switch to or close a window, or show the desktop.
- ✅ Screenshot, lock the PC, and battery, CPU, memory and disk status.
- ✅ Timers and reminders that Kumbha says out loud when they're due.
- ✅ **Phone calls** through your mobile with Windows Phone Link ("call Amma"), and saving contacts by voice.
- ✅ Several steps in one request ("open Spotify and set the volume to 30"). The local model writes one action per
  line and each runs as soon as its line is written (the first action starts ~0.2 s in instead of ~0.5 s).
- ✅ **Password lock.** Shutdown, restart and sign-out need a password, typed in the card only (never spoken).
- ✅ **Asks before risky actions.** Before a phone call or closing a window Kumbha asks ("Call Amma now?") and only
  acts on a clear yes, spoken or typed, in English, Tamil or Tanglish ("aama", "seri", "venaam").

**Security**
- ✅ The card's web server listens on `127.0.0.1` only (never the network) and is threaded, so the live event
  stream and normal requests run side by side.
- ✅ Every command needs a secret token that changes on each start and is only given to the card's own page.
  Requests from other websites, other hosts (DNS rebinding), non-JSON or oversized bodies and bad fields are refused and logged.
- ✅ The page can't be embedded by other sites, and it only loads its own files.

**Voice**
- ✅ **Indian voices.** Kumbha speaks with Microsoft's Tamil neural voice Pallavi, Ravana with the Tamil voice Valluvar
  (the voices behind Edge's Read Aloud, through edge-tts: online, free, no key). Names go to them in Tamil script,
  so Kumbhakarna and Ravana are said right (the Indian English voices cut and stressed them wrong). The reply text goes to Microsoft's voice service; set `KUMBHA_VOICE=stock` to keep everything offline.
- ✅ **Offline voice.** Kokoro on the CPU, used when the online voice can't be reached. It says Indian names and
  Tanglish words with Tamil sounds (Ravana is RAA-va-na, not ra-VAA-na).
- ✅ **Ravana talks Tanglish or English.** Say "talk in English" or "Tanglish-la pesu", or use the English switch in the tray;
  the choice is remembered.
- ✅ **Ravana works the computer too.** He has the same actions as Kumbha, except looking at the screen, with the
  same password and "are you sure" checks.
- ✅ **Ignores the PC's own sound.** A video, a call or a voice sample saying "Kumbhakarna is awake" no longer wakes
  him or gets answered: when the speakers were playing, what they played (recorded from the sound card's "Stereo
  Mix" input) is transcribed too, and words that match are ignored. You talking over a video still counts.
  English only: Tamil played by the PC isn't caught yet.
- ⏸️ **Tamil speech: taken out for now (0.3.0).** The second, multilingual Whisper that heard Tamil used about
  1 GB of GPU memory and ran on every turn, so Kumbha hears English only until it comes back in a lighter form.
  Ravana still talks Tanglish.
- ✅ **Voice effect.** An optional deep, metallic effect.
- ✅ **Voice cloning pipeline.** Record your own clips, prepare long recordings and fine-tune GPT-SoVITS to speak in your voice (optional, see below).

**In the tray (the default)**
- ✅ **Tray icon.** A Face ID glyph: white when Kumbha is on, red while he's awake (blue for Ravana), grey when off.
  Left click opens the widget; right click has the same switches, plus **Start with Windows** and **Quit**.
- ✅ **Widget.** Kumbha on or off (on means the hotkey and the wake word work), subtitles on or off, model health
  (brain, Gemini quota, ears, voice speed, microphone) and the Ravana switch.
- ✅ **The island.** While Kumbha is awake, a small round black card with only his live face sits at the top middle of the
  screen; a ring round the face (red for Kumbha, glowing purple for Ravana, with light running round it) glows with your voice, with his, and while he thinks. It grows out of the top and folds back in when
  he sleeps. With subtitles on, it turns into a Dynamic-Island capsule while he talks: a small face on the left and his
  words typed in beside it, one by one (three lines, then they scroll); with subtitles off it stays a card. Click the island to type: it becomes a capsule with the
  text box inside. Sizes follow the screen, and the rounded edges are smooth (the window is see-through around them).
  The island never takes the keyboard focus by itself, so "minimise this" still means the window you were in.
- ✅ **Start with Windows.** Off unless you turn it on in the tray menu: a Startup shortcut that runs Kumbha with `pythonw`
  (no console window). If the microphone, the GPU or
  Ollama isn't ready yet right after sign-in, he tries again; and if the microphone drops out later (the PC slept, a headset was
  unplugged), he picks it up again by himself.

**The full-screen card (`uv run kumbha --card`)**
- ✅ **Full-screen display.** A black-and-red sci-fi screen in its own window: clock, status, conversation in large text, mic and message box.
- ✅ **Hologram, offline.** An orange orb made of square plates and particles (a few loose plates drift out and back),
  with Saturn-like rings and extra spinning rings of chain links, twinkling stars and streams of 0s and 1s.
  When Kumbha comes online the particles turn red and fly into the face.
- ✅ **Hologram, online.** The particles fly out and a face presses up through a red sheet, drawn as contour lines and a grid.
- ✅ **Two faces.** Switching turns the head round once: Kumbhakarna's red face sinks into the sheet and Ravana's blue
  face rises out of it, wearing a white crown and small white earrings.
- ✅ **Lip sync.** The lips move with the voice and glow while speaking. The irises glow and follow your mouse, the head turns with them, and the eyes blink.
- ✅ **A behaviour for every state:**

  | State | What you see |
  |---|---|
  | Standby | The orange orb, its rings and particles orbiting |
  | Listening | The face looks straight at you, eyes a little wider, leaning in; the sheet pulses with your voice |
  | Thinking | The face looks away while a bright scan band sweeps down it; ripples run across the sheet |
  | Speaking | Lips move in sync with the voice and glow |
  | Interrupted | Straight back to listening, at once |
- ✅ **Zoom.** The mouse wheel zooms from a face close-up to a wide view.
- ✅ **Action labels.** Each action shows as a small label in the chat ("✓ Opened Spotify").

**Housekeeping**
- ✅ Everything is logged to `logs/kumbha.log` (no console prints).
- ✅ Only one Kumbha runs at a time; starting it again just opens the window.

## Coming next

- **Ravana's own 3D face**, once his character model is ready (until then he wears a crown and earrings on Kumbha's face, in blue).
- Optional voice check (only answer the owner's voice), so the wake word only answers you.
- Tanglish from the local model itself (it needs fine-tuning on Tanglish replies), and the finished cloned voice.
- More actions, such as files and terminal commands. Anything that deletes or removes will sit behind the same password lock.

---

## Install as an app (Windows)

Kumbha also comes as a Windows installer, like Nyabagam: `Kumbha-Setup-<version>.exe` from the
[releases](https://github.com/RavanaYogan/kumbha/releases). It installs for you only (no admin) into
`%LOCALAPPDATA%\Programs\Kumbha`, and adds Start menu and desktop shortcuts. He runs only when you open him (the
tray menu can start him with Windows). The first install downloads Python 3.11 and the packages, about 3 GB, with the uv inside the setup.

**Your things stay where they are.** The app holds only the code. His settings, keys (`.env`), memory, models
(`engines/`) and logs live in `Documents\Kumbha` (or the folder in `KUMBHA_HOME`); on a new PC the setup's
`.env.example` is copied there on first start, to fill in. Installing, updating or uninstalling never touches it.

**Updates.** A few seconds after he starts, then twice a day, he checks this repository's latest GitHub release; so
do **Check for updates** in the tray menu and the link next to the version in the widget. A newer installer downloads
in the background and must match the SHA-256 GitHub keeps for it. Then **Restart to update** installs it silently and
starts him again; if you quit him instead, it installs then. Run from a git checkout, he never updates himself: use
`git pull`.

To build and ship a version:

```
uv run python packaging/build.py      # dist/Kumbha-Setup-<version>.exe (only committed files go in)
```

Raise `version` in `pyproject.toml` (then `uv lock`), build, and upload `dist/Kumbha-Setup-<version>.exe` to a new
GitHub release tagged `v<version>`. The build stops if a key or a personal file would end up in the installer. It
uses NSIS: the copy Nyabagam's electron-builder keeps in its cache, `makensis` on PATH, or `MAKENSIS`.

## Requirements

- Windows 11
- An NVIDIA GPU with CUDA (speech recognition runs on it; tested on an RTX 5060 Laptop, 8 GB)
- A microphone (headphones help interrupting work well)
- Microsoft Edge (the card opens in its own Edge window)
- [uv](https://docs.astral.sh/uv/) for Python (Python 3.11 is installed by uv)
- A free Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey) (a second one for Ravana is best)
- Optional, for offline commands: [Ollama](https://ollama.com) (free) with about 5 GB of disk for the model

## Setup

1. **Install the Python packages**
   ```
   uv sync
   ```
2. **Get the voice model.** Download `kokoro-v1.0.onnx` and `voices-v1.0.bin` from the
   [kokoro-onnx releases](https://github.com/thewh1teagle/kokoro-onnx/releases) into `engines/kokoro/`.
3. **Settings.** Copy `.env.example` to `.env` and fill in at least:
   ```
   GEMINI_API_KEY=your-key
   USER_NAME=YourName
   KUMBHA_PASSWORD=choose-one
   ```
   Keep `.env` private and never share or commit it.
4. **Offline commands (recommended).** Kumbha uses the command-line build of [Ollama](https://ollama.com), no desktop app.
   Unzip `ollama-windows-amd64.zip` from the [Ollama releases](https://github.com/ollama/ollama/releases) into
   `engines/ollama/` (so `engines/ollama/ollama.exe` exists), then get the model once (~2.5 GB):
   ```
   engines\ollama\ollama.exe serve          (in one terminal, only needed for this download)
   engines\ollama\ollama.exe pull qwen3:4b-instruct
   ```
   From then on Kumbha starts the Ollama server by herself, in the background, and runs commands on the GPU
   (about 4 GB, well under a second per command once loaded). The server stops when Kumbha does, so that memory is
   free again. An Ollama you installed and started yourself is left running. Its log is `logs/ollama.log`.
5. **Start Kumbha**
   ```
   uv run kumbha
   ```
   The first start downloads the speech recognizer and the memory model, so it takes a little longer.
   Kumbha goes to the tray (the Face ID icon). Once the widget's status says **Standby**, say "Hey Kumbha" (or press
   the hotkey) and talk. To start him without a console window, use `.venv\Scripts\pythonw.exe -m kumbha.app`, or
   turn on **Start with Windows** in the tray menu.

`uv run kumbha --card` opens the old full-screen card instead; `uv run kumbha --no-window` runs only the server.

## Using Kumbha

| To... | Do this |
|---|---|
| Turn Kumbha on or off | The switch in the tray widget (off: the hotkey and the wake word do nothing) |
| Wake it | Say "Hey Kumbha" or "Wake up, Kumbhakarna", or press `Ctrl+Alt+K` |
| Talk | Just speak after the greeting; pause when you're done |
| Type instead | Click the island and type, then press Enter (Esc goes back) |
| Interrupt | Talk over it, or press X |
| End the conversation | Press the hotkey again (any time he's awake), say "that's all" or "thanks Kumbha", or stay quiet a few seconds |
| Talk with Ravana | Say or type "switch to Ravana", "to Ravana", "conversation mode", "chat mode" or "switch" |
| Back to Kumbha | Say or type "hey Kumbha", "wake up, Kumbhakarna" or "switch back" |
| Use the old full-screen card | `uv run kumbha --card` (mouse wheel zooms, `F11` leaves full screen) |

### Things you can ask

- "Open Spotify" · "Open YouTube" · "Search YouTube for lo-fi music"
- "Turn the volume down" · "Set brightness to 40" · "Pause the music" · "Next song"
- "Minimize this" · "Switch to Chrome" · "Close WhatsApp" · "Show the desktop"
- "Take a screenshot" (saved in Pictures > Screenshots) · "Lock the PC"
- "What's on my screen?" · "What does this error say?" · "Read me this message" (see Privacy: the picture goes to Gemini)
- "How's my battery?" · "Remind me in 20 minutes to drink water" · "Cancel my timers"
- "Shut down the PC" · "Restart" · "Cancel the shutdown"
- "Remember that my exam is on the 3rd of December" · "When is my exam?"
- "Save Amma's number, plus nine one, nine eight seven..." · "Call Amma" · "Call 98765 43210"

### Phone calls

Calls go out through your mobile, using Windows **Phone Link**:

1. Open Phone Link, pair your phone and turn on **Calls** (Bluetooth needed).
2. Save contacts by voice ("save Amma's number ...") or in `data/contacts.json`, for example `{"Amma": "+91 98765 43210"}`.
3. Say "call Amma". The first time, Windows may ask which app opens phone links: choose Phone Link.

Contact names must match closely, so Kumbha won't guess and call the wrong person. Only the name is sent to Gemini;
the numbers stay in the local file.

### The password lock

Shutdown, restart and sign-out are locked behind `KUMBHA_PASSWORD`.

- Kumbha asks for it, and the message box on the card turns into a hidden password field.
- It accepts the password **only when typed** into that field, never by voice.
- The password is checked on your PC. It is never sent to Gemini, and never saved in the chat, the memory or the log.
- A wrong password, no answer within 30 seconds, or pressing the hotkey or X cancels the action.
- Shutdown and restart wait 15 seconds, so "cancel the shutdown" still works.
- With no password set, these actions are blocked completely.

Kumbha has **no** delete, remove, uninstall or terminal actions yet, so it can't remove anything from your PC.

### Asking first

Actions that reach other people or can lose work are checked by `decide.py` before they run:

| Action | What Kumbha does |
|---|---|
| Shutdown, restart, sign-out | The typed password (above) |
| Phone call, closing a window | Asks out loud ("Call Amma now?", "Close Notepad?") and waits 8 seconds for a yes |
| Any future action it doesn't know | Asks if its name or arguments hold a risky word (delete, send, pay...) |
| Everything else | Just does it |

- Only a clear yes counts. A no word anywhere wins ("yes... no, wait" is a no).
- An unclear answer is asked once more; then, like silence or the hotkey, it means no.
- He doesn't ask about a contact or a window that isn't there; he says so instead.

## Your own model or server

Anyone who installs Kumbha can run him on their own model. Open the tray widget, click **Brains**, pick Kumbha or
Ravana, pick a provider, type the model (and the key or address if it needs one) and press **Check and use**.
Kumbha checks the server, the key and the model first (a free check, no request spent), switches the brain at once
(no restart, the memory stays) and only then writes the settings into `.env`. If anything is wrong, nothing changes
and the widget says why.

- **On this PC, free and offline:** Ollama (built in), LM Studio, llama.cpp, or vLLM on your own GPU server.
- **Online:** Gemini, OpenAI, Groq, OpenRouter, Mistral, DeepSeek, Together.
- **Anything else** that speaks the OpenAI chat API: **Custom**, with its address (ending in `/v1`).
- **Several models** separated by commas: when one is out of quota, busy or silent, the next one answers.
- **Keys** stay in `.env` on this PC. They're never logged, never shown in the widget again, never sent anywhere
  but the provider's own server, and only over `https` (plain `http` only to this PC or the home network). When the
  provider changes, the old key is dropped, so one provider's key never goes to another.
- **Adding a provider** that speaks the OpenAI chat API is one line in `src/kumbha/providers.py`.

Kumbha on Ollama keeps the command brain tuned for small local models; on every other provider he streams like he
does on Gemini, with the same computer actions.

## Settings (`.env`)

| Setting | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY` | (required) | Your free Gemini key |
| `LOCAL_ONLY` | `0` | `1` = the local model does everything (commands, questions, doubts, live lookups, conversation) and Ravana is off; only hard questions go to Gemini (see `GEMINI_HARD`) |
| `GEMINI_HARD` | `on` | A long "why" or an "explain ..." question goes to Gemini when a key is set; the local model answers if Gemini can't. `off` = always local |
| `HARD_MIN_WORDS` | `6` | How long a "why" / "how does" question must be to count as hard ("explain ..." needs 3 words) |
| `HARD_GEMINI_MODELS` | `gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite` | Gemini models for hard questions, tried in turn |
| `HARD_THINKING` | `512` | Gemini's thinking budget for a hard question, in tokens (`-1` = Gemini decides, slower) |
| `HOME_CITY` | (empty) | City for "what's the weather" when no place is said |
| `NEWS_REGION` | `IN` | Country for news headlines and for picking the right town in weather lookups |
| `HEARD_KEEP` | `40` | Recent things you said kept in `data/heard` (wav + text, on this PC only) for testing recognition; `0` = keep none |
| `KUMBHA_BRAIN` | `auto` | What Kumbha runs on: `auto` (local model if Ollama has it, else Gemini) or a provider: `ollama`, `gemini`, `openai`, `groq`, `openrouter`, `mistral`, `deepseek`, `together`, `lmstudio`, `llamacpp`, `vllm`, `custom`. Easiest from the widget's **Brains** page (see "Your own model or server") |
| `KUMBHA_MODEL` | (the provider's default) | Kumbha's model, or several separated by commas (the next takes over when one is out of quota or busy) |
| `KUMBHA_URL` | (the preset's address) | The server's address: needed for `custom`, or to point a preset at another machine or port |
| `KUMBHA_API_KEY` | (empty) | Kumbha's key; empty = the provider's usual variable (`GROQ_API_KEY`, `OPENAI_API_KEY`, `OPENROUTER_API_KEY`...) |
| `CHAT_BRAIN` | `gemini` | What Ravana runs on: any provider above, or `same` (Kumbha's provider, model and key). `CHAT_MODEL`, `CHAT_URL`, `CHAT_API_KEY` work like Kumbha's |
| `OLLAMA_MODEL` | `qwen3:4b-instruct` | Local model when `KUMBHA_MODEL` is empty; `kumbha-qwen` is the fine-tuned one (see "The fine-tuned local brain") |
| `GEMINI_MODELS` | `gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite` | Kumbha's Gemini models, tried in turn |
| `CHAT_GEMINI_API_KEY` | (empty) | Only used if `GEMINI_API_KEY` isn't set; Ravana uses `GEMINI_API_KEY` |
| `CHAT_NAME` | `Ravana` | The chat character's name (also what you say to switch to him) |
| `CHAT_EDGE_VOICE` | `ta-IN-ValluvarNeural` | Ravana's online voice (native Tamil; reads his Tamil words from Tamil script) |
| `CHAT_VOICE` | `am_michael` | Ravana's offline (Kokoro) voice (men: `am_michael`, `bm_george`, `hm_omega`...) |
| `CHAT_LANGUAGE` | `tanglish` | Ravana's language until you pick one by voice or in the tray: `tanglish` (Tamil and English mixed, shown in English letters) or `english` |
| `CHAT_GEMINI_MODELS` | `gemini-3.1-flash-lite,...` | Ravana's Gemini models, tried in turn |
| `GEMINI_WAIT_S` | `12` | Gemini silent for this many seconds: the next model in the list answers instead |
| `USER_NAME` | (empty) | Your name (Ravana uses it) |
| `KUMBHA_TITLE` | `Master` | How Kumbha addresses you ("Welcome back, Master.") |
| `KUMBHA_PASSWORD` | (empty, actions blocked) | Password for shutdown, restart and sign-out (typed only) |
| `KUMBHA_PLANNER` | `lines` | How the local model writes PC commands: `lines` (one action per line, run as written) or `tools` (JSON tool calls) |
| `PC_SOUND_CHECK` | `on` | Ignore speech that came out of the PC's speakers (needs a loopback input such as Stereo Mix) |
| `PC_SOUND_DEVICE` | `stereo mix,what u hear,loopback` | Names of the loopback input to look for |
| `KUMBHA_TAMIL_VOICE` | `ta-IN-PallaviNeural` | The voice for Kumbha's Tanglish replies |
| `KUMBHA_BROWSER` | `brave` | Browser for "open the browser", websites and searches (brave, chrome, firefox, edge) |
| `VOICE_WAKE` | `on` | Listen for "Hey Kumbha" / "Wake up, Kumbhakarna" in standby (`off` = hotkey only) |
| `KUMBHA_HOTKEY` | `ctrl+alt+k` | The wake-up hotkey (registered with Windows, so it works over admin windows too) |
| `KUMBHA_UI` | `island` | `island` = tray, widget and the island at the top of the screen; `card` = the old full-screen card |
| `ISLAND_TOP` | `10` | How far below the top of the screen the island sits (logical pixels) |
| `FOLLOW_UP_S` | `20` | Seconds Kumbha waits for a follow-up before going back to standby |
| `CHAT_IDLE_S` | `180` | Ravana's conversation mode: seconds of silence before he goes back to standby |
| `BARGE_IN` | `on` | Talking over Kumbha interrupts it (`off` to disable) |
| `WHISPER_MODEL` | `medium.en` | Speech recognizer (`small.en` is faster but mishears more on an Indian accent) |
| `KUMBHA_VOICE` | `edge` | `edge` (Microsoft's Indian neural voices, online), `bulbul` (Sarvam AI, online, needs a key, see below), `parler` (Indic Parler-TTS on the GPU, see below), `stock` (Kokoro, offline) or `clone` (your trained voice) |
| `EDGE_VOICE` | `ta-IN-PallaviNeural` | Kumbha's online voice. The Tamil voice says Kumbhakarna and Ravana right (from Tamil script); the English ones (`en-IN-NeerjaNeural`, `en-IN-PrabhatNeural`) don't |
| `KOKORO_VOICE` | `am_onyx` | Offline voice: `af_heart`, `am_michael`, `bm_george`, `hf_alpha`, `hm_omega`... |
| `KUMBHA_ACCENT` | `names` | Offline voice: `names` = Indian names and Tanglish words with Tamil sounds; `indian` = English too (rough); `off` |
| `VOICE_SPEED` | `1.0` | Speaking speed |
| `VOICE_FX` | `ultron` | `ultron` = deep metallic effect, `off` = plain voice |
| `CARD` | `fullscreen` | `fullscreen` desk display, or `window` for a small card |

## How it works

```
 wake ────► greeting ──► listen (Whisper, GPU) ──► Gemini (+ memory, + actions) ──► speak (Indian voice)
    ▲                         ▲                                                        │
    │                         └───────────── follow-up, or interrupt ◄─────────────────┘
    └──────────────────── standby  ◄── silence / "that's all"
```

- **Listening.** The mic is calibrated to the room. A turn ends after about 0.8 s of silence.
- **Thinking.** Each request goes to Gemini with the persona, the time, the recent conversation and related memories.
  Gemini can call computer actions; their results go back to it so it can confirm or take the next step.
- **Speaking.** Sentences are spoken as soon as they're ready. Each one also sends mouth shapes (open, round, wide)
  to the card for lip sync, timed to the speaker's delay.
- **The card.** A local web page (Three.js) served by Kumbha and updated live over server-sent events.
  The face is a 3D character model whose bones move the lips, eyelids, eyes and head. It's rendered as a height map
  under the red sheet rather than drawn directly.

## Memory

Kumbha's memory is `data/memory/kumbha.db` and Ravana's is `data/memory/chat.db` (SQLite, the same layout):

- **Messages:** the conversation; the last 40 messages go with every request.
- **Facts:** things worth keeping. Gemini marks them at the end of an answer and Kumbha saves them; the card shows "Remembered: ...".
- **Recall:** each old exchange is also stored with an embedding (`BAAI/bge-small-en-v1.5`, runs on the CPU).
  Similar ones are found by meaning and added to the request.

Delete the file to start fresh.

## Privacy

- **With Ollama, Kumbha's commands never leave your PC.** Ravana's conversations always go to Gemini.
- **Sent to Google Gemini:** your words (typed, or transcribed on your PC), the recent conversation and the related memories.
  On the free tier, Google may use this data to improve its products, so don't share anything you wouldn't want stored.
- **Looking at the screen:** only Kumbha can, never Ravana, and only when you ask about it: a screenshot goes to Gemini with your question; nothing is
  saved. Kumbha won't read out passwords or codes it sees. `KUMBHA_SCREEN=off` in `.env` turns it off.
- **Stays on your PC:** your audio, the voice, the memory database, the logs, the password and your contacts' numbers.
- **The card's server** is reachable only from this PC, and only the card itself (with this run's token) can send it commands.

## Optional: Sarvam Bulbul voices

[Sarvam AI's Bulbul](https://www.sarvam.ai/text-to-speech) voices speak Tamil, Tanglish and English like Indian speakers, about a second a sentence, with nothing on your GPU. It is paid per character (new accounts get free credit).

1. Make a key at [dashboard.sarvam.ai](https://dashboard.sarvam.ai) and put it in `.env` as `SARVAM_API_KEY`.
2. Set `KUMBHA_VOICE=bulbul`. `BULBUL_VOICE` is Kumbha's voice (default `kavitha`), `CHAT_BULBUL_VOICE` Ravana's (default `gokul_ta_narration`). Voices named `*_ta_*` (`gokul_ta_narration`, `vijay_ta_narration`, `aravind_ta_ads`) use `bulbul:v4-flash`; the others (`kavitha`, `priya`, `roopa`, `shruti`, `gokul`, `vijay`, `mani` ...) use `bulbul:v3`.

The reply text goes to Sarvam. If it fails (no internet, no credit), the Microsoft voices speak for a minute before Bulbul is tried again.

## Optional: local Indic voices (Indic Parler-TTS)

[AI4Bharat's Indic Parler-TTS](https://huggingface.co/ai4bharat/indic-parler-tts) (Apache-2.0) speaks Tamil, Tanglish and English in one natural voice, on your own GPU: Kumbha is "Jaya", Ravana a warm male voice.

1. **Get access:** accept the model's terms on Hugging Face (it is gated) and log in: `hf auth login`.
2. **Set up its own Python** in `engines/parler/.venv`: torch with CUDA 12.8, `transformers==4.46.1`, `protobuf>=5.29` and `parler-tts` from its GitHub repo.
3. **Use it.** Set `KUMBHA_VOICE=parler`. Kumbha starts `src/kumbha/parler_server.py` (port 9881) and speaks with the Microsoft voices for the first minute while it warms up, or whenever it fails.

It makes speech about 1.25x faster than it plays, one sentence at a time, so the first words of a reply come a few seconds later than with the Microsoft voices. It needs about 3.3 GB of VRAM besides the brain and the ears: on an 8 GB card the overflow goes to system RAM and the brain becomes about ten times slower, so use it with a bigger GPU or a smaller brain.

## Optional: your own cloned voice

Kumbha can speak in your voice using [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) (set up in `engines/GPT-SoVITS`).

1. **Set up GPT-SoVITS:** `bash engines/setup_gptsovits.sh` (uv-based, CUDA 12.8).
2. **Record clips.** Either:
   - record sentence by sentence: `uv run python -m kumbha.record_voice en`, or
   - read the script in `data/scripts/` aloud, put the files (for example `A.mp3`) in `data/voice/raw/`, and run `uv run python -m kumbha.prep_recordings`.
3. **Train:** `engines/GPT-SoVITS/.venv/Scripts/python.exe engines/train_voice.py --lang en --exp yogan_en`.
4. **Use it.** Set `KUMBHA_VOICE=clone` in `.env`. Kumbha starts the voice server itself, or run `uv run python -m kumbha.voice_server` yourself.

Check the mic with `uv run python -m kumbha.mic_check`.

## Optional: the fine-tuned local brain (LoRA)

`kumbha-qwen` is Qwen3-4B-Instruct-2507 fine-tuned (LoRA) on about 1,240 Kumbha conversations, quantized to Q4_K_M like
`qwen3:4b-instruct`. It is the same size and speed. It is the default in `.env` (`OLLAMA_MODEL=kumbha-qwen`); delete
that line to go back to the original.

Results (20 November 2026, third version; LOCAL_ONLY, real web lookups; 2 runs with the app's tool hints, 1 without):

| Test | qwen3:4b-instruct | kumbha-qwen |
|---|---|---|
| 88 core cases (the ones the prompts were tuned on), hints on | 100% | 98.9% |
| 79 new cases, never trained on, hints on | 84.8% | 96.8% |
| 88 core cases, hints off | 90.9% | 97.7% |
| 79 new cases, hints off | 78.5% | 96.2% |
| 31 held-out questions, mostly live web lookups (read by hand) | 20/31 | 26/31 |
| Time per answer | 1.6–1.8 s | 1.3–1.4 s |

Better at indirect commands ("it's way too loud in here", "do I need to charge my laptop"), real dates in reminders,
Tanglish, acting instead of promising, ages worked out from the birth date, and picking the next date rather than a past
one. It answers from the search results, and says so when they don't hold the figure (a live share index, say) where
the original invents one. Neither model gets "the next solar eclipse" right: the results only show past ones.

To rebuild it (all in `finetune/`, about an hour on an 8 GB RTX 5060):

1. **Libraries:** `uv sync --group finetune`.
2. **Base models:** `uv run --group finetune hf download unsloth/Qwen3-4B-Instruct-2507-bnb-4bit --local-dir finetune/base` (for training) and `... Qwen/Qwen3-4B-Instruct-2507 --local-dir finetune/base_bf16` (for the merge).
3. **Live lookups:** `uv run python finetune/lookups.py`, then check each `answer` in `finetune/data/lookups.json` against its search results (an empty answer leaves it out).
4. **Training data:** `uv run python finetune/make_data.py`. Every example runs through the real pipeline (persona, clock, tool hints, prefetched lookups), with a scripted teacher in place of the model, so the prompts are exactly what Ollama sees.
5. **Train:** stop Ollama's model, then `uv run --group finetune python finetune/train_lora.py` (2 epochs, about 36 minutes).
6. **Export:** `uv run --group finetune python finetune/export_lora.py`. This merges the adapter into the full-precision weights, quantizes to Q4_K_M with the llama.cpp library that comes with Ollama, and creates `kumbha-qwen`. Ollama 0.40 no longer loads LoRA adapters, so the merge is needed.
7. **Test:** `uv run python finetune/eval_solo.py --model kumbha-qwen --set fresh` (`--set core`, `--no-router` for no tool hints).

The test questions in `finetune/eval_sets.py` are never used for training.

## Optional: test speech recognition on your voice

1. Read `data/scripts/Kumbha_Command_Recordings.pdf` aloud with the Windows Sound Recorder, one file per section (`A.m4a` … `M.m4a`).
2. Put the files in `data/voice/commands/`.
3. Run `uv run python -m kumbha.check_commands --models medium.en,large-v3-turbo`.

The report (`data/voice/commands/report.txt`) shows every command Whisper misheard. The clips, cut per line with their correct text, are saved to `data/voice/commands/clips/` for fine-tuning Whisper on your voice later.

## Preview the card without Kumbha running

Serve `src/kumbha/ui/` with any local web server and open it with these options, for example:

```
/?full=1&demo=asleep          the orb
/?full=1&demo=speaking        the face, talking
/?full=1&demo=listening&look=0.8,0.3&zoom=0
```

| Option | Effect |
|---|---|
| `demo` | The state to show: `asleep`, `listening`, `thinking` or `speaking` |
| `still=1` | No blinking, and forms at once (for screenshots) |
| `zoom` | From `0` (face close-up) to `1` (wide) |
| `look=x,y` | Where the "mouse" is, from -1 to 1 |

## Troubleshooting

| Problem | Fix |
|---|---|
| `cublas64_12.dll is not found` | Run Kumbha with `uv run kumbha` from the project folder, so the CUDA libraries that come with PyTorch are found |
| `429 RESOURCE_EXHAUSTED` | The free Gemini quota for today is used up. Wait, or set a lighter `GEMINI_MODEL` |
| The window shows "page not found" | Another Kumbha is still running. Close it (or end its `python` process) and start again |
| The card says "Link lost" after a restart | It reloads itself once Kumbha is back; if not, press `F5` in the card |
| "Call ..." does nothing | Pair your phone in Phone Link with Calls on, and pick Phone Link for phone links if Windows asks |
| It interrupts itself on speakers | It hears its own voice. Use headphones, or set `BARGE_IN=off` |
| "Used up today's free Gemini requests" | Install Ollama for Kumbha (see Setup), so only Ravana uses the Gemini quota |
| Kumbha still says it runs on Gemini | Check that Ollama is running and `enginesollamaollama.exe list` shows `qwen3:4b-instruct`; the card's top-right shows the brain in use |
| An app doesn't open | It must be in the Start menu; say the name as it appears there |
| Shutdown says it's blocked | Set `KUMBHA_PASSWORD` in `.env` and restart Kumbha |

## Project layout

```
src/kumbha/
  app.py            the always-on app: wake word, hotkey, states, the card's web server, password prompt
  assistant.py      listening, interrupting, speaking, lip-sync mouth shapes, streaming replies
  brains.py         persona, Gemini, memory (SQLite + RAG), computer-action rounds
  tools.py          the computer actions and the password lock
  decide.py         which actions ask first, and reading a spoken yes or no
  playback.py       telling the PC's own sound (videos, calls, Kumbha) from you
  hotkey.py         the system-wide hotkey (Windows RegisterHotKey)
  ends_with.py      programs that must end when Kumbha ends, also after a crash (Ollama)
  opened.py         a click on his icon while he runs: the second start tells the first
  tamil.py          Tamil script to Tanglish, for what's shown on screen
  voices.py         Microsoft's Indian voices, Sarvam's Bulbul voices, the Parler voices, Kokoro voices, the voice effect, the cloned voice
  parler_server.py  the Indic Parler-TTS server (runs with engines/parler/.venv)
  accent.py         Indian names and Tanglish said with Tamil sounds (offline voice)
  ui/index.html     the card: HUD, chat, hologram (Three.js)
  ui/vendor/        Three.js, its add-ons, the face models (face.glb, face.obj)
  record_voice.py, prep_recordings.py, voice_server.py, mic_check.py   voice cloning tools
  check_commands.py how well Whisper hears your recorded commands
finetune/           LoRA fine-tuning of the local brain: data, training, export to Ollama, tests
engines/            Kokoro model, GPT-SoVITS, embedding cache, training script
data/               memory database, voice recordings, recording scripts, the card's Edge profile
logs/kumbha.log     the log
```

## Credits and licences

Built on free and open-source projects:

- [Gemini API](https://ai.google.dev/) (Google, free tier)
- [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT)
- [edge-tts](https://github.com/rany2/edge-tts) (LGPL-3.0) for Microsoft's neural voices
- [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) (Apache-2.0) via [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx) (MIT)
- [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) (MIT)
- [FastEmbed](https://github.com/qdrant/fastembed) (Apache-2.0) with [bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) (MIT)
- [Three.js](https://threejs.org/) (MIT)
- [MediaPipe face mesh](https://github.com/google-ai-edge/mediapipe) (Apache-2.0), the fallback face
- [pycaw](https://github.com/AndreMiras/pycaw) (MIT), [psutil](https://github.com/giampaolo/psutil) (BSD-3),
  [screen-brightness-control](https://github.com/Crozzers/screen_brightness_control) (MIT),
  [keyboard](https://github.com/boppreh/keyboard) (MIT), [sounddevice](https://github.com/spatialaudio/python-sounddevice) (MIT)

The character model in `src/kumbha/ui/vendor/face.glb` is a third-party download. Check its licence before sharing or publishing this project.

## No scraping or AI training

Scraping this repository, mirroring it onto directory or aggregator sites, or using its code, text or images to train AI models is not permitted. All rights are reserved; see [LICENSE](LICENSE).
