"""Offline checks for how the Intune deployment tools talk to Microsoft Graph."""
import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "Intune" / "tools"))

import deploy_remediations  # noqa: E402
import deploy_win32_app  # noqa: E402

GRAPH = "https://graph.microsoft.com/beta/"
SCRIPTS = "deviceManagement/deviceHealthScripts"
APPS = "deviceAppManagement/mobileApps"
MANIFEST = ROOT / "Intune" / "Win32Apps" / "CloudflareOneClient" / "app.json"


class FakeGraph:
    """Answers urlopen from (method, path without query) and records each request."""

    def __init__(self, answers):
        self.answers = {key: list(value) for key, value in answers.items()}
        self.requests = []

    def __call__(self, request, timeout=None):
        path = request.full_url.removeprefix(GRAPH)
        key = (request.get_method(), path if "skiptoken" in path else path.split("?")[0])
        self.requests.append(key)
        queue = self.answers.get(key, [{}])
        answer = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(answer, int):
            headers = Message()
            headers["Retry-After"] = "7"
            raise urllib.error.HTTPError(request.full_url, answer, "error", headers, io.BytesIO(b"{}"))
        return contextlib.closing(io.BytesIO(json.dumps(answer).encode()))


class DeployToolsTest(unittest.TestCase):
    def run_main(self, main, args, answers):
        fake, out = FakeGraph(answers), io.StringIO()
        with mock.patch("urllib.request.urlopen", fake), mock.patch("time.sleep") as sleep, \
                mock.patch.dict(os.environ, {"GRAPH_ACCESS_TOKEN": "stub"}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            try:
                code = main(args)
            except SystemExit as stop:
                code = stop.code
        return code, fake.requests, out.getvalue(), [c.args[0] for c in sleep.call_args_list]

    def remediation(self, answers, only=None):
        return self.run_main(deploy_remediations.main, ["--group-id", "g", "--only", only or self.first()["folder"]], answers)

    @staticmethod
    def first():
        return deploy_remediations.load_manifest(deploy_remediations.ROOT / "remediations.json")[0]

    def test_an_unknown_folder_is_an_error(self):
        code, requests, _, _ = self.remediation({}, only="NoSuchFolder")
        self.assertNotEqual(code, 0)
        self.assertEqual(requests, [])

    def test_an_existing_script_on_the_second_page_is_updated(self):
        code, requests, _, _ = self.remediation({
            ("GET", SCRIPTS): [{"value": [], "@odata.nextLink": f"{GRAPH}{SCRIPTS}?$skiptoken=2"}],
            ("GET", f"{SCRIPTS}?$skiptoken=2"): [{"value": [{"id": "old", "displayName": self.first()["displayName"]}]}],
            ("GET", f"{SCRIPTS}/old/assignments"): [{"value": []}],
        })
        self.assertEqual(code, 0)
        self.assertIn(("PATCH", f"{SCRIPTS}/old"), requests)
        self.assertNotIn(("POST", SCRIPTS), requests)

    def test_a_throttled_request_waits_as_told(self):
        code, requests, _, sleeps = self.remediation({
            ("GET", SCRIPTS): [429, {"value": []}],
            ("POST", SCRIPTS): [429, {"id": "new"}],
        })
        self.assertEqual((code, sleeps), (0, [7, 7]))
        self.assertEqual(requests.count(("POST", SCRIPTS)), 2)

    def test_a_write_is_not_repeated_after_503(self):
        with self.assertRaises(RuntimeError):
            self.remediation({("GET", SCRIPTS): [{"value": []}], ("POST", SCRIPTS): [503]})

    def test_replaced_assignments_are_printed_before_they_are_replaced(self):
        code, requests, out, _ = self.remediation({
            ("GET", SCRIPTS): [{"value": [{"id": "old", "displayName": self.first()["displayName"]}]}],
            ("GET", f"{SCRIPTS}/old/assignments"): [{"value": [{"target": {"groupId": "previous-group"}}]}],
        })
        self.assertEqual(code, 0)
        self.assertIn("previous-group", out)
        self.assertLess(requests.index(("GET", f"{SCRIPTS}/old/assignments")),
                        requests.index(("POST", f"{SCRIPTS}/old/assign")))

    def test_a_next_link_outside_graph_never_gets_the_token(self):
        with self.assertRaises(ValueError):
            self.remediation({("GET", SCRIPTS): [{"value": [], "@odata.nextLink": "https://example.com/x"}]})

    def test_win32_app_reads_all_pages_and_prints_replaced_assignments(self):
        name = json.loads(MANIFEST.read_text(encoding="utf-8"))["displayName"]
        app = {"id": "app", "displayName": name, "@odata.type": "#microsoft.graph.win32LobApp"}
        base = f"{APPS}/app/microsoft.graph.win32LobApp/contentVersions"
        answers = {
            ("GET", APPS): [{"value": [], "@odata.nextLink": f"{GRAPH}{APPS}?$skiptoken=2"}],
            ("GET", f"{APPS}?$skiptoken=2"): [{"value": [app]}],
            ("GET", f"{APPS}/app/assignments"): [{"value": [{"target": {"groupId": "previous-group"}}]}],
            ("POST", base): [{"id": "1"}],
            ("POST", f"{base}/1/files"): [{"id": "f"}],
            ("GET", f"{base}/1/files/f"): [
                {"uploadState": "azureStorageUriRequestSuccess", "azureStorageUri": "https://example.com/?sas"},
                {"uploadState": "commitFileSuccess"}],
        }
        manifest = deploy_win32_app.load_manifest(MANIFEST)
        with mock.patch.object(deploy_win32_app, "download", return_value=b"x"), \
                mock.patch.object(deploy_win32_app, "put_blob"), \
                mock.patch.object(deploy_win32_app, "load_manifest", return_value={
                    **manifest, "installer": {**manifest["installer"],
                                              "sha256": "2d711642b726b04401627ca9fbac32f5c8530fb1903cc4db02258717921a4881"}}):
            code, requests, out, _ = self.run_main(
                deploy_win32_app.main, [str(MANIFEST), "--group-id", "g", "--param", "ORGANIZATION=x"], answers)
        self.assertEqual(code, 0)
        self.assertIn(("PATCH", f"{APPS}/app"), requests)
        self.assertIn("previous-group", out)


if __name__ == "__main__":
    unittest.main()
