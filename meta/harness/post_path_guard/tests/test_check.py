# post_path_guard 검사기의 패턴·인자 규칙·해제 판정 단위 테스트
"""검사기(check.py) 단위 테스트.

경로 문자열은 전부 지어낸 것이다(사용자 이름 kim). 실행 시점 값(홈, 저장소
루트)은 인자로 주입해 이 기기의 실제 값에 기대지 않는다.
"""

from __future__ import annotations

import os
import re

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
    "로그는/tmp/build.log",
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


def _scan(args, stdin=None, values=()):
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
    ["{f}", "--body-file={f}", "body=@{f}", "-F{f}", "-F={f}", "-Fbody=@{f}", "@{f}"],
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


def test_given_stdin_is_scanned_once_whatever_the_arguments():
    # 사본을 뜰지는 대리 실행 파일이 정한다. 검사기는 받은 사본을 본다.
    for args in (
        ["api", "x", "--input", "-"],
        ["api", "x", "-F", "body=@-", "--input", "-"],
        ["issue", "comment", "1", "-F", "/proc/self/fd/0"],
        ["issue", "view", "1"],
    ):
        result = _scan(args, stdin=b"a\nb /home/kim/x\n")
        assert [(h.source, h.line) for h in result.hits] == [("stdin", 2)], args


def test_no_stdin_given_means_none_scanned():
    assert _scan(["api", "x", "--input", "-"]).count == 0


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


def _main(args, env=None, stdin=None, capsys=None):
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
        "/dev/fd/00",
        "/proc/self/fd/0",
        "--body-file=/proc/self/fd/0",
    ],
)
def test_argument_naming_stdin_is_neither_text_nor_a_file(arg):
    # 검사기 자신의 표준 입력은 호출자의 것이 아니다: 이 이름들을 열어 보지 않는다.
    result = _scan(["issue", "comment", "1", arg], stdin=b"see /home/kim/x\n")
    assert [(h.source, h.line) for h in result.hits] == [("stdin", 1)]
    assert result.refused == []


@pytest.mark.parametrize(
    "arg", ["/dev/stdout", "-O/dev/stderr", "--output=/dev/fd/1", "/dev/tty"]
)
def test_output_and_terminal_names_are_left_alone(arg):
    result = _scan(["release", "download", "v1", "-O", arg])
    assert result.count == 0 and result.refused == []


@pytest.mark.parametrize("arg", ["/dev/fd/63", "-F/dev/fd/3", "body=@/proc/self/fd/63"])
def test_other_descriptors_are_refused(arg):
    # 프로세스 치환(`<(명령)`)이 이 이름으로 온다: 읽으면 내용이 사라진다.
    assert _scan(["issue", "comment", "1", "-F", arg]).refused != []


def test_text_starting_with_a_dash_and_a_space_is_not_a_flag(tmp_path):
    existing = tmp_path / "exists.txt"
    existing.write_text("clean", encoding="utf-8")
    assert _scan(["issue", "comment", "1", "--body", f"- {existing}"]).count == 1


@pytest.mark.parametrize("text", ["file:///tmp/x/y.log", "file:///root/secret"])
def test_root_in_a_file_url_is_a_hit(text):
    assert check.find_hits(text, ()) != []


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


# ---------- 리뷰 루프 1라운드의 산문 공격에서 나온 것 ----------


@pytest.mark.parametrize(
    "body", ["see /home/kim/x @-", "/home/kim/x@/dev/stdout", "a=/home/kim/x=-"]
)
def test_text_ending_like_a_descriptor_name_is_still_checked(body):
    assert _scan(["issue", "comment", "1", "--body", body]).count == 1


def test_a_directory_named_by_the_whole_argument_does_not_hide_a_file(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x=f").mkdir()
    (tmp_path / "f").write_text("see /home/kim/x", encoding="utf-8")
    result = _scan(["issue", "comment", "1", "x=f"])
    assert [(h.source, h.line) for h in result.hits] == [("f", 1)]


# ---------- 두 번째 산문 공격에서 나온 것 ----------


@pytest.mark.parametrize(
    "arg", ["--body=/home/kim/x@/dev/null", "/home/kim/a@/dev/null"]
)
def test_null_device_in_one_part_does_not_excuse_the_text(arg):
    result = _scan(["issue", "comment", "1", arg])
    assert result.count == 1 and result.refused == []


def test_unreadable_whole_name_does_not_hide_a_readable_part(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "e=c").write_text("x", encoding="utf-8")
    (tmp_path / "e=c").chmod(0)
    if os.access(tmp_path / "e=c", os.R_OK):
        pytest.skip("권한을 무시하는 사용자(root)")
    (tmp_path / "c").write_text("see /home/kim/x", encoding="utf-8")
    result = _scan(["issue", "comment", "1", "e=c"])
    assert [(h.source, h.line) for h in result.hits] == [("c", 1)]


@pytest.mark.parametrize(
    "arg",
    ["built in /home/kim/proj; details @notes.md", "/home/kim/a=notes.md"],
)
def test_text_before_a_named_file_is_checked(tmp_path, monkeypatch, arg):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "notes.md").write_text("clean\n", encoding="utf-8")
    result = _scan(["issue", "comment", "1", "--body", arg])
    assert [h.source for h in result.hits] == ["argument 5"]


@pytest.mark.parametrize(
    "body",
    [
        r'{"body":"log at \/home\/kim\/proj\/out.txt"}',
        r'{"body":"log at \u002fhome\u002fkim\u002fp"}',
        r'{"body":"\/tmp\/build-1\/log"}',
    ],
)
def test_escaped_slashes_in_a_file_are_a_hit(tmp_path, monkeypatch, body):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "in.json").write_text(body, encoding="utf-8")
    assert _scan(["api", "x", "--input", "in.json"]).count == 1


def test_text_before_the_longest_named_file_is_what_is_checked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "v1.md").write_text("clean\n", encoding="utf-8")
    real = tmp_path / "notes=v1.md"
    real.write_text("clean\n", encoding="utf-8")
    assert _scan(["issue", "create", f"-F{real}"]).count == 0


def test_every_part_that_names_a_file_is_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "body=@f").write_text("clean\n", encoding="utf-8")
    (tmp_path / "f").write_text("see /home/kim/x\n", encoding="utf-8")
    result = _scan(["api", "x", "-Fbody=@f"])
    assert [h.source for h in result.hits] == ["f"]


@pytest.mark.parametrize(
    "arg", ["-m/tmp/build.log failed at step 3", "-b/root/.cache/x is stale"]
)
def test_root_glued_to_a_one_letter_flag_is_a_hit(arg):
    assert _scan(["issue", "comment", "1", arg]).count == 1


@pytest.mark.parametrize(
    "text", ["gcc -o/tmp/out main.c", "cc -I/root/inc a.c", "x\n-o/tmp/out"]
)
def test_root_glued_to_a_flag_inside_text_is_a_hit(text):
    assert _scan(["issue", "comment", "1", "--body", text]).count == 1


@pytest.mark.parametrize(
    "text",
    ["a-b/tmp/x", "x--o/tmp/y", "at-home-x/tmp/y", "https://h/-o/tmp/x", "a.-o/tmp/x"],
)
def test_root_after_a_hyphenated_word_is_not_a_hit(text):
    assert _scan(["issue", "comment", "1", "--body", text]).count == 0


@pytest.mark.parametrize("text", ["-b/srv/acct/kim/x.log", "cc -I/srv/acct/kim/inc"])
def test_runtime_value_glued_to_a_one_letter_flag_is_a_hit(text):
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    assert _scan(["issue", "comment", "1", "--body", text], values=values).count == 1


def test_runtime_value_after_a_hyphenated_word_is_not_a_hit():
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    for text in ("a-b/srv/acct/kim/x", "https://h/-o/srv/acct/kim/x"):
        assert (
            _scan(["issue", "comment", "1", "--body", text], values=values).count == 0
        )


@pytest.mark.parametrize(
    "body",
    [
        r"x\r/tmp/a",
        r"x\u000a/tmp/a",
        r"cmd \u003e/tmp/log",
        r"say \u0022/tmp/a\u0022",
        r"a \u0026/tmp/a",
        r"say \u0027/tmp/a\u0027",
        r"cmd \u003c/tmp/in",
        r"x\n_/tmp/a_",
        r"x\n__/tmp/a__",
        r"x\n___/tmp/a___",
        r"x\u000a-home-kim-atom-",
        r"x\u000a/srv/acct/kim/a",
        r"dirs:\n-home-kim-atom\n",
        r"see\n/srv/acct/kim/x.log",
        r"see\t/srv/acct/kim/x.log",
    ],
)
def test_path_after_a_written_out_escape_is_a_hit(body):
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    result = _scan(["api", "x", "-f", f"body={body}"], values=values)
    assert result.count == 1


@pytest.mark.parametrize(
    "body",
    [r"C:\new\tmp\x", r"docs\notes/tmp/x", r"caf\u00e9/tmp/x", r"A\u0041/tmp/x"],
)
def test_backslash_text_that_is_not_a_path_start_is_not_a_hit(body):
    assert _scan(["issue", "comment", "1", "--body", body]).count == 0


@pytest.mark.parametrize(
    "body",
    [
        r"C:\Users\tom\x",
        r"C:\Users\nina",
        r"C:\\Users\\rob",
        r"\\home\\nick",
        r"/home\tom",
        r"C:\Users\u00e9mile",
    ],
)
def test_home_name_that_reads_as_an_escape_is_still_a_hit(body):
    assert _scan(["issue", "comment", "1", "--body", body]).count == 1


@pytest.mark.parametrize(
    "text",
    [
        "see _/tmp/build.log_ now",
        "__/tmp/x__",
        "___/tmp/x___",
        "_/srv/acct/kim/f_",
        "_-home-kim-atom-_",
    ],
)
def test_path_in_underscore_emphasis_is_a_hit(text):
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    assert _scan(["issue", "comment", "1", "--body", text], values=values).count == 1


@pytest.mark.parametrize(
    "text",
    [
        "a_/tmp/b",
        "__init__/tmp/x",
        "a__/tmp/x",
        'echo "$_/tmp/x"',
        "a_/srv/acct/kim/b",
        "$_/srv/acct/kim/b",
    ],
)
def test_path_after_a_word_ending_in_an_underscore_is_not_a_hit(text):
    values = check.runtime_values({"HOME": "/srv/acct/kim"}, None)
    assert _scan(["issue", "comment", "1", "--body", text], values=values).count == 0


@pytest.mark.parametrize(
    "body", ["see " + "_" * 5000 + "/tmp/x", "/home/" + "a" * 5000]
)
def test_excerpt_of_a_long_hit_is_cut(body):
    (hit,) = _scan(["issue", "comment", "1", "--body", body]).hits
    assert len(hit.excerpt) <= 240


def test_slug_at_the_start_of_an_argument_is_a_hit():
    body = "-home-kim-project-foo is the memory dir"
    assert _scan(["issue", "comment", "1", "--body", body]).count == 1


@pytest.mark.parametrize("shape", ["Set CONFIG={f}", "ssh me@{f}"])
def test_file_name_after_text_with_a_space_is_checked_as_text(tmp_path, shape):
    # tmp_path 자체가 경로 꼴이다.
    note = tmp_path / "note.txt"
    note.write_text("clean\n", encoding="utf-8")
    result = _scan(["issue", "comment", "1", "--body", shape.format(f=note)])
    assert [h.source for h in result.hits] == ["argument 5"]


def test_file_named_after_a_key_with_a_space_is_still_read(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "body.md").write_text("see /home/kim/x\n", encoding="utf-8")
    result = _scan(["api", "x", "-F", "my key=@body.md"])
    assert [h.source for h in result.hits] == ["body.md"]


_BOUNDARY_HEADS = ["", "@", "body=@", "-b", "-b=", "--body="]


@pytest.mark.parametrize("head", _BOUNDARY_HEADS)
def test_scope_boundary_file_name_is_not_matched(tmp_path, head):
    """범위 경계(PR #252): 이 머리 뒤에서 읽은 파일의 이름은 패턴에 맞춰 보지 않는다."""
    note = tmp_path / "note.txt"
    note.write_text("clean\n", encoding="utf-8")
    assert _scan(["issue", "comment", "1", f"{head}{note}"]).count == 0


def test_scope_boundary_heads_cover_every_file_head_branch():
    for branch in check._FILE_HEAD.pattern.split("|"):
        assert any(re.fullmatch(branch, head) for head in _BOUNDARY_HEADS), branch


@pytest.mark.parametrize("shape", ["body={f}", "--body=see@{f}"])
def test_file_name_after_a_key_or_text_is_matched(tmp_path, shape):
    # tmp_path 자체가 경로 꼴이다.
    note = tmp_path / "note.txt"
    note.write_text("clean\n", encoding="utf-8")
    result = _scan(["api", "x", "-f", shape.format(f=note)])
    assert [h.source for h in result.hits] == ["argument 4"]


def test_report_names_the_release_for_a_path_that_is_not_sent(capsys):
    code = check.decide("gh", ["repo", "clone", "o/r", "/tmp/work/new"], None, {}, ())
    err = capsys.readouterr().err
    assert code == check.EXIT_BLOCK
    assert "about to send" not in err and "destination" in err


def test_report_offers_no_release_beside_a_refused_source(capsys):
    args = ["api", "x", "--input", "/dev/fd/7", "-f", "a=/tmp/x"]
    assert check.decide("gh", args, None, {}, ()) == check.EXIT_BLOCK
    assert check.OVERRIDE_ENV not in capsys.readouterr().err
