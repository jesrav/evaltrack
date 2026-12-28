"""The dashboard serves the files that runs hold, and never as a page."""

import hashlib

from fastapi.testclient import TestClient

from evaltrack.repositories import RunRepository

from ..fakes import MemoryStore
from .conftest import make_repo_client

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x02" * 16
_HTML = b"<html><script>alert(1)</script></html>\xff"


def _client_with(*files: bytes) -> TestClient:
    repo = RunRepository(MemoryStore())
    for content in files:
        repo.save_file(content)
    return make_repo_client(repo)


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_an_image_is_served_as_the_image() -> None:
    with _client_with(_PNG) as client:
        response = client.get(f"/api/files/{_sha(_PNG)}")
    assert response.status_code == 200
    assert response.content == _PNG
    assert response.headers["content-type"] == "image/png"
    assert "content-disposition" not in response.headers


def test_any_other_file_is_a_download_and_never_a_page() -> None:
    with _client_with(_HTML) as client:
        response = client.get(f"/api/files/{_sha(_HTML)}", params={"name": "a b.html"})
    assert response.content == _HTML
    assert response.headers["content-type"] == "application/octet-stream"
    assert (
        response.headers["content-disposition"]
        == "attachment; filename*=UTF-8''a%20b.html"
    )
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_file_no_repository_holds_is_not_found() -> None:
    with _client_with() as client:
        assert client.get(f"/api/files/{_sha(_PNG)}").status_code == 404


def test_a_name_that_is_no_hash_is_refused() -> None:
    with _client_with(_PNG) as client:
        assert client.get("/api/files/not-a-hash").status_code == 400
