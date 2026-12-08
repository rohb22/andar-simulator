"""Overpass mirror failover (Task 3.3 follow-up): no network, urlopen is stubbed.

The public Overpass server 502s during field use, so `osm_fetch` now walks the
mirror list in `config.OVERPASS_MIRRORS`. These tests replace
``urllib.request.urlopen`` with a fake keyed by URL: nothing leaves the process,
and every failover rule (HTTP error, timeout, HTML body) is exercised.
"""

import urllib.error
import urllib.request

import pytest
from fastapi.testclient import TestClient

from app import config
from app.api import projects as projects_api
from app.main import app
from app.sim import osm_fetch

client = TestClient(app)

# A bbox at one Manila intersection, ~0.01 km²: comfortably inside the guard.
SMALL_BBOX = (121.0470, 14.4090, 121.0479, 14.4096)

# The shape Overpass returns: an XML declaration followed by the <osm> root.
OSM_XML = (
    "<?xml version='1.0' encoding='UTF-8'?>\n"
    '<osm version="0.6" generator="Overpass API">'
    '<node id="1" lat="14.4093" lon="121.0475"/><way id="2">'
    '<nd ref="1"/><tag k="highway" v="residential"/></way></osm>\n'
)

# What a busy mirror actually returns: its HTML error/queue page, HTTP 200.
HTML_PAGE = (
    "<!DOCTYPE html><html><head><title>Overpass API</title></head>"
    "<body><h1>Too many requests</h1></body></html>"
)


class _Response:
    """Minimal stand-in for the object `urlopen` yields (a context manager)."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_Response":
        return self

    def __exit__(self, *exc_info) -> bool:
        return False


def _stub_urlopen(monkeypatch, responses) -> list:
    """Serve ``responses[url]`` (bytes, Exception, or callable) and log the URLs."""
    calls: list[tuple[str, float | None]] = []

    def fake_urlopen(request, timeout=None):
        calls.append((request.full_url, timeout))
        outcome = responses[request.full_url]
        if callable(outcome):
            outcome = outcome()
        if isinstance(outcome, Exception):
            raise outcome
        return _Response(outcome)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    return calls


@pytest.fixture()
def data_dir(tmp_path, monkeypatch) -> None:
    """Scratch data root, so an API-level test never touches the real data/."""
    monkeypatch.setenv(projects_api.DATA_DIR_ENV, str(tmp_path))


@pytest.fixture()
def mirrors(monkeypatch) -> list[str]:
    """The shipped mirror list is what failover order is tested against."""
    return list(config.OVERPASS_MIRRORS)


def test_first_mirror_502_fails_over_to_the_second(monkeypatch, mirrors) -> None:
    primary, secondary = mirrors[0], mirrors[1]
    calls = _stub_urlopen(
        monkeypatch,
        {
            primary: urllib.error.HTTPError(
                primary, 502, "Bad Gateway", {}, None
            ),
            secondary: OSM_XML.encode("utf-8"),
        },
    )

    assert osm_fetch.fetch_bbox_osm(SMALL_BBOX) == OSM_XML
    # Exactly two attempts, in config order, each with the per-mirror timeout.
    assert [url for url, _ in calls] == [primary, secondary]
    assert all(timeout == config.OVERPASS_TIMEOUT_S for _, timeout in calls)


def test_all_mirrors_fail_raises_overpass_failed_with_the_plain_message(
    monkeypatch, mirrors
) -> None:
    calls = _stub_urlopen(
        monkeypatch,
        {
            url: urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
            for url in mirrors
        },
    )

    with pytest.raises(osm_fetch.OverpassError) as excinfo:
        osm_fetch.fetch_bbox_osm(SMALL_BBOX)

    assert [url for url, _ in calls] == mirrors
    assert excinfo.value.code == "OVERPASS_FAILED"
    assert str(excinfo.value) == (
        "Could not fetch the map from OpenStreetMap — the public servers are "
        "busy right now. Upload the .osm file instead: see Help → Getting the "
        "map data."
    )
    # The technical detail stays on the exception for logs, not in the message.
    assert all(url in excinfo.value.reason for url in mirrors)


def test_a_timeout_fails_over_like_any_other_error(monkeypatch, mirrors) -> None:
    primary, secondary = mirrors[0], mirrors[1]
    _stub_urlopen(
        monkeypatch,
        {primary: TimeoutError("timed out"), secondary: OSM_XML.encode("utf-8")},
    )

    assert osm_fetch.fetch_bbox_osm(SMALL_BBOX) == OSM_XML


def test_an_html_body_counts_as_failure_and_fails_over(monkeypatch, mirrors) -> None:
    primary, secondary = mirrors[0], mirrors[1]
    calls = _stub_urlopen(
        monkeypatch,
        {
            primary: HTML_PAGE.encode("utf-8"),
            secondary: OSM_XML.encode("utf-8"),
        },
    )

    assert osm_fetch.fetch_bbox_osm(SMALL_BBOX) == OSM_XML
    assert [url for url, _ in calls] == [primary, secondary]


def test_only_html_from_every_mirror_is_still_a_failure(monkeypatch, mirrors) -> None:
    _stub_urlopen(monkeypatch, {url: HTML_PAGE.encode("utf-8") for url in mirrors})

    with pytest.raises(osm_fetch.OverpassError) as excinfo:
        osm_fetch.fetch_bbox_osm(SMALL_BBOX)

    assert excinfo.value.code == "OVERPASS_FAILED"
    assert str(excinfo.value) == osm_fetch.FAILURE_MESSAGE


def test_area_guard_rejects_before_any_mirror_is_called(monkeypatch, mirrors) -> None:
    # ~0.01° x ~0.01° at 14.4°N is about 1.19 km², over the 0.5 km² limit.
    big_bbox = (121.0, 14.0, 121.01, 14.01)
    calls = _stub_urlopen(
        monkeypatch, {url: OSM_XML.encode("utf-8") for url in mirrors}
    )

    with pytest.raises(osm_fetch.AreaTooLargeError):
        osm_fetch.fetch_bbox_osm(big_bbox)

    assert calls == []


def test_api_reports_the_plain_message_in_the_overpass_failed_envelope(
    monkeypatch, mirrors, data_dir
) -> None:
    _stub_urlopen(
        monkeypatch,
        {
            url: urllib.error.HTTPError(url, 502, "Bad Gateway", {}, None)
            for url in mirrors
        },
    )

    response = client.post(
        "/projects",
        json={
            "name": "Field use",
            "bbox": {
                "min_lon": SMALL_BBOX[0],
                "min_lat": SMALL_BBOX[1],
                "max_lon": SMALL_BBOX[2],
                "max_lat": SMALL_BBOX[3],
            },
        },
    )

    assert response.status_code == 400
    body = response.json()["error"]
    assert body["code"] == "OVERPASS_FAILED"
    assert body["message"] == osm_fetch.FAILURE_MESSAGE
    assert body["details"] == []
    # No half-created project is left behind.
    assert client.get("/projects").json() == {"projects": []}
