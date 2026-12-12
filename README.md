# Ration Bolo — voice-first ration shop assistant

Ration cardholders check stock, hear the live queue, book a time slot and report short
rations at their ration shop **by speaking**, on a phone call or a WhatsApp voice note.
No app, no reading, no typing.

About 80 crore people collect grain every month from about 5.5 lakh ration shops under the
National Food Security Act. Families arrive early, wait for hours and are often told
"come tomorrow". Ration Bolo turns that into one phone call and a time slot.

| | |
| --- | --- |
| **Live demo** | https://ration-bolo-production.up.railway.app |
| **Demo video** | https://youtu.be/NtjL8DGQeFY |
| **Pitch deck** | [docs/Ration-Bolo-Deck.pdf](docs/Ration-Bolo-Deck.pdf) (jury deck, built by `make deck` from computed numbers) · [3-minute pitch](docs/PITCH.md) · [jury Q&A prep](docs/QA_PREP.md) · [finale playbook](docs/FINALE.md) |

Built for the Scaler × Wispr Flow "Build for Bharat" hackathon, Round 2 (theme: public
infrastructure and civic services). Everything you see is fictional **demo data**.

## Try the live demo

Open the live demo in Chrome; it starts on the **call simulator**. No login is needed on any page.

1. Choose caller **Lakshmi** (Telugu, card 0421) and press **Start call**. The app asks
   *"Card chivari ankelu 0421, sare na?"* (card ending 0421, right?). It never says a name.
2. Tap the mic, speak, and tap again to send (or type, or tap an example phrase):
   - *Avunu* (yes) → *"Meeku ela sahayam cheyali?"* (how can I help?)
   - *Maa shop ki biyyam vachaya?* (has rice come?) → *24 kilolu* for her family of 4
   - *Ippudu entha mandi unnaru?* (how many now?) → *18 ahead, about 36 minutes*
   - *Repu poddhuna book cheyyandi* (book tomorrow morning) → *Repu 10:20 ki, sare na?* → *Avunu* → token **B-036**
   - *Naaku 15 kilolu ichharu* (I got 15 kg) → read back → *Avunu* → complaint **C-108-…**
3. **Dealer dashboard**: live queue, *Serve next*, walk-in tokens, *Machine down* (booking
   pauses on every channel), voice status updates, complaints and the message outbox.
4. Set Shop 108 to *Machine down* and call as Lakshmi again: she hears it first, then a
   nearby shop under One Nation One Ration Card (Shop 112, 1.2 km) and "go now".
5. Call as **Ramu** (Shop 112, no cooperating dealer): *Biyyam vachaya?* is answered from
   cardholder reports and public sales data. Open **/shop/112** for the public page.
6. Also try **Salma** (Hindi), the **WhatsApp voice note** mode, **Impact metrics** and **Admin**.
7. **Voice alone:** press the mic once and keep talking: after each reply the simulator listens again (barge-in: press the mic to cut a reply short). Change a slot with "time maarchandi" / "change my slot". On the dealer dashboard say "Biyyam vachindi 500 kilolu", "Next" or "Entha mandi?"; every change is read back and saved only after a yes.
8. Open **How it decides** (`/how-it-decides`): your last call turn by turn (what was heard, the intent, the data read, the rule that decided, the reply and its timing), the fallback ladder with live provider status, the rules in plain words, data freshness and the build's computed numbers.

On the live demo, speech is heard and replies are spoken by **Sarvam AI**. The demo shops
are open 8:00–12:00 and 16:00–22:00 IST; outside those hours the app says the shop is
closed and when it opens. Every new call starts fresh, and "machine down" switches back
after 10 minutes.

## Run it locally (no keys needed)

```bash
git clone https://github.com/sandeep-sakilam/ration-bolo
```

```bash
cd ration-bolo && docker compose up
```

Open **http://localhost:8000**. With no keys the app runs in keyless mode: the browser's own
speech recognition hears you, replies are shown and spoken by the browser, and messages go
to the dealer dashboard's outbox. A banner lists which services are live and which keys are
**not set** (also at `/api/status`).

## How it works

- **Voice is the product.** Phone call (any basic phone), WhatsApp voice notes or the web
  simulator — all three are thin wrappers around one dialogue engine.
- **Speech engines hear, rules decide.** Wispr Flow or Sarvam AI only turn audio into text.
  Intent, booking, wait time and complaints are deterministic, tested code using keyword
  and fuzzy matching. No LLM makes decisions.
- **Never strand the caller.** Ask again → switch speech engine after two failures → keypad
  menu after a third → end politely with a text summary.
- **Confirm before saving.** Card digits, kilos and times are read back; nothing is saved without a yes.
- **Walk-ins are never turned away.** Each 20-minute window keeps half its places for walk-ins.
- **Works without a partner.** Every shop has a level: 0 (nobody cooperates), 1 (a willing
  dealer or volunteer), 2 (dealer and department). Even at Level 0 callers get cardholder
  reports, public sales data, the best time to go, a nearby shop, complaints routed to
  officials and a public transparency page.
- **Private by default.** Names are never spoken; phones are masked; caller audio is deleted
  after transcription.
- **Every state is configuration.** Languages, phrases, keywords and entitlements live in
  `packs/<state>.json`.

```
Phone call ─► Twilio Voice ─┐
WhatsApp ───► Twilio WA ────┼─► Speech pipeline (Wispr → Sarvam → fallback) ─► Dialogue engine (rules)
Simulator ──► Web + API ────┘                                                   ├─ Slot & queue engine
Dealer ─────► Dashboard ──────────────────────────────────────────────────────── ├─ Complaints
                                                                                 └─ Reminders (scheduler)
                        SQLite locally · PostgreSQL in production
```

## Tech stack

| Layer | Choice | Why |
| --- | --- | --- |
| Language | Python 3.12 | Strong libraries for Twilio, audio and APIs |
| Web | FastAPI, Uvicorn, Pydantic v2 | Webhooks, JSON API and pages from one typed app |
| Pages | Plain HTML, CSS, JavaScript | No build step; light on cheap phones |
| Database | SQLAlchemy 2; SQLite default, PostgreSQL via `DATABASE_URL` | Zero-setup local start |
| Speech-to-text | Wispr Flow, Sarvam AI, browser Web Speech API with no keys | Indian languages; keyless demo |
| Reply voice | Sarvam Bulbul (cached), Twilio `<Say>`, browser speech | Natural Indian voices with free fallbacks |
| Audio | ffmpeg | WebM, OGG/Opus and 8 kHz calls → 16 kHz WAV |
| Understanding | rapidfuzz keyword matching | Accent and spelling variation, fully deterministic |
| Phone & WhatsApp | Twilio Voice, WhatsApp, SMS | Working phone line and WhatsApp quickly |
| Scheduling | APScheduler, reminders in the database | No separate worker; survives restarts |
| Quality | ruff, mypy, pytest, Playwright, axe-core; GitHub Actions | Unit tests, browser flows, accessibility, PostgreSQL and fresh-clone CI |
| Hosting | Docker, Railway | One command locally; always-on HTTPS |

## Configuration

Copy `.env.example` to `.env` and fill in only what you have; every key is optional.
`docs/DEPLOY.md` covers Railway, Twilio and local tunnelling.

## Development

```bash
make install        # dev dependencies
make check          # ruff lint + format check, mypy, pytest
make e2e            # Playwright browser flows
make test-pg        # unit tests on PostgreSQL
make fresh-clone-check   # keyless docker compose start from a fresh clone
```

`docs/ACCEPTANCE.md` maps every acceptance check to the tests that prove it;
`docs/ACCESSIBILITY.md` covers WCAG 2.2 AA.

## Repository layout

```
app/       FastAPI app: dialogue, understanding, slots and queue, reminders, metrics,
           speech/ (stt, tts, audio, pipeline), channels/ (simulator, dealer, voice,
           whatsapp, messaging), static/ (pages)
packs/     state packs (telangana.json, tamil_nadu.json) and schema.json
tests/     unit tests; tests/e2e/ Playwright flows
scripts/   check_fresh_clone.sh, build_deck.py, smoke_deploy.sh, smoke_real.py,
           generate_prompts.py, count_loc.py
docs/      DEPLOY.md, ACCEPTANCE.md, ACCESSIBILITY.md, deck.html, Ration-Bolo-Deck.pdf
```

## Limits

Production needs each state's Civil Supplies Department for card data and ePoS feeds (the
prototype simulates both and says so). The phone line uses a Twilio number, not yet an
Indian toll-free number, and SMS to India needs DLT registration. Speech accuracy for
elderly callers, strong dialects and noisy shops is unproven until piloted, and the Telugu
and Hindi phrases should be checked by native speakers.
