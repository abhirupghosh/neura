"""The PR file list names the commit it was read at (Reviews Code tab anchoring)."""

from __future__ import annotations

from neura.server.api_admin_orchestration import files_head_sha

_SHA = "a" * 40


def _file(url: object) -> dict[str, object]:
    return {"filename": "pkg/core.py", "contents_url": url}


def test_reads_the_ref_of_the_first_file_that_has_one() -> None:
    url = f"https://api.github.com/repos/o/r/contents/pkg/core.py?ref={_SHA.upper()}"
    assert files_head_sha([_file(None), _file(url)]) == _SHA


def test_skips_removed_files() -> None:
    old = "b" * 40
    removed = {**_file(f"https://api.github.com/repos/o/r/contents/x?ref={old}")}
    removed["status"] = "removed"
    kept = _file(f"https://api.github.com/repos/o/r/contents/y?ref={_SHA}")
    assert files_head_sha([removed, kept]) == _SHA
    assert files_head_sha([removed]) is None


def test_none_without_a_usable_ref() -> None:
    assert files_head_sha([]) is None
    assert files_head_sha([_file("https://api.github.com/repos/o/r/contents/x")]) is None
    assert files_head_sha([_file("https://api.github.com/repos/o/r/contents/x?ref=main")]) is None
    assert files_head_sha(["not a dict"]) is None
