"""Real HTTP tests for the routes page, with an invented watch and coordinates."""

import http.client
import json
import os
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from fake import RouteWatch
from test_routes import FOLDERS

from nanuk_sync import cli, i18n, routes, settings, web
from nanuk_sync.device import Port
from nanuk_sync.routes import Point, Route
from nanuk_sync.web import App, make_server

NOW = datetime(2026, 5, 4, 12, 30, tzinfo=UTC)
GPX = """<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1">
<trk><name>File name</name><trkseg>
<trkpt lat="0.0" lon="-30.0"><ele>100</ele></trkpt>
<trkpt lat="0.0" lon="-29.999"><ele>110</ele></trkpt>
</trkseg></trk></gpx>
"""


def make_route(name="Atlantic", route_id=0x40000001):
    points = [Point(0.0, -30.0, 100.0, 0.0), Point(0.0, -29.999, 110.0, 60.0)]
    return Route(name, points, 123.5, route_id=route_id)


class WebRoutesTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.enterContext(mock.patch.dict(os.environ, XDG_STATE_HOME=str(self.dir / "state")))
        i18n.use("en")
        self.fake = RouteWatch(folders=FOLDERS)
        self.addCleanup(self.fake.close)
        self.ports = [Port(self.fake.path, "Fake", "AAA")]
        self.enterContext(mock.patch.object(cli, "find_ports", lambda: list(self.ports)))
        self.app = App(self.dir)
        self.addCleanup(self.app.stop)
        self.server = make_server(self.app, 0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.cookie = f"nanuk-sync-{self.server.server_port}={self.app.token}"

    def request(self, method, path, body=None, **headers):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        self.addCleanup(connection.close)
        connection.request(method, path, body, {"Cookie": self.cookie, **headers})
        response = connection.getresponse()
        return response, response.read()

    def post(self, path, value):
        response, body = self.request("POST", path, json.dumps(value), **{"Content-Type": "application/json"})
        return response.status, json.loads(body)

    def get(self, path):
        response, body = self.request("GET", path)
        return response.status, json.loads(body)

    def watch_route(self, number, route):
        path = f"/U/0/ROUTES/{number}/PROUTE.BPB"
        self.fake.files[path] = routes.encode_proute(route, route.route_id, NOW)
        self.fake.folders.add(f"/U/0/ROUTES/{number}/")

    def copy_route(self, number, route):
        path = self.dir / f"AAA/U/0/ROUTES/{number}/PROUTE.BPB"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(routes.encode_proute(route, route.route_id, NOW))
        return path

    def test_list_live(self):
        self.watch_route(2, make_route())
        status, found = self.get("/api/AAA/routes")
        self.assertEqual(status, 200)
        self.assertTrue(found["live"])
        self.assertTrue(found["supported"])
        self.assertIsNone(found["date"])
        (item,) = found["items"]
        self.assertEqual((item["number"], item["route_id"], item["name"]), (2, 0x40000001, "Atlantic"))
        self.assertEqual((item["count"], item["climb"]), (2, 10.0))
        self.assertAlmostEqual(item["length"], 123.5, delta=0.01)
        self.assertEqual(len(item["points"]), 2)

    def test_list_from_copy_when_unplugged(self):
        self.copy_route(4, make_route("Copied", 0x40000004))
        (self.dir / "AAA/settled.json").write_bytes(b"{}\n")
        self.ports.clear()
        with mock.patch.object(self.app, "quiet", side_effect=AssertionError("took the device lock")):
            status, found = self.get("/api/AAA/routes")
        self.assertEqual(status, 200)
        self.assertFalse(found["live"])
        self.assertTrue(found["supported"])
        self.assertIsNotNone(found["date"])
        self.assertEqual([item["name"] for item in found["items"]], ["Copied"])

    def test_without_routes_folder(self):
        self.fake.folders.remove("/U/0/ROUTES/")
        status, live = self.get("/api/AAA/routes")
        self.assertEqual(status, 200)
        self.assertTrue(live["live"])
        self.assertFalse(live["supported"])
        self.assertEqual(live["items"], [])
        self.ports.clear()
        status, copied = self.get("/api/AAA/routes")
        self.assertEqual(status, 200)
        self.assertFalse(copied["live"])
        self.assertFalse(copied["supported"])
        self.assertEqual(copied["items"], [])

    def test_other_route_errors_are_not_hidden(self):
        with mock.patch.object(routes, "list_routes", side_effect=routes.RouteError("damaged route")):
            status, answer = self.get("/api/AAA/routes")
        self.assertEqual((status, answer), (400, {"error": "damaged route"}))

    def test_preview_writes_nothing_and_needs_no_watch(self):
        rows = "".join(
            f'<trkpt lat="0.0" lon="{-30 + i * 0.25:.2f}"><ele>{100 + i % 2}</ele></trkpt>' for i in range(600)
        )
        gpx = f'<gpx version="1.1"><trk><name>Preview</name><trkseg>{rows}</trkseg></trk></gpx>'
        before = dict(self.fake.files)
        self.ports.clear()
        with mock.patch.object(web, "JSON_MAX", 16):
            status, found = self.post("/api/AAA/routes/preview", {"gpx": gpx, "name": None})
        self.assertEqual(status, 200)
        self.assertEqual((found["name"], found["count"], found["original"]), ("Preview", 2, 600))
        self.assertIsNone(found["number"])
        self.assertIsNone(found["route_id"])
        self.assertEqual(found["points"], [[0.0, -30.0, 100.0], [0.0, 119.75, 101.0]])
        self.assertEqual(self.fake.files, before)
        self.assertEqual(self.fake.writes, [])
        self.assertFalse((self.dir / "AAA").exists())

    def test_add_then_list(self):
        status, added = self.post("/api/AAA/routes", {"gpx": GPX, "name": "Added"})
        self.assertEqual(status, 200)
        self.assertEqual((added["number"], added["name"], added["count"]), (0, "Added", 2))
        self.assertIsInstance(added["route_id"], int)
        self.assertIn("/U/0/ROUTES/0/PROUTE.BPB", self.fake.files)
        status, found = self.get("/api/AAA/routes")
        self.assertEqual(status, 200)
        (item,) = found["items"]
        for key in ("number", "route_id", "name", "count", "climb"):
            self.assertEqual(item[key], added[key])
        self.assertAlmostEqual(item["length"], added["length"], delta=0.01)
        self.assertEqual(len(item["points"]), 2)

    def test_add_refused_when_unplugged(self):
        self.ports.clear()
        before = dict(self.fake.files)
        status, answer = self.post("/api/AAA/routes", {"gpx": GPX, "name": None})
        self.assertEqual(status, 503)
        self.assertIn("error", answer)
        self.assertEqual(self.fake.files, before)
        self.assertEqual(self.fake.writes, [])

    def test_remove_checks_route_id_then_removes(self):
        route = make_route("Remove", 0x40000123)
        self.watch_route(3, route)
        path = "/U/0/ROUTES/3/PROUTE.BPB"
        status, answer = self.post("/api/AAA/routes/3/remove", {"route_id": route.route_id + 1})
        self.assertEqual(status, 400)
        self.assertEqual(answer, {"error": i18n.t("error.route_changed")})
        self.assertIn(path, self.fake.files)
        self.assertFalse(settings.backup_dir().exists())
        status, answer = self.post("/api/AAA/routes/3/remove", {"route_id": route.route_id})
        self.assertEqual(status, 200)
        self.assertEqual((answer["removed"], answer["name"]), (3, "Remove"))
        self.assertTrue(answer["backup"].endswith("nanuk-sync/backups"))
        self.assertNotIn(path, self.fake.files)
        self.assertEqual(len(list(settings.backup_dir().iterdir())), 1)

    def test_remove_an_absent_number(self):
        status, answer = self.post("/api/AAA/routes/9/remove", {"route_id": 0x40000001})
        self.assertEqual(status, 400)
        self.assertEqual(answer, {"error": i18n.t("error.no_route", n=9)})

    def test_export_live_copied_and_absent(self):
        self.watch_route(1, make_route("Live", 0x40000001))
        self.copy_route(2, make_route("Copied", 0x40000002))
        response, body = self.request("GET", "/export/AAA/route-1.gpx")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "application/xml")
        self.assertEqual(response.getheader("Content-Disposition"), 'attachment; filename="route-1.gpx"')
        self.assertIn(b"Live", body)
        self.assertEqual(self.request("GET", "/export/AAA/route-2.gpx")[0].status, 404)
        self.ports.clear()
        response, body = self.request("GET", "/export/AAA/route-2.gpx")
        self.assertEqual(response.status, 200)
        self.assertIn(b"Copied", body)
        self.assertEqual(self.request("GET", "/export/AAA/route-9.gpx")[0].status, 404)

    def test_bad_bodies_are_400(self):
        bodies = (
            None,
            [],
            "text",
            {},
            {"gpx": GPX},
            {"name": None},
            {"gpx": 1, "name": None},
            {"gpx": GPX, "name": 1},
            {"gpx": GPX, "name": None, "extra": True},
        )
        for path in ("/api/AAA/routes/preview", "/api/AAA/routes"):
            for body in bodies:
                with self.subTest(path=path, body=body):
                    status, answer = self.post(path, body)
                    self.assertEqual((status, answer), (400, {"error": i18n.t("error.request")}))
        for body in (None, [], {}, {"route_id": True}, {"route_id": 1.0}, {"route_id": "1"}):
            with self.subTest(remove=body):
                status, answer = self.post("/api/AAA/routes/0/remove", body)
                self.assertEqual((status, answer), (400, {"error": i18n.t("error.request")}))
        status, answer = self.post("/api/AAA/routes/0/remove", {"route_id": 1, "extra": 0})
        self.assertEqual((status, answer), (400, {"error": i18n.t("error.request")}))
        self.assertEqual(self.fake.writes, [])

    def test_gpx_body_over_the_limit_is_413_without_reading_it(self):
        with mock.patch.object(routes, "MAX_GPX", 32):
            for path in ("/api/AAA/routes/preview", "/api/AAA/routes"):
                with self.subTest(path=path):
                    response, body = self.request(
                        "POST",
                        path,
                        None,
                        **{"Content-Type": "application/json", "Content-Length": "65"},
                    )
                    self.assertEqual(response.status, 413)
                    self.assertEqual(json.loads(body), {"error": i18n.t("error.gpx_too_large")})
        self.assertEqual(self.fake.writes, [])

    def test_the_small_json_limit_still_holds_on_settings(self):
        with mock.patch.object(web, "JSON_MAX", 16):
            status, answer = self.post("/api/AAA/settings", {"weight": "80", "alarm.time": "07:15"})
        self.assertEqual((status, answer), (400, {"error": i18n.t("error.request")}))

    def test_token_and_content_type_are_checked_before_the_gpx_limit(self):
        with mock.patch.object(routes, "MAX_GPX", 8):
            response, body = self.request(
                "POST",
                "/api/AAA/routes/preview",
                None,
                Cookie="",
                **{"Content-Type": "application/json", "Content-Length": "999"},
            )
            self.assertEqual(response.status, 403)
            self.assertEqual(json.loads(body), {"error": i18n.t("error.token")})
            response, body = self.request(
                "POST",
                "/api/AAA/routes/preview",
                None,
                **{"Content-Type": "text/plain", "Content-Length": "999"},
            )
            self.assertEqual(response.status, 415)
            self.assertEqual(json.loads(body), {"error": i18n.t("error.request")})


if __name__ == "__main__":
    unittest.main()
