"""The companion page's guards: localhost only, no traversal, same-origin writes, index-only opens, no CDN."""
import json
import re
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from jarvis.config import Settings
from jarvis.web.server import STATIC, Hub, make_handler


@pytest.fixture
def server(tmp_path, monkeypatch):
    import jarvis.config as config
    monkeypatch.setattr(config, "APP_SUPPORT", tmp_path / "appsupport")
    root = tmp_path / "company"
    root.mkdir()
    settings = Settings(root=root)
    settings.data_dir.mkdir(parents=True)
    hub = Hub(settings, mute=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(hub, port)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()


def call(url, method="GET", headers=None, body=None):
    request = urllib.request.Request(url, method=method, headers=headers or {}, data=json.dumps(body).encode() if body is not None else None)
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read()


def test_page_and_static(server):
    assert call(server + "/")[0] == 200
    assert call(server + "/static/app.js")[0] == 200


def test_no_traversal_or_company_files(server):
    for path in ("/static/../server.py", "/static/%2e%2e/server.py", "/static/../../../pyproject.toml", "/etc/passwd"):
        assert call(server + path)[0] == 404, path


def test_foreign_host_is_refused(server):
    assert call(server + "/api/status", headers={"Host": "evil.example.com"})[0] == 403


def test_writes_need_the_page_origin(server):
    assert call(server + "/api/open", "POST", {"Content-Type": "application/json"}, {"rel": "x"})[0] == 403
    assert call(server + "/api/open", "POST", {"Origin": "http://evil.example.com"}, {"rel": "x"})[0] == 403
    status, body = call(server + "/api/open", "POST", {"Origin": server, "Content-Type": "application/json"}, {"rel": "../../etc/passwd"})
    assert status == 400 and b"isn't in the index" in body


def test_page_loads_nothing_from_the_internet():
    """Everything the page needs is vendored (works with Wi-Fi off)."""
    for page in STATIC.rglob("*"):
        if page.suffix in (".html", ".css") or (page.suffix == ".js" and "vendor" not in page.parts):
            text = page.read_text()
            assert not re.search(r"""(src|href)\s*=\s*["']https?://|@import\s+url\(\s*["']?https?://|fetch\(\s*["']https?://""", text), page


def test_brain_and_voice_switches_are_validated(server):
    origin = {"Origin": server, "Content-Type": "application/json"}
    status, body = call(server + "/api/brain", "POST", origin, {"model": "some-model-from-the-internet"})
    assert status == 400 and b"isn't on this Mac's shelf" in body
    status, body = call(server + "/api/voice", "POST", origin, {"voice": "../../etc/passwd"})
    assert status == 400
    assert call(server + "/api/brain", "POST", {"Content-Type": "application/json"}, {"model": "gemma4:12b"})[0] == 403
    status, body = call(server + "/api/voice/preview", "POST", origin, {})
    assert b"muted" in body, "a muted server never plays a preview"


def test_pick_by_word_and_voice_accents(tmp_path):
    from jarvis.brain.shelf import describe_voice
    from jarvis.voice.tts import Voice
    assert describe_voice("bm_george") == "George · British male" and describe_voice("af_heart") == "Heart · American female"
    assert Voice(tmp_path, voice="bf_emma").lang == "b" and Voice(tmp_path, voice="am_adam").lang == "a"


def test_read_aloud_only_last_answer_files_and_passages_stay_server_side():
    hub = Hub.__new__(Hub)
    hub.readable = {}
    page = hub.for_page({"files": [{"n": 1, "rel": "a.md", "title": "A", "read": "The passage."}]})
    assert "read" not in page["files"][0], "the page gets links, not passages"
    hub.for_page(page)                                     # the same answer re-emitted without passages
    assert hub.readable == {"a.md": "From A. The passage."}


def test_read_is_guarded(server):
    origin = {"Origin": server, "Content-Type": "application/json"}
    status, body = call(server + "/api/read", "POST", origin, {"rel": "../../etc/passwd"})
    assert status == 400 and b"recent answers" in body
    assert call(server + "/api/read", "POST", {"Content-Type": "application/json"}, {"rel": "x"})[0] == 403
    status, body = call(server + "/api/read/stop", "POST", origin, {})
    assert status == 200


def test_overview_on_an_empty_folder(server):
    status, body = call(server + "/api/overview")
    data = json.loads(body)
    assert status == 200 and data["changes"] == []
    assert data["eye"]["unindexed"] == {"added": 0, "changed": 0, "removed": 0} and data["eye"]["indexed_at"] is None


def test_versions_waiting_for_review(tmp_path):
    from jarvis.overview import versions_to_review
    settings = Settings(root=tmp_path)
    (settings.jarvis_dir / "versions").mkdir(parents=True)
    (settings.jarvis_dir / "versions" / "proposal.yaml").write_text(
        "families:\n- {id: a, action: review}\n- {id: b, action: accept}\n- {id: c}\n")
    assert versions_to_review(settings) == 2
