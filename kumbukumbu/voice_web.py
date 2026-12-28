"""The Voice notes page."""
from __future__ import annotations

import html

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse

from . import answer, sunbird, voice
from .db import audit, session_scope
from .models import VoiceCheck, utcnow

BOX = "background:#fff;padding:14px;border:1px solid #e3dccb;white-space:pre-wrap;overflow-wrap:anywhere"
# Stops double clicks and says why nothing is happening yet.
WAIT = ("onsubmit=\"var b=this.querySelector('button');b.disabled=true;"
        "b.textContent='Working. The first one can take two minutes...'\"")


def esc(x) -> str:
    return html.escape(str(x))


def _language_options() -> str:
    def group(label, langs):
        return f"<optgroup label='{label}'>" + "".join(f"<option value={c}>{esc(n)}</option>" for c, n in langs.items()) + "</optgroup>"
    return group("Voice notes and text", sunbird.VOICE) + group("Text only", sunbird.TEXT_ONLY)


def _key_form(label: str) -> str:
    return ("<form method=post action=/voice/key><p>Sunbird key: <input type=password name=key autocomplete=off required> "
            f"<button>{label}</button></p></form><p><small>Get a key at api.sunbird.ai/keys. It is saved in a file on this "
            "computer only and is never shown again.</small></p>")


def _rating(name: str, label: str) -> str:
    return f"<p>{label} " + " ".join(
        f"<label><input type=radio name={name} value={r} required> {r}</label>" for r in voice.RATINGS) + "</p>"


def register(app: FastAPI, auth, page) -> None:
    def failed(e: Exception) -> HTMLResponse:
        return page("Voice notes", f"<h2>Voice notes</h2><div class=warn>{esc(e)}</div><p><a href=/voice>Go back</a></p>")

    def check_language(language: str) -> None:
        if language not in sunbird.LANGUAGES:
            raise HTTPException(400, "unknown language")

    @app.get("/voice", response_class=HTMLResponse)
    def voice_form(user: str = Depends(auth)):
        body = "<h2>Voice notes</h2>"
        if not sunbird.load_key():
            return page("Voice notes", body + "<p>Add your Sunbird key to start.</p>" + _key_form("Save key"))
        body += ("<p>Upload a WhatsApp voice note, or paste a message. You get the words, the English and a draft reply.</p>"
                 f"<form method=post action=/voice enctype=multipart/form-data {WAIT}>"
                 f"<p><label>Language: <select name=language>{_language_options()}</select></label></p>"
                 "<p><label>Voice note: <input type=file name=audio accept='audio/*,.opus,.ogg,.m4a,.mp3,.wav'></label></p>"
                 "<p><label>Or paste the message:<br><textarea name=typed maxlength=5000></textarea></label></p>"
                 "<div class=warn><label><input type=checkbox name=agreed value=1 required> The sender agreed to this, and it is "
                 "<b>not a study interview</b>.</label><br><small>The recording or text goes to Sunbird AI, which may keep a copy. "
                 "Kumbukumbu does not keep the recording.</small></div><button>Listen and translate</button></form>")
        with session_scope() as s:
            rows = voice.scorecard(s)
        body += "<h2>How well it does</h2>"
        if rows:
            body += ("<table><tr><th>Language</th><th>Type</th><th>Checked</th><th>Words right</th><th>Meaning right</th><th>Meaning wrong</th></tr>"
                     + "".join(f"<tr><td>{esc(r['language'])}</td><td>{esc(r['kind'])}</td><td>{r['checked']}</td><td>{r['heard_good']}</td>"
                               f"<td>{r['meaning_good']}</td><td>{r['meaning_wrong']}</td></tr>" for r in rows) + "</table>")
        else:
            body += "<p>No checks yet. After each message, have a fluent speaker score it. Aim for 20 before relying on a language.</p>"
        return page("Voice notes", body + "<details><summary>Change the Sunbird key</summary>" + _key_form("Replace key") + "</details>")

    @app.post("/voice/key")
    def voice_key(key: str = Form(...), user: str = Depends(auth)):
        try:
            sunbird.save_key(key)
        except sunbird.SunbirdError as e:
            return failed(e)
        with session_scope() as s:
            audit(s, user, "sunbird_key_saved")
        return RedirectResponse("/voice", 303)

    @app.post("/voice", response_class=HTMLResponse)
    def hear(language: str = Form(...), typed: str = Form("", max_length=5000), agreed: str = Form(""),
             audio: UploadFile | None = File(None), user: str = Depends(auth)):
        check_language(language)
        if agreed != "1":
            return failed(ValueError("Tick the box to confirm the sender agreed and this is not a study interview."))
        data = audio.file.read(sunbird.MAX_AUDIO_BYTES + 1) if audio and audio.filename else b""
        if not data and not typed.strip():
            return failed(ValueError("Choose a voice note or paste a message."))
        try:
            with sunbird.build_client() as client:
                h = voice.understand(client, language, data, typed)
        except sunbird.SunbirdError as e:
            return failed(e)
        with session_scope() as s:
            d = None if h.restricted else answer.compose(s, h.english)
            audit(s, user, "voice_understood", f"{language} {h.kind}")
        name = sunbird.LANGUAGES[language]
        body = f"<h2>{esc(name)} {'voice note' if h.kind == 'voice' else 'message'}</h2>"
        if h.trimmed:
            body += "<div class=warn>This voice note was too long, so Sunbird cut it. The end is missing.</div>"
        body += f"<h3>What they said</h3><div style='{BOX}'>{esc(h.original)}</div>"
        if language != "eng":
            body += f"<h3>In English</h3><div style='{BOX}'>{esc(h.english)}</div>"
        body += "<h3>Your reply, in English</h3>"
        if h.restricted:
            body += "<div class=warn>This mentions money, so no answer is drafted. Write the reply yourself.</div>"
        elif d is None:
            body += "<div class=warn>The project record has no answer to this. Write the reply yourself.</div>"
        else:
            cites = "; ".join(f"{c.get('role') or 'msg'} {c.get('date', '')}" for c in d.citations)
            body += f"<p><small>Drafted from the project record: {esc(cites)}</small></p>"
        body += (f"<form method=post action=/voice/reply {WAIT}><input type=hidden name=language value={language}>"
                 f"<input type=hidden name=question value='{esc('' if h.restricted else h.english)}'>"
                 f"<textarea name=reply maxlength=5000 required>{esc(d.text if d else '')}</textarea><br>"
                 f"<button>{'Save draft' if language == 'eng' else 'Translate to ' + esc(name)}</button></form>"
                 "<h2>Was it right?</h2><p>For a fluent speaker. Only the scores are kept, not the words.</p>"
                 "<form method=post action=/voice/check>"
                 f"<input type=hidden name=language value={language}><input type=hidden name=kind value={h.kind}>"
                 f"<input type=hidden name=seconds value={h.seconds}>"
                 + (_rating("heard", "The words:") if h.kind == "voice" else "")
                 + _rating("meaning", "The English meaning:") + "<button>Save score</button></form>")
        return page("Voice notes", body)

    @app.post("/voice/reply", response_class=HTMLResponse)
    def reply(language: str = Form(...), reply: str = Form(..., max_length=5000), question: str = Form(""),
              user: str = Depends(auth)):
        check_language(language)
        if not reply.strip():
            return failed(ValueError("Write a reply first."))
        try:
            if language == "eng":
                r = voice.Reply(reply.strip(), reply.strip(), reply.strip())
            else:
                with sunbird.build_client() as client:
                    r = voice.translate_reply(client, language, reply)
        except sunbird.SunbirdError as e:
            return failed(e)
        with session_scope() as s:
            row = voice.save_draft(s, language, r, question)
            audit(s, user, "voice_reply_drafted", str(row.id))
        name = sunbird.LANGUAGES[language]
        body = f"<h2>Reply in {esc(name)}</h2>" + "".join(f"<div class=warn>{esc(w)}</div>" for w in r.warnings)
        body += f"<div style='{BOX}'>{esc(r.text)}</div>"
        if language != "eng":
            body += (f"<h3>What it says, translated back</h3><div style='{BOX}'>{esc(r.back)}</div>"
                     "<p>If this does not match what you meant, go back and use simpler English.</p>")
        return page("Voice notes", body + "<p>Saved in the <a href=/outbox>approval queue</a>. Nothing has been sent. "
                                          "<a href=/voice>Next message</a></p>")

    @app.post("/voice/check")
    def save_check(language: str = Form(...), kind: str = Form(...), meaning: str = Form(...), heard: str = Form(""),
                   seconds: float = Form(0.0), user: str = Depends(auth)):
        check_language(language)
        if kind not in ("voice", "text") or meaning not in voice.RATINGS or (kind == "voice" and heard not in voice.RATINGS):
            raise HTTPException(400, "bad score")
        with session_scope() as s:
            s.add(VoiceCheck(language=language, kind=kind, seconds=seconds, heard=heard if kind == "voice" else "",
                             meaning=meaning, created_at=utcnow()))
        return RedirectResponse("/voice", 303)
