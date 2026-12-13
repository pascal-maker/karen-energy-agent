"""/llms.txt and /about: what Karen does, readable by AI agents without JavaScript."""

import re

from fastapi.testclient import TestClient


def _client(monkeypatch) -> TestClient:
    import energy_voice_app

    monkeypatch.setenv("SPACE_HOST", "karen.example.hf.space")
    return TestClient(energy_voice_app.api_app)


def test_llms_txt_is_plain_text_with_the_api(monkeypatch) -> None:
    reply = _client(monkeypatch).get("/llms.txt")
    assert reply.status_code == 200
    assert reply.headers["content-type"].startswith("text/plain")
    text = reply.text
    assert text.startswith("# Karen, Belgian energy assistant\n\n> ")
    assert "https://karen.example.hf.space/openapi.json" in text
    assert "`POST https://karen.example.hf.space/api/upload`" in text
    assert "https://www.vtest.be/" in text


def test_about_page_needs_no_javascript(monkeypatch) -> None:
    reply = _client(monkeypatch).get("/about")
    assert reply.status_code == 200
    assert reply.headers["content-type"].startswith("text/html")
    html = reply.text
    assert "<script" not in html
    assert "<title>Karen, Belgian energy assistant</title>" in html
    assert 'href="https://karen.example.hf.space/llms.txt"' in html
    assert "/api/contract-check" in html


def test_pages_only_name_endpoints_that_exist() -> None:
    import energy_voice_app
    from luminus_harness import agent_pages

    routes = {(method, route.path) for route in energy_voice_app.api_app.routes for method in getattr(route, "methods", ())}
    for method, path, _ in agent_pages.ENDPOINTS:
        assert (method, path) in routes, f"{method} {path} is described but not served"


def test_pages_hold_no_personal_data(monkeypatch) -> None:
    client = _client(monkeypatch)
    for path in ("/llms.txt", "/about"):
        text = client.get(path).text
        assert not re.search(r"@\w+\.\w+|BE\d{2}\s?\d{4}|5414\d{14}", text)
