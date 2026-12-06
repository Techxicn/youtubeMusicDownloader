"""Pruebas de la correspondencia OMV → ATV (sin red)."""

from __future__ import annotations

from typing import Any

import pytest

from ytm_dl.core.matching import (
    CounterpartMatch,
    find_atv_counterpart,
    looks_like_same_song,
    normalize_text,
)
from ytm_dl.models import Track

TITLE = "cobain (feat. Lil Tracy)"


def make_track(**kwargs: Any) -> Track:
    data = {
        "video_id": "HX3CtTLcwJk",
        "title": TITLE,
        "artist": "Lil Peep",
        "album": "HELLBOY",
        "duration_s": 151,
        "video_type": "OMV",
    }
    data.update(kwargs)
    return Track(**data)


def candidate(**kwargs: Any) -> dict[str, Any]:
    data = {
        "videoId": "RvWRmx6e4Vc",
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        "title": TITLE,
        "duration_seconds": 151,
        "album": {"name": "HELLBOY"},
        "artists": [{"name": "Lil Peep"}],
    }
    data.update(kwargs)
    return data


class TestNormalize:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Cobain (feat. Lil Tracy)", "cobain"),
            ("Cobain [feat. Lil Tracy]", "cobain"),
            ("Rivière", "riviere"),
            ("  Multiple   spaces  ", "multiple spaces"),
            ("AC/DC — Back in Black!", "ac dc back in black"),
            ("Canción (with X) (prod. Y)", "cancion"),
            (None, ""),
        ],
    )
    def test_normalize(self, raw: str | None, expected: str) -> None:
        assert normalize_text(raw) == expected

    def test_collab_suffixes_do_not_block_matching(self) -> None:
        track = make_track(title="Sextape", artist="Deftones")
        found = find_atv_counterpart(
            track, [candidate(title="Sextape (Remastered)", videoId="abc")]
        )
        # «(Remastered)» no es una colaboración: el título normalizado difiere y no se sustituye.
        assert found.found is False


class TestFindCounterpart:
    def test_unique_match(self) -> None:
        match = find_atv_counterpart(make_track(), [candidate()])

        assert match == CounterpartMatch("RvWRmx6e4Vc", match.reason, 1)
        assert match.found is True

    def test_ignores_non_atv(self) -> None:
        other = candidate(videoId="zzz", videoType="MUSIC_VIDEO_TYPE_OMV")
        assert find_atv_counterpart(make_track(), [other]).found is False

    def test_ignores_itself(self) -> None:
        same = candidate(videoId="HX3CtTLcwJk")
        assert find_atv_counterpart(make_track(), [same]).found is False

    def test_duration_out_of_tolerance(self) -> None:
        match = find_atv_counterpart(make_track(), [candidate(duration_seconds=160)])
        assert match.found is False
        assert "descartadas" in match.reason

    def test_missing_duration_is_rejected(self) -> None:
        payload = candidate()
        payload.pop("duration_seconds")
        assert find_atv_counterpart(make_track(), [payload]).found is False

    def test_album_mismatch(self) -> None:
        mismatch = candidate(album={"name": "Otro álbum"})
        assert find_atv_counterpart(make_track(), [mismatch]).found is False

    def test_artist_mismatch(self) -> None:
        mismatch = candidate(artists=[{"name": "Otra persona"}])
        assert find_atv_counterpart(make_track(), [mismatch]).found is False

    def test_ambiguous_is_not_replaced(self) -> None:
        matches = [candidate(), candidate(videoId="another1")]
        match = find_atv_counterpart(make_track(), matches)

        assert match.found is False
        assert match.candidates == 2
        assert "ambiguo" in match.reason

    def test_feat_variation_matches(self) -> None:
        # El ATV suele venir sin el «(feat. …)» del videoclip.
        payload = candidate(title="cobain")
        assert find_atv_counterpart(make_track(), [payload]).video_id == "RvWRmx6e4Vc"

    def test_no_candidates(self) -> None:
        assert find_atv_counterpart(make_track(), []).reason == "sin candidatos"


class TestSameSong:
    def test_same_title_and_duration(self) -> None:
        assert looks_like_same_song(
            title_a="Cobain (feat. Lil Tracy)",
            title_b="cobain",
            duration_a=151,
            duration_b=152,
        )

    def test_different_duration(self) -> None:
        assert not looks_like_same_song(
            title_a="Cobain", title_b="Cobain", duration_a=151, duration_b=160
        )

    def test_unknown_duration_is_not_enough(self) -> None:
        assert not looks_like_same_song(
            title_a="Cobain", title_b="Cobain", duration_a=None, duration_b=151
        )
