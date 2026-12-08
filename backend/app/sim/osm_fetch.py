"""Download OSM data for one bounding box from public Overpass mirrors (Task 3.3).

The bbox route of `POST /projects` is a convenience for users who have no
``.osm`` export at hand; the multipart upload route must always work without it.
Overpass is free, key-less and shared, with no uptime guarantee (AGENTS.md §11),
so this module keeps the blast radius small:

* one bbox is one intersection — anything above ``config.OVERPASS_MAX_AREA_KM2``
  is refused **before** a request is made (``AREA_TOO_LARGE``);
* the mirrors in ``config.OVERPASS_MIRRORS`` are tried in order, each with a
  hard timeout of ``config.OVERPASS_TIMEOUT_S``. A timeout, an HTTP error or a
  non-XML body (busy servers answer with HTML) fails over to the next mirror,
  so one overloaded server no longer takes the feature down;
* when every mirror fails the raised `OverpassError` tells the user, in plain
  words, to upload an ``.osm`` file instead. There is no silent fallback to a
  cached or invented network (AGENTS.md §14).

Only the standard library is used (``urllib.request``): fetching a small XML
file does not justify a new dependency (AGENTS.md §2).
"""

import http.client
import math
import urllib.error
import urllib.parse
import urllib.request

from app import config

# Degree -> kilometre conversions for the area guard. Unit conversions, not
# model parameters (same convention as `app/demand/store.py`), so they stay here.
_KM_PER_DEG_LAT = 110.574
_KM_PER_DEG_LON_AT_EQUATOR = 111.320

# Identifies us to Overpass; the project has no website yet, so the repo speaks.
_USER_AGENT = "andar-simulator/0.1 (intersection traffic simulator)"

# Shown verbatim when every mirror fails. Plain product voice, no jargon: the
# user cannot fix a shared server, but they can upload a file (ui/help copy).
FAILURE_MESSAGE = (
    "Could not fetch the map from OpenStreetMap — the public servers are busy "
    "right now. Upload the .osm file instead: see Help → Getting the map data."
)

# Enough of the body to hold the XML declaration and the opening <osm> element.
_XML_SNIFF_CHARS = 2000


class OverpassError(Exception):
    """The Overpass download failed; `POST /projects` returns 400 with `.code`.

    Subclasses carry the exact envelope code from `docs/api.md`; the router maps
    the exception to `{"error": {"code": exc.code, ...}}` without re-interpreting.
    """

    code = "OVERPASS_FAILED"

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        # Technical detail kept for logs/tests, never shown to the user.
        self.reason = reason


class AreaTooLargeError(OverpassError):
    """The requested bbox is bigger than one intersection (docs/api.md)."""

    code = "AREA_TOO_LARGE"


class _AttemptError(Exception):
    """One failed mirror; `fetch_bbox_osm` fails over to the next one."""


def bbox_area_km2(bbox) -> float:
    """Approximate area of ``bbox`` in square kilometres.

    `bbox` is ``(min_lon, min_lat, max_lon, max_lat)``. The equirectangular
    approximation is accurate to well under a percent at intersection scale and
    needs no projection library; the guard only has to separate "a street
    corner" from "a whole district".
    """
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    lat_mid = (min_lat + max_lat) / 2.0
    width_km = (max_lon - min_lon) * _KM_PER_DEG_LON_AT_EQUATOR * _cos_deg(lat_mid)
    height_km = (max_lat - min_lat) * _KM_PER_DEG_LAT
    return abs(width_km * height_km)


def _cos_deg(degrees: float) -> float:
    """Cosine of an angle given in degrees (math.cos takes radians)."""
    return math.cos(math.radians(degrees))


def check_area(bbox) -> None:
    """Raise `AreaTooLargeError` unless `bbox` fits one intersection.

    Also refuses an inverted or zero-sized box loudly: that is a caller bug, not
    a small area, and must never produce a pointless Overpass request.
    """
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    if max_lon <= min_lon or max_lat <= min_lat:
        raise ValueError(
            "bbox must satisfy max_lon > min_lon and max_lat > min_lat; "
            f"got ({min_lon}, {min_lat}, {max_lon}, {max_lat})"
        )

    area = bbox_area_km2(bbox)
    if area > config.OVERPASS_MAX_AREA_KM2:
        raise AreaTooLargeError(
            f"the selected area is {area:.2f} km²; the maximum for one project "
            f"is {config.OVERPASS_MAX_AREA_KM2} km² — zoom in to one intersection "
            "and select a smaller box"
        )


def build_query(min_lon: float, min_lat: float, max_lon: float, max_lat: float) -> str:
    """Overpass QL for every highway way (and its nodes) inside the bbox."""
    # Overpass bbox order is (south, west, north, east) = (min_lat, min_lon,
    # max_lat, max_lon); the contract's BBox order is different on purpose.
    south, west, north, east = min_lat, min_lon, max_lat, max_lon
    # Server-side budget matches the socket timeout, so an abandoned mirror stops
    # working on our query at about the moment we stop waiting for it.
    tag = f"[out:xml][timeout:{int(config.OVERPASS_TIMEOUT_S)}]"
    return (
        f"{tag};"
        f'(way["highway"]({south},{west},{north},{east}););'
        "(._;>;);"
        "out meta;"
    )


def _fetch_once(url: str, query: str) -> str:
    """POST one query to ``url``; return the XML body or raise `_AttemptError`."""
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        method="POST",
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "application/xml",
            "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
        },
    )

    try:
        with urllib.request.urlopen(
            request, timeout=config.OVERPASS_TIMEOUT_S
        ) as response:
            body = response.read()
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        # HTTPError and socket timeouts both surface here (socket.timeout is an
        # OSError subclass); RemoteDisconnected is an HTTPException. This mirror
        # failed; the caller moves on to the next one.
        reason = getattr(exc, "reason", exc)
        raise _AttemptError(f"{type(exc).__name__}: {reason}") from exc

    text = body.decode("utf-8", errors="replace")
    if "<osm" not in text[:_XML_SNIFF_CHARS]:
        # A 200 response can still be an HTML error/queue page; importing that
        # would fail later in netconvert with a far more confusing message.
        raise _AttemptError("the server did not return OSM XML")
    return text


def fetch_bbox_osm(bbox) -> str:
    """Return OSM XML for ``bbox`` = ``(min_lon, min_lat, max_lon, max_lat)``.

    Tries each mirror in ``config.OVERPASS_MIRRORS`` once, in order. Raises
    `AreaTooLargeError` before any network access when the box is too big, and
    `OverpassError` with `FAILURE_MESSAGE` when every mirror fails. The success
    path returns the raw Overpass XML, which is written to
    ``<project>/osm/raw.osm.xml`` verbatim by the API.
    """
    min_lon, min_lat, max_lon, max_lat = (float(value) for value in bbox)
    check_area((min_lon, min_lat, max_lon, max_lat))
    query = build_query(min_lon, min_lat, max_lon, max_lat)

    reasons: list[str] = []
    for url in config.OVERPASS_MIRRORS:
        try:
            return _fetch_once(url, query)
        except _AttemptError as exc:
            reasons.append(f"{url}: {exc}")

    raise OverpassError(FAILURE_MESSAGE, reason="; ".join(reasons))
