#!/usr/bin/env python3
"""Newsie UI server. Usage: python3 server.py [port]  (default 8787, binds 127.0.0.1 only).
Open it at http://newsie.localhost:8787 (*.localhost always resolves to this Mac)."""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import news

STATIC = Path(__file__).resolve().parent / "static"
STORY_COLS = """s.id, s.headline, s.description, s.url, s.source, s.also_covered_by, s.topic, s.pick_type,
  s.confidence, s.rationale, s.is_major_release, s.published, s.created_at, s.run_id, s.image_url"""
LUKEWARM_MIN, LUKEWARM_SHARE = 8, 0.4


def lukewarm(con):
    """Overall deck quality: skip share across every decided card. Display only: never fed to the picking run."""
    recent = con.execute("""SELECT w.direction, s.pick_type FROM swipes w
                            JOIN stories s ON s.id=w.story_id""").fetchall()
    skips = [r for r in recent if r["direction"] == "skip"]
    share = len(skips) / len(recent) if recent else 0
    return {"window": len(recent), "skips": len(skips), "share": round(share, 2),
            "fit_skips": sum(1 for r in skips if r["pick_type"] == "fit"),
            "warn": len(recent) >= LUKEWARM_MIN and share >= LUKEWARM_SHARE}


def rows(cur):
    out = []
    for r in cur:
        d = dict(r)
        if "also_covered_by" in d:
            d["also_covered_by"] = json.loads(d["also_covered_by"] or "[]")
        out.append(d)
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        con = news.db()
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            return self.send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path in ("/icon.png", "/apple-touch-icon.png", "/favicon.png"):
            return self.send(200, (STATIC / "icon.png").read_bytes(), "image/png")
        if path in ("/icon.svg", "/favicon.svg"):
            return self.send(200, (STATIC / "icon.svg").read_bytes(), "image/svg+xml")
        if path == "/api/deck":
            return self.send(200, rows(con.execute(
                "SELECT %s FROM stories s WHERE s.id NOT IN (SELECT story_id FROM swipes) "
                "ORDER BY s.run_id, s.rank" % STORY_COLS)))
        if path == "/api/history":
            return self.send(200, rows(con.execute(
                "SELECT %s, w.direction, w.reason, w.swiped_at FROM stories s JOIN swipes w ON w.story_id=s.id "
                "ORDER BY w.swiped_at DESC LIMIT 300" % STORY_COLS)))
        if path == "/api/stats":
            prof = con.execute("SELECT * FROM profile ORDER BY id DESC LIMIT 1").fetchone()
            runs = con.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 10").fetchall()
            return self.send(200, {
                "calibration": news.calibration(con), "sources": news.source_stats(con), "lukewarm": lukewarm(con),
                "profile": dict(prof) if prof else None, "runs": [dict(r) for r in runs],
                "totals": dict(con.execute(
                    "SELECT (SELECT count(*) FROM stories) stories, (SELECT count(*) FROM swipes WHERE direction != 'skip') swipes, "
                    "(SELECT count(*) FROM swipes WHERE direction = 'skip') skipped, "
                    "(SELECT count(*) FROM swipes WHERE direction='right') rights").fetchone())})
        self.send(404, {"error": "not found"})

    def do_POST(self):
        con = news.db()
        b = self.body()
        if self.path == "/api/swipe":
            if b.get("direction") not in ("right", "left", "skip"):
                return self.send(400, {"error": "direction must be right, left or skip"})
            con.execute("""INSERT INTO swipes(story_id,direction,reason,swiped_at) VALUES(?,?,?,?)
                           ON CONFLICT(story_id) DO UPDATE SET direction=excluded.direction,
                           reason=coalesce(excluded.reason, swipes.reason), swiped_at=excluded.swiped_at""",
                        (int(b["story_id"]), b["direction"], b.get("reason") or None, news.now()))
            con.commit()
            return self.send(200, {"ok": True})
        if self.path == "/api/reason":
            con.execute("UPDATE swipes SET reason=? WHERE story_id=?",
                        ((b.get("reason") or "").strip() or None, int(b["story_id"])))
            con.commit()
            return self.send(200, {"ok": True})
        if self.path == "/api/undo":
            con.execute("DELETE FROM swipes WHERE story_id=?", (int(b["story_id"]),))
            con.commit()
            return self.send(200, {"ok": True})
        if self.path == "/api/profile":
            text = (b.get("text") or "").strip()
            if not text:
                return self.send(400, {"error": "empty"})
            total = con.execute("SELECT count(*) FROM swipes WHERE direction != 'skip'").fetchone()[0]
            con.execute("INSERT INTO profile(created_at,author,text,swipes_seen) VALUES(?,?,?,?)",
                        (news.now(), "user", text, total))
            con.commit()
            return self.send(200, {"ok": True})
        self.send(404, {"error": "not found"})


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
    news.db()
    print("Newsie on http://newsie.localhost:%d" % port, flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
