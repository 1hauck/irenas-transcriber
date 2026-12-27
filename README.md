# Irena's Transcriber

Convert MP3s (and other audio files) to plain-text transcripts using the
Whisper medium model running **entirely on this Mac**. No audio, text, or
any data ever leaves your machine. After one-time setup it works fully
offline.

- English and Polish (or auto-detect)
- Handles long files (tested design target: 2 hours; roughly 8–25 min
  to transcribe on Apple Silicon)
- Live progress bar and streaming transcript while it works
- Copy or download the result as `.txt`

## One-time setup (internet required once)

Double-click **`setup.command`**.

It installs the Python libraries (~300–500 MB of software) and converts
the Whisper model that's already on this Mac
(`~/.cache/whisper/medium.pt`) into MLX format. Takes a few minutes.

## Daily use (no internet needed)

1. Double-click **`start.command`** — a Terminal window opens and your
   browser appears at `http://127.0.0.1:8765`.
2. Drag an MP3 onto the page, pick the language (Auto / English / Polish).
3. Click **Transcribe**. Text streams in as it's processed.
4. **Copy** or **Download .txt** when it's done.

Close the Terminal window (or press Ctrl+C in it) to stop the app.

### Record directly in Brave

Click **Nagraj** and allow microphone access. The timer and level meter show
that recording has started. Keep the tab open and the Mac awake; you can use
other apps. Click **Zatrzymaj i transkrybuj** to save the MP3 and start local
transcription. Play the audio on the page, or open the dated MP3 and matching
TXT in `~/Documents/Irena`. **Wybierz plik…** still accepts existing files.

The recorder sends short audio chunks to disk about every three seconds
instead of holding the entire session in Brave. If recording is interrupted,
relaunch the app and choose **Odzyskaj i transkrybuj**. Only chunks already
saved can be recovered. Closing the tab or sleeping the Mac does not record
in the background. Before a critical long session, test the microphone and
complete a two-hour trial on the intended Mac, with free disk space for the
recording and temporary transcription audio.

## Staying updated (automatic)

The app is a git repo on GitHub (`1hauck/irenas-transcriber`). On every launch it
runs a quick `git pull` first — so changes pushed from another computer
arrive here automatically the next time the app is opened. No credentials
are needed on this Mac, and it silently keeps the current version when
offline.

For the family developer, on your own Mac:

```sh
git clone https://github.com/1hauck/irenas-transcriber.git
# ... edit files ...
git add -A && git commit -m "describe the change" && git push
```

If a future update ever changes Python dependencies, run `setup.command`
on this Mac once more (rare).

## Files

| File | What it is |
|---|---|
| `index.html`, `style.css`, `app.js` | The site (plain HTML/CSS/JS, no frameworks) |
| `server.py` | Small localhost-only server that runs Whisper and streams results |
| `setup.command` | One-time installer (double-click once) |
| `start.command` | Daily launcher (double-click) |
| `.venv/` | Python environment created by setup |
| `models/medium/` | Your Whisper model, converted to MLX format |

## Notes & troubleshooting

- **It stops itself.** After 15 minutes with nothing to do, the Transcriber
  closes its server (the dot disappears from the Dock icon). Click the icon
  any time to start it again — takes a few seconds. Nothing ever piles up.
- **Server already running?** If `start.command` says the port is in use,
  the Transcriber is probably already open in another Terminal window or
  browser tab.
- **Slow first chunk is normal** — the model loads once (~10–20 s);
  everything after that is fast.
- **Privacy** — the server binds to `127.0.0.1` (localhost only). Nothing
  is reachable from your network, and no requests are made to the internet.
- To reset everything, delete `.venv/` and `models/`, then re-run
  `setup.command`.
