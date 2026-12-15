"""Review and approval pages. HTTP Basic: any username, password = KUMBUKUMBU_ADMIN_TOKEN.

Refuses every request if no token is configured, so a fresh deploy is never open.
"""
from __future__ import annotations

import html
import secrets

from fastapi import Depends, FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import func, select

from . import checks, outbox
from .config import get_settings
from .db import init_db, session_scope
from .models import Conflict, Fact, Instruction, Item, Link, Message, Outbox

security = HTTPBasic()
CSS = """body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#faf7f0;color:#14213d}
header{background:#14213d;color:#fff;padding:14px 24px;border-bottom:4px solid #f2a900}
header b{font-size:18px}nav a{color:#f2a900;margin-left:18px;text-decoration:none;font-weight:600}
main{max-width:960px;margin:24px auto;padding:0 20px}h2{margin-top:28px}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3dccb}
td,th{padding:8px 10px;border-bottom:1px solid #eee5d3;text-align:left;vertical-align:top}
th{background:#14213d;color:#fff}.pill{background:#0e7c7b;color:#fff;border-radius:10px;padding:1px 9px;font-size:12px}
.warn{background:#fff3cd;border-left:5px solid #f2a900;padding:10px 14px;margin:12px 0}
button{background:#0e7c7b;color:#fff;border:0;border-radius:6px;padding:6px 12px;cursor:pointer}
button.no{background:#8a1c1c}textarea{width:100%;min-height:60px}"""


def esc(x) -> str:
    return html.escape(str(x))


def page(title: str, body: str) -> HTMLResponse:
    nav = "".join(f'<a href="{h}">{t}</a>' for h, t in
                  [("/", "Today"), ("/outbox", "Approval queue"), ("/memory", "Memory"), ("/review", "Review")])
    return HTMLResponse(f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                        f"<title>{esc(title)} · Kumbukumbu</title><style>{CSS}</style>"
                        f"<header><b>Kumbukumbu</b><nav style='display:inline'>{nav}</nav></header><main>{body}</main>")


def auth(creds: HTTPBasicCredentials = Depends(security)) -> str:
    token = get_settings().admin_token
    if not token:
        raise HTTPException(503, "KUMBUKUMBU_ADMIN_TOKEN is not set")
    if not secrets.compare_digest(creds.password.encode(), token.encode()):
        raise HTTPException(401, "bad credentials", headers={"WWW-Authenticate": "Basic"})
    return creds.username or "manager"


def create_app() -> FastAPI:
    app = FastAPI(title="Kumbukumbu")
    init_db()

    @app.get("/", response_class=HTMLResponse)
    def today(user: str = Depends(auth)):
        with session_scope() as s:
            n_msg = s.scalar(select(func.count()).select_from(Message))
            drafts = s.scalar(select(func.count()).select_from(Outbox).where(Outbox.state == "draft"))
            review = s.scalar(select(func.count()).select_from(Item).where(Item.status == "review"))
            conflicts = checks.open_conflicts(s)
            pinned = [p for p in checks.pinned_candidates(s) if p["answerable"]]
            paused = outbox.is_paused(s)
            body = (f"<h2>Today</h2><p>{n_msg} messages filed &middot; <b>{drafts}</b> drafts waiting &middot; "
                    f"<b>{review}</b> to review &middot; <b>{len(conflicts)}</b> open conflicts</p>")
            if paused:
                body += "<div class=warn>Kill switch is ON: nothing can be sent.</div>"
            for c in conflicts:
                f = s.get(Fact, c.fact_id)
                body += (f"<div class=warn><b>Conflict on {esc(c.key)}</b>: the record says {esc(f.value)}; "
                         f"another message says {esc(c.other_value)} ({esc(c.kind)}). Decide which is right.</div>")
            for p in pinned:
                body += f"<div class=warn>Asked {p['asked']} times, and the record can answer: pin an answer on <b>{esc(p['topic'])}</b>.</div>"
            body += ("<form method=post action=/pause><button class=no>Pause all sending</button></form>" if not paused
                     else "<form method=post action=/resume><button>Resume</button></form>")
            return page("Today", body)

    @app.get("/outbox", response_class=HTMLResponse)
    def outbox_page(user: str = Depends(auth)):
        with session_scope() as s:
            rows = list(s.scalars(select(Outbox).order_by(Outbox.id.desc()).limit(100)))
            body = "<h2>Approval queue</h2><p>Nothing leaves until you approve it.</p><table><tr><th>Draft</th><th>Why</th><th></th></tr>"
            for r in rows:
                cites = "; ".join(f"{c.get('role') or 'msg'} {c.get('date','')}" for c in r.citations or [])
                act = ""
                if r.state == "draft":
                    act = (f"<form method=post action=/outbox/{r.id}/approve><textarea name=text>{esc(r.text)}</textarea>"
                           f"<button>Approve</button></form><form method=post action=/outbox/{r.id}/reject><button class=no>Reject</button></form>")
                body += (f"<tr><td>{esc(r.text) if r.state != 'draft' else ''}{act}<br><small>{esc(cites)}</small></td>"
                         f"<td>{esc(r.kind)}<br><small>{esc(r.reason)}</small></td><td><span class=pill>{esc(r.state)}</span></td></tr>")
            return page("Approval queue", body + "</table>")

    @app.post("/outbox/{oid}/approve")
    def approve(oid: int, text: str = Form(""), user: str = Depends(auth)):
        with session_scope() as s:
            try:
                outbox.approve(s, oid, user, text or None)
            except outbox.SendRefused as e:
                raise HTTPException(409, str(e))
        return RedirectResponse("/outbox", 303)

    @app.post("/outbox/{oid}/reject")
    def reject(oid: int, user: str = Depends(auth)):
        with session_scope() as s:
            try:
                outbox.reject(s, oid, user)
            except outbox.SendRefused as e:
                raise HTTPException(409, str(e))
        return RedirectResponse("/outbox", 303)

    @app.post("/pause")
    def pause(user: str = Depends(auth)):
        with session_scope() as s:
            outbox.set_paused(s, True, user)
        return RedirectResponse("/", 303)

    @app.post("/resume")
    def resume(user: str = Depends(auth)):
        with session_scope() as s:
            outbox.set_paused(s, False, user)
        return RedirectResponse("/", 303)

    @app.get("/memory", response_class=HTMLResponse)
    def memory(user: str = Depends(auth)):
        with session_scope() as s:
            body = "<h2>Rules and facts</h2><table><tr><th>Key</th><th>Value</th><th>Set by</th><th>Status</th></tr>"
            for f in s.scalars(select(Fact).order_by(Fact.key, Fact.id)):
                body += f"<tr><td>{esc(f.key)}</td><td>{esc(f.value)}</td><td>{esc(f.authority_role)} {f.created_at:%d %b}</td><td><span class=pill>{esc(f.status)}</span></td></tr>"
            body += "</table><h2>Links</h2><table><tr><th>Purpose</th><th>URL</th><th>Last seen</th></tr>"
            for l in s.scalars(select(Link).order_by(Link.id)):
                body += f"<tr><td>{esc(l.purpose or '-')}</td><td>{esc(l.url)}</td><td>{l.last_seen:%d %b}</td></tr>"
            body += "</table><h2>Instructions</h2><table><tr><th>Date</th><th>Topic</th><th>Text</th></tr>"
            for i in s.scalars(select(Instruction).order_by(Instruction.id.desc()).limit(50)):
                body += f"<tr><td>{i.effective_at:%d %b}</td><td>{esc(i.topic)}</td><td>{esc(i.text[:300])}</td></tr>"
            return page("Memory", body + "</table>")

    @app.get("/review", response_class=HTMLResponse)
    def review(user: str = Depends(auth)):
        with session_scope() as s:
            body = "<h2>To review</h2><p>Low confidence, or a claim that needs a person.</p><table><tr><th>When</th><th>Category</th><th>Summary</th><th>Conf.</th></tr>"
            for it in s.scalars(select(Item).where(Item.status == "review").order_by(Item.ts.desc()).limit(100)):
                body += f"<tr><td>{it.ts:%d %b %H:%M}</td><td>{esc(it.category)}</td><td>{esc(it.summary)}</td><td>{it.confidence:.2f}</td></tr>"
            return page("Review", body + "</table>")

    return app
