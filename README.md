# Kumbukumbu

**Your study's memory, on WhatsApp.** Kumbukumbu (Swahili: records, remembrance) reads the WhatsApp groups a field study already uses, files every instruction, rule and link with its source, answers repeat questions with citations, and drafts everything else for a person to approve. Nothing is sent without approval.

Product page: https://odoema.github.io/field-research-manager/ &middot; Design: [concept.html](concept.html) &middot; Brand: [brand.html](brand.html)

## Status

**MVP.** A working app you can run today: import a chat, see what the record knows, ask it questions, read a daily brief, settle conflicting rules, and approve drafts. Tested on invented messages (run the tests below). Read-only toward WhatsApp: it imports exports and queues drafts; no sending is wired up.

What the MVP does, in order of use:

1. **People** page: set who is the study lead, tech lead, field worker (roles decide who can set a rule).
2. **Import** page: upload WhatsApp's own *Export chat* text file (no media), or a connector JSON export, into a group on the allow-list. Re-importing is safe: known messages are skipped.
3. **Today**: open conflicts with one-click "use this value", questions asked 3+ times, counts, kill switch.
4. **Brief**: new instructions, rule changes, conflicts, incidents, units with no report for 3 days, waiting drafts.
5. **Ask**: type a question, get a cited answer saved as a draft. Pay questions get no answer.
6. **Voice notes**: upload a WhatsApp voice note or paste a message in a Ugandan language; Sunbird AI gives the words and the English, the record drafts a reply, and the reply is translated back with a meaning check. A fluent speaker can score each one.
7. **Approval queue**: edit, approve or reject every draft. Nothing is sent from the MVP.

| Piece | What it does | File |
| --- | --- | --- |
| Door | Refuses any group not on the allow-list; masks phone numbers and emails; flags money talk as restricted; never stores media | `ingest.py`, `privacy.py` |
| Classifier | Rule-based offline classifier, or a Claude model with the study glossary; falls back to rules on any error | `classify.py`, `glossary.py` |
| Memory | Versioned instructions, facts, links, documents, incidents, questions | `models.py`, `memory.py` |
| Authority | Only roles with authority set rules; the same role supersedes itself; two authorities make a conflict; a worker's claim opens a conflict and a draft clarification | `memory.py` |
| Checks | Open conflicts, silent units, repeat questions | `checks.py` |
| Answers | Cited drafts from the record; pay questions are never answered | `answer.py` |
| Voice notes | Speech to text and translation through Sunbird AI; audio is not stored; scores hold no words | `sunbird.py`, `voice.py`, `voice_web.py` |
| Approval gate | draft, approve, send; sending off by default; kill switch | `outbox.py`, `web.py` |

On a real 300-message study-forum export with no role roster loaded, the offline classifier now files about 63% of messages with confidence (it was 40% before the first round of tuning) and sends 111 of 300 to review. Counts, not accuracy: precision still has to be measured against hand-labelled messages. A Claude classifier and a role roster are expected to raise that a lot; measuring it is the first pilot task.

## Run it

```bash
pip install fastapi "sqlalchemy>=2" uvicorn anthropic httpx pytest
cp .env.example .env            # then export the variables
python -m pytest -q             # no network, no API key needed

export KUMBUKUMBU_ADMIN_TOKEN=choose-a-long-secret
python -m kumbukumbu serve      # http://127.0.0.1:8000, then use People and Import

# or from the command line
python -m kumbukumbu init-db
python -m kumbukumbu load-people tests/fixtures/synthetic_people.json
python -m kumbukumbu ingest tests/fixtures/synthetic_forum.json
python -m kumbukumbu process
```

Sign in to the review pages with any username and the admin token as the password. With no token set, every page refuses.

## Voice notes

Get a key at https://api.sunbird.ai/keys and save it on the **Voice notes** page (kept in `sunbird-key.txt`, which git ignores), or set `SUNBIRD_API_KEY`.

- The recording or text goes to Sunbird AI, whose API reports saving transcriptions. Use it only with the sender's agreement, never for study interviews.
- Phone numbers and emails are masked in text before it is translated or shown. They cannot be masked inside a recording.
- A message about money that the manager chooses to translate does go to Sunbird, but no answer is drafted.
- Alur, Lango, Runyoro and some others are text only: Sunbird cannot transcribe them yet.

## Deploy

A `Dockerfile` is included. Put the container behind HTTPS (for example on Fly.io, Render or a small VPS), set `KUMBUKUMBU_ADMIN_TOKEN`, `DATABASE_URL` and, optionally, `ANTHROPIC_API_KEY`. Do not expose the pages without the token: with no token every page refuses. The database holds sender names or ids from the chats, so treat it as personal data: restrict access and back it up.

## Database

Locally it runs on SQLite. For Supabase, apply the files in `supabase/migrations/` in order (`0001_init.sql` was generated by `python -m kumbukumbu ddl`) and set `DATABASE_URL` to the Postgres connection string. Row level security is on with no policies, so only the server (service role) can read or write. Do not add anon policies.

## Rules of the house

- No real study data, phone numbers, tokens or keys in this repository. Test data here is invented.
- The allow-list is the first line of defence: a group that is not listed is never stored.
- The system never decides a study rule and never answers pay questions.
- Anything that leaves the system goes through the approval queue.

Not affiliated with or endorsed by WhatsApp or Meta.
