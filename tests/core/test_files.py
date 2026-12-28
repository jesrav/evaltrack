"""Files in user values: what a run stores for one, and when its content is kept."""

import dataclasses
import hashlib
from pathlib import Path
from typing import Any

import pytest

from evaltrack import File
from evaltrack.core.files import collect_files, iter_fingerprints
from evaltrack.core.run_record import dump_plain
from evaltrack.views import View, blocks

from ..factories import make_attempt

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 20
_OTHER = b"\x00\xff\x01\xfe"


class _Kept:
    """A sink that keeps what it is handed, by hash."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def put(self, content: bytes, *, sha256: str) -> None:
        self.files[sha256] = content


def _store(value: Any) -> Any:
    """`value` as a run stores it when it is the output of an attempt."""
    return dump_plain(make_attempt(output=value))["output"]


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def test_a_file_is_a_fingerprint_only_when_nothing_collects_files() -> None:
    assert _store(_OTHER) == {"$binary": {"sha256": _sha(_OTHER), "size": 4}}


def test_a_collected_file_is_marked_stored_and_its_content_is_kept() -> None:
    kept = _Kept()
    with collect_files(kept):
        stored = _store({"image": _PNG})
    assert stored == {
        "image": {
            "$binary": {
                "sha256": _sha(_PNG),
                "size": len(_PNG),
                "media_type": "image/png",
                "stored": True,
            }
        }
    }
    assert kept.files == {_sha(_PNG): _PNG}


def test_a_file_over_the_limit_keeps_its_fingerprint_and_not_its_content() -> None:
    kept = _Kept()
    with collect_files(kept, max_bytes=3):
        stored = _store(_OTHER)
    assert stored == {"$binary": {"sha256": _sha(_OTHER), "size": 4}}
    assert kept.files == {}


def test_collecting_ends_with_the_block_and_the_outer_one_comes_back() -> None:
    outer, inner = _Kept(), _Kept()
    with collect_files(outer):
        with collect_files(inner):
            _store(_PNG)
        _store(_OTHER)
    _store(b"\x00\x01\x02\xff")
    assert list(inner.files) == [_sha(_PNG)]
    assert list(outer.files) == [_sha(_OTHER)]


def test_bytes_that_are_text_are_not_a_file() -> None:
    kept = _Kept()
    with collect_files(kept):
        assert _store(b"plain text") == b"plain text"
    assert kept.files == {}


def test_a_file_object_names_the_file_and_its_type() -> None:
    stored = _store(File(_OTHER, name="report.pdf"))
    assert stored == {
        "$binary": {
            "sha256": _sha(_OTHER),
            "size": 4,
            "media_type": "application/pdf",
            "name": "report.pdf",
        }
    }


def test_a_file_object_keeps_text_content_as_a_file() -> None:
    stored = _store(File(b"a,b\n1,2\n", name="rows.csv"))
    assert stored["$binary"]["name"] == "rows.csv"
    assert stored["$binary"]["media_type"] == "text/csv"


def test_a_file_object_reads_a_path_and_takes_its_name(tmp_path: Path) -> None:
    path = tmp_path / "shot.png"
    path.write_bytes(_PNG)
    file = File(path)
    assert (file.data, file.name, file.media_type) == (_PNG, "shot.png", "image/png")


def test_a_file_object_from_a_missing_path_fails_where_it_is_built(
    tmp_path: Path,
) -> None:
    with pytest.raises(FileNotFoundError):
        File(tmp_path / "absent.png")


def test_an_object_with_a_media_type_gives_it_to_its_bytes() -> None:
    @dataclasses.dataclass
    class Part:
        data: bytes
        media_type: str

    stored = _store(Part(data=_OTHER, media_type="audio/wav"))
    assert stored["data"]["$binary"]["media_type"] == "audio/wav"


def test_user_data_with_a_binary_key_among_others_is_not_a_file() -> None:
    plain = {"$binary": {"sha256": _sha(_PNG), "size": 1}, "note": "mine"}
    assert list(iter_fingerprints({"value": plain})) == []


def test_iter_fingerprints_finds_files_at_any_depth() -> None:
    plain = dump_plain(make_attempt(inputs=[{"a": _PNG}], output=(_OTHER, "text")))
    assert sorted(inner["size"] for inner in iter_fingerprints(plain)) == [
        4,
        len(_PNG),
    ]


# --- the image and file blocks ---


def _stored_view(view: View) -> dict[str, Any]:
    return dump_plain(view)


def test_an_image_block_from_bytes_stores_the_file() -> None:
    kept = _Kept()
    with collect_files(kept):
        view = _stored_view(View(blocks=[blocks.image(_PNG, alt="the chart")]))
    assert view["blocks"] == [
        {
            "type": "image",
            "alt": "the chart",
            "file": {
                "$binary": {
                    "sha256": _sha(_PNG),
                    "size": len(_PNG),
                    "media_type": "image/png",
                    "stored": True,
                }
            },
        }
    ]
    assert kept.files == {_sha(_PNG): _PNG}


def test_a_file_block_from_text_bytes_is_still_a_file() -> None:
    view = _stored_view(View(blocks=[blocks.file(b"a,b\n", name="rows.csv")]))
    assert view["blocks"][0]["file"]["$binary"]["name"] == "rows.csv"


def test_a_block_takes_the_file_a_renderer_finds_in_the_stored_value() -> None:
    found = _store(_PNG)
    block = blocks.file(found, name="chart.png")
    assert block["file"] == {"$binary": {**found["$binary"], "name": "chart.png"}}
    assert blocks.image(found)["file"] == found


def test_a_block_refuses_a_source_that_is_no_file() -> None:
    with pytest.raises(TypeError, match="not str"):
        blocks.image("chart.png")  # pyright: ignore[reportArgumentType]
    with pytest.raises(TypeError, match="not dict"):
        blocks.file({"path": "chart.png"})
