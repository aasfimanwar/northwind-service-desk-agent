from pathlib import Path
from typing import Any, cast

from fastapi.testclient import TestClient

from northwind_agent.web.app import create_app
from northwind_agent.web.service import DeskService


def test_serves_the_built_ui_with_the_security_headers(tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (tmp_path / "index-abc.js").write_text("1;", encoding="utf-8")
    client = TestClient(create_app(cast(DeskService, cast(Any, None)), {}, dist=tmp_path))
    for path in ("/", "/approver"):
        assert "id=root" in client.get(path).text
    script = client.get("/ui/index-abc.js")
    assert script.headers["content-type"].startswith("text/javascript")
    assert "script-src 'self'" in script.headers["content-security-policy"]
    assert client.get("/ui/index.html").status_code == 404
    assert client.get("/ui/missing.js").status_code == 404
