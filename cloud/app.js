// AI News (cloud): the local card UI, backed by this artifact's private per-person storage.
// Everything lives in one private collection, data/users/<id>:
//   card-<YYYYMMDD>-<NN>  a story, written by the person's cloud scheduled run (never edited by the page)
//   swipe-<card id>       { direction: right|left|skip, reason, at }, written by the page
//   profile               { text (the person's own words), editor_notes (the run's), ... }
//   run-<YYYYMMDD>[-n]    { started_at, n_added, n_fit, n_long, notes }
const ARTIFACT_SLUG = "a21be8af-00a9-4e8f-9891-2c9ebdb19263";
const CHIPS = {
  right: ["big story", "useful for my work", "gen media / games", "new to me", "fun read"],
  left: ["too minor", "not my area", "already knew", "hype / marketing", "duplicate", "too academic"],
};
const LUKEWARM_MIN = 8, LUKEWARM_SHARE = 0.4;

let db = null, uid = null, col = null;
const docs = new Map();            // id -> data, from the live snapshot
let loaded = false;
let deck = [], last = [], pendingReason = null;

const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const day = s => s ? new Date(s.length === 10 ? s + "T12:00:00" : s).toLocaleDateString(undefined, {month: "short", day: "numeric"}) : "";
const safeUrl = u => /^https:\/\//i.test(u || "") ? u : "#";
const status = t => { $("#status").textContent = t || ""; };

// ---------- data ----------
const cards = () => [...docs].filter(([k]) => k.startsWith("card-")).map(([id, d]) => ({...d, id}));
const swipeOf = id => docs.get("swipe-" + id);
const byOrder = (a, b) => (a.run || "").localeCompare(b.run || "") || (a.rank || 0) - (b.rank || 0) || a.id.localeCompare(b.id);
const unswiped = () => cards().filter(c => !swipeOf(c.id)).sort(byOrder);
const rated = () => cards().map(c => ({...c, sw: swipeOf(c.id)})).filter(c => c.sw);

async function write(id, data) {
  try { await db.collection(col).doc(id).set(data); }
  catch (e) { status("Couldn't save: " + e.message); throw e; }
}
async function remove(id) {
  try { await db.collection(col).doc(id).delete(); }
  catch (e) { status("Couldn't undo: " + e.message); throw e; }
}

async function start() {
  status("Loading your private feed…");
  const timer = setTimeout(() => status("Storage is not answering. Are you signed in to Claude? Reloading the page may help."), 10000);
  const [d, user] = await Promise.all([claude.use("db"), claude.use("user")]);
  if (!d || !user) { clearTimeout(timer); status("Private storage isn't available here. Open this page signed in to claude.ai."); return; }
  db = d; uid = await user.id(); col = "data/users/" + uid;
  db.collection(col).onSnapshot(snap => {
    clearTimeout(timer);
    docs.clear();
    snap.docs.forEach(s => docs.set(s.id, s.data()));
    loaded = true;
    if (!snap.metadata || !snap.metadata.fromCache) status("");
    onData();
  }, e => { clearTimeout(timer); status("Error reading your feed: " + e.message); });
}

function onData() {
  const ids = unswiped().map(c => c.id);
  // Keep the deck we already show (local swipes shift it first); only rebuild when the set changed.
  if (ids.join() !== deck.map(c => c.id).join()) { deck = unswiped(); render(); }
  refreshLukewarm();
  const v = document.querySelector(".view.on").id;
  if (v === "history") loadHistory();
  if (v === "insights" && !document.activeElement.closest("#insights")) loadInsights();
  if (v === "setup" && !document.activeElement.closest("#setup")) loadSetup();
}

// ---------- deck ----------
function badge(s) {
  const pct = s.confidence != null ? ` · ${Math.round(s.confidence * 100)}%` : "";
  return s.pick_type === "long_shot"
    ? `<span class="pill long" title="Exploration pick: outside your known taste">Long shot${pct}</span>`
    : `<span class="pill fit" title="Predicted good fit">Good fit${pct}</span>`;
}

function cardHTML(s) {
  const also = (s.also_covered_by || []).length ? ` · also in ${esc(s.also_covered_by.join(", "))}` : "";
  return `<div class="stamp yes">INTERESTING</div><div class="stamp no">NOPE</div>
    <div class="badges">${badge(s)}<span class="pill">${esc(s.topic)}</span>${s.is_major_release ? '<span class="pill major">★ major release</span>' : ""}</div>
    <h2><a href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">${esc(s.headline)}</a></h2>
    <div class="desc">${esc(s.description)}</div>
    ${s.rationale ? `<div class="why">Why it's here: ${esc(s.rationale)}</div>` : ""}
    <div class="foot"><span>${esc(s.source)}${s.published ? " · " + day(s.published) : ""}${also}</span>
      <a class="open" href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">Open ↗</a></div>`;
}

function render() {
  const stack = $("#stack");
  stack.innerHTML = "";
  $("#count").textContent = deck.length ? `${deck.length} to review` : "";
  $("#controls").style.visibility = deck.length ? "visible" : "hidden";
  if (!loaded) return;
  if (!deck.length) {
    const none = !cards().length;
    stack.innerHTML = none
      ? `<div class="empty">No cards yet.<br><span class="sub">Set up your daily run in the Setup tab. Cards appear here after its first run.</span></div>`
      : `<div class="empty">All caught up.<br><span class="sub">New picks arrive with your next daily run.</span></div>`;
    return;
  }
  deck.slice(0, 3).reverse().forEach((s, i, arr) => {
    const depth = arr.length - 1 - i;
    const el = document.createElement("div");
    el.className = "card" + (depth === 0 ? " top" : "");
    el.style.transform = `translateY(${depth * 10}px) scale(${1 - depth * 0.035})`;
    el.style.opacity = depth === 2 ? .5 : 1;
    el.innerHTML = cardHTML(s);
    if (depth === 0) drag(el);
    stack.appendChild(el);
  });
}

function drag(el) {
  let x0 = null, y0 = null, dx = 0, dy = 0;
  el.addEventListener("pointerdown", e => {
    if (e.target.closest("a")) return;
    x0 = e.clientX; y0 = e.clientY; el.setPointerCapture(e.pointerId); el.classList.add("dragging");
  });
  el.addEventListener("pointermove", e => {
    if (x0 === null) return;
    dx = e.clientX - x0; dy = Math.min(0, e.clientY - y0);
    el.style.transform = `translate(${dx}px, ${dy}px) rotate(${dx / 18}deg)`;
    el.style.opacity = dy < -40 && Math.abs(dx) < 80 ? Math.max(.4, 1 + dy / 300) : 1;
    $(".stamp.yes", el).style.opacity = Math.max(0, dx / 120);
    $(".stamp.no", el).style.opacity = Math.max(0, -dx / 120);
  });
  const end = () => {
    if (x0 === null) return;
    x0 = null; el.classList.remove("dragging");
    if (Math.abs(dx) > 110) swipe(dx > 0 ? "right" : "left");
    else if (dy < -110) swipe("skip");
    else { el.style.transform = ""; el.style.opacity = 1; el.querySelectorAll(".stamp").forEach(s => s.style.opacity = 0); }
    dx = 0; dy = 0;
  };
  el.addEventListener("pointerup", end);
  el.addEventListener("pointercancel", end);
}

async function swipe(direction) {
  if (!deck.length) return;
  if (pendingReason) await saveReason(true);
  const s = deck[0];
  const el = $(".card.top");
  if (el) {
    el.style.transform = direction === "skip" ? "translateY(-520px) scale(.9)"
      : `translateX(${direction === "right" ? 700 : -700}px) rotate(${direction === "right" ? 25 : -25}deg)`;
    el.style.opacity = 0;
  }
  last.push({story: s, direction});
  deck.shift();
  setTimeout(render, 180);
  if (direction === "skip") $("#reasonbar").classList.remove("on");
  else askReason(s, direction);
  await write("swipe-" + s.id, {card: s.id, direction, reason: "", at: new Date().toISOString()});
}

function askReason(s, direction) {
  pendingReason = {id: s.id, direction};
  $("#rlabel").innerHTML = `${direction === "right" ? "♥ Interesting" : "✕ Not interesting"}: <b>${esc(s.headline)}</b>`;
  $("#rinput").value = "";
  $("#chips").innerHTML = CHIPS[direction].map(c => `<button class="chip">${esc(c)}</button>`).join("");
  $("#chips").querySelectorAll(".chip").forEach(b => b.onclick = () => {
    const i = $("#rinput"); i.value = i.value ? i.value + "; " + b.textContent : b.textContent; i.focus();
  });
  $("#reasonbar").classList.add("on");
  $("#rinput").focus({preventScroll: true});
}

async function setReason(id, reason) {
  const cur = swipeOf(id);
  if (!cur || (cur.reason || "") === reason) return;
  await write("swipe-" + id, {...cur, reason});
}

async function saveReason() {
  if (!pendingReason) return;
  const reason = $("#rinput").value.trim();
  const {id, direction} = pendingReason;
  pendingReason = null;
  $("#reasonbar").classList.remove("on");
  $("#rinput").blur();
  if (reason) await write("swipe-" + id, {...(swipeOf(id) || {card: id, direction, at: new Date().toISOString()}), reason});
}

async function undo() {
  const l = last.pop();
  if (!l) return;
  pendingReason = null; $("#reasonbar").classList.remove("on");
  deck.unshift(l.story);
  render();
  await remove("swipe-" + l.story.id);
}

document.addEventListener("keydown", e => {
  if (e.target.id === "rinput") {
    // With an empty reason box, arrows keep swiping so the keyboard flow stays fast.
    const keyDir = {ArrowRight: "right", ArrowLeft: "left", ArrowDown: "skip"}[e.key];
    if (!e.target.value && keyDir) { e.preventDefault(); swipe(keyDir); return; }
    if (e.key === "Enter") saveReason();
    if (e.key === "Escape") { $("#rinput").value = ""; saveReason(); }
    return;
  }
  if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
  if (!$("#deck").classList.contains("on")) return;
  if (e.key === "ArrowRight") swipe("right");
  else if (e.key === "ArrowLeft") swipe("left");
  else if (e.key === "ArrowDown") { e.preventDefault(); swipe("skip"); }
  else if (e.key.toLowerCase() === "u") undo();
  else if (e.key.toLowerCase() === "o" && deck[0]) window.open(safeUrl(deck[0].url), "_blank", "noopener");
});

// ---------- history ----------
function loadHistory() {
  const items = rated().sort((a, b) => (b.sw.at || "").localeCompare(a.sw.at || ""));
  const el = $("#history");
  if (!items.length) { el.innerHTML = `<div class="empty">No swipes yet.</div>`; return; }
  el.innerHTML = items.map(s => `
    <div class="item" data-id="${esc(s.id)}">
      <div class="dir ${esc(s.sw.direction)}">${{right: "♥", left: "✕", skip: "–"}[s.sw.direction] || ""}</div>
      <div>
        <a class="t" href="${esc(safeUrl(s.url))}" target="_blank" rel="noopener">${esc(s.headline)}</a>
        <div class="meta">${badge(s)}<span>${esc(s.topic)}</span><span>${esc(s.source)}</span><span>${day(s.sw.at)}</span></div>
        ${s.sw.direction === "skip" ? '<div class="meta">skipped, not rated</div>' : `<input value="${esc(s.sw.reason || "")}" placeholder="add a reason…">`}
      </div>
      <div class="rate">${["right", "skip", "left"].map(d => `<button data-d="${d}" class="${d}${s.sw.direction === d ? " on" : ""}" title="${d === "skip" ? "skip (no rating)" : d === "right" ? "interesting" : "not interesting"}">${{right: "♥", left: "✕", skip: "–"}[d]}</button>`).join("")}</div>
    </div>`).join("");
  el.querySelectorAll(".item").forEach(row => {
    const id = row.dataset.id;
    const inp = $("input", row);
    if (inp) inp.addEventListener("change", () => setReason(id, inp.value.trim()));
    row.querySelectorAll(".rate button").forEach(b => b.onclick = () => {
      const cur = swipeOf(id);
      if (cur && cur.direction !== b.dataset.d) write("swipe-" + id, {...cur, direction: b.dataset.d});
    });
  });
}

// ---------- insights ----------
function calibration() {
  const out = {};
  const all = rated();
  for (const k of ["fit", "long_shot"]) {
    const of = all.filter(c => (c.pick_type || "fit") === k);
    const r = of.filter(c => c.sw.direction !== "skip");
    const rights = r.filter(c => c.sw.direction === "right").length;
    const conf = r.filter(c => c.confidence != null);
    out[k] = {swiped: r.length, rights, skipped: of.length - r.length,
      hit_rate: r.length ? rights / r.length : null,
      avg_predicted: conf.length ? conf.reduce((a, c) => a + c.confidence, 0) / conf.length : null};
  }
  out.by_confidence = [];
  for (let lo = 0; lo < 1; lo += 0.2) {
    const hi = lo + 0.2;
    const r = all.filter(c => c.sw.direction !== "skip" && c.confidence != null && c.confidence >= lo && (c.confidence < hi || hi >= 1));
    if (r.length) out.by_confidence.push({range: `${Math.round(lo * 100)}–${Math.round(hi * 100)}%`, swiped: r.length,
      hit_rate: r.filter(c => c.sw.direction === "right").length / r.length});
  }
  return out;
}

function lukewarm() {
  const all = rated();
  const skips = all.filter(c => c.sw.direction === "skip");
  const share = all.length ? skips.length / all.length : 0;
  return {window: all.length, skips: skips.length, share,
    fit_skips: skips.filter(c => (c.pick_type || "fit") === "fit").length,
    warn: all.length >= LUKEWARM_MIN && share >= LUKEWARM_SHARE};
}

function lukewarmHTML(l) {
  if (!l || !l.warn) return "";
  return `<div class="warn"><b>Deck is lukewarm:</b> ${Math.round(l.share * 100)}% of all cards so far were skipped
    (${l.skips} of ${l.window}; ${l.fit_skips} were predicted good fits). Too many picks are "fine, not exciting". Rating a
    few skips in History, or adding a line to your interests in Insights, will sharpen the next run.</div>`;
}
function refreshLukewarm() { $("#lukewarm").innerHTML = lukewarmHTML(lukewarm()); }

function loadInsights() {
  const c = calibration();
  const all = rated();
  const r = all.filter(x => x.sw.direction !== "skip");
  const rights = r.filter(x => x.sw.direction === "right").length;
  const rate = x => x && x.hit_rate != null ? Math.round(x.hit_rate * 100) + "%" : "–";
  const cal = ["fit", "long_shot"].map(k => {
    const x = c[k];
    return `<tr><td>${k === "fit" ? "Good fit" : "Long shot"}</td><td class="n">${x.swiped}</td><td class="n">${x.rights}</td><td class="n">${x.skipped}</td>
      <td class="n">${rate(x)}</td><td class="n">${x.avg_predicted != null ? Math.round(x.avg_predicted * 100) + "%" : "–"}</td></tr>`;
  }).join("");
  const buckets = c.by_confidence.map(b => `<tr><td>${b.range}</td><td class="n">${b.swiped}</td><td class="n">${Math.round(b.hit_rate * 100)}%</td></tr>`).join("");
  const src = {};
  cards().forEach(x => {
    const s = src[x.source] ||= {shown: 0, rights: 0, rated: 0};
    s.shown++;
    const sw = swipeOf(x.id);
    if (sw && sw.direction !== "skip") { s.rated++; if (sw.direction === "right") s.rights++; }
  });
  const srcs = Object.entries(src).sort((a, b) => b[1].shown - a[1].shown)
    .map(([n, s]) => `<tr><td>${esc(n)}</td><td class="n">${s.shown}</td><td class="n">${s.rights}/${s.rated}</td></tr>`).join("");
  const runs = [...docs].filter(([k]) => k.startsWith("run-")).sort((a, b) => b[0].localeCompare(a[0])).slice(0, 15)
    .map(([k, x]) => `<tr><td>${esc(k.slice(4))}</td><td class="n">${esc(x.n_added ?? "")}</td><td class="n">${esc(x.n_fit ?? "")} / ${esc(x.n_long ?? "")}</td><td>${esc(x.notes || "")}</td></tr>`).join("");
  const p = docs.get("profile") || {};
  $("#insights").innerHTML = `${lukewarmHTML(lukewarm())}
    <div class="tiles">
      <div class="tile"><div class="v">${cards().length}</div><div class="k">stories picked</div></div>
      <div class="tile"><div class="v">${r.length}</div><div class="k">rated</div></div>
      <div class="tile"><div class="v">${all.length - r.length}</div><div class="k">skipped (not counted)</div></div>
      <div class="tile"><div class="v">${r.length ? Math.round(100 * rights / r.length) + "%" : "–"}</div><div class="k">rated interesting</div></div>
      <div class="tile"><div class="v">${rate(c.fit)} / ${rate(c.long_shot)}</div><div class="k">hit rate: good fit / long shot</div></div>
    </div>
    <h3>How well picks are predicted</h3>
    <table><tr><th>Pick type</th><th class="n">Rated</th><th class="n">Right</th><th class="n">Skipped</th><th class="n">Hit rate</th><th class="n">Predicted</th></tr>${cal}</table>
    <div class="sub" style="margin-top:6px">Hit rate counts rated cards only. Skips never change picks.</div>
    ${buckets ? `<table style="margin-top:12px"><tr><th>Confidence</th><th class="n">Rated</th><th class="n">Hit rate</th></tr>${buckets}</table>` : ""}
    <h3>Your interests <span class="sub">(your words; the daily run reads these first and never rewrites them)</span></h3>
    <textarea id="prof" placeholder="What AI news do you want? What should it skip?">${esc(p.text || "")}</textarea>
    <div style="margin-top:8px"><button class="btn" id="saveprof">Save</button> <span class="sub" id="profmsg"></span></div>
    <h3>What the editor has learned <span class="sub">${p.editor_updated_at ? "(updated " + day(p.editor_updated_at) + ")" : "(after your first swipes)"}</span></h3>
    <pre class="prompt">${esc(p.editor_notes || "Nothing yet.")}</pre>
    <h3>Sources of picked stories</h3>
    <table><tr><th>Source</th><th class="n">Picked</th><th class="n">♥ / rated</th></tr>${srcs || '<tr><td colspan="3" class="sub">none yet</td></tr>'}</table>
    <h3>Recent runs</h3>
    <table><tr><th>Run</th><th class="n">Added</th><th class="n">Fit / long</th><th>Notes</th></tr>${runs || '<tr><td colspan="4" class="sub">none yet</td></tr>'}</table>`;
  $("#saveprof").onclick = saveInterests;
}

async function saveInterests() {
  const text = $("#prof").value.trim();
  const cur = docs.get("profile") || {};
  await write("profile", {...cur, text, user_updated_at: new Date().toISOString()});
  const m = $("#profmsg"); if (m) m.textContent = "Saved.";
}

// ---------- setup ----------
function editorPrompt() {
  return `You are the editor of my personal AI news feed. It lives in my Claude artifact "AI News (cloud)" (artifact slug ${ARTIFACT_SLUG}). It is my own artifact and my own private data space: reading and writing it is the whole point of this task. Use your built-in ArtifactData tool for every read and write.

All my data is in ONE collection: data/users/${uid}
Document ids in it:
- card-<YYYYMMDD>-<NN>: a story card (you create these; never edit or delete existing ones)
- swipe-<card id>: my reaction {direction: right|left|skip, reason, at}. right = interesting, left = not interesting, skip = dismissed WITHOUT rating: neutral, never treat a skip as a like or dislike
- profile: {text: my own words about what I want (never change this field), editor_notes: your learned taste summary, editor_updated_at, swipes_seen}
- run-<YYYYMMDD>: one per run (add -2, -3 if that id exists)

STEPS
1. List every document in the collection. Work out: cards from the last 30 days (for dedupe), my rated swipes (right/left only) with reasons, calibration (right-swipe rate vs your predicted confidence, for fit and long_shot picks separately), the unswiped backlog, and how many rated swipes exist now.
2. Taste. Read profile.text first: my own words win over everything. If there is no editor_notes yet, or there are 8+ more rated swipes than profile.swipes_seen, rewrite editor_notes (150–300 words): what I like and dislike, my reasons in my words, and open questions long shots could test. Write the profile doc back with text unchanged, the new editor_notes, editor_updated_at = now, swipes_seen = current rated count.
   If profile.text is empty and there are no swipes, use this baseline: an AI engineer who wants AI news worth knowing (big stories people will talk about; things that make them better at building with AI: models, APIs, agents, evals, tooling, techniques); frameworks and libraries only at the scale of a major release; a personal interest in AI generative media (world models and 3D worlds, AI video, image models) and AI in games; wants signal with no filler.
3. Search the web (WebSearch; WebFetch to confirm what a story is and when it happened): 8–12 searches covering big AI news from the last ~2 days, major lab and product announcements, gen media / world models / video / AI in games, major framework releases, plus a few aimed at what my taste says I like.
4. Pick 10–15 stories (on a slow day 8 is fine; if the unswiped backlog is over 40, pick only the 5–8 strongest).
   - About 85% "fit" picks: your best predictions of a right swipe.
   - About 15% "long_shot" picks (2 of 10–13, 2–3 of 14–15): plausibly interesting but outside my demonstrated taste, each testing a specific hypothesis; vary hypotheses across runs.
   - confidence = your honest probability (0–1) of a right swipe, adjusted by calibration.
5. Deduplicate hard: one card per real-world event; skip anything already in the last 30 days of cards unless there's a genuinely new development (then say what's new in the headline). Link the primary source (announcement, paper, release notes, best original reporting), not a recap.
6. Write each card as its own document, card-<today YYYYMMDD>-<NN> (NN = 01, 02… in the order I should see them: a strong fit first, long shots mixed in). Fields:
   headline (plain, specific, ≤90 chars, no hype); description (2–3 sentences: what happened, then why it matters to me); url (https); source (publication or site name); also_covered_by (array of other outlets, may be empty); topic (one of: models, agents & tooling, research, industry, policy & safety, open source, infra, gen media, games); pick_type ("fit" or "long_shot"); confidence (number); rationale (one line: cite my profile/swipes for fits, name the hypothesis for long shots); is_major_release (boolean); published (YYYY-MM-DD if known); run (the run doc id); rank (number); created_at (ISO time).
7. Write the run doc: {started_at, n_added, n_fit, n_long, notes: one line (slow day? searches that failed?)}.

Touch nothing else: no repos, files, messages or notifications. Finish with a 2–3 line summary: cards added (fit / long shot) and the top headline.`;
}

function loadSetup() {
  if (!uid) { $("#setup").innerHTML = `<div class="empty">Sign in to claude.ai to set up your feed.</div>`; return; }
  $("#setup").innerHTML = `
    <h3>How this works</h3>
    <p>This page is the same for everyone who opens it, but your cards, swipes and interests are stored privately for you; nobody else, not even the page's owner, can read them. New cards come from a Claude scheduled task in <b>your</b> account that runs once a day, on your Claude plan.</p>
    <h3>Set up your daily run (one time, ~2 minutes)</h3>
    <ol class="steps">
      <li>Optional: write a few lines about what you want in <b>Insights → Your interests</b>.</li>
      <li>Copy the prompt below.</li>
      <li>Open <b>claude.ai/code</b> → <b>Scheduled</b> (routines) → <b>New</b>. Paste the prompt, pick a daily time, and use your default cloud environment. No repository is needed.</li>
      <li>Use <b>Run now</b> once to get your first cards, then swipe here (phone works too).</li>
    </ol>
    <div style="margin:10px 0"><button class="btn" id="copy">Copy prompt</button> <span class="sub" id="copymsg"></span></div>
    <pre class="prompt" id="prompt">${esc(editorPrompt())}</pre>
    <div class="sub">Your private id: ${esc(uid)}. The prompt only works for you.</div>`;
  $("#copy").onclick = async () => {
    try { await navigator.clipboard.writeText(editorPrompt()); $("#copymsg").textContent = "Copied."; }
    catch { const r = document.createRange(); r.selectNodeContents($("#prompt")); getSelection().removeAllRanges(); getSelection().addRange(r);
      $("#copymsg").textContent = "Selected; press Cmd/Ctrl+C."; }
  };
}

// ---------- tabs ----------
document.querySelectorAll("nav button").forEach(b => b.onclick = () => {
  document.querySelectorAll("nav button").forEach(x => x.classList.toggle("on", x === b));
  document.querySelectorAll(".view").forEach(v => v.classList.toggle("on", v.id === b.dataset.v));
  if (b.dataset.v === "history") loadHistory();
  if (b.dataset.v === "insights") loadInsights();
  if (b.dataset.v === "setup") loadSetup();
  if (b.dataset.v === "deck") render();
});

render();
start();
