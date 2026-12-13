# post_path_guard 검사기의 패턴·인자 규칙·해제 판정 단위 테스트
"""검사기(check.py) 단위 테스트.

경로 문자열은 전부 지어낸 것이다(사용자 이름 kim). 실행 시점 값(홈, 저장소
루트)은 인자로 주입해 이 기기의 실제 값에 기대지 않는다.
"""

from __future__ import annotations

import os

import pytest

from harness.post_path_guard import check

HIT = [
    "/home/kim/proj/a.py",
    "/Users/kim/proj",
    r"C:\Users\kim\proj",
    "C:/Users/kim/proj",
    "/c/Users/kim/proj",
    "/cygdrive/c/Users/kim",
    "/mnt/c/Users/kim",
    r"\\wsl$\Ubuntu\home\kim\p",
    "//wsl.localhost/Ubuntu/home/kim/p",
    "file:///home/kim/p",
    "/var/home/kim/p",
    "/export/home/kim/a",
    "/System/Volumes/Data/Users/kim",
    r"C:\\Users\\kim",
    "vscode://file/home/kim/a",
    "path:/home/kim/a",
    "/root/.cache/x",
    "/tmp/claude-1000/s/1/scratchpad/a.md",
    "/var/tmp/x/y",
    "/run/user/1000/x",
    "/mnt/d/work/a",
    "/private/var/folders/ab/x",
    "/var/folders/ab/cd/T/x",
    "(/tmp/x.sh)",
    "`/tmp/x.sh`",
    "--upload-pack=/tmp/x.sh",
    "-home-kim-project-atom",
    "-Users-kim-project-",
    r"first line\n/tmp/x.sh",
    r"col\t/root/a",
]

MISS = [
    "/usr/local/bin/x",
    "/bin/sh",
    "/dev/null",
    "/opt/homebrew/bin",
    "~/project/atom",
    "/workspaces/atom/meta",
    "https://example.com/tmp/x",
    "https://example.com/a/root/b",
    "meta/harness/x.py",
    "homepage/Users guide",
    "the home directory and the Users table",
    "a/tmp/b",
    "repos/{owner}/{repo}/issues/1/comments",
    "at-home-and-away",
]


@pytest.mark.parametrize("text", HIT)
def test_pattern_hits(text):
    assert check.find_hits(text, ()) != []


@pytest.mark.parametrize("text", MISS)
def test_pattern_misses(text):
    assert check.find_hits(text, ()) == []


def test_runtime_value_is_found_literally():
    assert check.find_hits("see /data/work/atom/meta/x.py", ("/data/work/atom",))
    assert check.find_hits("see /data/work/atom/meta/x.py", ()) == []


def test_overlapping_matches_count_once():
    # 홈 꼴과 실행 시점 값이 같은 자리를 가리켜도 한 건이다.
    hits = check.find_hits("/home/kim/atom/x", ("/home/kim", "/home/kim/atom"))
    assert len(hits) == 1


def test_two_paths_on_one_line_count_twice():
    assert len(check.find_hits("/home/kim/a and /tmp/b", ())) == 2


def test_runtime_values_drop_short_and_missing(tmp_path):
    assert check.runtime_values({"HOME": "/"}, None) == ()
    assert check.runtime_values({}, tmp_path) == (str(tmp_path),)
    assert check.runtime_values({"HOME": "/home/kim"}, tmp_path) == (
        "/home/kim",
        str(tmp_path),
    )


# ---------- 인자 규칙 ----------


def _scan(args, stdin=b"", values=()):
    return check.scan(args, stdin, values)


def test_argument_text_is_scanned():
    result = _scan(["issue", "comment", "1", "--body", "see /home/kim/a"])
    assert [h.source for h in result.hits] == ["argument 5"]
    assert result.refused == []


def test_clean_arguments_pass():
    result = _scan(["issue", "view", "1", "--json", "body"])
    assert result.hits == [] and result.refused == []


@pytest.mark.parametrize(
    "shape",
    ["{f}", "--body-file={f}", "body=@{f}", "-F{f}", "-Fbody=@{f}", "@{f}"],
)
def test_file_argument_is_read_not_scanned_as_text(tmp_path, shape):
    # tmp_path 자체가 경로 꼴이다: 인자 글자를 검사하면 걸린다.
    body = tmp_path / "body.md"
    body.write_text("clean\n", encoding="utf-8")
    assert _scan(["api", "x", shape.format(f=body)]).hits == []
    body.write_text("line\nsee /home/kim/a\n", encoding="utf-8")
    hits = _scan(["api", "x", shape.format(f=body)]).hits
    assert [(h.source, h.line) for h in hits] == [(str(body), 2)]


def test_relative_file_argument(tmp_path, monkeypatch):
    (tmp_path / "note.md").write_text("in /tmp/x.sh\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert _scan(["issue", "comment", "1", "-F", "note.md"]).count == 1


def test_missing_file_path_is_text(tmp_path):
    assert len(_scan(["run", "download", "-D", str(tmp_path / "new")]).hits) == 1


def test_directory_argument_is_text(tmp_path):
    assert len(_scan(["repo", "clone", "o/r", str(tmp_path)]).hits) == 1


def test_stdin_is_scanned_for_dash_arguments():
    for args in (["api", "x", "--input", "-"], ["api", "x", "-F", "body=@-"]):
        result = _scan(args, stdin=b"a\nb /home/kim/x\n")
        assert [(h.source, h.line) for h in result.hits] == [("stdin", 2)]


def test_stdin_is_ignored_without_dash():
    assert _scan(["issue", "view", "1"], stdin=b"/home/kim/x").hits == []


def test_fifo_is_refused(tmp_path):
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    result = _scan(["issue", "comment", "1", "-F", str(fifo)])
    assert result.refused == [str(fifo)]


def test_devnull_is_not_refused():
    result = _scan(["api", "x", "--input", os.devnull])
    assert result.refused == [] and result.hits == []


def test_binary_file_is_skipped(tmp_path):
    blob = tmp_path / "app.bin"
    blob.write_bytes(b"\x7fELF\x00/home/kim/build\x00")
    assert _scan(["release", "upload", "v1", str(blob)]).hits == []


def test_oversize_file_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "MAX_BYTES", 16)
    big = tmp_path / "big.txt"
    big.write_text("/home/kim/a " * 4, encoding="utf-8")
    assert _scan(["issue", "comment", "1", "-F", str(big)]).hits == []
    small = tmp_path / "small.txt"
    small.write_text("/home/kim/a", encoding="utf-8")
    assert len(_scan(["issue", "comment", "1", "-F", str(small)]).hits) == 1


def test_unreadable_bytes_do_not_raise(tmp_path):
    odd = tmp_path / "odd.txt"
    odd.write_bytes(b"\xff\xfe caf\xe9 /home/kim/a\n")
    assert len(_scan(["issue", "comment", "1", "-F", str(odd)]).hits) == 1


# ---------- 판정 ----------


def _main(args, env=None, stdin=b"", capsys=None):
    return check.decide("gh", args, stdin, env or {}, ())


def test_decide_passes_clean(capsys):
    assert _main(["issue", "view", "1"]) == 0
    assert capsys.readouterr().err == ""


def test_decide_blocks_and_reports(capsys):
    code = _main(["issue", "comment", "1", "-b", "a /home/kim/x\nb /tmp/y"])
    err = capsys.readouterr().err
    assert code == check.EXIT_BLOCK
    assert "[post-path-guard]" in err
    assert "2 local path" in err
    assert "argument 5:1" in err and "argument 5:2" in err
    assert "ATOM_PATH_REVIEWED=2" in err


def test_release_needs_the_reported_count(capsys):
    args = ["issue", "comment", "1", "-b", "a /home/kim/x\nb /tmp/y"]
    assert _main(args, {"ATOM_PATH_REVIEWED": "2"}) == 0
    assert _main(args, {"ATOM_PATH_REVIEWED": "1"}) == check.EXIT_BLOCK
    assert _main(args, {"ATOM_PATH_REVIEWED": "yes"}) == check.EXIT_BLOCK
    assert "ATOM_PATH_REVIEWED=2" in capsys.readouterr().err


def test_release_does_not_cover_a_refused_source(tmp_path, capsys):
    fifo = tmp_path / "pipe"
    os.mkfifo(fifo)
    args = ["issue", "comment", "1", "-F", str(fifo)]
    assert _main(args, {"ATOM_PATH_REVIEWED": "0"}) == check.EXIT_BLOCK
    assert "not a regular file" in capsys.readouterr().err


def test_long_report_is_capped(capsys):
    body = "\n".join(f"/home/kim/{n}" for n in range(60))
    assert _main(["issue", "comment", "1", "-b", body]) == check.EXIT_BLOCK
    err = capsys.readouterr().err
    assert "60 local path" in err and "more" in err
    assert err.count("argument 5:") == check.MAX_REPORTED


# ---------- 공격에서 나온 것 (2026-12-14) ----------


@pytest.mark.parametrize(
    ("home", "text"),
    [
        ("/root", "repos/o/r/contents/rootfs/etc"),
        ("/opt", "repos/o/r/issues/1/options"),
        ("/srv/acct", "repos/o/r/contents/srv/acct/x"),
        ("data", "fix data loader"),
    ],
)
def test_runtime_value_needs_a_boundary_and_an_absolute_path(home, text):
    assert check.find_hits(text, check.runtime_values({"HOME": home}, None)) == []


def test_runtime_value_is_found_at_a_boundary():
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    for text in (
        "/srv/acct/kim",
        "in /srv/acct/kim/p.",
        "x=/srv/acct/kim",
        "file:///srv/acct/kim/a",
    ):
        assert len(check.find_hits(text, values)) == 1, text


@pytest.mark.parametrize("text", ["log:/tmp/x.log", "PATH=/usr/bin:/tmp/x/bin"])
def test_root_after_a_colon_is_a_hit(text):
    assert check.find_hits(text, ()) != []


@pytest.mark.parametrize(
    "arg",
    [
        "-",
        "--body-file=-",
        "-F-",
        "body=@-",
        "-Fbody=@-",
        "/dev/stdin",
        "--input=/dev/stdin",
        "-F/dev/fd/0",
    ],
)
def test_stdin_shapes(arg):
    assert check.reads_stdin(arg)
    result = _scan(["issue", "comment", "1", arg], stdin=b"see /home/kim/x\n")
    assert [(h.source, h.line) for h in result.hits] == [("stdin", 1)]
    assert result.refused == []


@pytest.mark.parametrize(
    "arg", ["--", "---", "a-", "-F", "--body=x-", "/dev/stdin2", ""]
)
def test_not_stdin_shapes(arg):
    assert not check.reads_stdin(arg)


def test_unreadable_file_is_checked_as_text(tmp_path):
    locked = tmp_path / "locked.md"
    locked.write_text("x", encoding="utf-8")
    locked.chmod(0)
    if os.access(locked, os.R_OK):
        pytest.skip("권한을 무시하는 사용자(root)")
    result = _scan(["issue", "comment", "1", "-b", "at /home/kim/x", "-F", str(locked)])
    assert result.count == 2 and result.refused == []


def test_count_is_whole_and_listing_is_capped():
    body = "\n".join(f"at /home/kim/proj/file{n}.py" for n in range(5000))
    result = _scan(["gist", "create", "-d", body])
    assert result.count == 5000 and len(result.hits) == check.MAX_REPORTED
    assert result.hits[-1].line == check.MAX_REPORTED


def test_block_stands_when_stderr_cannot_be_written(monkeypatch):
    class Closed:
        def write(self, _text):
            raise BrokenPipeError

        def flush(self):
            raise BrokenPipeError

    monkeypatch.setattr(check.sys, "stderr", Closed())
    assert _main(["issue", "comment", "1", "-b", "at /home/kim/x"]) == check.EXIT_BLOCK
