"""Group developer accounts that are really one operation ("studio groups").

Developer clustering counts each developer once per tag mix, but clone operations
ship near-identical games under a new developer name each time, so they still count
as many independent developers. Two analysed games from different developers are
linked when their tags are near-identical (rank-weighted cosine), they came out
close together, and one more piece of evidence ties them:

- **publisher**: same publisher (a mill releasing look-alikes under a few developer
  names; publishers whose small games come from many developer accounts are labels,
  not one operation, and are skipped),
- **name**: near-identical titles once numbers and edition words are removed
  ("Hentai Girl Karen" / "Hentai Girl Linda"),

Publisher and name links only apply to small games (under 2,000 reviews), so
franchise sequels and the separate studios of big publishers stay apart.
- **shell**: both are self-named shells (developer or publisher named after the
  game), the pattern of the Chinese "传奇" MMO clones.

A fourth rule needs no tag or date match, because the evidence is direct:

- **copy**: the store pages share a description (40+ words, identical or within a
  few bits by SimHash) or at least two identical screenshots.

Linked developers are merged transitively (union-find) and the group is named by its
smallest developer key, so the result is deterministic.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class StudioConfig:
    publisher_min_cos: float = 0.95
    publisher_max_months: int = 6
    # A publisher whose small games come from more developer accounts than this is a label
    # releasing many studios' work (Kagura, PlayWay, BFG), not one operation using aliases.
    publisher_max_devs: int = 8
    max_reviews: int = 2_000  # publisher and name links are for small games: franchises and
    # big publishers' studios stay separate
    name_min_similarity: float = 0.5  # character-bigram Jaccard of cleaned titles
    name_min_cos: float = 0.8
    name_max_months: int = 24
    shell_min_cos: float = 0.85
    shell_max_months: int = 12
    max_block: int = 2_000  # skip name blocks bigger than this (generic prefixes)
    copy_min_words: int = 40  # shorter descriptions are too generic to be evidence
    copy_max_bits: int = 3  # SimHash bits that may differ for a near-identical description
    copy_min_shots: int = 2  # identical screenshots needed


STUDIOS = StudioConfig()


@dataclass(frozen=True)
class Game:
    appid: int
    name: str
    developer: str | None
    publisher: str | None
    dev_key: str
    released: date | None
    review_count: int
    tags: dict[int, int]  # tagid → weight (11 − vote rank)
    desc_words: int = 0
    desc_hash: str | None = None
    desc_simhash: int | None = None
    shot_ids: tuple[str, ...] = ()


def normalize(s: str | None) -> str:
    # Strip marks first: NFKC would turn "™" into "TM".
    s = unicodedata.normalize("NFKC", re.sub(r"[™®©]", "", s or "")).lower()
    return re.sub(r"\s+", " ", s).strip()


_EDITION = re.compile(
    r"\b(remastered|remaster|edition|deluxe|definitive|goty|demo|vr|hd|dx)\b|\b[ivx]+\b|[\d.]+"
)


def title_key(name: str) -> str:
    """Title without numbers, roman numerals, edition words or punctuation."""
    s = _EDITION.sub(" ", normalize(name))
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def bigrams(s: str) -> set[str]:
    s = s.replace(" ", "")
    return {s[i : i + 2] for i in range(len(s) - 1)} or {s}


def tag_cosine(a: dict[int, int], b: dict[int, int]) -> float:
    dot = sum(w * b[t] for t, w in a.items() if t in b)
    na = sum(w * w for w in a.values()) ** 0.5
    nb = sum(w * w for w in b.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def months_apart(a: date | None, b: date | None) -> int | None:
    if a is None or b is None:
        return None
    return abs((a.year - b.year) * 12 + a.month - b.month)


def self_named(g: Game) -> bool:
    name = normalize(g.name)
    return bool(name) and name in (normalize(g.developer), normalize(g.publisher))


@dataclass(frozen=True)
class Link:
    a: int
    b: int
    rule: str
    similarity: float


def find_links(games: list[Game], cfg: StudioConfig = STUDIOS) -> list[Link]:
    """Candidate pairs per rule, filtered by tag similarity and release window."""
    by_id = {g.appid: g for g in games}
    found: dict[tuple[int, int], Link] = {}

    def consider(x: Game, y: Game, rule: str, min_cos: float, max_months: int) -> None:
        if x.dev_key == y.dev_key:
            return
        key = (min(x.appid, y.appid), max(x.appid, y.appid))
        if key in found:
            return
        gap = months_apart(x.released, y.released)
        if gap is None or gap > max_months:
            return
        cos = tag_cosine(x.tags, y.tags)
        if cos >= min_cos:
            found[key] = Link(key[0], key[1], rule, round(cos, 3))

    def pairs(ids: list[int]):
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                yield by_id[ids[i]], by_id[ids[j]]

    by_pub: dict[str, list[int]] = defaultdict(list)
    for g in games:
        if g.publisher and g.review_count < cfg.max_reviews:
            by_pub[normalize(g.publisher)].append(g.appid)
    for ids in by_pub.values():
        if len({by_id[a].dev_key for a in ids}) > cfg.publisher_max_devs:
            continue
        for x, y in pairs(ids):
            consider(x, y, "publisher", cfg.publisher_min_cos, cfg.publisher_max_months)

    keys = {g.appid: title_key(g.name) for g in games}
    grams = {a: bigrams(k) for a, k in keys.items()}
    by_prefix: dict[str, list[int]] = defaultdict(list)
    for a, k in keys.items():
        if len(k) >= 3 and by_id[a].review_count < cfg.max_reviews:
            by_prefix[k[:3]].append(a)
    for ids in by_prefix.values():
        if len(ids) > cfg.max_block:
            continue
        for x, y in pairs(ids):
            gx, gy = grams[x.appid], grams[y.appid]
            if len(gx & gy) / len(gx | gy) >= cfg.name_min_similarity:
                consider(x, y, "name", cfg.name_min_cos, cfg.name_max_months)

    shells = [g.appid for g in games if self_named(g)]
    for x, y in pairs(shells):
        consider(x, y, "shell", cfg.shell_min_cos, cfg.shell_max_months)

    for x, y, sim in copy_pairs(games, cfg):
        key = (min(x.appid, y.appid), max(x.appid, y.appid))
        if x.dev_key != y.dev_key and key not in found:
            found[key] = Link(key[0], key[1], "copy", sim)

    return sorted(found.values(), key=lambda link: (link.a, link.b))


def copy_pairs(games: list[Game], cfg: StudioConfig = STUDIOS):
    """Pairs of games whose store pages share description text or screenshots.

    Yields (game, game, similarity): 1.0 for identical text, 1 - bits/64 for a
    near-identical SimHash, or the shared share of screenshots.
    """
    by_hash: dict[str, list[Game]] = defaultdict(list)
    bands: dict[tuple[int, int], list[Game]] = defaultdict(list)
    by_shot: dict[str, list[Game]] = defaultdict(list)
    for g in games:
        if g.desc_words >= cfg.copy_min_words:
            if g.desc_hash:
                by_hash[g.desc_hash].append(g)
            if g.desc_simhash is not None:
                u = g.desc_simhash & (2**64 - 1)
                for band in range(4):  # any 3-bit difference leaves at least one band equal
                    bands[(band, (u >> (16 * band)) & 0xFFFF)].append(g)
        for shot in set(g.shot_ids):
            by_shot[shot].append(g)

    seen: set[tuple[int, int]] = set()

    def emit(x: Game, y: Game, sim: float):
        key = (min(x.appid, y.appid), max(x.appid, y.appid))
        if x.appid != y.appid and key not in seen:
            seen.add(key)
            yield x, y, round(sim, 3)

    for group in by_hash.values():
        if 1 < len(group) <= cfg.max_block:
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    yield from emit(group[i], group[j], 1.0)
    for group in bands.values():
        if 1 < len(group) <= 200:  # huge bands are generic text, not copies
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    x, y = group[i], group[j]
                    bits = bin((x.desc_simhash ^ y.desc_simhash) & (2**64 - 1)).count("1")
                    if bits <= cfg.copy_max_bits:
                        yield from emit(x, y, 1 - bits / 64)
    shared: dict[tuple[int, int], int] = defaultdict(int)
    by_id = {g.appid: g for g in games}
    for group in by_shot.values():
        if 1 < len(group) <= 50:
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    a, b = sorted((group[i].appid, group[j].appid))
                    shared[(a, b)] += 1
    for (a, b), n in shared.items():
        if n >= cfg.copy_min_shots:
            x, y = by_id[a], by_id[b]
            yield from emit(x, y, n / max(1, min(len(x.shot_ids), len(y.shot_ids))))


def studio_keys(games: list[Game], links: list[Link]) -> dict[str, str]:
    """dev_key → studio key (the smallest dev_key in its linked group)."""
    parent: dict[str, str] = {}

    def find(k: str) -> str:
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    dev_of = {g.appid: g.dev_key for g in games}
    for g in games:
        find(g.dev_key)
    for link in links:
        ra, rb = find(dev_of[link.a]), find(dev_of[link.b])
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    return {k: find(k) for k in parent}
