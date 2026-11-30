"""
Shared text utilities: tokenisation, sentence splitting, number extraction
and content hashing. Used by the demo engine, the local embedding provider,
claim verification and contradiction analysis, so all of them agree on what
a "term" is.
"""

import hashlib
import re
import unicodedata
from typing import List, Set

_STOPWORDS = frozenset("""
a an and are as at be been but by can do does for from has have how i if in into is it its
me my no not of on or our should so than that the their them then there these they this to
use used using was we what when where which who why will with without you your
""".split())

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)*")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")


def _stem(word: str) -> str:
    """Tiny suffix stemmer: enough to conflate authenticate/authenticated, policy/policies."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    for suffix in ("ing", "ed", "s"):
        if not word.endswith(suffix) or len(word) - len(suffix) < 3:
            continue
        if (suffix == "ed" and word.endswith("eed")) or (suffix == "s" and word.endswith("ss")):
            continue  # exceed, access: not inflections
        word = word[: -len(suffix)]
        break
    if word.endswith("e") and len(word) >= 4:
        word = word[:-1]
    return word


def tokenize(text: str) -> List[str]:
    return [_stem(w) for w in _TOKEN_RE.findall(text.lower()) if w not in _STOPWORDS and len(w) > 1]




def normalise(text: str) -> str:
    """Canonical form used for hashing queries and answers: NFC, collapsed whitespace."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text or "")).strip()


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def content_hash(text: str) -> str:
    """Hash of a passage's normalised text. Two chunks with equal hashes say the same thing."""
    return sha256_hex(normalise(text))


_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])")
_ABBREVIATIONS = ("e.g.", "i.e.", "etc.", "vs.", "No.", "Art.", "Sec.", "para.")


def split_sentences(text: str) -> List[str]:
    """Split prose into sentences without breaking common abbreviations."""
    text = (text or "").strip()
    if not text:
        return []
    protected = text
    for i, abbr in enumerate(_ABBREVIATIONS):
        protected = protected.replace(abbr, f"\x00{i}\x00")
    parts = _SENTENCE_SPLIT.split(protected)
    out = []
    for part in parts:
        for i, abbr in enumerate(_ABBREVIATIONS):
            part = part.replace(f"\x00{i}\x00", abbr)
        part = part.strip()
        if part:
            out.append(part)
    return out


_NUMBER_RE = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(%?)")
_WORD_NUMBERS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11", "twelve": "12",
    "fifteen": "15", "twenty": "20", "thirty": "30", "sixty": "60", "ninety": "90", "hundred": "100",
}


def extract_numbers(text: str) -> Set[str]:
    """
    Numeric facts in a passage, normalised ("2,000" -> "2000", "five" -> "5", "10%" -> "10%").
    Numbers are the most common way a grounded-looking answer is quietly wrong.
    """
    found: Set[str] = set()
    for whole, frac, pct in _NUMBER_RE.findall(text or ""):
        value = whole.replace(",", "") + (f".{frac}" if frac else "")
        found.add(value + pct)
    for word in re.findall(r"[a-z]+", (text or "").lower()):
        if word in _WORD_NUMBERS:
            found.add(_WORD_NUMBERS[word])
    return found


NEGATIONS = frozenset({"not", "no", "never", "cannot", "can't", "mustn't", "shouldn't", "without", "prohibited"})


def has_negation(text: str) -> bool:
    words = set(re.findall(r"[a-z']+", (text or "").lower()))
    return bool(words & NEGATIONS)
