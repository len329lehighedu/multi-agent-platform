"""Open a folder by clicking through this computer's folders."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from module_platform import folders
from module_platform.api import create_app

ROOT = Path(__file__).resolve().parents[1]


class FolderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows keeps the lock file of a platform that still runs
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home, self.modules = self.base / "home", self.base / "modules"
        module = self.home / "Documents" / "teaching" / "Gas_Laws"
        for folder in (module, self.home / "Desktop", self.home / "Library", self.home / ".ssh", self.home / "Documents" / "notes", self.modules / "SINDy"):
            folder.mkdir(parents=True)
        (module / "Gas_Laws.py").write_text("from bokeh.io import curdoc\ncurdoc().title = 'x'\n")
        (module / "flask_app.py").write_text("")
        (self.modules / "SINDy" / "flask_app.py").write_text("")
        (self.home / "Documents" / "letter.txt").write_text("private")
        patch = mock.patch.object(Path, "home", return_value=self.home)
        patch.start()
        self.addCleanup(patch.stop)
        self.client = create_app(ROOT, self.base / "data", modules_root=self.modules).test_client()

    def look(self, path="", status=200):
        response = self.client.get("/api/v1/folders", query_string={"path": str(path)})
        self.assertEqual(response.status_code, status, response.get_json())
        return response.get_json()

    def names(self, found):
        return [item["name"] for item in found["items"]]

    def test_walk_from_the_places_to_a_module_and_open_it(self):
        start = self.look()
        self.assertEqual((start["path"], self.names(start), start["items"][0]["module"]), (str(self.modules), ["SINDy"], True))
        places = {place["name"]: place["path"] for place in start["places"]}
        self.assertEqual(places["Documents"], str(self.home / "Documents"))
        self.assertNotIn("Downloads", places)  # not there on this computer

        documents = self.look(places["Documents"])
        self.assertEqual(self.names(documents), ["notes", "teaching"])  # folders only: no file is named
        teaching = self.look(documents["items"][1]["path"])
        self.assertEqual((teaching["parent"], teaching["items"][0]["module"], teaching["blocked"]), (str(self.home / "Documents"), True, None))
        chosen = teaching["items"][0]
        self.assertEqual(self.look(chosen["path"])["entry"], "Gas_Laws.py")

        project = self.client.post("/api/v1/projects", json={"name": "", "module_path": chosen["path"]})
        self.assertEqual((project.status_code, project.get_json()["name"]), (201, "Gas_Laws"))  # named after the folder on every system
        self.assertEqual(self.look(teaching["path"])["items"][0]["linked_project_id"], project.get_json()["id"])

    def test_home_shows_no_hidden_or_system_folder_and_cannot_be_the_module(self):
        home = self.look(self.home)
        self.assertNotIn(".ssh", self.names(home))
        self.assertEqual([n for n in self.names(home) if n in ("Desktop", "Documents")], ["Desktop", "Documents"])
        self.assertNotIn("Library", self.names(home))
        self.assertTrue(home["blocked"])

    def test_a_wrong_path_and_a_closed_folder_say_so_plainly(self):
        self.assertIn("there is no folder", self.look(self.base / "nowhere", 400)["error"]["message"])
        self.assertIn("whole path", self.look("Documents", 400)["error"]["message"])
        with mock.patch.object(folders.os, "scandir", side_effect=PermissionError):
            self.assertIn("does not let the platform look inside", self.look(self.home / "Desktop", 400)["error"]["message"])

    def test_another_computer_cannot_look(self):
        response = self.client.get("/api/v1/folders", environ_base={"REMOTE_ADDR": "192.168.1.20"})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn("items", response.get_json())


if __name__ == "__main__":
    unittest.main()
