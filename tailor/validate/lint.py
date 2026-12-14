"""Writing lint for bullets. The rules live in config/lint.toml so they can be edited."""

from __future__ import annotations

import re
import tomllib
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from tailor.models import Issue, Severity

# Clause endings that make bullets read as if stamped from one template.
_TAIL_TEMPLATES = {
    "resulting in": re.compile(r",\s*resulting in\b", re.I),
    "leading to": re.compile(r",\s*leading to\b", re.I),
    "which": re.compile(r",\s*which\b", re.I),
    "comma-ing": re.compile(r",\s*(improving|reducing|increasing|enabling|cutting|saving)\b", re.I),
}
_ARTICLES = {"the", "a", "an"}


@dataclass
class LintRules:
    banned_chars: list[str] = field(default_factory=list)
    banned_phrases: list[str] = field(default_factory=list)
    buzzwords: list[str] = field(default_factory=list)
    max_same_verb_per_role: int = 1
    max_same_verb_total: int = 2
    max_same_opening_share: float = 0.5
    max_bold_per_bullet: int = 2
    weak_verbs: list[str] = field(default_factory=list)
    outcome_words: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "LintRules":
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        variety = data.get("variety", {})
        return cls(
            banned_chars=data.get("banned_chars", []),
            banned_phrases=data.get("banned_phrases", []),
            buzzwords=data.get("buzzwords", []),
            max_same_verb_per_role=variety.get("max_same_verb_per_role", 1),
            max_same_verb_total=variety.get("max_same_verb_total", 2),
            max_same_opening_share=variety.get("max_same_opening_share", 0.5),
            max_bold_per_bullet=data.get("bold", {}).get("max_per_bullet", 2),
            weak_verbs=[w.lower() for w in data.get("weak_verbs", [])],
            outcome_words=[w.lower() for w in data.get("outcome_words", [])],
        )


def _phrase_re(phrase: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![\w-]){re.escape(phrase)}(?![\w-])", re.IGNORECASE)


def lint_bullet(text: str, rules: LintRules, bullet_id: str | None = None) -> list[Issue]:
    issues: list[Issue] = []
    for ch in rules.banned_chars:
        if ch in text:
            name = unicodedata.name(ch, repr(ch)).lower()
            issues.append(Issue(bullet_id=bullet_id, code="banned_char",
                                message=f"Contains a banned character ({name})."))
    for phrase in rules.banned_phrases:
        if _phrase_re(phrase).search(text):
            issues.append(Issue(bullet_id=bullet_id, code="banned_phrase",
                                message=f'Uses "{phrase}".'))
    for word in rules.buzzwords:
        if _phrase_re(word).search(text):
            issues.append(Issue(bullet_id=bullet_id, code="buzzword",
                                message=f'Uses the buzzword "{word}".'))
    verb = first_verb(text)
    if verb.endswith("ed") and (m := re.search(r",\s+and\s+(\w+ing)\b", text)):
        issues.append(Issue(bullet_id=bullet_id, code="mixed_tense",
                            message=f'Starts in the past tense ("{verb}") but continues with ", and {m.group(1)}". '
                                    f'Use "and {m.group(1)[:-3]}ed ..." or drop the "and".'))
    if verb and verb in rules.weak_verbs:
        issues.append(Issue(bullet_id=bullet_id, code="weak_verb",
                            message=f'Starts with "{verb}". Start with a specific action verb, such as '
                                    f'"Triaged", "Configured" or "Wrote".'))
    return issues


_STOP = {"a", "an", "the", "and", "or", "of", "to", "in", "for", "with", "on", "at", "by", "from", "as",
         "into", "via", "across", "within", "using", "that", "this", "its", "their", "per", "each", "all"}
_WORD = re.compile(r"[a-z0-9][a-z0-9/+.#&'-]*[a-z0-9+#]|[a-z0-9]")


def _repeats(text: str) -> dict[str, int]:
    """Phrases of 2 to 6 words (not all filler words) and how often each occurs."""
    words = _WORD.findall(text.lower())
    out: dict[str, int] = {}
    for n in range(2, 7):
        for i in range(len(words) - n + 1):
            gram = words[i:i + n]
            if all(w in _STOP for w in gram):
                continue
            key = " ".join(gram)
            out[key] = out.get(key, 0) + 1
    return out


def check_repeats(source: str, rewrite: str, bullet_id: str | None = None) -> list[Issue]:
    """A line may not say the same thing twice ("... TCP/IP packets ..., TCP/IP packets.")."""
    before = _repeats(source)
    twice = [g for g, n in _repeats(rewrite).items() if n > 1 and n > before.get(g, 0)]
    if not twice:
        return []
    longest = max(twice, key=lambda g: (len(g.split()), len(g)))
    return [Issue(bullet_id=bullet_id, code="repeated_phrase",
                  message=f'Says "{longest}" twice. Never repeat words to make a line longer.')]


_IRREGULAR = {"led": "lead", "drove": "driv"}


def _stem(word: str) -> str:
    """A rough stem so "reduced", "reducing" and "reduces" count as the same result."""
    w = word.lower().split()[0]
    if w in _IRREGULAR:
        return _IRREGULAR[w]
    for suffix in ("ing", "ed", "es", "e", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            w = w[: -len(suffix)]
            break
    return w[:-1] if len(w) > 2 and w[-1] == w[-2] else w  # cutting -> cutt -> cut


def check_outcomes(source: str, rewrite: str, rules: LintRules, bullet_id: str | None = None) -> list[Issue]:
    """A rewrite may not claim a result its master line does not ("ensuring compliance")."""
    have = {_stem(w) for w in re.findall(r"[A-Za-z]+", source)}
    issues, seen = [], set()
    for word in rules.outcome_words:
        stem = _stem(word)
        if stem in seen or not _phrase_re(word).search(rewrite) or stem in have:
            continue
        seen.add(stem)
        issues.append(Issue(bullet_id=bullet_id, code="new_outcome",
                            message=f'Adds the result "{word}", which is not in the master line.'))
    return issues


def first_verb(text: str) -> str:
    m = re.match(r"\W*([A-Za-z][A-Za-z'-]*)", text)
    return m.group(1).lower() if m else ""


def _opening_shape(text: str) -> tuple[str, str] | None:
    """A rough sentence shape: article or not after the verb, plus the clause template.

    Returns None for bullets with no recognizable template, since plain
    "verb + object" bullets are normal and should not be flagged.
    """
    tail = next((name for name, rx in _TAIL_TEMPLATES.items() if rx.search(text)), None)
    if tail is None:
        return None
    words = text.split()
    second = words[1].lower() if len(words) > 1 else ""
    return ("article" if second in _ARTICLES else "other", tail)


def lint_variety(
    groups: dict[str, list[tuple[str, str]]], rules: LintRules
) -> list[Issue]:
    """Check verb variety and sentence patterns.

    groups maps a role or project id to its (bullet_id, text) pairs in output order.
    The first use of a verb is fine; later repeats are flagged so a retry only
    needs to touch those bullets.
    """
    issues: list[Issue] = []
    total: Counter[str] = Counter()
    for parent_id, bullets in groups.items():
        in_role: Counter[str] = Counter()
        for bullet_id, text in bullets:
            verb = first_verb(text)
            if not verb:
                continue
            in_role[verb] += 1
            total[verb] += 1
            if in_role[verb] > rules.max_same_verb_per_role:
                issues.append(Issue(bullet_id=bullet_id, code="repeated_verb",
                                    message=f'Starts with "{verb}" like another bullet in this section.'))
            elif total[verb] > rules.max_same_verb_total:
                issues.append(Issue(bullet_id=bullet_id, code="overused_verb",
                                    message=f'"{verb}" already starts {rules.max_same_verb_total} bullets.'))

        if len(bullets) >= 3:
            shapes = Counter(s for _, t in bullets if (s := _opening_shape(t)))
            if shapes:
                shape, count = shapes.most_common(1)[0]
                if count / len(bullets) > rules.max_same_opening_share:
                    issues.append(Issue(
                        bullet_id=None, code="same_pattern", severity=Severity.warning,
                        message=f'{count} of {len(bullets)} bullets in {parent_id} follow the '
                                f'same "..., {shape[1]} ..." pattern.'))
    return issues
