# Kumbha (Kumbhakarna)

A personal voice assistant for Windows, in the spirit of Siri or Bixby, built only from free tools.
It is named after Kumbhakarna, Ravana's giant brother from the Ramayana, who slept until someone woke him.
Say "Hey Kumbha" or "Wake up, Kumbhakarna" (or press a hotkey) and give a command: Kumbha carries it out and confirms out loud. It works your PC (apps, volume,
windows, timers, phone calls and more), remembers what you ask it to, and shows itself as a hologram on a
full-screen card. Kumbha is the commander. A second character, **Ravana**, is a calm, human-like chat assistant
with a man's voice: switch to him for questions, doubts and conversation, and back to Kumbha for commands.

Kumbha runs fully offline on a local model (Qwen3 4B through Ollama); without it he uses Google's Gemini on its free tier.
Ravana talks through Gemini with his own free key. Speech recognition, voices and memory always run on your own PC.

<p align="center">
  <img src="docs/kumbha-demo.webp" width="640" alt="Kumbha demo: typing Wake up, Kumbhakarna wakes the orange orb into the red Kumbhakarna hologram face, Switch to Ravana turns it into the blue Ravana face with a white crown and earrings, and Go to sleep folds it back into the orb">
</p>

---

## What's done so far

**Voice assistant (Phase 1)**
- ✅ **Wake word.** In standby, "Hey Kumbha" or "Wake up, Kumbhakarna" wakes him with a spoken greeting ("Welcome back, Master.
  Good evening. Ready when you are."). "Hey Kumbha, open Notepad" wakes him and does it in one go. What the mic hears in
  standby is checked for the wake phrase only, never kept or logged.
- ✅ **Hotkey wake-up.** `Ctrl+Alt+K` wakes him too.
- ✅ **Voice commands.** Speech recognition on your GPU (faster-whisper); replies are spoken sentence by sentence as they stream in.
- ✅ **Command assistant.** A local model (Qwen3 4B Instruct through Ollama, offline) or Gemini decides what to do and calls
  the right actions. Kumbha answers quick questions (time, date, sums, a one-line fact, your saved notes) in one
  sentence and hands open conversation to Ravana. On Gemini the card shows what it's thinking ("Thought for 3 s").
- ✅ **Never stuck on quota.** Gemini's free tier limits each model separately (about 20 requests a day for 2.5 Flash),
  so each character has a chain of models and moves to the next when one runs out or is overloaded.

**Two characters**
- ✅ **Kumbhakarna, "Kumbha" for short (commander):** the red hologram face; works the PC.
- ✅ **Ravana (chat):** brief, calm, human-like replies in a man's voice; clears up doubts, explains things and remembers
  what you tell him in his own memory. He doesn't touch the PC. He shows as the blue hologram face with a white crown and small white earrings.
- ✅ **Switching** by voice or typing: "switch to Ravana", "to Ravana", "Ravana", "conversation mode", "chat mode" → Ravana;
  "hey Kumbha", "wake up, Kumbhakarna", "switch back" → Kumbha; "switch" swaps. "Hey Kumbha, open Notepad" switches and does it in one go.
- ✅ **Follow-ups.** After an answer Kumbha keeps listening for a few seconds, so you can give the next command.
- ✅ **Interrupting.** Talk over Kumbha (or press the hotkey or X) and it stops at once and listens again. The words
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
- ✅ Several steps in one request ("open Spotify and set the volume to 30").
- ✅ **Password lock.** Shutdown, restart and sign-out need a password, typed in the card only (never spoken).

**Security**
- ✅ The card's web server listens on `127.0.0.1` only (never the network) and is threaded, so the live event
  stream and normal requests run side by side.
- ✅ Every command needs a secret token that changes on each start and is only given to the card's own page.
  Requests from other websites, other hosts (DNS rebinding), non-JSON or oversized bodies and bad fields are refused and logged.
- ✅ The page can't be embedded by other sites, and it only loads its own files.

**Voice**
- ✅ **Local voice.** Kokoro voices (several American, British and Indian-accented options; a woman's voice is the current setting).
- ✅ **Voice effect.** An optional deep, metallic effect.
- ✅ **Voice cloning pipeline.** Record your own clips, prepare long recordings and fine-tune GPT-SoVITS to speak in your voice (optional, see below).

**The card (interface)**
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
- Tamil and Tanglish replies, and the finished cloned voice.
- Start with Windows (tray icon).
- More actions, such as files and terminal commands. Anything that deletes or removes will sit behind the same password lock.

---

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
   (about 4 GB, well under a second per command once loaded). Its log is `logs/ollama.log`.
5. **Start Kumbha**
   ```
   uv run kumbha
   ```
   The first start downloads the speech recognizer and the memory model, so it takes a little longer.
   When the card says **Standby**, say "Hey Kumbha" (or press the hotkey) and talk.

`uv run kumbha --no-window` starts it without opening the card (open http://127.0.0.1:8765 yourself).

## Using Kumbha

| To... | Do this |
|---|---|
| Wake it | Say "Hey Kumbha" or "Wake up, Kumbhakarna", press `Ctrl+Alt+K`, or the mic button on the card |
| Talk | Just speak after the greeting; pause when you're done |
| Type instead | Type in the box at the bottom and press Enter |
| Interrupt | Talk over it, or press the hotkey or X |
| End the conversation | Say "that's all" or "thanks Kumbha", stay quiet a few seconds, or press the hotkey while it listens |
| Talk with Ravana | Say or type "switch to Ravana", "to Ravana", "conversation mode", "chat mode" or "switch" |
| Back to Kumbha | Say or type "hey Kumbha", "wake up, Kumbhakarna" or "switch back" |
| Zoom the hologram | Mouse wheel over the face |
| Leave full screen | `F11` |

### Things you can ask

- "Open Spotify" · "Open YouTube" · "Search YouTube for lo-fi music"
- "Turn the volume down" · "Set brightness to 40" · "Pause the music" · "Next song"
- "Minimize this" · "Switch to Chrome" · "Close WhatsApp" · "Show the desktop"
- "Take a screenshot" (saved in Pictures > Screenshots) · "Lock the PC"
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

## Settings (`.env`)

| Setting | Default | What it does |
|---|---|---|
| `GEMINI_API_KEY` | (required) | Your free Gemini key |
| `LOCAL_ONLY` | `0` | `1` = the local model does everything (commands, questions, doubts, live lookups, conversation); Gemini is never called and Ravana is off |
| `HOME_CITY` | (empty) | City for "what's the weather" when no place is said |
| `NEWS_REGION` | `IN` | Country for news headlines and for picking the right town in weather lookups |
| `HEARD_KEEP` | `40` | Recent things you said kept in `data/heard` (wav + text, on this PC only) for testing recognition; `0` = keep none |
| `KUMBHA_BRAIN` | `auto` | `auto` = local model if Ollama has it, else Gemini; or `ollama` / `gemini` |
| `OLLAMA_MODEL` | `qwen3:4b-instruct` | Local model; `kumbha-qwen` is the fine-tuned one (see "The fine-tuned local brain") |
| `GEMINI_MODELS` | `gemini-2.5-flash,gemini-3.1-flash-lite,gemini-2.5-flash-lite` | Kumbha's Gemini models, tried in turn |
| `CHAT_GEMINI_API_KEY` | (empty) | Only used if `GEMINI_API_KEY` isn't set; Ravana uses `GEMINI_API_KEY` |
| `CHAT_NAME` | `Ravana` | The chat character's name (also what you say to switch to him) |
| `CHAT_VOICE` | `am_michael` | Ravana's voice (men: `am_adam`, `am_eric`, `bm_george`, `hm_omega`...) |
| `CHAT_GEMINI_MODELS` | `gemini-3.1-flash-lite,...` | Ravana's Gemini models, tried in turn |
| `USER_NAME` | (empty) | Your name (Ravana uses it) |
| `KUMBHA_TITLE` | `Master` | How Kumbha addresses you ("Welcome back, Master.") |
| `KUMBHA_PASSWORD` | (empty, actions blocked) | Password for shutdown, restart and sign-out (typed only) |
| `KUMBHA_BROWSER` | `brave` | Browser for "open the browser", websites and searches (brave, chrome, firefox, edge) |
| `VOICE_WAKE` | `on` | Listen for "Hey Kumbha" / "Wake up, Kumbhakarna" in standby (`off` = hotkey only) |
| `KUMBHA_HOTKEY` | `ctrl+alt+k` | The wake-up hotkey |
| `FOLLOW_UP_S` | `20` | Seconds Kumbha waits for a follow-up before going back to standby |
| `CHAT_IDLE_S` | `180` | Ravana's conversation mode: seconds of silence before he goes back to standby |
| `BARGE_IN` | `on` | Talking over Kumbha interrupts it (`off` to disable) |
| `WHISPER_MODEL` | `medium.en` | Speech recognizer (`small.en` is faster but mishears more on an Indian accent) |
| `KUMBHA_VOICE` | `stock` | `stock` (Kokoro) or `clone` (your trained voice) |
| `KOKORO_VOICE` | `am_onyx` | Voice name, e.g. `af_heart`, `af_bella`, `am_michael`, `bm_george`, `hm_omega` (Indian accent) |
| `VOICE_SPEED` | `1.0` | Speaking speed |
| `VOICE_FX` | `ultron` | `ultron` = deep metallic effect, `off` = plain voice |
| `CARD` | `fullscreen` | `fullscreen` desk display, or `window` for a small card |

## How it works

```
 wake ────► greeting ──► listen (Whisper, GPU) ──► Gemini (+ memory, + actions) ──► speak (Kokoro)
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
- **Stays on your PC:** your audio, the voice, the memory database, the logs, the password and your contacts' numbers.
- **The card's server** is reachable only from this PC, and only the card itself (with this run's token) can send it commands.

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
  voices.py         Kokoro voices, the voice effect, the cloned voice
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
