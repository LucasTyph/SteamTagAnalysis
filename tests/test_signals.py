from pipeline.fetch.signals import HEAVY_KEYS, compute, simhash64, slim

SHA = "c0fed447426b69981cf1721756acf75369801b31"


def item(**extra):
    base = {
        "appid": 10,
        "success": 1,
        "name": "Test Game",
        "basic_info": {"short_description": "A short pitch.", "developers": [{"name": "Dev"}]},
        "screenshots": {
            "all_ages_screenshots": [
                {"filename": f"steam/apps/10/ss_{SHA}.jpg?t=1"},
                {"filename": "steam/apps/10/0000005220.jpg?t=1"},  # old-style name: no fingerprint
            ],
            "mature_content_screenshots": [{"filename": f"steam/apps/10/abc/ss_{'f' * 40}.jpg"}],
        },
        "trailers": {"highlights": [{"trailer_name": "Launch"}], "other_trailers": [{}, {}]},
        "supported_languages": [
            {"elanguage": 0, "supported": True, "full_audio": True, "subtitles": True},
            {"elanguage": 2, "supported": True, "full_audio": False, "subtitles": True},
            {"elanguage": 3, "supported": False},
        ],
        "full_description_bbcode": (
            "[h2]About[/h2][p]Explore a vast world.[/p][img src=x][/img] Fight bosses."
        ),
        "links": [{"link_type": 1, "url": "https://example.com"}],
        "assets": {"header": "header.jpg"},
        "categories": {"feature_categoryids": [22, 29], "supported_player_categoryids": [2]},
        "platforms": {"windows": True, "mac": True, "steam_deck_compat_category": 3},
        "game_rating": {"rating": "t"},
    }
    return {**base, **extra}


def test_compute_counts_the_store_page():
    s = compute(item())
    assert (s["screenshots"], s["mature_screenshots"], s["trailers"]) == (3, 1, 3)
    assert (s["languages"], s["languages_audio"], s["languages_subtitles"]) == (2, 1, 2)
    assert s["desc_words"] == 7 and s["desc_images"] == 1  # markup is not counted as words
    assert s["shot_ids"] == [SHA[:12], "f" * 12]
    assert s["feature_categories"] == [22, 29] and s["deck"] == 3 and s["mac"] and not s["linux"]
    assert s["links"] == 1 and s["rating"] == "t" and s["short_desc_chars"] == 14


def test_slim_drops_heavy_parts_but_keeps_the_rest():
    out = slim(item())
    assert not any(k in out for k in HEAVY_KEYS)
    assert out["basic_info"]["developers"] == [{"name": "Dev"}]
    assert out["_signals"]["screenshots"] == 3
    assert slim({"missing": True}) == {"missing": True}


def test_same_text_hashes_the_same_whatever_the_markup():
    a = compute(item(full_description_bbcode="[b]Explore[/b] a vast world. Fight bosses!"))
    b = compute(item(full_description_bbcode="Explore a vast world fight bosses"))
    assert a["desc_hash"] == b["desc_hash"]


def test_simhash_is_close_for_near_identical_texts():
    words = (
        "explore a vast handcrafted world full of secrets fight bosses and level up " * 10
    ).split()
    edited = list(words)
    edited[5] = "dangers"
    other = (
        "a cozy farming sim about crops friendship and fishing in a small seaside town " * 10
    ).split()
    bits = lambda x, y: bin((x ^ y) & (2**64 - 1)).count("1")  # noqa: E731
    assert bits(simhash64(words), simhash64(edited)) <= 3
    assert bits(simhash64(words), simhash64(other)) > 10
    assert simhash64(["too", "short"]) is None
