# Windows voice overlay for Urdu

This optional example adds a draggable microphone, Urdu and approximate Roman Urdu captions, and an ordered queue for follow-up requests. It runs separately from the installed app. It does not change the main CLI defaults or install a background service.

## Try the offline preview first

Use Windows and a standard Python 3.12 installation with Tkinter. From the repository root in PowerShell, run

```powershell
py -3.12 examples/windows_voice/floating.py
```

Click the microphone to show a sample caption. Drag the center to reposition the overlay and click **×** to close it. The preview uses no microphone, credentials, network, planner or desktop actions. It only demonstrates the display.

## Optional live control

Live mode is experimental. Use a trusted checkout and a private room. Background speech can be captured. Do not speak passwords or show sensitive information on screen.

1. Create a virtual environment and install the existing voice extra from the repository root.

   ```powershell
   py -3.12 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install ".[voice]"
   ```

   The existing `voice` extra pins `sounddevice==0.5.6` for microphone capture. The base package pins `httpx==0.29.0` for HTTPS. Windows calls use Python's ctypes. No pywin32 package or local Whisper model is required.

2. Use an existing signed-in Codex CLI for the `chatgpt:` planner. Provide `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` through the launching process environment using a trusted secret manager. Keep values out of scripts, screenshots, shell history and Git. Check provider usage limits and charges before use.

3. Launch the example with both flags.

   ```powershell
   .\.venv\Scripts\python.exe examples/windows_voice/floating.py --cloudflare --live
   ```

4. While stopped, right-click to choose an input device. Click the microphone and type `live` in the consent dialog to start. Cancel leaves the mic off. Try “Calculator kholo” on a test desktop. Local shortcuts still go through the project's action checks. A confirmation prompt requires **Y** in the worker console within 15 seconds. **N** or timeout cancels the task.

5. Click the square or press **Esc twice** to stop. Say “cancel” to cancel the current request and clear queued speech. Spoken cancellation depends on transcription and may be delayed. Use the keyboard for urgent stops. Stopping cannot undo actions already completed.

## Data and limits

- Voice activity detection runs locally. Speech segments are sent as audio to Cloudflare Workers AI at `api.cloudflare.com` for `@cf/openai/whisper-large-v3-turbo` with language `ur`. Audio can be sent before the assistant knows whether a speaker is addressing it. The adapter does not follow redirects.
- The planner can receive transcripts, recent context and screenshots. Up to four recent exchanges from the last five minutes are used for follow-ups. Review the underlying app's logging settings before use.
- Up to two speech segments can be transcribed concurrently. Completed requests run one at a time. Up to six requests can wait. Requests waiting over two minutes expire. A full queue rejects the new request. Check the active window before queuing actions.
- Pauses are estimated. Long pauses may split a sentence. Captions use simple transliteration rules and can misread names or mixed-language speech. This is not a translation of the whole application.

## Offline verification

With the project installed, run these from the repository root.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s examples/windows_voice -v
```

The tests use synthetic PCM, fake execution and mock HTTP transport. The main pytest suite also runs them through `tests/test_windows_voice_example.py`. The Windows integration test is skipped on other operating systems. These tests do not verify microphone hardware, live provider availability or desktop injection.
