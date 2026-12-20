import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from shapely import Polygon, STRtree

from run.cities import city_hint, intersect_route, ranking
from run.routes import distance
from run.managed_files import atomic_json


class CityTests(unittest.TestCase):
    def test_city_hint_requires_a_recognized_prefix(self):
        for title in (None, "", "Evening workout"):
            self.assertEqual(city_hint(title), "")
        for title in ("Québec Course à pied", "Québec Running", "Québec - Easy"):
            self.assertEqual(city_hint(title), "Québec")

    def test_crossing_city_without_start_and_preserving_repeated_passages(self):
        polygons = [
            Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
            Polygon([(1, 0), (2, 0), (2, 1), (1, 1)]),
        ]
        features = [(dict(id="a"), polygons[0]), (dict(id="b"), polygons[1])]
        route = [[[0.5, 0.5], [0.5, 1.5], [0.5, 0.5], [0.5, 1.5]]]
        totals, total = intersect_route(route, features, STRtree(polygons))
        self.assertAlmostEqual(totals["a"], totals["b"], places=5)
        self.assertAlmostEqual(sum(totals.values()), total, delta=2)
        self.assertGreater(totals["b"], distance((0.5, 1), (0.5, 1.5)) * 2.9)

    def test_holes_gaps_and_shared_border_are_not_double_counted(self):
        a = Polygon([(0, 0), (1, 0), (1, 1), (0, 1)])
        b = Polygon([(1, 0), (2, 0), (2, 1), (1, 1)])
        features = [(dict(id="a"), a), (dict(id="b"), b)]
        values, total = intersect_route(
            [[[0.1, 1], [0.9, 1]]], features, STRtree([a, b])
        )
        self.assertAlmostEqual(sum(values.values()), total, places=6)
        hole = Polygon(
            [(0, 0), (3, 0), (3, 3), (0, 3)], holes=[[(1, 1), (2, 1), (2, 2), (1, 2)]]
        )
        values, total = intersect_route(
            [[[1.5, 0], [1.5, 3]]], [(dict(id="hole"), hole)], STRtree([hole])
        )
        self.assertAlmostEqual(values["hole"] / total, 2 / 3, places=4)
        self.assertEqual(
            intersect_route([[[0, 0]], [[1, 1]]], features, STRtree([a, b])), ({}, 0)
        )

    def test_threshold_filters_caching_and_one_count_per_run(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            work = root / ".run"
            work.mkdir()
            boundary = dict(
                type="FeatureCollection",
                features=[
                    dict(
                        type="Feature",
                        properties=dict(nom="Test", code="1"),
                        geometry=dict(
                            type="Polygon",
                            coordinates=[[[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]],
                        ),
                    )
                ],
            )
            atomic_json(work / "boundaries/fr-test.geojson", boundary)
            atomic_json(
                work / "routes/key.json",
                dict(detailed=[[[0.5, 0.5], [0.5, 0.503], [0.5, 0.5]]]),
            )
            atomic_json(
                work / "routes/short.json", dict(detailed=[[[0.5, 0.5], [0.5, 0.5001]]])
            )
            rows = [
                dict(key="key", bounds=[[0.5, 0.5], [0.5, 0.503]]),
                dict(key="short", bounds=[[0.5, 0.5], [0.5, 0.5001]]),
            ]
            with (
                patch("run.cities.index", return_value=rows) as idx,
                patch("run.cities.french_boundaries"),
                patch("run.cities.foreign_boundaries"),
            ):
                first = ranking(root, "2026-01-01", "2026-01-31")
                self.assertEqual(first["cities"][0]["runs"], 1)
                idx.assert_called_with(root, "2026-01-01", "2026-01-31")
                with patch("run.cities._ranking", side_effect=AssertionError("reuse final ranking")):
                    self.assertEqual(ranking(root, "2026-01-01", "2026-01-31"), first)
                with patch(
                    "run.cities.intersect_route",
                    side_effect=AssertionError("must use cache"),
                ):
                    self.assertEqual(ranking(root), first)
