PROJECT SOVEREIGN - API EDITION
===============================
A 1066 medieval life-sim. A living world of souls with kin, bonds, memory,
faith and grudges; the player is a lord inside it.

This edition runs its people on an internet model instead of on your graphics
card, so it plays on an ordinary PC. It needs an internet connection and your
own API key for Claude or NanoGPT.


SETTING UP
----------
1. Extract this folder if it came in a zip file, then double-click
   Play Sovereign.bat. The game opens in a browser window.
2. On first start, the game directs you to Settings > Model.
3. Choose Claude or NanoGPT.
4. Press "How do I get a key?" for the steps and links (each link opens in
   your normal web browser).
   - Claude: paid from prepaid developer credit on platform.claude.com. A
     Claude Pro chat subscription does NOT pay for API use.
   - NanoGPT: paid from a top-up balance or NanoGPT's subscription. The
     subscription covers Gemma 4 31B and DeepSeek and includes daily portraits.
5. Paste your key into the key box, press Check key, then press Use (and
   confirm the restart).

Your key is stored in API_KEYS.json in this folder. Keep that file private:
anyone with the key can spend on its account.


SYSTEM REQUIREMENTS
-------------------
- Windows 10 or Windows 11 (64-bit).
- About 7 GB of free disk space.
- 8 GB of system RAM; any graphics card that runs a modern browser.
- An internet connection while you play.


WHAT IS DIFFERENT IN THIS EDITION
---------------------------------
- No local models or local portrait painter are included ("On this computer"
  in Settings > Model is disabled). If you have an 8 GB+ GPU and prefer to
  play offline without API fees, try the Local Edition instead (it includes a
  1-click first-launch Gemma 4 downloader for Fast ~4 GB / Full ~14 GB /
  Ultra ~16 GB models plus an Advanced Custom GGUF picker).
- Portraits: Claude does not paint new portraits (new worlds give unpainted
  people their initials; the two bundled tutorial worlds, Tutoria and Tutrix,
  already have their household, kin and neighbouring rulers painted). NanoGPT
  paints portraits over the internet.
- Intimate scenes always fade to black, and no one under 18 marries or takes
  a lover.


WHAT IT COSTS
-------------
Every reply a soul gives is a small API call. Settings > Model shows the
estimated cost of the current session, and logs\cloud_usage.txt records the
session's calls and estimated cost as you play.


HOW TO PLAY
-----------
1. Double-click Play Sovereign.bat. The game opens in a browser window.
2. To quit, use Quit in the game's menu so your world saves cleanly. If you
   ever need to stop background processes manually, double-click
   Stop Sovereign.bat.


IF SOMETHING GOES WRONG & REPORTING A BUG
-----------------------------------------
- People do not speak, or a notice says the voices are silent: open
  Settings > Model and press Check key to see whether the key was refused,
  the balance is empty, or the internet connection dropped.
- Press F8 in-game to report a bug: screenshots are game-window only and can
  be unchecked, recent dialogue prompts & chat text are UNCHECKED by default,
  and API keys and Windows user paths are automatically scrubbed. Reports save
  locally in bugs\inbox\ (and upload anonymously to a private write-only inbox
  when configured). Never share API_KEYS.json.


SOURCE-AVAILABLE LICENCE & FORKS
--------------------------------
Project Sovereign is free, source-available software under the PolyForm
Noncommercial License 1.0.0 (see LICENSE): free to play, mod, and fork for
non-commercial use — not for resale. Gameplay streaming and videos (including
monetized YouTube/Twitch channels) are explicitly permitted. Third-party
attributions are in THIRD_PARTY_LICENSES.txt; see TRADEMARK.md for rules on
naming community forks.
