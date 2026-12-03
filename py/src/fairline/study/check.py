"""Checks an answer before it is shown: every line with a number must name its lookup, as [R1], and the
number must be in that lookup's result (as stored, rounded, or as a percentage).

It cannot tell whether a real number is used for the wrong thing, so the lookups are shown too.
"""

from __future__ import annotations

import re
import unicodedata

_REF = re.compile(r"\[(R\d+)\]")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?|\.\d+")
_MARKER = re.compile(r"^\s*\d+[.)]\s+")
_WORDS = re.compile(
    r"\b(eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety"
    r"|hundreds?|thousands?|millions?|percent|per cent|evens|odds[- ]on|double|triple|twice)\b",
    re.I,
)


def _collect(x) -> tuple[list[float], list[float]]:
    """(numbers stored as numbers, numbers found inside text such as dates and team names)"""
    if isinstance(x, bool) or x is None:
        return [], []
    if isinstance(x, int | float):
        return [float(x)], []
    if isinstance(x, str):
        return [], [float(m.replace(",", "")) for m in _NUM.findall(x)]
    nums, text = [], []
    for v in x.values() if isinstance(x, dict) else x:
        a, b = _collect(v)
        nums += a
        text += b
    return nums, text


def _matches(tok: str, percent: bool, nums: list[float], text: list[float]) -> bool:
    v = float(tok.replace(",", ""))
    d = len(tok.split(".")[1]) if "." in tok else 0
    tol = 0.5 * 10**-d + 1e-9
    if percent:
        return any(abs(abs(x) * 100 - v) <= tol for x in nums)
    return any(abs(abs(x) - v) <= tol for x in nums) if d else (v in text or any(abs(x) == v for x in nums))


def problems(answer: str, results: dict[str, dict]) -> list[str]:
    """Reasons not to show the answer. Empty means it passed."""
    out: list[str] = []
    for raw in answer.splitlines():
        # digits in other scripts and look-alike forms become plain ones, so they cannot slip past
        line = unicodedata.normalize("NFKC", raw)
        refs = _REF.findall(line)
        for r in refs:
            if r not in results:
                out.append(f"it names {r}, which was not looked up")
        body = _MARKER.sub("", _REF.sub(" ", line))
        for w in _WORDS.findall(body):
            out.append(f"it writes an amount in words ({w!r})")
        if any(c.isnumeric() and not c.isascii() for c in body):
            out.append("it uses number characters that cannot be checked")
        toks = list(_NUM.finditer(body))
        known = [r for r in refs if r in results]
        if toks and not known:
            out.append(f"a line with {toks[0].group()} does not name a lookup")
            continue
        nums, text = _collect([results[r] for r in known])
        for m in toks:
            percent = body[m.end() :].lstrip().startswith("%")
            if not _matches(m.group(), percent, nums, text):
                out.append(f"{m.group()}{'%' if percent else ''} is not in {', '.join(known)}")
    return out
