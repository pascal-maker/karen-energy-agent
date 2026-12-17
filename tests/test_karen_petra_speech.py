"""Public Petra playback must never receive text from a PDF session."""

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from luminus_harness.knowledge import KnowledgeChunk


def test_public_answer_can_be_spoken_after_text_is_returned(monkeypatch) -> None:
    import energy_voice_app as app

    async def public_answer(*_args):
        return {"answer": "De voorschotten worden op de afrekening verrekend.", "sources": []}

    spoken = []
    monkeypatch.setattr(app, "answer_energy_question", public_answer)
    monkeypatch.setattr(app, "synthesize_petra", lambda text: spoken.append(text) or b"RIFF0000WAVE")
    with TestClient(app.api_app) as client:
        answer = client.post("/api/answer", json={"question": "Wat zijn voorschotten?"})
        assert answer.status_code == 200
        assert spoken == []
        token = answer.json()["petra_speech_token"]

        audio = client.post("/api/petra-speech", json={"token": token})
        assert audio.status_code == 200
        assert audio.headers["content-type"] == "audio/wav"
        assert audio.headers["cache-control"] == "no-store"
        assert spoken == [answer.json()["answer"]]


def test_pdf_answer_never_receives_petra_token(monkeypatch) -> None:
    import energy_voice_app as app

    monkeypatch.setattr(
        app, "answer_uploaded_pdf_question",
        lambda *_args: {"answer": "Je factuur toont een persoonlijk bedrag.", "sources": []},
    )
    session_id = app._store_upload_session(
        [KnowledgeChunk(text="Privéfactuur", page=1, urls=(), source="factuur.pdf")],
        {}, "factuur.pdf",
    )
    with TestClient(app.api_app) as client:
        answer = client.post(
            "/api/answer",
            json={"question": "Wat staat op mijn factuur?", "session_id": session_id},
        )
    assert answer.status_code == 200
    assert answer.json()["processing"] == "local-only"
    assert "petra_speech_token" not in answer.json()
    app._upload_sessions.pop(session_id, None)


def test_petra_service_failure_does_not_expose_internal_error(monkeypatch) -> None:
    import energy_voice_app as app

    def unavailable(_text):
        raise RuntimeError("demo secret diagnostic")

    monkeypatch.setattr(app, "synthesize_petra", unavailable)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    token = app._sign_public_speech("Publiek antwoord")
    with TestClient(app.api_app) as client:
        response = client.post("/api/petra-speech", json={"token": token})
    assert response.status_code == 503
    assert response.json()["detail"] == "Petra is nu niet beschikbaar."


def test_petra_token_rejects_tampering_and_expiry(monkeypatch) -> None:
    import energy_voice_app as app

    monkeypatch.setattr(app.time, "time", lambda: 1000)
    token = app._sign_public_speech("Publiek antwoord")
    assert token is not None
    assert app._public_speech_from_token(token) == "Publiek antwoord"
    with pytest.raises(HTTPException) as invalid:
        app._public_speech_from_token("x" * 40)
    assert invalid.value.status_code == 404

    monkeypatch.setattr(app.time, "time", lambda: 1301)
    with pytest.raises(HTTPException) as expired:
        app._public_speech_from_token(token)
    assert expired.value.status_code == 404
    assert app._sign_public_speech("a" * (app.MAX_SPEECH_CHARS + 1)) is None


def test_petra_calls_babbeldoos_with_the_space_token(monkeypatch, tmp_path):
    import sys
    import types

    from luminus_harness import petra_tts

    wav = tmp_path / "petra.wav"
    wav.write_bytes(b"RIFF\x00\x00\x00\x00WAVEdata")
    seen = {}

    class FakeClient:
        def __init__(self, src, hf_token=None, verbose=True):
            seen["token"] = hf_token

        def submit(self, *args, **kwargs):
            return types.SimpleNamespace(result=lambda timeout: [str(wav)])

    monkeypatch.setitem(sys.modules, "gradio_client", types.SimpleNamespace(Client=FakeClient))
    monkeypatch.setenv("HF_TOKEN", "hf_test")
    assert petra_tts.synthesize_petra("Hallo").startswith(b"RIFF")
    assert seen["token"] == "hf_test"


def test_petra_failure_falls_back_to_openai_voice_and_reports_why(monkeypatch) -> None:
    import energy_voice_app as app

    def quota(_text):
        raise RuntimeError("You have exceeded your ZeroGPU runs limit.")

    read = []
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(app, "synthesize_petra", quota)
    monkeypatch.setattr(app.realtime_voice, "speech", lambda text, language: read.append((text, language)) or iter([b"ID3", b"mp3"]))
    app._petra_problem.clear()
    monkeypatch.setattr(app._petra_rate_limiter, "allow", lambda *_args: True)
    token = app._sign_public_speech("Het capaciteitstarief hangt af van je **piekvermogen**.")
    with TestClient(app.api_app) as client:
        audio = client.post("/api/petra-speech", json={"token": token})
        health = client.get("/api/health").json()
    assert audio.status_code == 200
    assert audio.headers["content-type"] == "audio/mpeg"
    assert audio.content == b"ID3mp3"
    assert read == [("Het capaciteitstarief hangt af van je piekvermogen.", "nl")]
    assert health["voice_problems"] == {"petra": "ZeroGPU quota used up (HF_TOKEN account or anonymous limit)"}
    app._petra_problem.clear()


def test_petra_failure_without_backup_budget_stays_503(monkeypatch) -> None:
    import energy_voice_app as app

    def refused(_text):
        raise RuntimeError("401 Unauthorized")

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(app, "synthesize_petra", refused)
    monkeypatch.setattr(app.realtime_voice, "speech", lambda text, language: None)
    app._petra_problem.clear()
    monkeypatch.setattr(app._petra_rate_limiter, "allow", lambda *_args: True)
    token = app._sign_public_speech("Publiek antwoord")
    with TestClient(app.api_app) as client:
        response = client.post("/api/petra-speech", json={"token": token})
    assert response.status_code == 503
    assert app._petra_problem == {"petra": "HF_TOKEN refused by Hugging Face", "backup_voice": "daily spoken-character budget used up"}
    app._petra_problem.clear()
