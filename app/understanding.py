"""Speech understanding: deterministic keyword and fuzzy matching. No AI makes decisions.

Takes the text a speech engine heard and returns intents and entities using only
the state pack's word lists, matched across all of the pack's languages, so mixed
speech ("Kal ka slot book cheyyandi") works.
"""

from __future__ import annotations

import unicodedata
from collections import Counter, OrderedDict
from dataclasses import dataclass, field, replace
from functools import lru_cache

from rapidfuzz import fuzz, process

from app.packs import Pack

CUSTOMER_INTENTS = (
    "stock",
    "queue",
    "book",
    "complaint",
    "end",
    # version 3: cardholder reports and check-ins
    "report_stock_in",
    "report_stock_out",
    "report_machine_down",
    "report_queue",
    "checkin",
    "nearby_yes",
    "grievance_ref",
    "broadcast_optin",
    "broadcast_optout",
    # version 4 (F49): general questions, a human, cancelling a booking
    "cancel_booking",
    "human",
    "info_about",
    "info_nfsa",
    "info_card",
    "info_complain",
)
# Intents that lead to an action (saved only after a read-back and a spoken yes). A wrong
# guess here is a "wrong action" in the off-script report (F49).
ACTION_INTENTS = frozenset(
    {"book", "complaint", "cancel_booking", "report_stock_in", "report_stock_out",
     "report_machine_down", "report_queue", "checkin", "dealer_stock_out", "dealer_stock_in",
     "dealer_machine_down", "dealer_machine_up"}
)  # fmt: skip
# Questions answered from data, never saved. When one of these ties with an action, the
# question is answered and the action is not proposed (version 4 finale).
QUESTION_INTENTS = frozenset(
    {"stock", "queue", "info_about", "info_nfsa", "info_card", "info_complain"}
)
# Words that ask for a booking to move ("slot change", "time badalna", "time maarchandi"):
# the change flow reads back the cancel first, never a second booking (version 4 finale).
CHANGE_STEMS = ("chang", "resched", "shift", "postpon", "badal", "badl", "maarch", "march",
                "tabdeel", "మార్చ", "बदल")  # fmt: skip
# Question intents that can be answered together, in the order said (F49: two in one).
COMBINABLE = ("stock", "queue")
# Saying something at the shop ("rice has come", "12 people here"): never inferred from a
# question ("has rice come?"), F49.
STATEMENT_INTENTS = frozenset(
    {"report_stock_in", "report_stock_out", "report_machine_down", "report_queue", "checkin"}
)
# When one of these matched, it beats the generic stock / queue / book / complaint words
# ("cancel my booking" is not a booking; "where do I complain" is not a complaint), F49.
SPECIFIC_INTENTS = frozenset(
    {
        "cancel_booking",
        "human",
        "info_about",
        "info_nfsa",
        "info_card",
        "info_complain",
        "broadcast_optin",
        "broadcast_optout",
    }
    | STATEMENT_INTENTS
)
REPORT_INTENTS = {
    "report_stock_in": "stock_in",
    "report_stock_out": "stock_out",
    "report_machine_down": "machine_down",
    "report_queue": "queue_size",
}
DEALER_STATUS_INTENTS = (
    "dealer_stock_out",
    "dealer_stock_in",
    "dealer_machine_down",
    "dealer_machine_up",
)
DEALER_INTENTS = (*DEALER_STATUS_INTENTS, "dealer_serve_next", "dealer_waiting")
# Intents whose words differ from their opposite by one syllable ("cheppakandi" = don't tell,
# "cheppandi" = tell): matched exactly, never by a close spelling (F57).
EXACT_ONLY = frozenset({"broadcast_optout"})
MERGED_MIN = 92.0  # whole-phrase similarity needed when one word is off
NOUN_HEADS = frozenset(
    {"shop", "dukaan", "dukan", "card", "kard", "office", "दुकान", "कार्ड", "షాప్", "కార్డు"}
)
NOUN_MODIFIERS = frozenset({"ration", "rashan", "rasan", "राशन", "రేషన్"})
EXACT_MAX_LEN = 4  # words this short must match exactly ("kal" is not "kam")


@dataclass
class Understanding:
    text: str
    tokens: list[str]
    intent: str | None = None
    scores: dict[str, int] = field(default_factory=dict)
    yes: bool = False
    no: bool = False
    numbers: list[int] = field(default_factory=list)
    digits: str = ""
    kilos: int | None = None
    day: str | None = None
    session: str | None = None
    switch_to: str | None = None
    language: str | None = None
    intents: list[str] = field(default_factory=list)  # primary first, then a combinable one
    confidence: float = 0.0  # 0..1; low or tied means "unsure" (F50 fallback)

    @property
    def empty(self) -> bool:
        return not self.tokens

    @property
    def understood(self) -> bool:
        return bool(
            self.intent or self.yes or self.no or self.numbers or self.day or self.session
            or self.switch_to
        )  # fmt: skip


def normalise(text: str) -> list[str]:
    """Lowercase; keep letters, combining marks and digits; split digits from letters."""
    out: list[str] = []
    prev = ""
    for ch in text.lower():
        cat = unicodedata.category(ch)
        if cat[0] in "LM" or ch.isdigit():
            kind = "d" if ch.isdigit() else "a"
            if prev and kind != prev:
                out.append(" ")
            out.append(ch)
            prev = kind
        else:
            out.append(" ")
            prev = ""
    return "".join(out).split()


def script_language(text: str) -> str | None:
    """Telugu or Devanagari script gives the language away."""
    for ch in text:
        if "ఀ" <= ch <= "౿":
            return "te"
        if "ऀ" <= ch <= "ॿ":
            return "hi"
    return None


@lru_cache(maxsize=4096)
def _similar(a: str, b: str, threshold: float) -> bool:
    if a == b:
        return True
    if len(a) <= EXACT_MAX_LEN or len(b) <= EXACT_MAX_LEN:
        return False
    return fuzz.ratio(a, b) >= threshold


@lru_cache(maxsize=16384)
def _phrase_words(phrase: str) -> tuple[str, ...]:
    """Pack keywords are normalised once, not on every comparison."""
    return tuple(normalise(phrase))


def find_phrase(tokens: list[str], phrase: str, threshold: float) -> int:
    """Index where ``phrase`` (one or more words) starts in ``tokens``, or -1."""
    words = _phrase_words(phrase)
    n = len(words)
    if n == 0 or n > len(tokens):
        return -1
    for i in range(len(tokens) - n + 1):
        window = tokens[i : i + n]
        if all(_similar(t, w, threshold) for t, w in zip(window, words, strict=True)):
            return i
        # Close as a whole phrase (one word slightly off): stricter, so "bata do" is not
        # "hata do" and "office" is not "officer" (F49).
        if n > 1 and _similar(" ".join(window), " ".join(words), max(threshold, MERGED_MIN)):
            return i
    return -1


def _match_lists(
    tokens: list[str], lists: dict[str, list[str]], threshold: float, langs: Counter[str]
) -> int:
    """Number of distinct words from per-language lists found in ``tokens``."""
    hits: set[str] = set()
    for lang, words in lists.items():
        for word in words:
            if word not in hits and find_phrase(tokens, word, threshold) >= 0:
                hits.add(word)
                langs[lang] += 1
    return len(hits)


def _pick(
    tokens: list[str],
    groups: dict[str, dict[str, list[str]]],
    threshold: float,
    langs: Counter[str],
) -> str | None:
    """Which group's words were said. Exact matches win over close ones, so "kaalai"
    (morning) is never read as "maalai" (evening). When several were said, the last one
    wins ("tomorrow morning, no, evening" → evening), and a longer phrase ending at the
    same word beats a shorter one ("day after tomorrow" → day after), F49."""
    for t in (100.0, threshold):
        best: tuple[int, int, int] | None = None  # (end, length, group order)
        name_at: dict[tuple[int, int, int], str] = {}
        for order, (name, lists) in enumerate(groups.items()):
            for lang, words in lists.items():
                for word in words:
                    n = len(normalise(word))
                    for i in range(len(tokens) - n + 1):
                        if find_phrase(tokens[i : i + n], word, t) == 0:
                            key = (i + n, n, order)
                            langs[lang] += 1
                            name_at[key] = name
                            if best is None or key > best:
                                best = key
        if best is not None:
            return name_at[best]
    return None


def _number_table(pack: Pack) -> dict[tuple[str, ...], int]:
    table: dict[tuple[str, ...], int] = {}
    for words in pack.raw["numbers"].values():
        for word, value in words.items():
            table[tuple(normalise(word))] = int(value)
    return table


_TABLES: dict[int, dict[tuple[str, ...], int]] = {}


def parse_numbers(tokens: list[str], pack: Pack) -> list[tuple[int, int, int, str]]:
    """(start, end, value, digit-string) for each number, longest match first."""
    table = _TABLES.setdefault(id(pack), _number_table(pack))
    found: list[tuple[int, int, int, str]] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.isdigit():
            found.append((i, i + 1, int(tok), tok))
            i += 1
            continue
        for size in (3, 2, 1):
            key = tuple(tokens[i : i + size])
            if len(key) == size and key in table:
                value = table[key]
                found.append((i, i + size, value, str(value)))
                i += size
                break
        else:
            close = _fuzzy_number(tok, table)
            if close is not None:
                found.append((i, i + 1, close, str(close)))
            i += 1
    return found


NUMBER_FUZZY_MIN_LEN = 6
NUMBER_FUZZY_THRESHOLD = 85


def _fuzzy_number(token: str, table: dict[tuple[str, ...], int]) -> int | None:
    """Close spellings of long single-word numbers ("padihaaru" → 16)."""
    if len(token) < NUMBER_FUZZY_MIN_LEN or not token.isalpha():
        return None
    singles = {k[0]: v for k, v in table.items() if len(k) == 1 and len(k[0]) >= 5}
    match = process.extractOne(token, singles.keys(), scorer=fuzz.ratio)
    if match and match[1] >= NUMBER_FUZZY_THRESHOLD:
        return singles[match[0]]
    return None


def is_question(tokens: list[str], pack: Pack) -> bool:
    """A question word anywhere (exact match: "vachinda?" is not "vachindi"), a question
    phrase ("ya nahi", "or not"), or an English question opener as the first word after
    greetings and fillers ("hello, has the rice arrived")."""
    raw = pack.raw
    words = {w for ws in raw.get("question_words", {}).values() for w in ws}
    if any(t in words for t in tokens):
        return True
    if any(t.endswith("ా") and len(t) > 2 for t in tokens):
        return True  # Telugu question vowel: వచ్చాయా, ఉందా, పడుతుందా
    for ws in raw.get("question_phrases", {}).values():
        if any(find_phrase(tokens, w, 100.0) >= 0 for w in ws):
            return True
    fillers = {w for ws in raw.get("fillers", {}).values() for w in ws}
    starts = {w for ws in raw.get("question_starts", {}).values() for w in ws}
    rest = [t for t in tokens]
    while rest and rest[0] in fillers:
        rest.pop(0)
    return bool(rest) and rest[0] in starts


def _any_word(tokens: list[str], pack: Pack, key: str, threshold: float) -> bool:
    """True when a word from the pack list is said, or when the pack has no such list
    (older packs keep their behaviour)."""
    if key not in pack.raw:
        return True
    return any(
        find_phrase(tokens, w, threshold) >= 0 for ws in pack.raw.get(key, {}).values() for w in ws
    )


def _mostly_time(tokens: list[str], numbers: list[tuple[int, int, int, str]], pack: Pack) -> bool:
    """A bare day or time ("repu evening", "tomorrow morning eight o'clock") with at most one
    other word: only then does it mean "book" (F49)."""
    known = {
        w for key in ("time_words", "fillers") for ws in pack.raw.get(key, {}).values() for w in ws
    }
    for key in ("day_words", "session_words"):
        for group in pack.raw[key].values():
            for ws in group.values():
                known.update(w for phrase in ws for w in normalise(phrase))
    covered = {i for start, end, _, _ in numbers for i in range(start, end)}
    other = [t for i, t in enumerate(tokens) if i not in covered and t not in known]
    return len(other) <= 1


def _noun_phrases(tokens: list[str]) -> list[str]:
    """ "ration shop" / "ration card" are places and documents, not a stock question."""
    keep = []
    for i, t in enumerate(tokens):
        head = tokens[i + 1] if i + 1 < len(tokens) else ""
        if not (t in NOUN_MODIFIERS and head in NOUN_HEADS):
            keep.append(t)
    return keep


def _spans(tokens: list[str], lists: dict[str, list[str]], threshold: float) -> set[int]:
    """Indexes of the words matched by any phrase in ``lists``."""
    covered: set[int] = set()
    for words in lists.values():
        for w in words:
            i = find_phrase(tokens, w, threshold)
            if i >= 0:
                covered.update(range(i, i + len(_phrase_words(w))))
    return covered


def _ambiguous_statement(tokens: list[str], result: Understanding, pack: Pack, t: float) -> None:
    """ "chawal aa gaya hai" sounds the same asked or told. With nothing else that marks a
    statement (a number, "I", "abhi", "just now"), it is answered as a question and never
    becomes a report (version 4 finale)."""
    raw = pack.raw
    if "ambiguous_statements" not in raw or not STATEMENT_INTENTS & result.scores.keys():
        return
    if result.numbers or _any_word(tokens, pack, "first_person", 100.0):
        return
    if _any_word(tokens, pack, "statement_markers", 100.0):
        return
    unclear = _spans(tokens, raw["ambiguous_statements"], 100.0)
    if not unclear:
        return
    rest = ["·" if i in unclear else tok for i, tok in enumerate(tokens)]
    for intent in STATEMENT_INTENTS & result.scores.keys():
        if not _match_lists(rest, raw["intents"].get(intent, {}), t, Counter()):
            del result.scores[intent]
    if not STATEMENT_INTENTS & result.scores.keys() and _any_word(tokens, pack, "goods_words", t):
        result.scores.setdefault("stock", 1)


def _question_wins_tie(tokens: list[str], result: Understanding, pack: Pack, t: float) -> None:
    """An action and a question tied on the same words ("ration aa gaya"): the question is
    answered and the action is not proposed (version 4 finale). A complaint that names the
    kilos, or a statement with a short-ration word ("less", "kam", "takkuva"), keeps the
    complaint."""
    if not result.scores:
        return
    top = max(result.scores.values())
    tied = [k for k, v in result.scores.items() if v == top]
    questions = [k for k in tied if k in QUESTION_INTENTS]
    if not questions:
        return
    lists = pack.raw["intents"]
    short = bool(_spans(tokens, pack.raw.get("short_ration_markers", {}), 100.0))
    asking = is_question(tokens, pack)
    asked: set[int] = set()
    for q in questions:
        asked |= _spans(tokens, lists.get(q, {}), t)
    for action in [k for k in tied if k in ACTION_INTENTS]:
        if action == "complaint" and (result.kilos is not None or (short and not asking)):
            continue  # a short ration is reported, still read back and saved only after a yes
        if _spans(tokens, lists.get(action, {}), t) & asked:
            del result.scores[action]


def _short_ration_complaint(
    scoring_tokens: list[str], tokens: list[str], result: Understanding, pack: Pack
) -> None:
    """ "dukaan wale ne kam chawal diya": a short ration is a complaint, not a stock question,
    even when the grain words outscore the complaint words. Only for statements; the
    complaint is still read back and saved only after a spoken yes (finale fix)."""
    if "complaint" not in result.scores or "stock" not in result.scores:
        return
    if is_question(tokens, pack):
        return
    if _spans(scoring_tokens, pack.raw.get("short_ration_markers", {}), 100.0):
        del result.scores["stock"]


def _change_booking(tokens: list[str], pack: Pack, t: float) -> bool:
    """A change word next to a booking word: "mera slot change", "time badalna"."""
    if not any(tok.startswith(CHANGE_STEMS) for tok in tokens):
        return False
    return bool(_spans(tokens, pack.raw.get("booking_words", {}), t))


def _first_position(tokens: list[str], lists: dict[str, list[str]], threshold: float) -> int:
    found = [find_phrase(tokens, w, threshold) for words in lists.values() for w in words]
    hits = [i for i in found if i >= 0]
    return min(hits) if hits else len(tokens)


GROUPS = (
    ("stock", "queue", "book"),
    ("report_stock_in", "report_stock_out", "report_machine_down", "report_queue"),
)


def _ordered_intents(
    tokens: list[str], u: Understanding, pack: Pack, threshold: float
) -> list[str]:
    """The primary intent plus others of the same kind said in the same sentence, in the
    order said: "has rice come and how many people are there" (stock, queue), "how much
    rush, and book me for evening" (queue, book), "rice came, 30 people here" (two
    reports). A booking always comes last (F49)."""
    primary = u.intent
    if primary is None:
        return []
    group = next((g for g in GROUPS if primary in g), None)
    if group is None:
        return [primary]
    lists = pack.raw["intents"]
    at = {i: _first_position(tokens, lists.get(i, {}), threshold) for i in group if i in u.scores}
    # Each request must be said in its own words: one word matching two intents is one request.
    intents = [i for i in at if i == primary or at[i] != at[primary]]
    intents.sort(key=lambda i: (i == "book", at[i]))
    return intents


def _confidence(u: Understanding) -> float:
    """How sure the rules are: a clear winner with two or more matched words is 0.9, one
    matched word 0.7, a tie with another non-combinable intent 0.45."""
    if not u.intent:
        return 0.0
    top = u.scores[u.intent]
    rivals = [v for k, v in u.scores.items() if k != u.intent and k not in u.intents]
    if rivals and max(rivals) >= top:
        return 0.45
    return 0.9 if top >= 2 else 0.7


_CACHE: OrderedDict[tuple[str, int], Understanding] = OrderedDict()
CACHE_SIZE = 4096


def understand(text: str, pack: Pack) -> Understanding:
    """Understand one utterance. Results are memoised per pack (common phrases repeat
    across callers); each call gets its own copy, so callers can never change the cache."""
    key = (text, id(pack))
    hit = _CACHE.get(key)
    if hit is None:
        hit = _understand(text, pack)
        _CACHE[key] = hit
        if len(_CACHE) > CACHE_SIZE:
            _CACHE.popitem(last=False)
    return replace(
        hit, tokens=list(hit.tokens), scores=dict(hit.scores), numbers=list(hit.numbers),
        intents=list(hit.intents),
    )  # fmt: skip


def _understand(text: str, pack: Pack) -> Understanding:
    tokens = normalise(text)
    result = Understanding(text=text, tokens=tokens)
    if not tokens:
        return result
    t = pack.fuzzy_threshold
    langs: Counter[str] = Counter()

    numbers = parse_numbers(tokens, pack)
    result.numbers = [n[2] for n in numbers]
    result.digits = "".join(n[3] for n in numbers)
    units = pack.raw["units"]["kg"]
    unit_at = {i for i, tok in enumerate(tokens) if any(_similar(tok, u, t) for u in units)}
    for start, end, value, _ in numbers:
        if end in unit_at or (start - 1) in unit_at:
            result.kilos = value
            break

    scoring_tokens = _noun_phrases(tokens)
    for intent in CUSTOMER_INTENTS:
        threshold = 100.0 if intent in EXACT_ONLY else t
        score = _match_lists(scoring_tokens, pack.raw["intents"].get(intent, {}), threshold, langs)
        if intent == "complaint" and result.kilos is not None:
            score += 2  # "any number of kilos" means a complaint
        if score:
            result.scores[intent] = score
    if "report_queue" in result.scores and not result.numbers:
        del result.scores["report_queue"]  # "ikkada" alone is not a queue report
    if is_question(tokens, pack):
        for intent in STATEMENT_INTENTS & result.scores.keys():
            del result.scores[intent]  # "has rice come?" is a question, not a report
    _ambiguous_statement(scoring_tokens, result, pack, t)
    if _change_booking(tokens, pack, t):
        result.scores["cancel_booking"] = max(result.scores.get("cancel_booking", 0), 1)
    if "stock" in result.scores and not _any_word(scoring_tokens, pack, "goods_words", t):
        del result.scores["stock"]  # "pension eppudu vastundi": comes, but not rice (F49)
    if "checkin" in result.scores and not _any_word(tokens, pack, "first_person", 100.0):
        del result.scores["checkin"]  # "crowd at the shop" is not "I am at the shop"
    if "complaint" in result.scores and "report_stock_in" in result.scores:
        del result.scores["report_stock_in"]  # "rice came but he gave only 15": a complaint
    if "checkin" in result.scores:
        # "main aa gaya hoon": the person has come, not the rice (version 4 finale)
        here = _spans(scoring_tokens, pack.raw["intents"]["checkin"], t)
        rest = ["·" if i in here else tok for i, tok in enumerate(scoring_tokens)]
        for intent in STATEMENT_INTENTS - {"checkin"} & result.scores.keys():
            if not _match_lists(rest, pack.raw["intents"].get(intent, {}), t, Counter()):
                del result.scores[intent]
    if "checkin" in result.scores and STATEMENT_INTENTS - {"checkin"} & result.scores.keys():
        del result.scores["checkin"]  # a report from the shop already says "I'm here"
    specific = SPECIFIC_INTENTS & result.scores.keys()
    if specific and not (result.kilos is not None and "complaint" in result.scores):
        result.scores = {k: v for k, v in result.scores.items() if k in specific}
    _short_ration_complaint(scoring_tokens, tokens, result, pack)
    _question_wins_tie(scoring_tokens, result, pack, t)
    if result.scores:
        priority = pack.raw["intent_priority"]
        result.intent = max(
            result.scores,
            key=lambda k: (
                result.scores[k],
                -priority.index(k) if k in priority else -99,
            ),
        )
        result.intents = _ordered_intents(tokens, result, pack, t)
        result.confidence = _confidence(result)

    result.yes = _match_lists(tokens, pack.raw["yes"], t, langs) > 0
    result.no = _match_lists(tokens, pack.raw["no"], t, langs) > 0
    result.day = _pick(tokens, pack.raw["day_words"], t, langs)
    result.session = _pick(tokens, pack.raw["session_words"], t, langs)
    for target, phrases in pack.raw["switch_phrases"].items():
        if any(find_phrase(tokens, p, t) >= 0 for p in phrases):
            result.switch_to = target
            break
    if result.intent == "book" and result.no and not (result.day or result.session):
        # "booking vaddu", "I don't want the slot": not a booking (F49). A correction such as
        # "tomorrow, no, evening" carries a new time and stays a booking.
        result.intent, result.intents, result.confidence = "cancel_booking", ["cancel_booking"], 0.7
    if (
        not result.intent
        and (result.day or result.session)
        and not is_question(tokens, pack)
        and _mostly_time(tokens, numbers, pack)
    ):
        # "repu evening", "tomorrow morning eight o'clock": a time with nothing else is a
        # booking request; it is still read back and saved only after a yes (F49).
        result.intent, result.intents, result.scores["book"] = "book", ["book"], 1
        result.confidence = 0.6
    result.language = script_language(text) or (langs.most_common(1)[0][0] if langs else None)
    return result


def dealer_intent(text: str, pack: Pack, intents: tuple[str, ...] = DEALER_INTENTS) -> str | None:
    """Dealer updates by voice ("Biyyam aipoyindi", "Machine down", "Next", F54)."""
    tokens = normalise(text)
    best: tuple[int, str] | None = None
    for intent in intents:
        lists = pack.raw["intents"].get(intent, {})
        longest = 0
        for words in lists.values():
            for phrase in words:
                if find_phrase(tokens, phrase, pack.fuzzy_threshold) >= 0:
                    longest = max(longest, len(normalise(phrase)))
        if longest and (best is None or longest > best[0]):
            best = (longest, intent)
    return best[1] if best else None
