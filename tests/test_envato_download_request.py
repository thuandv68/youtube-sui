"""Chan hoi quy cho loi treo o buoc download Envato.

Loi that: trong `_try_start_accelerated_download` co dong `download_url = download_url(...)`
-> Python coi `download_url` la bien local nen goi truoc khi gan se raise
UnboundLocalError. Loi nay xay ra trong Qt slot nen bi nuot im lang, khien row dung
mai o trang thai "dang cho file tai ve" (khong log, khong timeout ro rang).
"""

from __future__ import annotations

import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from features.footage.domain.models import StockCandidate
from features.footage.application.download_runner import DownloadRunner


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeSignal:
    def connect(self, slot) -> None:
        return None


class FakeProfile:
    def __init__(self) -> None:
        self.downloadRequested = FakeSignal()

    def httpUserAgent(self) -> str:
        return "TestAgent/1.0"


class FakeBrowser:
    def __init__(self) -> None:
        self.load_finished = FakeSignal()
        self.profile = FakeProfile()
        self.loaded_urls: list[str] = []

    def load_url(self, url: str) -> None:
        self.loaded_urls.append(url)


class FakeUrl:
    def __init__(self, value: str) -> None:
        self._value = value

    def toString(self) -> str:
        return self._value


class FakeDownload:
    """Bat chuoc QWebEngineDownloadRequest du de di qua luong xu ly."""

    def __init__(self, url: str = "https://cdn.envato.com/file.zip") -> None:
        self._url = url
        self.accepted = False
        self.directory = ""
        self.filename = ""
        self.isFinishedChanged = FakeSignal()

    def url(self) -> FakeUrl:
        return FakeUrl(self._url)

    def suggestedFileName(self) -> str:
        return "tiger-on-a-walk.zip"

    def setDownloadDirectory(self, value: str) -> None:
        self.directory = value

    def setDownloadFileName(self, value: str) -> None:
        self.filename = value

    def accept(self) -> None:
        self.accepted = True

    def isFinished(self) -> bool:
        return False


def make_envato_candidate() -> StockCandidate:
    return StockCandidate(
        candidate_id="envato_1",
        source_row_id="row_1",
        source_row_number=2,
        beat_id="B001",
        main_idea="",
        visual_query="helicopter over farm",
        avoid="",
        search_query="helicopter over farm",
        title="Aerial View of Helicopter",
        item_url="https://elements.envato.com/aerial-view-ABC123",
        item_type="stock-video",
        provider="envato",
        raw_metadata={"provider": "envato"},
    )


class EnvatoDownloadRequestTests(unittest.TestCase):
    def setUp(self) -> None:
        # Thu muc tam: tuyet doi khong ghi vao data/ that cua nguoi dung.
        self.tmp = tempfile.TemporaryDirectory()
        self.runner = DownloadRunner(FakeBrowser())
        self.runner.running = True
        self.runner._waiting_for_download = True
        self.runner._active_candidate = make_envato_candidate()
        self.runner.output_dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_download_request_reaches_an_engine(self) -> None:
        """Phai chuyen sang aria2c hoac built-in, khong duoc raise/lang im."""
        download = FakeDownload()
        with patch.object(self.runner, "_try_start_accelerated_download", return_value=True) as fake_aria:
            self.runner._handle_download_requested(download)
        fake_aria.assert_called_once()

    def test_reads_download_url_without_unbound_local_error(self) -> None:
        """Goi truc tiep ham tung bi loi shadow ten bien."""
        download = FakeDownload()
        # aria2c co the khong co san tren may CI -> chi can KHONG raise la du.
        try:
            self.runner._try_start_accelerated_download(download, "B001-tiger.zip")
        except UnboundLocalError as exc:  # pragma: no cover
            self.fail(f"shadow ten bien lam vo luong download Envato: {exc}")

    def test_falls_back_to_builtin_when_aria2c_unavailable(self) -> None:
        download = FakeDownload()
        with patch.object(self.runner, "_try_start_accelerated_download", return_value=False):
            self.runner._handle_download_requested(download)
        self.assertTrue(download.accepted, "phai accept download built-in de file thuc su tai ve")
        self.assertEqual(download.filename, "B001-tiger-on-a-walk.zip")


class NoImportShadowingTests(unittest.TestCase):
    """Quet toan bo source: khong duoc vua import mot ten vua gan lai ten do roi goi."""

    def test_no_module_function_is_shadowed_by_local_variable(self) -> None:
        problems: list[str] = []
        for path in PROJECT_ROOT.rglob("*.py"):
            if any(part in {"__pycache__", ".venv", "venv", "build", "dist"} for part in path.parts):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            imported = {
                alias.asname or alias.name
                for node in ast.walk(tree)
                if isinstance(node, ast.ImportFrom)
                for alias in node.names
            }
            for fn in ast.walk(tree):
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                assigned = {
                    node.id
                    for node in ast.walk(fn)
                    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                }
                arg_names = {arg.arg for arg in fn.args.args + fn.args.kwonlyargs}
                for name in (imported & assigned) - arg_names:
                    called = any(
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                        and node.func.id == name
                        for node in ast.walk(fn)
                    )
                    if called:
                        problems.append(f"{path.relative_to(PROJECT_ROOT)}::{fn.name}() -> '{name}'")

        self.assertEqual(problems, [], "ten import bi bien local che khuat roi van goi -> UnboundLocalError")


if __name__ == "__main__":
    unittest.main()
