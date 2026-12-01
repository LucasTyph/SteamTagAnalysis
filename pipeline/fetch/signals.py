"""Store-page signals: compact numbers computed from a full GetItems item.

The store page parts (full description, screenshot and trailer lists, language
lists, links, image paths) are what make a full response ~7 KB per game, so they're
reduced to the numbers below as each batch arrives and then dropped. What's kept
is enough to describe the page's effort and to spot copies of it:

- counts: screenshots (and how many are mature-only), trailers, languages (with
  full audio / subtitles), description words and images, links
- feature, player and controller categories; platforms and Steam Deck status;
  age rating
- fingerprints: an exact hash and a 64-bit SimHash of the description text, and
  the first 12 hex digits of each screenshot's content hash (Steam names
  screenshot files after one), for finding pages that reuse text or images.
  Older pages use sequential names (0000005220.jpg) and get no screenshot
  fingerprints.
"""

from __future__ import annotations

import hashlib
import re

# Removed from the stored item once the signals are computed.
HEAVY_KEYS = (
    "full_description_bbcode",
    "screenshots",
    "trailers",
    "supported_languages",
    "links",
    "assets",
)

_TAG = re.compile(r"\[/?[^\]]*\]")
_WORD = re.compile(r"\w+", re.UNICODE)
_SHOT = re.compile(r"ss_([0-9a-f]{40})")


def _words(text: str) -> list[str]:
    return _WORD.findall(_TAG.sub(" ", text).lower())


_BITS = None


def simhash64(tokens: list[str], shingle: int = 3, max_tokens: int = 2000) -> int | None:
    """64-bit SimHash over word shingles: near-identical texts differ in few bits."""
    import numpy as np

    global _BITS
    tokens = tokens[:max_tokens]
    if len(tokens) < shingle:
        return None
    if _BITS is None:
        _BITS = np.arange(64, dtype=np.uint64)

    def h(text: str) -> int:
        return int.from_bytes(hashlib.blake2b(text.encode(), digest_size=8).digest())

    hashes = np.fromiter(
        (h(" ".join(tokens[i : i + shingle])) for i in range(len(tokens) - shingle + 1)),
        dtype=np.uint64,
    )
    ones = ((hashes[:, None] >> _BITS) & np.uint64(1)).sum(axis=0)
    value = sum(1 << b for b in range(64) if ones[b] * 2 > len(hashes))
    return value - (1 << 64) if value >= 1 << 63 else value  # fits a signed BIGINT


def compute(item: dict) -> dict:
    shots = item.get("screenshots") or {}
    all_ages = shots.get("all_ages_screenshots") or []
    mature = shots.get("mature_content_screenshots") or []
    trailers = item.get("trailers") or {}
    n_trailers = len(trailers.get("highlights") or []) + len(trailers.get("other_trailers") or [])
    langs = [x for x in item.get("supported_languages") or [] if x.get("supported", True)]
    desc = item.get("full_description_bbcode") or ""
    tokens = _words(desc)
    norm = " ".join(tokens)
    cats = item.get("categories") or {}
    platforms = item.get("platforms") or {}
    rating = item.get("game_rating") or {}
    shot_ids = []
    for s in all_ages + mature:
        m = _SHOT.search(s.get("filename") or "")
        if m:
            shot_ids.append(m.group(1)[:12])
    return {
        "screenshots": len(all_ages) + len(mature),
        "mature_screenshots": len(mature),
        "trailers": n_trailers,
        "languages": len(langs),
        "languages_audio": sum(1 for x in langs if x.get("full_audio")),
        "languages_subtitles": sum(1 for x in langs if x.get("subtitles")),
        "desc_words": len(tokens),
        "desc_images": len(re.findall(r"\[(img|video)\b", desc)),
        "desc_hash": hashlib.blake2b(norm.encode(), digest_size=8).hexdigest() if norm else None,
        "desc_simhash": simhash64(tokens),
        "short_desc_chars": len((item.get("basic_info") or {}).get("short_description") or ""),
        "links": len(item.get("links") or []),
        "feature_categories": cats.get("feature_categoryids") or [],
        "player_categories": cats.get("supported_player_categoryids") or [],
        "controller_categories": cats.get("controller_categoryids") or [],
        "windows": bool(platforms.get("windows")),
        "mac": bool(platforms.get("mac")),
        "linux": bool(platforms.get("steamos_linux")),
        "vr": bool(platforms.get("vr_support")),
        "deck": platforms.get("steam_deck_compat_category"),
        "rating": rating.get("rating"),
        "shot_ids": shot_ids,
    }


def slim(item: dict) -> dict:
    """The item with `_signals` added and the heavy store-page parts removed."""
    if item.get("missing") or item.get("success") != 1:
        return item
    out = {k: v for k, v in item.items() if k not in HEAVY_KEYS}
    out["_signals"] = compute(item)
    return out
