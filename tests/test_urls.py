"""Pruebas de `parse_url`: clasificación y URL canónica (sin red)."""

from __future__ import annotations

import pytest

from ytm_dl.core.errors import UnsupportedUrlError
from ytm_dl.core.urls import ParsedUrl, parse_url
from ytm_dl.models import SourceType

TRACK_URL = "https://music.youtube.com/watch?v=GaEG7K2xs6o&drli=1"
ALBUM_URL = "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc&si=ae4VthNBf13Kx3Zl&drli=1"
PLAYLIST_URL = (
    "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq&si=siOcwnN6QQFIXCR7"
)
RADIO_URL = "https://music.youtube.com/watch?v=D_QLxj8jCF0&list=RDAMVMD_QLxj8jCF0"


class TestTrack:
    def test_basic(self) -> None:
        parsed = parse_url(TRACK_URL)
        assert parsed.type is SourceType.TRACK
        assert parsed.video_id == "GaEG7K2xs6o"
        assert parsed.list_id is None
        assert parsed.url == "https://music.youtube.com/watch?v=GaEG7K2xs6o"

    @pytest.mark.parametrize(
        "url",
        [
            "https://www.youtube.com/watch?v=GaEG7K2xs6o",
            "https://youtube.com/watch?v=GaEG7K2xs6o&feature=share",
            "https://m.youtube.com/watch?v=GaEG7K2xs6o&pp=ygUJ",
            "https://music.youtube.com/watch?v=GaEG7K2xs6o&si=abc&feature=share&pp=x",
            "http://music.youtube.com/watch?v=GaEG7K2xs6o",
            "music.youtube.com/watch?v=GaEG7K2xs6o",
            "https://youtu.be/GaEG7K2xs6o?si=tracking",
            "https://youtu.be/GaEG7K2xs6o",
            "https://music.youtube.com/watch?app=desktop&v=GaEG7K2xs6o",
        ],
    )
    def test_equivalent_forms_share_the_canonical_url(self, url: str) -> None:
        parsed = parse_url(url)
        assert parsed.type is SourceType.TRACK
        assert parsed.video_id == "GaEG7K2xs6o"
        assert parsed.url == "https://music.youtube.com/watch?v=GaEG7K2xs6o"


class TestAlbum:
    def test_audio_playlist(self) -> None:
        parsed = parse_url(ALBUM_URL)
        assert parsed.type is SourceType.ALBUM
        assert parsed.list_id == "OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
        assert parsed.url == (
            "https://music.youtube.com/playlist?list=OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
        )

    def test_browse_album(self) -> None:
        parsed = parse_url("https://music.youtube.com/browse/MPREb_XJuqoI2ouSf?si=abc")
        assert parsed.type is SourceType.ALBUM
        assert parsed.browse_id == "MPREb_XJuqoI2ouSf"
        assert parsed.url == "https://music.youtube.com/browse/MPREb_XJuqoI2ouSf"

    def test_watch_with_album_list_keeps_the_album(self) -> None:
        parsed = parse_url(f"{ALBUM_URL.split('&')[0]}&v=GaEG7K2xs6o")
        assert parsed.type is SourceType.ALBUM
        assert parsed.list_id == "OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc"
        assert parsed.url.endswith("OLAK5uy_nlyLo7NWbsfom-CbEH4vpxghVIaoegeYc")


class TestPlaylist:
    def test_user_playlist(self) -> None:
        parsed = parse_url(PLAYLIST_URL)
        assert parsed.type is SourceType.PLAYLIST
        assert parsed.list_id == "PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        assert parsed.url == (
            "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        )

    def test_vl_prefixed_list_is_stripped(self) -> None:
        parsed = parse_url(
            "https://www.youtube.com/watch?v=GaEG7K2xs6o&list=VLPLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        )
        assert parsed.type is SourceType.PLAYLIST
        assert parsed.list_id == "PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        assert parsed.url == (
            "https://music.youtube.com/playlist?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq"
        )


class TestRadio:
    @pytest.mark.parametrize(
        "list_id",
        ["RDAMVMD_QLxj8jCF0", "RDEMabc123456", "RDCLAK5uy_abcdefghij", "RDAMPLPLabcdefghij"],
    )
    def test_radio_prefixes(self, list_id: str) -> None:
        parsed = parse_url(f"https://music.youtube.com/watch?v=D_QLxj8jCF0&list={list_id}")
        assert parsed.type is SourceType.RADIO
        assert parsed.video_id == "D_QLxj8jCF0"
        assert parsed.list_id == list_id
        assert parsed.url == f"https://music.youtube.com/watch?v=D_QLxj8jCF0&list={list_id}"
        assert parsed.is_radio is True

    def test_radio_without_seed_video_canonicalizes_to_playlist(self) -> None:
        parsed = parse_url("https://music.youtube.com/playlist?list=RDAMVMD_QLxj8jCF0&si=x")
        assert parsed.type is SourceType.RADIO
        assert parsed.video_id is None
        assert parsed.url == "https://music.youtube.com/playlist?list=RDAMVMD_QLxj8jCF0"


class TestErrors:
    @pytest.mark.parametrize(
        "url",
        [
            "",
            "   ",
            "https://music.youtube.com/",
            "https://music.youtube.com/feed/library",
            "https://music.youtube.com/watch?v=abc",
            "https://music.youtube.com/watch?v=",
            "https://music.youtube.com/watch?list=PLnmGglTWI8qttk2Dsmftf7CW4dKvesiTq",
            "https://music.youtube.com/playlist",
            "https://music.youtube.com/playlist?list=x",
            "https://music.youtube.com/browse/UCxuCGHaBDACUmz9Yq0sv2Nw",
            "https://music.youtube.com/channel/UCxuCGHaBDACUmz9Yq0sv2Nw",
            "https://music.youtube.com/@algún-artista",
            "https://youtu.be/channel/UCxuCGHaBDACUmz9Yq0sv2Nw",
            "https://music.youtube.com/shorts/GaEG7K2xs6o",
            "https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT",
            "https://vimeo.com/12345",
            "ftp://music.youtube.com/watch?v=GaEG7K2xs6o",
            "not a url at all",
        ],
    )
    def test_unsupported_urls_raise_with_help(self, url: str) -> None:
        with pytest.raises(UnsupportedUrlError) as excinfo:
            parse_url(url)

        message = str(excinfo.value)
        assert "No se puede procesar" in message
        assert "Se aceptan enlaces" in message

    def test_channel_message_mentions_channel(self) -> None:
        with pytest.raises(UnsupportedUrlError, match="canal o artista"):
            parse_url("https://music.youtube.com/channel/UCxuCGHaBDACUmz9Yq0sv2Nw")

    def test_other_domain_is_named(self) -> None:
        with pytest.raises(UnsupportedUrlError, match=r"open\.spotify\.com"):
            parse_url("https://open.spotify.com/track/4cOdK2wGLETKBW3PvgPWqT")

    def test_error_is_a_resolve_error(self) -> None:
        from ytm_dl.core.errors import ResolveError

        with pytest.raises(ResolveError):
            parse_url("https://example.invalid/watch?v=GaEG7K2xs6o")


class TestParsedUrl:
    def test_is_frozen_and_hashable(self) -> None:
        parsed = parse_url(TRACK_URL)
        assert isinstance(parsed, ParsedUrl)
        assert hash(parsed)
        with pytest.raises(AttributeError):
            parsed.video_id = "otro"  # type: ignore[misc]
