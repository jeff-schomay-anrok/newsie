<p align="center"><img src="static/icon.png" width="128" alt="Newsie icon"></p>

# Newsie

**Your own AI newsie.** Instead of a pile of AI newsletters, a Claude run on your Mac picks 10–15 stories a
day, and you swipe through them like cards. Every swipe (and the optional reason) goes into a local
preference catalog, so the picks get better the more you use it.

<!-- Add a screenshot: docs/screenshot.png -->

## How it works

```
 feeds (RSS, HN, release notes, papers)  ┐
                                          ├─▶  daily Claude run  ─▶  SQLite  ─▶  swipe UI
 web search + your taste profile         ┘     (RUN.md)              data/      newsie.localhost:8787
                                                    ▲                               │
                                                    └──── swipes, reasons, skips ◀───┘
```

- **Picks with predictions.** Each card says whether it's a **Good fit** or a **Long shot** (about 15% of
  picks deliberately test the edges of your taste), with a confidence score. Insights tracks how well
  those predictions hold up.
- **Swipe right / left / skip.** Right = interesting, left = not. Skip dismisses a card *without* rating it,
  so lukewarm cards never move the algorithm. If too many cards get skipped, a "deck is lukewarm"
  warning shows up.
- **A taste profile you can edit.** The run keeps a short profile of what you like and why; your own
  edits always win.
- **Sources that earn their place.** It starts wide (news sites, lab blogs, newsletters, release feeds,
  papers) and tracks which sources supply stories you actually like, which are redundant, and which are
  broken. One card per real-world event.
- **Everything local.** Python standard library only, no installs. Your data lives in `data/` and never
  leaves your Mac.

What it looks for: AI news worth knowing, things that make an AI engineer better at building, major
framework releases only, and AI generative media (world models, video, AI in games). Change that in the
taste profile, or in the baseline at the top of [RUN.md](RUN.md).

## Setup

You need macOS with the system `python3` (`xcode-select --install`) and Claude Code (the desktop app,
since scheduled tasks run there).

1. **Clone** somewhere outside `~/Documents` and `~/Desktop`, e.g. `~/code/newsie`.
2. **Keep the server running** in the background (starts at login, restarts if it stops):
   ```sh
   sh macos/install.sh
   ```
3. **Open it as an app:** go to http://newsie.localhost:8787 in Safari, then File → Add to Dock.
   Click **Enable badge & alerts** in the header once: the Dock icon then shows how many cards are
   waiting, and you get a notification when a daily run adds new ones (while the app is open).
4. **Schedule the daily run:** create a Claude Code scheduled task with the prompt in
   [scheduled-task.md](scheduled-task.md). Use "Run now" once to fill the first deck.

Or open Claude Code in the folder and say: *"Set up Newsie for me, following the README."*

## Using it

| Key | Action |
|---|---|
| → / ← (or drag) | Interesting / not interesting, then type an optional reason and press Enter |
| ↓ (or drag up) | Skip without rating |
| U | Undo |
| O | Open the story |

**History** lets you re-rate or annotate past cards. **Insights** shows hit rates for good fits vs. long
shots, confidence calibration, source usefulness, recent runs, and the editable taste profile.

## Files

| | |
|---|---|
| `RUN.md` | The editor's instructions for each daily run |
| `news.py` | CLI and SQLite layer: `gather`, `context`, `add`, `finish`, `stats`, `images`, … |
| `server.py` | Local UI server (127.0.0.1 only) |
| `static/` | The card UI and app icon |
| `sources.json` | Seed sources; the run adds, promotes and drops sources over time |
| `macos/install.sh` | launchd agent (`com.newsie.server`) |
| `data/` | Your database, run files and server log (git-ignored) |

## Maintenance

- After pulling code changes: `launchctl kickstart -k gui/$(id -u)/com.newsie.server`
- Server log: `data/server.log`
- Stats from the terminal: `python3 news.py stats`
- Uninstall the background server: `sh macos/install.sh uninstall`
