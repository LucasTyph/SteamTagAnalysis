import numpy as np
import pytest

from pipeline.export import quality

duckdb = pytest.importorskip("duckdb")


def make_db(seed=0, n=3000):
    """Games from 2023-2024 where 'one language' truly raises the unnoticed rate and the
    trailer flag (independent of outcome) doesn't."""
    rng = np.random.default_rng(seed)
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE games (appid BIGINT, first_release TIMESTAMP, review_count BIGINT, "
        "pct_positive BIGINT, price_usd DOUBLE, is_free BOOLEAN, is_early_access BOOLEAN, "
        "dev_key VARCHAR, dev_key_raw VARCHAR, is_coming_soon BOOLEAN)"
    )
    con.execute(
        "CREATE TABLE game_signals (appid BIGINT, screenshots INT, trailers INT, languages INT, "
        "desc_words INT, links INT, feature_categories BIGINT[])"
    )
    games, signals = [], []
    for a in range(n):
        one_lang = rng.random() < 0.5
        unnoticed = rng.random() < (0.7 if one_lang else 0.3)
        reviews = int(rng.integers(0, 10)) if unnoticed else int(rng.integers(10, 500))
        year = 2023 + a % 2
        dev = f"name:dev{a % 40}" if a < 400 else f"app:{a}"  # 40 developers with 10 games each
        games.append(
            (
                a,
                f"{year}-03-01",
                reviews,
                int(rng.integers(40, 100)),
                9.99,
                False,
                False,
                dev,
                dev,
                False,
            )
        )
        signals.append((a, 8, int(rng.random() < 0.5), 1 if one_lang else 5, 200, 1, [22]))
    con.executemany("INSERT INTO games VALUES (?, ?::TIMESTAMP, ?, ?, ?, ?, ?, ?, ?, ?)", games)
    con.executemany("INSERT INTO game_signals VALUES (?, ?, ?, ?, ?, ?, ?)", signals)
    return con


def test_signal_gaps_find_the_planted_effect_and_not_the_noise():
    doc = quality.compute(make_db(), "2026-06-01")
    by = {s["key"]: s for s in doc["signals"]}
    lang = by["one_language"]
    assert lang["unnoticed_gap"] == pytest.approx(40, abs=5)
    assert lang["unnoticed_adjusted"] == pytest.approx(40, abs=6)
    assert abs(by["no_trailer"]["unnoticed_gap"]) < 5
    assert abs(by["no_trailer"]["unnoticed_adjusted"]) < 5
    assert doc["validation"]["games"] == 3000


def test_effort_score_and_yearly_composition():
    doc = quality.compute(make_db(), "2026-06-01")
    # every page shows exactly one or zero of the five effort signals (one language)
    lacking = {e["lacking"]: e for e in doc["effort"]}
    assert lacking[0]["games"] + lacking[1]["games"] == 3000
    assert lacking[1]["unnoticed"] > lacking[0]["unnoticed"] + 30
    for y in doc["years"]:
        parts = [y["groups"][g]["share_of_unnoticed"] for g in ("clone_group", "prolific", "other")]
        assert sum(parts) == pytest.approx(100, abs=0.2)
        # each test developer releases all 10 games in one year (40 is even): prolific
        assert y["groups"]["prolific"]["share_of_releases"] > 0
