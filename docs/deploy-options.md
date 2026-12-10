# Running AI News off this Mac: findings (2026-12-10)

Goal: browse on a phone, and let other people use it. Each person gets **their own feed from their own
prefs**, with the picks made by Claude running as that person. No shared stories.

## What was tested

| Question | Result |
|---|---|
| Claude (desktop, as me) writes/reads my private artifact data (`data/users/<id>/…`) | ✅ works |
| A **cloud** Claude Code session reads my private artifact data (built-in `ArtifactData` tool) | ✅ works |
| A cloud session **writes** my private artifact data | ⚠️ blocked by the cloud session's automatic permission check ("destructive or unwanted action"). The instruction came from another session; a scheduled task the person sets up themselves may pass, or may need an allow rule. **Unverified.** |
| Cloud session has WebSearch / WebFetch | ✅ WebSearch works |
| Cloud session can curl RSS feeds | ❌ default cloud network blocks feed hosts (hnrss.org → 403). Each person would have to widen their environment's network, or the run relies on web search only |
| Page writes/reads the viewer's private data (`db` + `user`) | ✅ works (button 1, clicked by Jeff) |
| Page can ask Claude (`sample`) with live web search | ❌ failed (button 2). Option B is out |
| Page can create a scheduled cloud task in the viewer's account (`mcp` → Claude Code Remote `create_trigger`) | ⚠️ button 3 asked for a connector Jeff couldn't find to connect. Not usable as-is; fallback is the person creating the task themselves (claude.ai/code scheduled tasks or `/schedule`) from a prompt the page shows them to copy |
| Remote images in an artifact | ❌ artifacts only show data:/blob: images. Thumbnails would have to be embedded or uploaded as assets |

Test page (private, throwaway): https://claude.ai/artifact/NfRo52X5391w1kWsGduq7L
Each cloud probe session cost about $0.28–0.56 API-equivalent for a trivial task, so a full daily editor run would cost noticeably more.

## Key insight: no fork needed

Artifact storage under `data/users/<id>/` is private to each viewer, even from the owner. **One shared
link already gives every person their own private feed, swipes and profile.** The "fork" is the
agent rather than the page: each person sets up their own scheduled Claude run.

## Options

**A. One artifact + a per-person cloud scheduled task (best fit, partly unverified)**
- The person opens the link, writes a few lines about their interests (saved in their private space),
  and clicks "Set up my daily feed". The page creates a cloud scheduled task in *their* account
  (`create_trigger`) at a time they choose.
- That run uses their Claude plan. It reads their swipes and profile (ArtifactData), searches the web,
  and writes 10–15 cards into their private space. Swiping works on phone or desktop.
- Gaps: cloud write permission (above); feeds blocked by default (web search only, unless they
  widen their network); images need embedding; each person needs cloud Claude Code on their plan.

**B. One artifact, cards generated in the page on demand (`sample`)**
- A "Refresh my feed" button asks the viewer's Claude directly. No schedule, nothing to set up.
- Only works if `sample` has live web search (button 2). Pages can't fetch other sites, so
  without that it can't find news. Probably a dead end; check before ruling it out.

**C. Fork the repo (today's local app, fully working)**
- Each person clones `ai-news` and runs it with Claude Code desktop and a local scheduled task, the
  same as now. No phone access, and it needs a Mac with Claude Code. Could be packaged as a
  Claude Code plugin (`/ai-news setup`) to make forking one step.

**For me only: local run + artifact as the reading surface**
- Keep the Mac run. Each morning it pulls phone swipes from my artifact space into SQLite, picks, and
  pushes cards back. Gives phone access but doesn't help other people.

## Next spike (when ready)
1. ~~Click buttons 1–3~~ done: 1 ✅, 2 ❌, 3 needs a connector.
2. ~~Create one real cloud scheduled task~~ done 2026-12-10: a one-time cloud task saved a card into my private space in the new "AI News (cloud)" artifact (WRITE OK, ~12 s).
   Original plan: create one real cloud scheduled task by hand whose prompt writes a card into my private space on
   the test artifact. That confirms the write passes when the person themselves asked for it.
3. If both pass, design A's page around the existing card UI, with embedded thumbnails.

## Built: AI News (cloud), v1 (Jeff as first user)
- Artifact: https://claude.ai/artifact/M23G19G3C8pcR6gt1HCFeJ (private). Source in `cloud/` (`index.html` reuses the local UI's CSS/markup; `app.js` swaps the API for private storage).
- Data: one private collection `data/users/<id>` with `card-*`, `swipe-*`, `profile`, `run-*` docs.
- The Setup tab shows the editor prompt (inline rules adapted from RUN.md, web search only) to paste into a cloud scheduled task.
- v1 gaps: no thumbnails, no RSS feeds, no source curation. Local app untouched.
