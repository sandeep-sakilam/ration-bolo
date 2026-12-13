# Finale playbook (Round 3, Sunday 13 December 2026)

Mentors use the live link off-script and score build depth (50%), live reliability (20%),
voice-first flow (15%) and user fit (15%). This page is the plan for the day: what to show,
what to check before the doors open, what to do when something breaks, and how to turn
mentor feedback into small, safe fixes.

Live link: <https://ration-bolo-production.up.railway.app> · no login, no PIN.

---

## 1. The 2-minute mentor demo

Lead with the voice and finish on "How it decides". Hand the laptop or phone to the mentor
as early as you can: they score what they try themselves.

| Time | Show | Say or do |
| --- | --- | --- |
| 0:00 | **Call simulator**, caller **Lakshmi (Telugu)**. Press **Start call**, then press the **mic once** | "One phone call, no app. After this one press the call is hands-free." |
| 0:10 | Say **"Avunu"** (confirms card ••0421), then **"Maa shop ki biyyam vachaya?"** | Rice has come, 24 kg for her family. Open **What I understood** under the reply: engine, intent, confidence, the rule that decided |
| 0:30 | **"Ippudu entha mandi unnaru?"** then **"Repu poddhuna book cheyyandi"**, then **"Avunu"** | 18 ahead, about 36 minutes; "Repu 10:20 ki, sare na?"; token B-036. Nothing is booked before the yes |
| 0:50 | **"time maarchandi"**, then **"Avunu"**, then **"Repu saayantram"**, then **"Avunu"** | Changing a slot by voice: read back, cancelled after yes, new time, booked after yes |
| 1:05 | While a reply is still playing, **press the mic** and speak | Barge-in: the reply stops and it listens |
| 1:15 | **Dealer dashboard** → mic → **"Machine down"** → **"Avunu"** | The dealer's voice update is read back and saved only after a yes |
| 1:25 | Back to the simulator, Lakshmi again: **"Avunu"**, **"Maa shop ki biyyam vachaya?"**, **"Avunu"** | Machine down is said first, then the nearby open Shop 112 with its wait; "yes" sends her there |
| 1:40 | Open **How it decides** | Your last call turn by turn (heard, intent, data read, rule, reply, timing), the fallback ladder with live provider status, rules in plain words, data freshness, and the build's measured numbers, misses included |
| 1:55 | Hand over | "Try it in English as **Ravi**, Hindi as **Salma** or **Imran**, or a shop with no partner as **Ramu**." |

**Phrases mentors can try** (shown as try-it tasks in the simulator too):

- English (Ravi): "Has rice come at my shop?", "How many people are waiting?", "Book a slot tomorrow morning", "Cancel my slot", "I got only 15 kilos", "Can I talk to someone?"
- Hindi (Salma, Imran): "Mera ration aaya kya?", "Kitne log hain?", "Kal subah book karo", "Mujhe 15 kilo mila"
- Telugu (Lakshmi, Ramu): "Biyyam vachaya?", "Entha mandi unnaru?", "Naaku 15 kilolu ichharu"
- Two in one: "Rice vachinda, kitne log hain?"
- Level 0 (Ramu, Imran): answers come from cardholder reports and public sales data, each with its source and age; no booking is promised.

If a mentor says something it does not understand, it asks again with two short spoken
examples and does nothing else. That is the design: say so and let them rephrase.

---

## 2. Pre-event checklist (the evening before and 30 minutes before)

**Railway settings** (service `ration-bolo` → Variables). Changing a variable redeploys the service.

| Variable | Set to | Why |
| --- | --- | --- |
| `DEMO_HOURS` | `continuous` | Demo shops open from 07:00 without a midday break, so mentors hear the open-shop flow at any hour |
| `DEMO_EVENING_CLOSE` | `23:00` (it is `22:00` today) | Closing time in both modes; with `continuous` the shops are open 07:00–23:00 IST |
| `SARVAM_API_KEY` | already set | Server speech-to-text backup and the Sarvam reply voice |
| `LLM_FALLBACK` | `on` | Evaluated with the real provider on 13 Dec 2026 (`docs/eval/OFFSCRIPT.md`): held-out 83.2% → 90.1%, wrong actions stay 0, used on about 14% of turns, adds about 0.4 s on those turns. It only maps unclear words to one intent from the closed list; code still decides, and every action is still read back and saved only after a yes |
| `LLM_CALL_BUDGET` | `300` (default) | Upper limit on language-model requests per server process; when it is spent, unclear phrases get the clarifying reply with two examples, as before |
| `DEALER_PIN`, `ADMIN_PIN` | **unset** | No login wall on the live link |

To check after a rule change, run the evaluation again (at most 300 requests; each run is
appended to `docs/eval/CALL_LOG.md`) and keep `LLM_FALLBACK=on` only if wrong actions stay 0:

```bash
LLM_FALLBACK=on SARVAM_API_KEY=<your key> python scripts/offscript.py --fallback
```

Then `make numbers && make deck` refreshes the numbers on "How it decides" and in the deck.

**Checks**

- [ ] Railway deployment is green and the latest `main` commit is the one deployed (footer shows the build).
- [ ] Open the live link: the status banner shows the demo hours (`continuous`); `/api/status` and "How it decides" show each provider as live, degraded or off.
- [ ] Dealer dashboard → **Reset demo data** (shared demo), so phone and WhatsApp flows start clean. Each browser also gets its own fresh demo copy automatically.
- [ ] Run the 2-minute demo once end to end on the venue Wi-Fi.
- [ ] Watchdog running on your laptop (section 3).
- [ ] Phone hotspot charged and tested as a backup network.
- [ ] Browser microphone permission allowed for the live link (lock icon → Microphone → Allow), in Chrome; test the mic once.
- [ ] Laptop: `docker compose up` works offline as the last resort (section 3, "Railway down").
- [ ] Demo video open in a tab: <https://youtu.be/NtjL8DGQeFY>.

---

## 3. Live-link runbook

**Watchdog.** Start it before the doors open and leave it running:

```bash
python scripts/watch_live.py https://ration-bolo-production.up.railway.app
```

Every minute it checks `/health`, `/api/status` and one scripted conversation (with its own
demo visitor, so it never touches what mentors see) and prints `OK` or the failure.
`--once` checks once and exits non-zero on failure.

| What fails | What you see | What to do |
| --- | --- | --- |
| **A speech provider** (Wispr Flow or Sarvam) | One short notice in the call ("switched to …" or "using your browser's own recognition"); `/api/status` shows it **degraded** | Nothing: the circuit breaker skips it for 2 minutes and the next engine (or browser speech) takes over in the same turn. If the mic itself fails, type the same phrase: same engine, same rules |
| **Reply voice** | Replies are spoken by the browser voice instead of Sarvam | Nothing to do; say "the browser voice is the fallback" |
| **Language-model fallback** (if on) | Unclear phrases get the clarifying reply with two examples | Nothing: it is optional and falls back by design. If it misbehaves, remove `LLM_FALLBACK` on Railway |
| **Venue Wi-Fi** | Pages do not load | Switch the laptop to the phone hotspot |
| **Railway down or redeploying** | Watchdog prints failures; the link does not open | Check the Railway dashboard (deployments, logs). Redeploy the last green deployment. Meanwhile run locally: `docker compose up` and open <http://localhost:8000>: same app, no keys, browser speech |
| **The database** | 500 errors, watchdog reports `/health` or conversation failures | Railway → the Postgres service → Restart; connections are checked before use (`pool_pre_ping`), so the app reconnects on the next request without a restart. If Postgres stays down, remove the `DATABASE_URL` variable on the app service: it starts on its built-in SQLite with fresh demo data |
| **Demo data in a strange state** | Machine down or stock out when you did not set it | Dealer dashboard → **Reset demo data**, or open the page in a new private window (a fresh per-visitor demo) |
| **Too many requests** | "Could not start: too many requests" when starting a call | Limits are per visitor (30 call starts a minute) with a high ceiling per network; wait a minute or use another browser |

Never dial a real helpline or real phone number during the demo; the grievance flow prepares
the complaint and shows the handoff without dialling.

---

## 4. Mentor feedback during the 5-hour sprint

Write every piece of feedback down as it happens, then sort it. Only small, safe fixes go in
during the sprint: phrases, keywords, page text, a missing synonym. Anything that changes a
rule, a schema or a flow waits.

Copy this block for each piece of feedback:

```text
Time:            (IST)
Mentor:          (name or table)
What they tried: (exact words, language, caller, page)
What happened:   (reply text or screen; screenshot if possible)
What they expected:
Category:        understanding | wording | flow | page/UX | reliability | idea
Safe fix?        yes: phrase/keyword/text only | no: rule, schema or flow change
Fix:             (pack phrase or keyword to add, text to change)
Done:            (commit / PR link, re-tested on the live link at HH:MM)
```

**How to ship a safe fix during the sprint**

1. Add the phrase or keyword to `packs/telangana.json` (or fix the text), and add the mentor's
   exact words to `tests/fixtures/offscript/corpus.jsonl` with the expected intent.
2. `make check` and `make offscript`: the wrong-action count must not go up.
3. Branch → PR → local merge to `main` → redeploy → re-test the mentor's exact words on the live link.
4. Never change an existing reply at 11:00 IST, a booking rule or the read-back-and-yes rule during the sprint.
