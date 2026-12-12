# Off-script corpus (F49)

`corpus.jsonl`: utterances written the way callers actually speak (Indian English, Hindi and
Hinglish, Telugu and Tenglish, Urdu-flavoured Hindi, and hard cases: speech-to-text errors,
fillers, numbers as words, two requests in one, corrections, out-of-scope and noise). They
were written without looking at the state pack's keyword lists.

`heldout.txt`: 20% of the ids, stratified per language and chosen by a fixed hash
(`sha256("heldout-v1:" + id)`) before any rule fixes. Fixes are made only from failures
outside this set; the report gives the held-out accuracy separately.

Run `make offscript` to regenerate `docs/eval/OFFSCRIPT.md`.
