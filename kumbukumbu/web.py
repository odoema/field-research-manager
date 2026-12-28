"""Review and approval pages. HTTP Basic: any username, password = KUMBUKUMBU_ADMIN_TOKEN.

Refuses every request if no token is configured, so a fresh deploy is never open.
"""
from __future__ import annotations

import html
import secrets

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import func, select

import datetime as dt
import json

from . import answer as answer_mod
from . import checks, digest, memory as memory_mod, outbox, voice_web, whatsapp_txt
from .classify import build_classifier
from .ingest import ingest_messages
from .pipeline import process
from .config import get_settings
from .db import init_db, session_scope
from .models import Conflict, Fact, Instruction, Item, Link, Message, Outbox, Person, Source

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
                  [("/", "Today"), ("/brief", "Brief"), ("/ask", "Ask"), ("/voice", "Voice notes"), ("/outbox", "Approval queue"), ("/memory", "Memory"), ("/review", "Review"), ("/import", "Import"), ("/people", "People")])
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
                f = memory_mod.current_fact(s, c.key) or s.get(Fact, c.fact_id)
                body += (f"<div class=warn><b>Conflict on {esc(c.key)}</b>: the record says {esc(f.value)}; "
                         f"another message says {esc(c.other_value)} ({esc(c.kind)}). Decide which is right.<br>"
                         + "".join(f"<form method=post action=/conflicts/{c.id}/resolve style='display:inline'>"
                                   f"<input type=hidden name=value value='{esc(v)}'><button>Use {esc(v)}</button></form> "
                                   for v in dict.fromkeys([f.value, c.other_value])) + "</div>")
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

    @app.post("/conflicts/{cid}/resolve")
    def resolve(cid: int, value: str = Form(...), user: str = Depends(auth)):
        with session_scope() as s:
            memory_mod.resolve_conflict(s, cid, value, user)
        return RedirectResponse("/", 303)

    @app.get("/brief", response_class=HTMLResponse)
    def brief(user: str = Depends(auth)):
        with session_scope() as s:
            text = digest.build(s, dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))
        return page("Brief", f"<h2>Daily brief</h2><pre style='background:#fff;padding:16px;border:1px solid #e3dccb;white-space:pre-wrap'>{esc(text)}</pre>")

    @app.get("/ask", response_class=HTMLResponse)
    def ask_form(user: str = Depends(auth)):
        return page("Ask", "<h2>Ask the record</h2><form method=post action=/ask><textarea name=q placeholder='How many people in an FGD?'></textarea><br><button>Ask</button></form>")

    @app.post("/ask", response_class=HTMLResponse)
    def ask(q: str = Form(...), user: str = Depends(auth)):
        with session_scope() as s:
            d = answer_mod.compose(s, q)
            if d is None:
                return page("Ask", f"<h2>Ask the record</h2><div class=warn>The record has no sourced answer to: <b>{esc(q)}</b>. Pay questions are never answered here.</div><a href=/ask>Ask another</a>")
            s.add(Outbox(kind="answer", target="manual", text=d.text, reason=f"asked: {q[:80]}",
                         citations=d.citations, created_at=outbox.utcnow()))
            cites = "; ".join(f"{c.get('role') or 'msg'} {c.get('date','')}" for c in d.citations)
            return page("Ask", f"<h2>Answer</h2><pre style='background:#fff;padding:16px;border:1px solid #e3dccb;white-space:pre-wrap'>{esc(d.text)}</pre><p><small>Sources: {esc(cites)}</small></p><p>Saved as a draft in the <a href=/outbox>approval queue</a>. <a href=/ask>Ask another</a></p>")

    @app.get("/import", response_class=HTMLResponse)
    def import_form(user: str = Depends(auth)):
        with session_scope() as s:
            srcs = list(s.scalars(select(Source)))
            opts = "".join(f"<option value={x.id}>{esc(x.name or x.wa_group_id)}</option>" for x in srcs)
            body = ("<h2>Import a chat</h2><p>Upload WhatsApp's own <b>Export chat</b> text file (without media), or a connector JSON export. "
                    "Only groups listed below can be imported.</p>"
                    f"<form method=post action=/import enctype=multipart/form-data><p>Group: <select name=source_id>{opts}</select></p>"
                    "<p><input type=file name=file accept='.txt,.json' required></p>"
                    "<p><label><input type=checkbox name=monthfirst value=1> Dates are month/day (US style)</label></p><button>Import and process</button></form>"
                    "<h2>Add a group</h2><form method=post action=/sources><p>Name: <input name=name required> "
                    "Group id (for a connector export, its chat id; for a text export, any label): <input name=wa_group_id required></p><button>Add to allow-list</button></form>")
            return page("Import", body)

    @app.post("/sources")
    def add_source(name: str = Form(...), wa_group_id: str = Form(...), user: str = Depends(auth)):
        with session_scope() as s:
            if not s.scalar(select(Source).where(Source.wa_group_id == wa_group_id)):
                s.add(Source(name=name, wa_group_id=wa_group_id))
        return RedirectResponse("/import", 303)

    @app.post("/import", response_class=HTMLResponse)
    async def do_import(source_id: int = Form(...), file: UploadFile = File(...), monthfirst: str = Form(""),
                        user: str = Depends(auth)):
        raw_bytes = await file.read()
        if len(raw_bytes) > 20_000_000:
            raise HTTPException(413, "file too large")
        text = raw_bytes.decode("utf-8", errors="replace")
        with session_scope() as s:
            src = s.get(Source, source_id)
            if src is None or not src.enabled:
                raise HTTPException(400, "group is not on the allow-list")
            if file.filename and file.filename.lower().endswith(".json"):
                msgs = json.loads(text)
                if isinstance(msgs, dict):
                    msgs = msgs.get("messages", [])
            else:
                msgs = whatsapp_txt.parse_export(text, src.wa_group_id, dayfirst=not monthfirst)
            res = ingest_messages(s, msgs)
            stats = process(s, build_classifier(get_settings()), get_settings())
        return page("Import", f"<h2>Imported</h2><p>{res.stored} new messages, {res.duplicates} already known, {res.refused} refused. "
                              f"Filed {stats['processed']}, {stats['review']} to review, {stats['drafts']} drafts created.</p>"
                              "<p><a href=/>Go to Today</a> &middot; <a href=/brief>Daily brief</a></p>")

    @app.get("/people", response_class=HTMLResponse)
    def people(user: str = Depends(auth)):
        with session_scope() as s:
            body = ("<h2>People and roles</h2><p>Roles decide who can set a rule: <b>pi</b> (all), <b>it</b> (upload and link rules), "
                    "<b>data_lead</b> (codes), <b>finance</b> (pay), <b>field</b> (reports and questions only). "
                    "For a text export, use the sender name exactly as WhatsApp shows it.</p>"
                    "<table><tr><th>Sender</th><th>Code</th><th>Role</th><th>Unit</th></tr>")
            for p in s.scalars(select(Person).order_by(Person.role, Person.code)):
                body += f"<tr><td>{esc(p.wa_id)}</td><td>{esc(p.code)}</td><td>{esc(p.role)}</td><td>{esc(p.unit)}</td></tr>"
            body += ("</table><h2>Add or update</h2><form method=post action=/people><p>Sender: <input name=wa_id required> "
                     "Code: <input name=code> Unit: <input name=unit> Role: <select name=role>"
                     + "".join(f"<option>{r}</option>" for r in ["field", "pi", "it", "data_lead", "finance", "other"])
                     + "</select></p><button>Save</button></form>")
            return page("People", body)

    @app.post("/people")
    def save_person(wa_id: str = Form(...), code: str = Form(""), unit: str = Form(""), role: str = Form("field"),
                    user: str = Depends(auth)):
        with session_scope() as s:
            p = s.scalar(select(Person).where(Person.wa_id == wa_id)) or Person(wa_id=wa_id)
            p.code, p.unit, p.role = code, unit, role
            s.add(p)
        return RedirectResponse("/people", 303)

    voice_web.register(app, auth, page)
    return app
