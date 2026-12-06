"""Detección del runtime JS y paso de su ruta absoluta a yt-dlp."""

from __future__ import annotations

from pathlib import Path

from ytm_dl.core.downloader import YtDlpClient
from ytm_dl.core.runtime import find_runtime, js_runtimes, resolve_in_path


def make_executable(directory: Path, name: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    target.write_text("#!/bin/sh\nexit 0\n")
    target.chmod(0o755)
    return target


def test_resolve_and_preference(tmp_path: Path) -> None:
    system = tmp_path / "bin"
    make_executable(system, "node")
    assert resolve_in_path("node", str(system)) == system / "node"
    assert resolve_in_path("deno", str(system)) is None

    both = tmp_path / "both"
    make_executable(both, "node")
    make_executable(both, "deno")
    found = find_runtime(path=str(both))
    assert found is not None and found[0] == "deno"  # preferencia de yt-dlp


def test_js_runtimes_uses_absolute_path(tmp_path: Path) -> None:
    make_executable(tmp_path, "node")
    assert js_runtimes(path=str(tmp_path)) == {"node": {"path": str(tmp_path / "node")}}
    assert js_runtimes(path=str(tmp_path / "vacío")) == {}


def test_downloader_passes_the_detected_runtime(monkeypatch) -> None:
    import ytm_dl.core.downloader as downloader_module

    monkeypatch.setattr(
        downloader_module, "detect_js_runtimes", lambda: {"node": {"path": "/opt/node"}}
    )
    assert YtDlpClient().js_runtimes == {"node": {"path": "/opt/node"}}

    explicit = {"deno": {"path": "/opt/deno"}}
    assert YtDlpClient(js_runtimes=explicit).js_runtimes == explicit
