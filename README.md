# AI News

A personal, local replacement for AI newsletters: a daily Claude run picks 5–10 stories, and you swipe
them in a card UI. Swipes and reasons build a preference catalog that tunes later picks.

- **Swipe:** `python3 server.py` → http://127.0.0.1:8787. Use ← / → or drag, then type an optional
  reason and press Enter. History lets you flip past swipes. Insights shows prediction calibration
  (good fit vs. long shot), source usefulness, and the taste profile, which you can edit.
- **Daily run:** follows [RUN.md](RUN.md). It gathers feeds (`news.py gather`), reads the catalog
  (`news.py context`), searches the web, writes picks, and saves them (`news.py add`).
- **Sources:** seeded from [sources.json](sources.json). The run adds and drops sources over time;
  each source's state lives in the DB.
- **Data:** `data/news.db` (SQLite, git-ignored). `python3 news.py stats` prints source and calibration stats.
