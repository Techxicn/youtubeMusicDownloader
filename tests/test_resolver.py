"""Pruebas del resolutor con fixtures reales anonimizadas (sin red)."""

from __future__ import annotations

from typing import Any

import pytest

from fakes import TRACK_ALBUM, FakeApi, FakeFallback, load_fixture, make_resolver
from ytm_dl.core.clients import FallbackMetadata
from ytm_dl.core.errors import NetworkError, ResolveError
from ytm_dl.core.resolver import (
    ENRICH_PAUSE_FACTOR,
    ENRICH_RETRY_WAIT_S,
    best_cover_url,
    clean_text,
    format_artists,
    normalize_video_type,
    parse_duration,
    parse_year,
    upgrade_cover_url,
)
from ytm_dl.core.urls import parse_url
from ytm_dl.models import TrackStatus


class TestNormalization:
    def test_artists_joined_and_deduplicated(self) -> None:
        artists = [{"name": "A"}, {"name": "B"}, {"name": "A"}, {"name": "  C  "}]
        assert format_artists(artists) == "A, B, C"

    def test_artists_keep_accents_and_japanese(self) -> None:
        artists = [{"name": "Rosalía"}, {"name": "米津玄師"}]
        assert format_artists(artists) == "Rosalía, 米津玄師"

    def test_artists_accept_plain_strings(self) -> None:
        assert format_artists(["Paco Amoroso"]) == "Paco Amoroso"

    def test_artists_empty(self) -> None:
        assert format_artists([]) is None
        assert format_artists(None) is None
        assert format_artists([{"name": "   "}]) is None
        assert format_artists(None, fallback="Canal") == "Canal"

    def test_clean_text_collapses_whitespace_only(self) -> None:
        assert clean_text("  Hola \n mundo\t ") == "Hola mundo"
        assert clean_text("ÁÉÍÓÚ ñ 日本") == "ÁÉÍÓÚ ñ 日本"
        assert clean_text("") is None
        assert clean_text(None) is None

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (176, 176),
            ("176", 176),
            ("2:56", 176),
            ("1:02:03", 3723),
            ("0:00", None),
            ("", None),
            ("abc", None),
            (0, None),
            (None, None),
            (True, None),
            ("3:70", 250),
        ],
    )
    def test_parse_duration(self, value: Any, expected: int | None) -> None:
        assert parse_duration(value) == expected

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("2020", 2020),
            (1987, 1987),
            ("2019-05-01", 2019),
            ("12", None),
            ("abcd", None),
            (None, None),
            (True, None),
            ("1800", None),
            ("3000", None),
        ],
    )
    def test_parse_year(self, value: Any, expected: int | None) -> None:
        assert parse_year(value) == expected

    def test_video_type_is_shortened(self) -> None:
        assert normalize_video_type("MUSIC_VIDEO_TYPE_ATV") == "ATV"
        assert normalize_video_type("MUSIC_VIDEO_TYPE_OMV") == "OMV"
        assert normalize_video_type("MUSIC_VIDEO_TYPE_UGC") == "UGC"
        assert normalize_video_type("OTRA_COSA") == "OTRA_COSA"
        assert normalize_video_type(None) is None

    def test_cover_upgrade_rewrites_the_size_suffix(self) -> None:
        url = "https://yt3.googleusercontent.com/x=w120-h120-l90-rj"
        assert upgrade_cover_url(url) == "https://yt3.googleusercontent.com/x=w1200-h1200-l90-rj"

    def test_cover_upgrade_is_idempotent_and_conservative(self) -> None:
        big = "https://yt3.googleusercontent.com/x=w1200-h1200-l90-rj"
        assert upgrade_cover_url(big) == big
        other = "https://example.invalid/portada.jpg"
        assert upgrade_cover_url(other) == other

    def test_best_cover_picks_the_largest(self) -> None:
        thumbnails = [
            {
                "url": "https://yt3.googleusercontent.com/a=w60-h60-l90-rj",
                "width": 60,
                "height": 60,
            },
            {
                "url": "https://yt3.googleusercontent.com/a=w544-h544-l90-rj",
                "width": 544,
                "height": 544,
            },
            {
                "url": "https://yt3.googleusercontent.com/a=w120-h120-l90-rj",
                "width": 120,
                "height": 120,
            },
        ]
        assert (
            best_cover_url(thumbnails) == "https://yt3.googleusercontent.com/a=w1200-h1200-l90-rj"
        )

    def test_best_cover_without_sizes_uses_last(self) -> None:
        thumbnails = [
            {"url": "https://i.ytimg.com/vi/x/default.jpg"},
            {"url": "https://i.ytimg.com/vi/x/maxresdefault.jpg"},
        ]
        assert best_cover_url(thumbnails) == "https://i.ytimg.com/vi/x/maxresdefault.jpg"

    def test_best_cover_empty(self) -> None:
        assert best_cover_url(None) is None
        assert best_cover_url([]) is None
        assert best_cover_url([{"width": 120}]) is None


class TestTrackResolution:
    def test_single_track_is_enriched_with_its_album(self) -> None:
        api = FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        resolver, sleeps = make_resolver(api)

        result = resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1"))

        assert len(result.tracks) == 1
        track = result.tracks[0]
        assert track.video_id == "GaEG7K2xs6o"
        assert track.title == "Mi Deseo"
        assert track.artist == "Paco Amoroso"
        assert track.album == "Mi Deseo/Las Vegas Strip"
        assert track.album_artist == "Paco Amoroso"
        assert track.album_id == "MPREb_Pg1XjR0xKOq"
        assert track.year == 2020
        assert track.duration_s == 176
        assert track.track_number == 4
        assert track.video_type == "ATV"
        assert track.status is TrackStatus.PENDING
        assert "=w1200-h1200" in (track.cover_url or "")
        assert result.title == "Mi Deseo"
        assert result.source_type.value == "track"
        assert result.stats.album_lookups == 1
        assert api.count("get_watch_playlist") == 1
        assert api.count("get_album") == 1
        assert sleeps  # hay pausa de cortesía tras la consulta de álbum
        assert all(0 < delay <= max(1.0, 4.0) * ENRICH_PAUSE_FACTOR for delay in sleeps)

    def test_watch_call_uses_limit_one(self) -> None:
        api = FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        resolver, _ = make_resolver(api)

        resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o"))

        name, kwargs = api.calls[0]
        assert name == "get_watch_playlist"
        assert kwargs == {"video_id": "GaEG7K2xs6o", "list_id": None, "limit": 1}

    def test_missing_seed_falls_back_to_yt_dlp(self) -> None:
        api = FakeApi(watch={"tracks": []})
        fallback = FakeFallback(
            FallbackMetadata(title="Canción", artist="Artista", year=2001, duration_s=200)
        )
        resolver, _ = make_resolver(api, fallback=fallback)

        result = resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o"))

        assert len(result.tracks) == 1
        assert result.tracks[0].year == 2001
        assert result.tracks[0].album is None
        assert fallback.calls == ["GaEG7K2xs6o"]

    def test_unavailable_track_without_fallback_raises(self) -> None:
        api = FakeApi(watch={"tracks": []})
        resolver, _ = make_resolver(api)
        with pytest.raises(ResolveError, match="no devolvió metadatos"):
            resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o"))


class TestAlbumResolution:
    def test_album_playlist_is_completed_from_get_album(self) -> None:
        api = FakeApi(
            playlist=load_fixture("album_playlist.json"),
            album=load_fixture("album.json"),
        )
        resolver, _ = make_resolver(api)

        result = resolver.resolve(
            parse_url(
                "https://music.youtube.com/playlist?"
                "list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc&si=ae4VthNBf13Kx3Zl"
            )
        )

        assert result.source_type.value == "album"
        assert result.title == "HELLBOY"
        assert len(result.tracks) == 16
        assert [track.track_number for track in result.tracks] == list(range(1, 17))
        assert all(track.year == 2016 for track in result.tracks)
        assert all(track.album == "HELLBOY" for track in result.tracks)
        assert all(track.album_artist == "Lil Peep" for track in result.tracks)
        assert all(track.artist == "Lil Peep" for track in result.tracks)
        assert all(track.cover_url and "w1200" in track.cover_url for track in result.tracks)
        assert result.stats.album_lookups == 1
        assert api.count("get_album") == 1
        assert ("get_album", {"browse_id": "MPREb_XJuqoI2ouSf"}) in api.calls
        assert result.missing_year == 0
        assert result.missing_album == 0

    def test_browse_url_skips_the_playlist_request(self) -> None:
        api = FakeApi(album=load_fixture("album.json"))
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url("https://music.youtube.com/browse/MPREb_XJuqoI2ouSf"))

        assert len(result.tracks) == 16
        assert api.count("get_playlist") == 0
        assert api.count("get_album") == 1

    def test_album_without_browse_id_falls_back_to_playlist_tracks(self) -> None:
        playlist = load_fixture("album_playlist.json")
        playlist["tracks"] = [dict(track, album=None) for track in playlist["tracks"]]
        api = FakeApi(playlist=playlist, album=None)
        resolver, _ = make_resolver(api)

        result = resolver.resolve(
            parse_url(
                "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
            )
        )

        assert len(result.tracks) == 16
        assert api.count("get_album") == 0
        assert result.missing_album == 16


class TestPlaylistResolution:
    def test_all_entries_are_returned_and_enriched(self) -> None:
        api = FakeApi(playlist=load_fixture("playlist.json"), album=load_fixture("album.json"))
        resolver, _ = make_resolver(api)

        result = resolver.resolve(
            parse_url(
                "https://music.youtube.com/playlist?"
                "list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq&si=siOcwnN6QQFIXCR7"
            )
        )

        fixture_tracks = load_fixture("playlist.json")["tracks"]
        with_album = [
            track
            for track in fixture_tracks
            if isinstance(track.get("album"), dict) and track["album"].get("id")
        ]
        distinct_albums = {track["album"]["id"] for track in with_album}

        assert len(result.tracks) == len(fixture_tracks) == 40
        assert result.title == "Playlist de prueba"
        assert result.stats.expected == 123
        assert result.stats.album_lookups == len(distinct_albums)
        assert result.stats.album_cache_hits == len(with_album) - len(distinct_albums)
        # El fixture recortado declara 123 y trae 40: se reintenta dos veces y queda incompleto.
        assert api.count("get_playlist") == 3
        assert result.stats.incomplete_retries == 2
        assert result.incomplete is True
        assert api.count("get_album") == len(distinct_albums)
        assert api.calls[0][1] == {
            "list_id": "PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq",
            "limit": None,
        }

    def test_incomplete_playlist_retries_and_flags_the_result(self) -> None:
        full = load_fixture("album_playlist.json")["tracks"]
        payloads = [full[:3], full[:3], full]  # la tercera respuesta ya llega completa

        def playlist(kwargs: dict) -> dict:
            return {"title": "Corta", "trackCount": len(full), "tracks": payloads.pop(0)}

        api = FakeApi(playlist=playlist)
        resolver, sleeps = make_resolver(api, enrich=False)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq")
        )

        assert api.count("get_playlist") == 3
        assert result.stats.incomplete is False
        assert result.incomplete is False
        assert result.stats.incomplete_retries == 2
        assert len(result.tracks) == len(full) >= 10
        assert sleeps  # hubo espera entre reintentos

    def test_playlist_short_after_retries_stays_marked_incomplete(self) -> None:
        full = load_fixture("album_playlist.json")["tracks"]
        short = full[:2]
        api = FakeApi(playlist={"title": "Corta", "trackCount": len(full), "tracks": short})
        resolver, _ = make_resolver(api, enrich=False)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq")
        )

        assert api.count("get_playlist") == 3
        assert result.incomplete is True
        assert result.stats.expected == len(full)
        assert len(result.tracks) == 2

    def test_no_enrich_skips_album_requests(self) -> None:
        api = FakeApi(playlist=load_fixture("playlist.json"), album=load_fixture("album.json"))
        resolver, _ = make_resolver(api, enrich=False)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq")
        )

        assert len(result.tracks) == 40
        assert api.count("get_album") == 0
        assert result.stats.album_lookups == 0
        assert result.missing_year == 40


class TestAlbumCache:
    def test_thirty_tracks_of_one_album_trigger_one_request(self) -> None:
        api = FakeApi(
            playlist=load_fixture("playlist_same_album.json"),
            album=load_fixture("album.json"),
        )
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsamealbum"))

        assert len(result.tracks) == 30
        assert result.stats.album_lookups == 1
        assert result.stats.album_cache_hits == 29
        assert api.count("get_album") == 1
        assert len([call for call in api.calls if call[0] == "get_playlist"]) == 1
        assert result.missing_year == 0

    def test_without_cache_every_track_asks_for_the_album(self) -> None:
        api = FakeApi(
            playlist=load_fixture("playlist_same_album.json"),
            album=load_fixture("album.json"),
        )
        resolver, _ = make_resolver(api, cache_albums=False)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsamealbum"))

        assert result.stats.album_lookups == 30
        assert result.stats.album_cache_hits == 0
        assert api.count("get_album") == 30

    def test_album_failures_are_logged_and_do_not_stop_the_playlist(self) -> None:
        api = FakeApi(playlist=load_fixture("playlist.json"))
        api.errors["get_album"] = ResolveError("álbum no disponible")
        resolver, _ = make_resolver(api)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq")
        )

        assert len(result.tracks) == 40
        assert result.missing_year == 40
        assert result.stats.album_lookups == api.count("get_album") > 0


class TestSkippedTracks:
    def _playlist(self) -> dict[str, Any]:
        return {
            "id": "PLtest123456",
            "title": "Casos raros",
            "trackCount": 5,
            "tracks": [
                {"videoId": "aaa11111111", "title": "Buena", "duration_seconds": 100},
                {"title": "Sin id", "duration_seconds": 100},
                {"videoId": "bbb22222222", "title": "Bloqueada", "isAvailable": False},
                {"videoId": "ccc33333333", "title": "  "},
                {"videoId": "aaa11111111", "title": "Buena (repetida)"},
            ],
        }

    def test_odd_entries_are_skipped_with_reasons(self) -> None:
        api = FakeApi(playlist=self._playlist())
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLtest123456"))

        assert [track.video_id for track in result.tracks] == ["aaa11111111"]
        reasons = {skipped.position: skipped.reason for skipped in result.skipped}
        assert "sin videoId" in reasons[2]
        assert "no disponible" in reasons[3]
        assert reasons[4] == "sin título"
        assert "repetida" in reasons[5]

    def test_playlist_without_usable_tracks_raises(self) -> None:
        api = FakeApi(playlist={"tracks": [{"title": "sin id"}]})
        resolver, _ = make_resolver(api)
        with pytest.raises(ResolveError, match="ninguna pista utilizable"):
            resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLvacia1234"))


class TestFallback:
    def test_fallback_fills_gaps_without_overwriting(self) -> None:
        playlist = {
            "tracks": [
                {
                    "videoId": "sinAlbum01",
                    "title": "T",
                    "artists": [],
                    "album": None,
                    "duration_seconds": 200,
                }
            ]
        }
        fallback = FakeFallback(
            FallbackMetadata(
                title="Otro título", artist="Artista de yt-dlp", album="Álbum", year=1999
            )
        )
        api = FakeApi(playlist=playlist)
        resolver, _ = make_resolver(api, fallback=fallback)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsinAlbum1"))

        track = result.tracks[0]
        assert track.title == "T"  # no se sobrescribe lo que ya venía
        assert track.artist == "Artista de yt-dlp"
        assert track.album == "Álbum"
        assert track.year == 1999
        assert track.album_artist is None  # no se inventa
        assert result.stats.fallback_lookups == 1
        assert fallback.calls == ["sinAlbum01"]

    def test_fallback_is_not_used_when_metadata_is_complete(self) -> None:
        api = FakeApi(
            playlist=load_fixture("playlist_same_album.json"), album=load_fixture("album.json")
        )
        fallback = FakeFallback(FallbackMetadata(title="no debería usarse"))
        resolver, _ = make_resolver(api, fallback=fallback)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsamealbum"))

        assert result.stats.fallback_lookups == 0
        assert fallback.calls == []

    def test_fallback_network_error_is_counted_and_ignored(self) -> None:
        playlist = {"tracks": [{"videoId": "sinAlbum02", "title": "T", "album": None}]}
        fallback = FakeFallback(error=NetworkError("yt-dlp sin red"))
        api = FakeApi(playlist=playlist)
        resolver, _ = make_resolver(api, fallback=fallback)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsinAlbum2"))

        assert len(result.tracks) == 1
        assert result.tracks[0].album is None
        assert result.stats.fallback_failures == 1


class TestRetries:
    def test_transient_failures_are_retried_with_growing_backoff(self) -> None:
        api = FakeApi(watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        api.failures["get_watch_playlist"] = 2
        resolver, sleeps = make_resolver(api, max_retries=3)

        result = resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o"))

        assert len(result.tracks) == 1
        assert result.stats.retries == 2
        assert sum(1 for name, _ in api.calls if name == "get_watch_playlist") == 3
        assert len(sleeps) == 3  # 2 reintentos + 1 pausa de enriquecimiento
        assert sleeps[0] < sleeps[1]

    def test_retries_are_exhausted(self) -> None:
        api = FakeApi(playlist={"tracks": []})
        api.failures["get_playlist"] = 99
        resolver, sleeps = make_resolver(api, max_retries=2)

        with pytest.raises(NetworkError, match="fallo simulado"):
            resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLcaida1234"))

        assert resolver.stats.network_attempts == 3
        assert resolver.stats.retries == 2
        assert len(sleeps) == 2

    def test_definitive_errors_are_not_retried(self) -> None:
        api = FakeApi(playlist=None)
        api.errors["get_playlist"] = ResolveError("playlist privada")
        resolver, sleeps = make_resolver(api, max_retries=3)

        with pytest.raises(ResolveError, match="privada"):
            resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLprivada123"))

        assert resolver.stats.network_attempts == 1
        assert resolver.stats.retries == 0
        assert sleeps == []

    def test_zero_retries_means_one_attempt(self) -> None:
        api = FakeApi(watch={"tracks": []})
        api.failures["get_watch_playlist"] = 1
        resolver, _ = make_resolver(api, max_retries=0)

        with pytest.raises(NetworkError):
            resolver.resolve(parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o"))
        assert resolver.stats.network_attempts == 1


class TestRadioResolution:
    def test_radio_is_truncated_to_the_limit(self) -> None:
        tracks = []
        for index in range(148):
            tracks.append(
                {
                    "videoId": f"radio{index:06d}",
                    "title": f"Pista {index}",
                    "duration_seconds": 200,
                    "videoType": "MUSIC_VIDEO_TYPE_ATV",
                }
            )
        api = FakeApi(watch={"playlistId": "RDAMVMseed", "tracks": tracks})
        resolver, _ = make_resolver(api, limit=100)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0")
        )

        assert len(result.tracks) == 100
        assert result.stats.truncated == 48
        assert result.title is None
        assert api.calls[0][1]["list_id"] == "RDAMVMD_QLxj8jCF0"
        assert api.calls[0][1]["limit"] == 100

    def test_radio_below_the_limit_is_kept_whole(self) -> None:
        api = FakeApi(watch=load_fixture("radio.json"), album=load_fixture("album.json"))
        resolver, _ = make_resolver(api, limit=100)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0")
        )

        assert len(result.tracks) == 12
        assert result.stats.truncated == 0
        assert result.stats.album_lookups > 0


class TestCounterpart:
    def test_counterpart_video_id_is_captured(self) -> None:
        playlist = {
            "tracks": [
                {
                    "videoId": "omv11111111",
                    "title": "Videoclip oficial",
                    "videoType": "MUSIC_VIDEO_TYPE_OMV",
                    "counterpart": {"videoId": "atv22222222", "title": "Audio"},
                }
            ]
        }
        api = FakeApi(playlist=playlist)
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLcounterpar"))

        assert result.tracks[0].video_type == "OMV"
        assert result.tracks[0].counterpart_video_id == "atv22222222"


class TestProgress:
    def test_progress_reports_every_track(self) -> None:
        seen: list[tuple[int, int]] = []
        api = FakeApi(
            playlist=load_fixture("playlist_same_album.json"), album=load_fixture("album.json")
        )
        resolver, _ = make_resolver(api, progress=lambda done, total: seen.append((done, total)))

        resolver.resolve(parse_url("https://music.youtube.com/playlist?list=PLsamealbum"))

        assert seen[0] == (1, 30)
        assert seen[-1] == (30, 30)
        assert len(seen) == 30


def watch_payload(*entries):
    """Payload mínimo de `get_watch_playlist` con las entradas dadas."""
    return {"tracks": list(entries), "playlistId": "RDAMVM" + entries[0]["videoId"]}


def omv_entry(**overrides):
    entry = {
        "videoId": "HX3CtTLcwJk",
        "title": "cobain (feat. Lil Tracy)",
        "duration_seconds": 151,
        "videoType": "MUSIC_VIDEO_TYPE_OMV",
        "artists": [{"name": "Lil Peep"}],
        "album": {"name": "HELLBOY", "id": "MPREb_XJuqoI2ouSf"},
    }
    entry.update(overrides)
    return entry


def atv_candidate(**overrides):
    candidate = {
        "videoId": "RvWRmx6e4Vc",
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        "title": "cobain (feat. Lil Tracy)",
        "duration_seconds": 151,
        "album": {"name": "HELLBOY"},
        "artists": [{"name": "Lil Peep"}],
    }
    candidate.update(overrides)
    return candidate


class TestCounterparts:
    URL = "https://music.youtube.com/watch?v=HX3CtTLcwJk"

    def test_omv_gets_its_atv_counterpart(self) -> None:
        api = FakeApi(
            watch=watch_payload(omv_entry()),
            album={"title": "HELLBOY", "trackCount": 1, "tracks": []},
            search=[atv_candidate()],
        )
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url(self.URL))

        track = result.tracks[0]
        assert track.video_type == "OMV"
        assert track.counterpart_video_id == "RvWRmx6e4Vc"
        assert result.stats.counterpart_searches == 1
        assert result.stats.counterpart_found == 1
        assert api.count("search_songs") == 1

    def test_atv_does_not_search(self) -> None:
        entry = omv_entry(videoType="MUSIC_VIDEO_TYPE_ATV")
        api = FakeApi(watch=watch_payload(entry), album={"title": "x", "tracks": []})
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url(self.URL))

        assert result.tracks[0].counterpart_video_id is None
        assert api.count("search_songs") == 0

    def test_search_failure_does_not_break_resolution(self) -> None:
        api = FakeApi(watch=watch_payload(omv_entry()), album={"title": "x", "tracks": []})
        api.failures["search_songs"] = 1
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url(self.URL))

        assert len(result.tracks) == 1
        assert result.tracks[0].counterpart_video_id is None
        assert result.stats.counterpart_failures == 1

    def test_ambiguous_search_keeps_the_omv(self) -> None:
        api = FakeApi(
            watch=watch_payload(omv_entry()),
            album={"title": "x", "tracks": []},
            search=[atv_candidate(), atv_candidate(videoId="otroATV123")],
        )
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url(self.URL))

        assert result.tracks[0].counterpart_video_id is None
        assert result.stats.counterpart_ambiguous == 1

    def test_search_is_skipped_when_disabled(self) -> None:
        api = FakeApi(watch=watch_payload(omv_entry()), album={"title": "x", "tracks": []})
        resolver, _ = make_resolver(api, enrich=False)

        resolver.resolve(parse_url(self.URL))

        assert api.count("search_songs") == 0

    def test_existing_counterpart_skips_the_search(self) -> None:
        entry = omv_entry(counterpart={"videoId": "yaExiste1"})
        api = FakeApi(watch=watch_payload(entry), album={"title": "x", "tracks": []})
        resolver, _ = make_resolver(api)

        result = resolver.resolve(parse_url(self.URL))

        assert result.tracks[0].counterpart_video_id == "yaExiste1"
        assert api.count("search_songs") == 0


class _FlakyAlbumApi(FakeApi):
    """`get_album` que falla con KeyError las primeras veces (respuesta sin 'contents')."""

    def __init__(self, failures: int, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.key_errors = failures
        self.album_calls = 0

    def get_album(self, *, browse_id: str) -> Any:
        self.album_calls += 1
        if self.album_calls <= self.key_errors:
            raise KeyError("Unable to find 'contents'")
        return super().get_album(browse_id=browse_id)


def _capture_warnings(caplog: pytest.LogCaptureFixture) -> Any:
    import logging

    logger = logging.getLogger("ytm_dl.core.resolver")
    logger.addHandler(caplog.handler)
    caplog.set_level(logging.WARNING)
    return logger


class TestAlbumRobustness:
    def test_unexpected_album_error_retries_once_and_never_aborts(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        api = _FlakyAlbumApi(99, watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        resolver, _ = make_resolver(api)
        logger = _capture_warnings(caplog)
        try:
            result = resolver.resolve(
                parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1")
            )
        finally:
            logger.removeHandler(caplog.handler)

        assert len(result.tracks) == 1
        track = result.tracks[0]
        assert track.title == "Mi Deseo"
        # El álbum no se pudo leer: se conservan los metadatos de la lista y la
        # resolución sigue (no hay excepción ni lista vacía).
        assert track.year == 2020
        assert track.album == "Mi Deseo/Las Vegas Strip"
        assert api.album_calls == 2  # un reintento
        assert resolver.stats.enrich_retries == 1
        assert resolver.stats.enrich_failures == 1
        text = caplog.text
        assert "Respuesta inesperada del álbum" in text
        assert "No se pudo enriquecer con el álbum" in text

    def test_album_recovers_on_the_retry(self, caplog: pytest.LogCaptureFixture) -> None:
        api = _FlakyAlbumApi(1, watch=load_fixture("watch_track.json"), album=TRACK_ALBUM)
        resolver, _ = make_resolver(api)
        logger = _capture_warnings(caplog)
        try:
            result = resolver.resolve(
                parse_url("https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1")
            )
        finally:
            logger.removeHandler(caplog.handler)

        assert api.album_calls == 2
        assert result.tracks[0].year == 2020
        assert resolver.stats.enrich_retries == 1
        assert resolver.stats.enrich_failures == 0


class TestAlbumRobustnessManyTracks:
    @staticmethod
    def _playlist_payload(count: int, *, bad_album: bool = False) -> dict[str, Any]:
        base = load_fixture("playlist.json")["tracks"][0]
        tracks = []
        for index in range(count):
            item = dict(base)
            item["videoId"] = f"v{index:010d}"
            item["title"] = f"Pista {index}"
            item["album"] = {
                "name": "Álbum",
                "id": "MPREb_MALO" if bad_album and index == 7 else "MPREb_BUENO",
            }
            tracks.append(item)
        return {"title": "Lista larga", "trackCount": count, "tracks": tracks}

    def test_one_bad_album_among_thirty_does_not_lose_tracks(self) -> None:
        good_album = load_fixture("album.json")

        def album(kwargs: dict[str, Any]) -> Any:
            if kwargs["browse_id"] == "MPREb_MALO":
                raise KeyError("contents")
            return good_album

        api = FakeApi(playlist=self._playlist_payload(30, bad_album=True), album=album)
        resolver, sleeps = make_resolver(api)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLlong1234567890")
        )

        assert len(result.tracks) == 30
        assert resolver.stats.enrich_retries == 1
        assert resolver.stats.enrich_failures == 1
        assert ENRICH_RETRY_WAIT_S in sleeps
        # El resto sí se enriqueció.
        enriched = [track for track in result.tracks if track.year is not None]
        assert len(enriched) >= 29

    def test_empty_album_response_counts_as_unenriched(self) -> None:
        api = FakeApi(
            playlist=self._playlist_payload(2),
            album=lambda kwargs: {},
        )
        resolver, _ = make_resolver(api)

        result = resolver.resolve(
            parse_url("https://music.youtube.com/playlist?list=PLempty123456789")
        )

        assert len(result.tracks) == 2
        assert resolver.stats.enrich_retries == 1  # un reintento por álbum vacío
        assert resolver.stats.enrich_failures == 2
