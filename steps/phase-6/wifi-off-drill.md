# The Wi-Fi-off drill

Proves Jarvis works with no internet at all. About two minutes.

**Before you start** (with Wi-Fi on): run `uv run jarvis preflight`. It must end `0 fail`, and the line
"Models are on disk (works offline)" must pass. If it doesn't, the install hasn't finished downloading.

1. **Turn Wi-Fi off** (menu bar → Wi-Fi → off) and unplug any network cable.
2. **Start Jarvis with the page:**
   ```bash
   cd ~/projects/jarvis
   uv run jarvis serve --listen --open
   ```
   The page loads the galaxy from this Mac (no CDN), and the terminal says it is listening.
3. **Ask out loud:** "Hey Jarvis, if a new member changes their mind, can they get their joining fee back?"
4. **What you should see and hear:**
   - the status pill goes *thinking* → *speaking*; the question appears on the page as Jarvis heard it
   - the answer streams in; it mentions the **10 Business Days** cooling-off period
   - the camera **flies to the Terms and Conditions** star (the source)
   - Jarvis answers in his own voice, with no pauses mid-sentence

Then, still offline, in a second terminal: `uv run jarvis drill`. It must end `DRILL: PASS · outside hosts: 0`.

Turn Wi-Fi back on when you are done. Nothing needs to be re-run.
