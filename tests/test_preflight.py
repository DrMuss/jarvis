"""The preflight must fail loudly when something is wrong (on a throwaway folder; brain checks are real)."""
import pytest

from jarvis.config import Settings
from jarvis.preflight import FAIL, PASS, Preflight


@pytest.fixture
def settings(tmp_path, monkeypatch):
    import jarvis.config as config
    monkeypatch.setattr(config, "APP_SUPPORT", tmp_path / "appsupport")
    root = tmp_path / "company"
    (root / "Legal").mkdir(parents=True)
    (root / "Legal/note.md").write_text("# Note\n\nNothing indexed yet.\n")
    s = Settings(root=root)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s


def results(pf: Preflight) -> dict[str, str]:
    return {r.name: r.status for r in pf.results}


def test_empty_index_fails_and_exits_nonzero(settings):
    pf = Preflight(settings, quick=True, printer=lambda *_: None)
    assert pf.run() == 1
    assert results(pf)["Index exists and is current"] == FAIL


def test_security_folder_inside_root_fails(settings):
    (settings.root / "Admin/_SECURITY-DO-NOT-SHARE").mkdir(parents=True)
    pf = Preflight(settings, quick=True, printer=lambda *_: None)
    pf.check("Forbidden folders are outside the searched folder", pf.forbidden)
    assert results(pf)["Forbidden folders are outside the searched folder"] == FAIL


def test_remote_brain_endpoint_fails(settings, monkeypatch):
    pf = Preflight(settings, quick=True, printer=lambda *_: None)
    monkeypatch.setenv("OLLAMA_HOST", "https://brain.example.com:11434")
    pf.check("Brain endpoint is this machine", pf.local_endpoint)
    monkeypatch.setenv("OLLAMA_HOST", "http://127.0.0.1:11434")
    pf.check("Brain endpoint is this machine (local)", pf.local_endpoint)
    statuses = [r.status for r in pf.results]
    assert statuses == [FAIL, PASS]
