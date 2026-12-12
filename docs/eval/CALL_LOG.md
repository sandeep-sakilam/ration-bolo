# Real API call log

Real paid calls are allowed only for the F50 corpus evaluation and the F51 provider check,
only when `SARVAM_API_KEY` is present in the build session, within a budget of 300 requests.
Tests always use mocks. Keys are never printed, stored or committed.

| When | Purpose | Provider | Requests |
| --- | --- | --- | --- |
| 2026-12-12 | F50 corpus evaluation, F51 provider check | none | 0 (SARVAM_API_KEY not present in the build session) |
