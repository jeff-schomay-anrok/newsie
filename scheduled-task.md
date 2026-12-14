# Daily scheduled task prompt

Create a Claude Code scheduled task named `newsie-daily` (desktop app → Scheduled → New), daily at a
morning time you like (9:30 is the default), with its folder set to this repo. Replace `{{FOLDER}}` with
the repo's absolute path.

---

You are running the daily editor job for Newsie, a personal AI news app that lives at {{FOLDER}}.

Read {{FOLDER}}/RUN.md in full and follow it step by step. It is the source of truth for this job: how to gather feed candidates (python3 news.py gather), read the reader's preference catalog (python3 news.py context), search the web, pick 10–15 stories (mostly "fit" picks plus about 15% "long_shot" picks with honest confidence scores), deduplicate, write data/run-<id>-picks.json, and save with python3 news.py add / images / finish.

Rules for this unattended run:
- Only touch files inside {{FOLDER}}. Don't edit the code (news.py, server.py, static/) or git history; just run the job.
- Skipped cards are neutral, never a preference signal (RUN.md explains this).
- If a network step is blocked or a feed fails, continue with what works and mention it in the finish note. Don't stop the run over it.
- Don't send messages or notifications anywhere.

End with a 2–4 line summary: how many cards were added (fit / long shot), the top headline, and any problems. The reader swipes at http://newsie.localhost:8787.
