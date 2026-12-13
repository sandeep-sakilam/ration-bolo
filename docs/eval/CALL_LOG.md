# Real API call log

Real paid calls are allowed only for the F50 corpus evaluation and the F51 provider check,
only when `SARVAM_API_KEY` is present in the build session, within a budget of 300 requests.
Tests always use mocks. Keys are never printed, stored or committed.

| When | Purpose | Provider | Requests |
| --- | --- | --- | --- |
| 2026-12-12 | F50 corpus evaluation, F51 provider check | none | 0 (SARVAM_API_KEY not present in the build session) |
| 2026-12-13 | **Incident, not an allowed purpose:** `SARVAM_API_KEY` was present in the finale-day session and one unit-test run read it, so the reply-voice and speech-to-text adapters made real calls. Fixed in `fix/tests-ignore-real-keys`: `tests/conftest.py` now removes every real key before any test runs, and a test checks it. The local audio cache from that run was deleted | Sarvam (reply voice, speech-to-text) | 44 (43 reply-voice calls, each confirmed by a cached audio file; at least 1 speech-to-text call that returned HTTP 400; the exact number of speech-to-text calls is not known, so the total may be slightly higher) |
| 2026-12-13 | F51 provider check: one chat-completion request before the corpus run (answered correctly) | sarvam | 1 |
| 2026-12-13 04:31 | F50 corpus evaluation | sarvam | 81 |
