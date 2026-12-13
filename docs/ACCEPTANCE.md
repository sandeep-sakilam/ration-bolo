# Acceptance checks ("Done when")

| # | Check | Proven by |
| --- | --- | --- |
| 1 | Fresh clone, no `.env`: `docker compose up` starts, simulator loads, status says "key not set" | `scripts/check_fresh_clone.sh` (CI job `fresh-clone`), `tests/e2e/test_simulator.py::test_simulator_loads_with_key_not_set_banner` |
| 2 | Lakshmi: confirm 0421, stock 24 kg, 18 ahead / 36 min, book tomorrow 10:20, all by speech (text box) | `tests/e2e/test_acceptance.py::test_check2_lakshmi_books_by_speech` |
| 3 | Same booking through the WhatsApp channel handler (mock adapter) | `tests/test_acceptance.py::test_check3_…`, `tests/test_whatsapp.py`, `tests/e2e/test_acceptance.py::test_check3_…` |
| 4 | Machine down → booking refused on every channel, status heard first | `tests/e2e/test_acceptance.py::test_check4_…`, `tests/test_acceptance.py::test_check4_…`, `tests/test_voice.py` |
| 5 | Two failures → backup engine; third → fallback menu | `tests/e2e/test_acceptance.py::test_check5_…`, `tests/test_dialogue.py::test_failures_switch_engine_then_menu` |
| 6 | Booked family arriving 11 minutes late moves to the walk-in line | `tests/e2e/test_acceptance.py::test_check6_…`, `tests/test_queue.py::test_arrival_11_minutes_late_joins_walkins` |
| 7 | "Naaku 15 kilolu ichharu" files a complaint with an ID; "24 kilolu" files nothing | `tests/e2e/test_acceptance.py::test_check7_…`, `tests/test_dialogue.py` |
| 8 | Unknown number registers by digits and is recognised next call; two-card phone is asked which | `tests/e2e/test_acceptance.py::test_check8_…`, `tests/test_dialogue.py` |
| 9 | Full suite passes on SQLite and PostgreSQL | `make check`, `make test-pg`, `make e2e-pg` (CI job `postgres`) |
| 11 | Two Lakshmi calls in a row: the second hears Telugu and is offered 10:20 again | `tests/test_shared_demo.py::test_check11_…`, `tests/e2e/test_acceptance.py::test_check11_…` |
| 12 | "Machine down" in demo mode is normal again after 10 minutes | `tests/test_shared_demo.py::test_check12_…` |
| 13 | No `DEALER_PIN`/`ADMIN_PIN`: dealer and admin pages work without a PIN; with them set, a wrong PIN is refused | `tests/test_dealer.py::test_check13_…`, `test_pin_required_when_set`, `tests/e2e/test_acceptance.py::test_check13_…`, `scripts/check_fresh_clone.sh` |
| 14 | `/health` and every footer show the commit the app was built from | `tests/test_buildinfo.py::test_check14_…`, `tests/e2e/test_acceptance.py::test_check14_…`, `scripts/check_fresh_clone.sh` |
| 10 | More than 300 lines of application code | `scripts/count_loc.py` (`make loc`), `tests/test_acceptance.py::test_check10_…` |
| 15 | Level 0: "book" gives best-time advice with the honest reason and creates no booking; Level 1/2 book as before | `tests/test_levels.py::test_check15_…`, `test_level1_and_2_book_as_before` |
| 16 | Two phones within 45 minutes confirm "rice arrived" (spoken with source and age); one report is "one person"; older than 3 hours ignored; 3× queue outlier dropped | `tests/test_crowd.py::test_check16_…`, `test_queue_outlier_dropped_and_checkins_count` |
| 17 | Public PDS mock "selling since 9:10" gives a Level 0 status; a failing source keeps calls working and shows "unavailable" | `tests/test_public_pds.py::test_check17_…` |
| 18 | Fewer than 20 data points → the pack's default pattern, spoken with "usually" | `tests/test_besttime.py::test_check18_…` |
| 19 | Shop 108 "Machine down" → Lakshmi offered Shop 112 with distance, landmark and wait; yes → "go now" with the quoted wait (F44; best time when closed), no booking | `tests/test_nearby.py::test_check19_…` |
| 20 | Unresolved 7 days → reminder and district escalation offer; helpline never dialled in tests; reference read back and stored | `tests/test_grievance.py::test_check20_…`, `test_reference_number_read_back_and_stored`, `test_helpline_handoff_only_after_yes_as_twiml` |
| 21 | `/shop/112` has no login, no names, phones or card numbers, "fewer than 5" for small counts; monthly CSV downloads | `tests/test_transparency.py::test_check21_…`, `tests/e2e/test_acceptance.py::test_check21_…` |
| 22 | Dealer phone presses 1 → stock arrived; opted-in cardholders get exactly one "rice arrived" message that day | `tests/test_incentives.py::test_check22_…`, `tests/e2e/test_acceptance.py::test_check22_…` |
| 23 | Volunteer on duty at Shop 109: tokens and bookings; off duty: Level 0 | `tests/test_volunteers.py::test_check23_…`, `tests/e2e/test_acceptance.py::test_check23_…` |
| 24 | All Shop 108 checks 1–14 still pass unchanged | the whole suite above; assertions changed only where version 3.1 rules require (listed in PRs #44–#47) |
| 25 | Demo public sales stay fresh all day (~25 an hour, never "possibly stopped"), before opening and after closing | `tests/test_fresh_demo_sales.py::test_check25_…` |
| 26 | No advice time in "HH:MM" 24-hour form in any reply; slot and token times keep their format | `tests/test_spoken_times.py::test_check26_…` |
| 27 | Ramu "Repu poddhuna book cheyyandi" → tomorrow-morning advice (or "mornings are busy" plus the best other time) | `tests/test_advice_context.py::test_check27_…` |
| 28 | Machine down: warning at the greeting, not repeated in the stock answer; every scripted reply fits the length budget | `tests/test_reply_budget.py` |
| 29 | Lakshmi accepts Shop 112 during open hours → "go now" with the quoted wait | `tests/test_nearby_today.py::test_check29_…` |
| 30 | Machine down at 01:30, 14:00, 21:00: Shop 112 offer says closed and when it opens, and "yes" repeats the same time and wait; 11:00 and 17:00 unchanged | `tests/test_closed_shop.py::test_check30_…` |
| 31 | At closed hours Ramu's stock answer and `/shop/112` say "this morning" / "yesterday evening", never "in the last 30 minutes"; open hours unchanged | `tests/test_closed_shop.py::test_check31_…` |
| 32 | Every reply of checks 30–31 fits the length budget and has no "HH:MM" advice time | `tests/test_closed_shop.py` (`_check_budget`) |
| 33 | `DEMO_HOURS=continuous` at 14:00 IST: Lakshmi's flow gives open-shop replies and machine down offers Shop 112 "go now"; `standard` unchanged | `tests/test_demo_hours.py::test_check33_…` |
| 34 | `make offscript`: rules-only accuracy on the 572-utterance off-script corpus (targets and measured results in `docs/eval/OFFSCRIPT.md`) | `tests/test_offscript.py` |
| 35 | Mocked fallback: unclear words the mock maps to an intent go through read-back and a spoken yes; invalid, unknown, out-of-range or slow answers give the clarifying reply; no card or phone digits are sent | `tests/test_llm_fallback.py::test_check35_…` |
| 36 | A provider failing 3 times opens its circuit breaker: the next provider is used in the same turn, one short notice, `/api/status` shows "degraded", recovery after 2 minutes | `tests/test_reliability.py::test_check36_…` |
| 37 | Two browser sessions (visitor cookies) do not see each other's tokens or machine status; requests without the cookie and "Shared demo" use the shared demo | `tests/test_reliability.py::test_check37_…` |
| 38 | `make loadtest`: 30 concurrent conversations for 3 minutes, zero errors, p95 under 800 ms (provider time excluded) | `docs/eval/LOADTEST.md` |
| 39 | On a 360 px screen a first-time visitor sees the guide, completes try-it tasks by typing or voice, the drawer shows engine, intent, confidence and the deciding rule; axe passes on the simulator with the guide and drawer open and on `/how-it-decides`, which shows the same call turn by turn on the phone screen (F53) | `tests/e2e/test_mentor.py::test_check39_…`, `tests/e2e/test_accessibility.py` |
| 40 | Every core task by voice alone in the browser with the speech mock and no tap after the mic: stock, queue, book, change the slot ("time maarchandi" → yes → new time → yes), complaint, ask for a person, nearby accept and decline; barge-in stops a playing reply and listens; dealer voice updates (stock out, stock arrived with kilos, serve next, how many waiting, machine down) are read back and saved only after a spoken yes, and "no" changes nothing; the metrics page shows the share of tasks done by voice alone (F54) | `tests/e2e/test_voice_first.py`, `tests/test_voice_first.py` |
| 41 | The jury deck (`make deck`) has the four jury sections as text (problem and market, competitive edge and adoption, technical depth, risks), 14 slides (at most 14) as a PDF under 10 MB and as an editable 16:9 PowerPoint (`docs/Ration-Bolo-Deck.pptx`, organisers' finale rule) with no text box overflowing and no non-footnote text under 16 pt; every measured number comes from `app/numbers.json` and the PDF, `docs/PITCH.md` and `docs/QA_PREP.md` are rebuilt from it; market figures not in the spec are marked "to verify" and no rupee amount is quoted; the pitch fits 3 minutes and the Q&A has 20 questions (F55) | `tests/test_deck.py::test_check41_…`, `tests/test_deck.py::test_pitch_fits_three_minutes_and_qa_has_20_questions` |

Run everything locally:

```bash
make check          # lint, format, types, unit tests (SQLite)
make e2e            # browser flows
make test-pg        # unit tests on PostgreSQL (needs a server; see Makefile for the URL)
make fresh-clone-check
```
