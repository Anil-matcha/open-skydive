<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/openskydive-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/openskydive-logo-light.png">
    <img src="assets/openskydive-logo-light.png" alt="Open Skydive" width="320">
  </picture>
</h1>

<p align="center"><a href="https://youtu.be/Ak2X5R_5OBk"><img src="https://i.ytimg.com/vi/Ak2X5R_5OBk/maxresdefault.jpg" width="720"></a></p>
<p align="center"><a href="https://youtu.be/Ak2X5R_5OBk"><b>▶ Watch: How To use Free Uncensored Grok Bot Alternative: 800+ Video, Image and LLM Tools (How to Get Them) </b></a></p>

<p align="center"><b>Say what you want. Your Mac does it.</b></p>

<p align="center"><img src="assets/openskydive-cover.png" alt="Open Skydive: a voice-and-screen agent for macOS, Windows and Linux" width="720"></p>

Open Skydive is an open-source voice-and-screen agent. It watches your screen, listens to you (or reads what you type), and drives the mouse and keyboard to get the job done. It works with the model you already have: an API key from OpenAI, Anthropic, Google, OpenRouter or DeepSeek, a model running on your own machine, or your existing **ChatGPT** or **Claude** subscription through the Codex and Claude Code command-line tools, with no API key at all.

> **Also from the same maker: [Suparagent](https://github.com/Anil-matcha/suparagent)**, a free, open-source Grok bot alternative. A workspace for AI coworkers: create named agents, give each a job and workspace, and keep conversations, memory, routines and approvals in one place. Any model, no restrictions, desktop app or self-hosted. [Try it at suparagent.ai](https://suparagent.ai).

## Install

macOS 14 or later, Apple silicon.

1. Download `OpenSkydive-macOS.dmg` from the [latest release](../../releases/latest) and drag the app to Applications.
2. The app is not notarized yet, so macOS blocks the first launch. Open **System Settings > Privacy & Security** and choose **Open Anyway** (or right-click the app and pick **Open**). You only do this once.
3. Follow onboarding: grant Screen Recording, Accessibility and Input Monitoring, pick a model, and run the dry run.

From source (Command Line Tools and Python 3.11+ or `uv`; no Xcode needed):

```bash
git clone <this repository> && cd open-skydive
make app                  # brain in .venv plus the app bundle
open app/build/OpenSkydive.app
make demo                 # scripted dry run, no key needed
make doctor               # what is missing, in plain words
```

## Choosing a model

Pick one in onboarding or Settings, or on the command line with `--provider vendor:model`:

| You have | Use |
|---|---|
| A ChatGPT plan | `chatgpt:` (runs your signed-in Codex CLI, `codex login`) |
| A Claude plan | `claudecode:` (runs your signed-in Claude Code CLI, `claude auth login`) |
| An API key | `openai:`, `anthropic:`, `gemini:`, `openrouter:`, `deepseek:` |
| Nothing to send to the cloud | `ollama:`, `lmstudio:`, `vllm:`, `rapid-mlx:` or any OpenAI-compatible server |
| Just curious | `fake:` / Demo, a scripted model that never acts |

For `rapid-mlx:`, start the server with `rapid-mlx --no-telemetry serve <model> --port 8000`; the flag turns off Rapid-MLX's anonymous usage metadata for that run.

The plan-based options only run the other tool's command line. Open Skydive never reads its credentials, never passes it an API key, and runs it with every tool switched off so the model can only write commands.

## Using it

```bash
openskydive doctor                                       # permissions, keys, models
openskydive run --dry-run --text "open Safari and search for flights"
openskydive run --live --text "scroll down"              # real input; asks first
openskydive run --live --check-steps --text "find and open a settings page" # verify each action before continuing
openskydive run --voice --provider claudecode:           # talk instead of type
openskydive replay runs/                                 # timing table of the last run
openskydive mcp                                          # let other agents use it
```

The MCP server offers both `openskydive_act` (validated command lines) and
typed controls such as `openskydive_click`, `openskydive_type_text`,
`openskydive_press`, `openskydive_scroll`, and `openskydive_drag`. Each uses the
same mode checks and safety gate. Set **Settings > Brain > Check each step in a
multi-step task**, or pass `check_steps: true` to `openskydive_run_task`, to
verify each action on the screen before the planner continues.

The safety decision backend can be set with `--decider` or `decider` in
`~/.config/openskydive/config.toml`:

```bash
openskydive run --decider gemini-decision:gemini-decision-2 --text "open Notepad"
openskydive run --decider clef:clef-flash --text "open Notepad"  # Cloudflare Workers AI
openskydive run --decider nemotron --text "open Notepad"  # local System One endpoint; text only
```

Gemini Decisions uses `GEMINI_API_KEY` and can inspect the current frame.
Clef uses `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` (Workers AI
permission) and sends the current frame to Cloudflare.
Nemotron uses `base_urls.nemotron` (default `http://127.0.0.1:8000/v1`), needs
no key, and never sends screenshots; it combines its risk score with the local
safety check. Its visual Live `check` tool is unavailable. The macOS app names
the configured decision backend in its data-sharing disclosure when it will
receive data.

On macOS, **Settings > Readiness** also records a private, machine-readable
snapshot at `~/Library/Application Support/OpenSkydive/readiness.json`.
`openskydive doctor` reads it to report OpenSkydive.app's own permissions and
talk shortcut separately from the terminal's grants. The snapshot contains
status categories only, not keys, model IDs, URLs, logs, requests, or screen
content.

In the app, hold the talk shortcut (Control+Space by default), speak, and release. Three modes:

- **Dry-run** shows what it would do and sends nothing.
- **Background** acts inside another app while your pointer stays where it is.
- **Drive** uses the real mouse and keyboard.

A fourth, **Guide**, explains and points at things on screen and never acts.

### Download and manage on-device speech models

In the macOS app, open **Settings > Voice**. Download a model, select **Use** to make it the speech-to-text provider, or remove it there. For an installed Windows MSI, use the bundled command from PowerShell:

```powershell
openskydive-speech-model status
openskydive-speech-model install parakeet:v3
openskydive-speech-model remove parakeet:v3
```

For a Windows source install, run these from the project folder instead:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[local-stt]"
.\.venv\Scripts\python.exe -m openskydive.cli speech-model status
.\.venv\Scripts\python.exe -m openskydive.cli speech-model install parakeet:v3
.\.venv\Scripts\python.exe -m openskydive.cli speech-model remove parakeet:v3
```

To select a downloaded model for Windows microphone input, run the packaged brain with `openskydive-run --live --voice --stt parakeet:v3` and pass your configured provider options. The launcher uses the bundled Python runtime and local speech engine.

On macOS and Linux, use the `openskydive speech-model` command instead. Windows also includes a desktop task window from the Start menu; the command-line client and speech-model command remain available for scripts and PowerShell.

Available models are `parakeet:v3`, `canary:180m-flash`, `whisper:small` and `whisper:turbo`. Downloads range from about 250 MB to 1.1 GB. Files are saved under `~/.openskydive/models` on Windows and Linux, or `~/Library/Application Support/OpenSkydive/models` on macOS. Each file is checked against a pinned SHA-256 hash before it is accepted. After download, transcription runs locally and does not send audio to a speech provider.

The on-device runtime requires Python 3.12 or 3.13. A source install needs the `local-stt` extra; the macOS DMG includes it. A source install can add it with `pip install -e ".[local-stt]"`. Cloud speech remains selected until you choose an installed local model in Settings.

### Share a background preview during Live on macOS

In a whole-screen Live session, use **Add a background window…** in the
menu bar popover. Choose a window, check the recipient, and click **Share
window**. For example, open Photo Booth yourself and leave its preview
running behind your document. The window can be covered. Keep it on the
current desktop, open and unminimized. Some apps pause drawing when covered.

The Live provider receives the entire selected window next to your usual
screen, up to once a second. This can increase costs. The panel is for
visual context only. Desktop actions still use the original screen.
OpenSkydive uses Screen Recording and never opens the camera or brings the
window forward. This option is off by default and unavailable in Private mode.

**+ Window** in the menu bar indicates sharing. Choose **Stop sharing window**
to keep Live going without the extra view. Sharing also ends on lock, loss
of the window or fresh frames, disconnect, or when Live stops. Pick the
window again to resume. Stopping cannot recall images already delivered.

### Cloudflare transcription and queued Windows requests

The optional `--stt cloudflare:whisper-large-v3-turbo` adapter sends speech clips to
[Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/models/whisper-large-v3-turbo/)
for transcription. Audio may include nearby conversations and leaves the machine before
the assistant can judge who is being addressed. Provider usage charges may apply.
Set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` through your environment.
Use `--stt-language ur` for Urdu or omit the language for automatic detection.
No new SDK is needed.

With microphone support installed and a planner configured, the following command enables
**real desktop actions** after the normal live confirmation on Windows.

```powershell
openskydive run --voice --live --voice-loop --voice-queue --stt cloudflare:whisper-large-v3-turbo --stt-language ur
```

The queue works independently of the transcription provider. Start each request with
“OpenSkydive” or “اوپن اسکائی ڈائیو”. For example, say “OpenSkydive, open Calculator”.
The normal address check runs on the original speech. Up to six follow-ups wait in order
while a task runs. Each starts with fresh task state. The queue clears on interruption,
failure, a clarification request or a wait over two minutes. Say “cancel” to cancel work
or “stop listening” to exit. Press Esc twice for an immediate emergency stop without
waiting for transcription. Without `--voice-queue`, new requests still replace active work.

## How it works

1. A change-gated, downscaled stream of screenshots and your request go to the planner model.
2. The planner writes one command per line, and each line runs as soon as it is complete.
3. Every line passes the safety gate first, then the executor on your machine.
4. Fresh frames come back and the loop continues until the planner says it is done.

Commands: `move`, `click`, `double`, `drag`, `scroll`, `type`, `press`, `wait`, `open`, `say`, `done`, plus element-by-number actions and on-screen drawing for Guide mode. Coordinates are screenshot pixels, mapped to screen points for you. Plain requests such as "scroll down", "next tab" or "open Safari" skip the model entirely. Add `--speak` to `run` to hear replies in the system voice (Windows, macOS, or Linux with spd-say or espeak-ng).

## Safety

- The command line is dry-run unless you pass `--live` and confirm.
- Press **Esc twice** to stop everything. Touching the mouse or keyboard pauses it.
- It asks before anything hard to undo: sending, deleting, paying, entering credentials.
- Dangerous shell text is refused outright.
- Password fields are never read or sent.
- No telemetry. Run logs stay on your machine. To debug a run, read its JSONL file in `runs/`: it records the system prompt and context of each turn, the model's reply, and each command's verdict, deny reason and error. Frames go only to the provider you chose, so pick a local model if that is not acceptable.

App-only notes are managed in **Settings > Privacy > Memory** on macOS. They are sent only when Private mode targets the matching app. The Windows client manages notes with `openskydive-windows notes set|list|remove` and applies them only when launched with the matching `--private APP` target.

On Windows, open **OpenSkydive** from the Start menu. On Linux, launch the
OpenSkydive AppImage from your desktop environment. The task window can start
the bundled brain, preview a task in Dry run or Guide, and run Background mode
inside one selected app. Background mode refuses steps that need a user
confirmation; use the macOS app for its interactive confirmation flow.

## Repository layout

| Path | What is there |
|---|---|
| `src/openskydive/` | The Python brain: planner loop, providers, safety gate, voice, MCP server |
| `app/` | The macOS app (SwiftUI) and its client library |
| `clients/` | Windows and Linux clients (Rust) |
| `protocol/` | The wire protocol between the brain and the clients |
| `scripts/` | DMG build, install and release helpers |
| `tests/` | Python test suite (`make test`) |

## Contributing

Run `make test` before opening a pull request. See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

## License

MIT. See [LICENSE](LICENSE), which also keeps the copyright notice of the code this project grew from.
