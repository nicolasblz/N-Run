"""Municipal distances from local routes, preserving repeated passages."""

import json
import time
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from shapely import LineString, STRtree, make_valid
from shapely.geometry import shape, box, Point

from .classify_run import publication_lock
from .routes import distance, index
from .managed_files import atomic_json

MINIMUM_METRES = 200
VERSION = 1
DEPARTMENTS_URL = "https://raw.githubusercontent.com/gregoiredavid/france-geojson/master/departements.geojson"


def download(url):
    request = Request(
        url, headers={"User-Agent": "Run/3.3 (personal running dashboard)"}
    )
    with urlopen(request, timeout=90) as response:
        return json.load(response)


@lru_cache(maxsize=2)
def boundaries(folder, signature):
    features = []
    for path in sorted(Path(folder).glob("*.geojson")):
        for feature in json.loads(path.read_bytes())["features"]:
            props = feature["properties"]
            country = props.get("country", "FR")
            features.append(
                (
                    dict(
                        id=country + ":" + str(props["code"]),
                        city=props["nom"],
                        country=country,
                    ),
                    make_valid(shape(feature["geometry"])),
                )
            )
    features.sort(key=lambda f: f[0]["id"])
    return features, STRtree([f[1] for f in features])


def line_length(geometry):
    if geometry.geom_type in ("LineString", "LinearRing"):
        coordinates = list(geometry.coords)
        return sum(
            distance((a[1], a[0]), (b[1], b[0]))
            for a, b in zip(coordinates, coordinates[1:])
        )
    return (
        sum(line_length(g) for g in geometry.geoms) if hasattr(geometry, "geoms") else 0
    )


def intersect_route(segments, features, tree):
    totals = defaultdict(float)
    total = 0
    for points in segments:
        # Intersect every traversed edge separately: a whole-route union loses laps.
        for a, b in zip(points, points[1:]):
            edge = LineString([(a[1], a[0]), (b[1], b[0])])
            total += distance(a, b)
            remaining = edge
            for i in sorted(tree.query(edge)):
                city, polygon = features[i]
                if remaining.is_empty:
                    break
                clipped = remaining.intersection(polygon)
                length = line_length(clipped)
                if length:
                    totals[city["id"]] += length
                    # A shared municipal border is assigned once, deterministically.
                    remaining = remaining.difference(polygon)
    return dict(totals), total


def signature(folder):
    return sha256(
        b"".join(
            p.name.encode() + p.read_bytes() for p in sorted(folder.glob("*.geojson"))
        )
    ).hexdigest()


def french_boundaries(rows, folder):
    path = folder / "departments.json"
    if not path.exists() or not isinstance(json.loads(path.read_bytes()), dict):
        atomic_json(path, download(DEPARTMENTS_URL))
    data = json.loads(path.read_bytes())["features"]
    polygons = [shape(f["geometry"]) for f in data]
    tree = STRtree(polygons)
    needed = set()
    for row in rows:
        if row.get("bounds"):
            a, b = row["bounds"]
            needed.update(
                int(i)
                for i in tree.query(box(a[1], a[0], b[1], b[0]), predicate="intersects")
            )
    for i in sorted(needed):
        code = data[i]["properties"]["code"]
        path = folder / ("fr-" + code + ".geojson")
        if not path.exists():
            url = "https://geo.api.gouv.fr/communes?" + urlencode(
                dict(
                    codeDepartement=code,
                    fields="nom,code",
                    format="geojson",
                    geometry="contour",
                )
            )
            atomic_json(path, download(url))


def city_hint(title):
    """Recognize the same Garmin location prefixes as the training log."""
    prefix, separator, _ = (title or "").partition(" - ")
    for suffix in (" Course à pied", " Running"):
        if prefix.endswith(suffix):
            return prefix.removesuffix(suffix).strip()
    return prefix.strip() if separator else ""


def foreign_boundaries(root, rows, folder):
    """Fetch named municipal polygons only when France does not cover a route."""
    features, tree = boundaries(str(folder), signature(folder))
    registry = json.loads((root / ".run/garmin-sync.json").read_bytes()).get(
        "activities", {}
    )
    attempted_path = folder / "lookups.json"
    attempted = (
        json.loads(attempted_path.read_bytes()) if attempted_path.exists() else {}
    )
    for row in rows:
        bounds = row.get("bounds")
        if not bounds:
            continue
        a, b = bounds
        if len(tree.query(box(a[1], a[0], b[1], b[0]), predicate="intersects")):
            continue
        route = json.loads(
            (root / ".run/routes" / (row["key"] + ".json")).read_bytes()
        )
        first = route["detailed"][0][0]
        point = Point(first[1], first[0])
        if any(features[i][1].covers(point) for i in tree.query(point)):
            continue
        name = city_hint(registry.get(row["activity_id"], {}).get("title"))
        if not name or "query-v3:" + name in attempted:
            continue
        time.sleep(1.1)  # Respect Nominatim's one-request-per-second policy.
        config_path = root / "user/map-cities.json"
        config = json.loads(config_path.read_bytes()) if config_path.exists() else {}
        service = config.get("search_url", "https://nominatim.openstreetmap.org/search")
        url = (
            service
            + "?"
            + urlencode(
                dict(
                    q=name,
                    format="jsonv2",
                    polygon_geojson=1,
                    addressdetails=1,
                    limit=3,
                    featuretype="city",
                )
            )
        )
        try:
            results = download(url)
            if not any(
                r.get("geojson", {}).get("type") in ("Polygon", "MultiPolygon")
                for r in results
            ):
                municipality = next(
                    (
                        r.get("address", {}).get("municipality")
                        for r in results
                        if r.get("address", {}).get("municipality")
                    ),
                    None,
                )
                if municipality:
                    time.sleep(1.1)
                    results = download(
                        service
                        + "?"
                        + urlencode(
                            dict(
                                q=municipality.split(" / ")[0],
                                format="jsonv2",
                                polygon_geojson=1,
                                addressdetails=1,
                                limit=3,
                            )
                        )
                    )
            for result in results:
                geo = result.get("geojson", {})
                if geo.get("type") not in ("Polygon", "MultiPolygon") or not shape(
                    geo
                ).covers(point):
                    continue
                code = str(result["osm_type"]) + str(result["osm_id"])
                country = result.get("address", {}).get("country_code", "").upper()
                feature = dict(
                    type="Feature",
                    properties=dict(
                        nom=name, code=code, country=country
                    ),
                    geometry=geo,
                )
                atomic_json(
                    folder / (code + ".geojson"),
                    dict(type="FeatureCollection", features=[feature]),
                )
                break
            attempted["query-v3:" + name] = True
            atomic_json(attempted_path, attempted)
        except (OSError, ValueError):
            continue  # Retry transient failures on a later visit.


def ranking(root, start="", end=""):
    root = Path(root)
    rows = index(root, start, end)
    from .result_cache import cached_result, signature as file_signature

    workspace = root / ".run"
    folder = workspace / "boundaries"
    def key():
        return [rows, [(p.name, file_signature(p)) for p in sorted(folder.glob("*")) if p.is_file()]]
    cache_name = sha256(f"{start}:{end}".encode()).hexdigest()
    return cached_result(workspace / "city-rankings" / (cache_name + ".json"), key,
                         lambda: _ranking(root, rows), max_age=86400)


def _ranking(root, rows):
    workspace = root / ".run"
    with publication_lock(workspace / "cities.lock", timeout=120):
        folder = workspace / "boundaries"
        folder.mkdir(exist_ok=True)
        french_boundaries(rows, folder)
        foreign_boundaries(root, rows, folder)
        fingerprint = signature(folder)
        features, tree = boundaries(str(folder), fingerprint)
        names = {f[0]["id"]: f[0] for f in features}
        totals = defaultdict(float)
        counts = defaultdict(int)
        incomplete = 0
        for row in rows:
            if not row.get("bounds"):
                continue
            a, b = row["bounds"]
            nearby = sorted(tree.query(box(a[1], a[0], b[1], b[0])))
            local = sha256(
                b"".join(
                    features[i][0]["id"].encode() + features[i][1].wkb for i in nearby
                )
            ).hexdigest()
            key = sha256(f"{VERSION}:{local}:{row['key']}".encode()).hexdigest()
            path = workspace / "city-distances" / (key + ".json")
            if path.exists():
                result = json.loads(path.read_bytes())
            else:
                route = json.loads(
                    (workspace / "routes" / (row["key"] + ".json")).read_bytes()
                )
                distances, total = intersect_route(route["detailed"], features, tree)
                result = dict(distances=distances, total=total)
                atomic_json(path, result)
            if result["total"] - sum(result["distances"].values()) > MINIMUM_METRES:
                incomplete += 1
            for cid, metres in result["distances"].items():
                if metres >= MINIMUM_METRES:
                    totals[cid] += metres
                    counts[cid] += 1
        cities = [
            dict(names[cid], runs=counts[cid], distance_m=metres)
            for cid, metres in totals.items()
        ]
        cities.sort(key=lambda c: (-c["distance_m"], -c["runs"], c["city"], c["id"]))
        return dict(
            cities=cities, incomplete_routes=incomplete, minimum_metres=MINIMUM_METRES
        )
