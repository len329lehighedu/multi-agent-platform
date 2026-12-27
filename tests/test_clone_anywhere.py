"""The platform on a teammate's computer: any project name, macOS, Windows or Linux.

Windows and Linux branches are simulated here by patching; `.github/workflows/tests.yml` runs the suite on the real systems."""

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from urllib.parse import unquote

from module_platform.layout import entry_stem
from module_platform.preview import PreviewManager
from test_workflow import Helpers, Tweaked

APP = "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hi'))\n"


class NameTests(Helpers):
    def test_names_work_on_every_system(self):
        for name, stem in {"Gas Laws": "Gas_Laws", "Nhiệt động học": "Nhiet_dong_hoc", "Đạo hàm": "Dao_ham", "Éléments finis": "Elements_finis",
                           "熱力学": "module", "熱力学 PCA": "PCA", "3D plots": "m_3D_plots", "Con": "m_Con", "lpt1": "m_lpt1",
                           "lambda": "m_lambda", "x² + 1": "x2_1", "!!!": "module"}.items():
            self.assertEqual(entry_stem(name), stem)
            self.assertTrue(stem.isascii() and stem.isidentifier(), stem)
            self.assertEqual(entry_stem(stem), stem)  # the Builder is told the name from the folder, not from the project

    def test_a_project_with_a_vietnamese_name_previews_and_downloads(self):
        """2026-12-27: the download failed (a raw name in a header), and Bokeh answered 404 for the app."""
        client = self.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Nhiệt động học"}).get_json()
        module = Path(project["module_dir"])
        (module / f"{module.name}.py").write_text(APP, encoding="utf-8")
        info = client.post(f"/api/v1/projects/{project['id']}/preview").get_json()
        client.delete(f"/api/v1/projects/{project['id']}/preview")
        self.assertEqual(info["state"], "running", info)
        response = client.get(f"/api/v1/projects/{project['id']}/download")
        header = response.headers["Content-Disposition"]
        header.encode("ascii")
        self.assertIn('filename="Nhiet_dong_hoc.zip"', header)
        self.assertEqual(unquote(header.split("filename*=UTF-8''")[1]), "Nhiệt_động_học.zip")
        self.assertIn("Nhiet_dong_hoc/Nhiet_dong_hoc.py", zipfile.ZipFile(io.BytesIO(response.data)).namelist())

    def test_a_linked_module_bokeh_cannot_serve_says_what_to_rename(self):
        module = Path(tempfile.mkdtemp()) / "Mod"
        module.mkdir()
        (module / "Nhiệt.py").write_text(APP, encoding="utf-8")
        info = PreviewManager().start("p", module)
        self.assertEqual(info["state"], "failed")
        self.assertIn("for example to Nhiet.py", info["message"])


if __name__ == "__main__":
    unittest.main()
