"""Answers of a kilobyte or more are compressed for a client that asks for it (2026-11-09)."""

from __future__ import annotations

from fastapi import FastAPI, Response
from fastapi.testclient import TestClient

from app.core.compression import CompressExceptFiles
from app.main import create_app


def test_the_application_compresses_large_answers() -> None:
    app = create_app()

    assert any(item.cls is CompressExceptFiles for item in app.user_middleware)


def test_a_small_answer_is_left_as_it_was_and_a_large_one_is_compressed_on_request() -> None:
    app = FastAPI()
    app.add_middleware(CompressExceptFiles, minimum_size=1024, compresslevel=5)

    @app.get("/small")
    def small() -> dict[str, str]:
        return {"a": "b"}

    @app.get("/large")
    def large() -> dict[str, str]:
        return {"text": "שלום עולם " * 400}

    client = TestClient(app)
    asked = {"Accept-Encoding": "gzip"}

    assert "content-encoding" not in client.get("/small", headers=asked).headers
    answer = client.get("/large", headers=asked)
    assert answer.headers["content-encoding"] == "gzip"
    assert answer.json()["text"].startswith("שלום עולם")
    plain = client.get("/large", headers={"Accept-Encoding": "identity"})
    assert "content-encoding" not in plain.headers


def test_a_stored_file_is_served_as_stored_with_its_exact_length() -> None:
    app = FastAPI()
    app.add_middleware(CompressExceptFiles, minimum_size=1024, compresslevel=5)
    body = ("שלום עולם " * 400).encode()

    @app.get("/attachments/abc/file")
    def file() -> Response:
        return Response(content=body, media_type="application/octet-stream")

    answer = TestClient(app).get("/attachments/abc/file", headers={"Accept-Encoding": "gzip"})

    assert "content-encoding" not in answer.headers
    assert int(answer.headers["content-length"]) == len(body)
    assert answer.content == body
