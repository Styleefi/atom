# post_path_guard 대리 실행 파일(bin/gh·bin/glab)을 실제로 실행하는 프로세스 경계 테스트
"""대리 실행 파일의 프로세스 경계 테스트.

진짜 CLI 자리에 가짜를 세운다. 가짜는 받은 인자와 표준 입력을 파일에 적고
정해진 종료 코드로 끝난다. 본문 파일은 저장소 밖의 임시 폴더에 두고, 그 폴더
자체가 경로 꼴이므로 "존재하는 파일을 가리키는 인자의 글자는 넘긴다"도 함께
지나간다.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
from pathlib import Path

import pytest

from harness.post_path_guard import install

_UV_DIR = os.path.dirname(shutil.which("uv") or "")
_SYSTEM = "/usr/bin:/bin"
# 홈을 가짜 값으로 바꿔도 uv가 제 캐시와 파이썬을 찾도록 실제 위치를 넘긴다.
_UV_ENV = {
    key: subprocess.run(
        ["uv", *args], capture_output=True, text=True, check=False
    ).stdout.strip()
    for key, args in (
        ("UV_CACHE_DIR", ("cache", "dir")),
        ("UV_PYTHON_INSTALL_DIR", ("python", "dir")),
    )
}

_FAKE = """#!/usr/bin/env python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "calls.jsonl"), "a") as log:
    stdin = "" if os.environ.get("FAKE_NO_STDIN") else sys.stdin.read()
    fd3 = os.read(3, 100).decode() if os.environ.get("FAKE_READ_FD3") else ""
    log.write(json.dumps({"name": os.path.basename(sys.argv[0]), "argv": sys.argv[1:],
                          "stdin": stdin, "cwd": os.getcwd(), "fd3": fd3}) + "\\n")
sys.stdout.write("fake-out\\n")
sys.stderr.write("fake-err\\n")
sys.exit(int(os.environ.get("FAKE_RC", "0")))
"""


@pytest.fixture
def real(tmp_path):
    """가짜 진짜 CLI가 든 폴더."""
    folder = tmp_path / "real"
    folder.mkdir()
    for name in ("gh", "glab"):
        target = folder / name
        target.write_text(_FAKE, encoding="utf-8")
        target.chmod(target.stat().st_mode | stat.S_IXUSR)
    return folder


def _run(
    real,
    args,
    *,
    name="gh",
    stdin=None,
    env=None,
    cwd=None,
    bin_dir=None,
    path=None,
    stdin_file=None,
):
    bin_dir = bin_dir or install.BIN_DIR
    stdin_file = stdin_file if stdin_file is not None else subprocess.DEVNULL
    full_env = {
        "PATH": path or f"{bin_dir}:{real}:{_UV_DIR}:{_SYSTEM}",
        "HOME": "/nonexistent-home-for-tests",
        **_UV_ENV,
        **(env or {}),
    }
    return subprocess.run(
        [name, *args],
        executable=str(Path(bin_dir) / name),
        input=stdin,
        stdin=stdin_file if stdin is None else None,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=cwd,
        timeout=60,
        check=False,
    )


def _tools(tmp_path, *, uv=True):
    """진짜 gh·glab이 없는 것이 확실한 도구 폴더(필요한 실행 파일의 심볼릭 링크만)."""
    folder = tmp_path / "tools"
    folder.mkdir()
    names = ["bash", "env", "cat", "mktemp", "dirname", "rm", "python3"]
    for tool in [*names, *(["uv"] if uv else [])]:
        (folder / tool).symlink_to(shutil.which(tool))
    return folder


def _calls(real):
    log = real / "calls.jsonl"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_clean_call_passes_through_unchanged(real):
    args = ["issue", "comment", "1", "--body", "two words\nsecond line", "", "$x `y`"]
    done = _run(real, args, env={"FAKE_RC": "7"})
    assert done.returncode == 7
    assert done.stdout == "fake-out\n" and done.stderr == "fake-err\n"
    assert [c["argv"] for c in _calls(real)] == [args]


def test_stdin_reaches_the_real_cli_untouched_without_a_dash(real):
    done = _run(real, ["auth", "git-credential", "get"], stdin="in /home/kim/x\n")
    assert done.returncode == 0
    assert _calls(real)[0]["stdin"] == "in /home/kim/x\n"


def test_stdin_body_is_checked_and_passed_on(real):
    args = ["api", "x", "--input", "-"]
    done = _run(real, args, stdin='{"body": "clean"}\n')
    assert done.returncode == 0
    assert _calls(real)[0]["stdin"] == '{"body": "clean"}\n'


def test_stdin_body_with_a_path_is_blocked(real):
    done = _run(real, ["api", "x", "-F", "body=@-"], stdin="see /home/kim/x\n")
    assert done.returncode == 42
    assert "[post-path-guard] blocked: 1 local path" in done.stderr
    assert "stdin:1" in done.stderr
    assert _calls(real) == []


def test_file_body_with_a_path_is_blocked_then_released(real, tmp_path):
    body = tmp_path / "body.md"
    body.write_text("ok\nsee /home/kim/x\n", encoding="utf-8")
    args = ["issue", "comment", "1", "-F", str(body)]
    done = _run(real, args)
    assert done.returncode == 42 and done.stdout == ""
    assert f"{body}:2" in done.stderr
    assert _calls(real) == []
    assert _run(real, args, env={"ATOM_PATH_REVIEWED": "2"}).returncode == 42
    assert _calls(real) == []
    assert _run(real, args, env={"ATOM_PATH_REVIEWED": "1"}).returncode == 0
    assert [c["argv"] for c in _calls(real)] == [args]


def test_clean_file_in_a_path_shaped_folder_passes(real, tmp_path):
    body = tmp_path / "body.md"
    body.write_text("nothing local here\n", encoding="utf-8")
    assert _run(real, ["pr", "create", "--body-file", str(body)]).returncode == 0
    assert len(_calls(real)) == 1


def test_working_directory_is_the_callers(real, tmp_path):
    (tmp_path / "note.md").write_text("see /tmp/x.sh\n", encoding="utf-8")
    assert (
        _run(real, ["issue", "comment", "1", "-F", "note.md"], cwd=tmp_path).returncode
        == 42
    )
    (tmp_path / "note.md").write_text("clean\n", encoding="utf-8")
    assert (
        _run(real, ["issue", "comment", "1", "-F", "note.md"], cwd=tmp_path).returncode
        == 0
    )
    assert _calls(real)[0]["cwd"] == str(tmp_path)


def test_glab_name_runs_glab(real):
    done = _run(real, ["issue", "note", "1", "-m", "at /home/kim/x"], name="glab")
    assert done.returncode == 42 and "`glab`" in done.stderr
    assert (
        _run(real, ["issue", "note", "1", "-m", "clean"], name="glab").returncode == 0
    )
    assert [c["name"] for c in _calls(real)] == ["glab"]


def test_runtime_home_is_found(real):
    done = _run(
        real,
        ["issue", "comment", "1", "-b", "in /srv/acct/kim/p"],
        env={"HOME": "/srv/acct/kim"},
    )
    assert done.returncode == 42


def test_broken_check_still_runs_the_real_cli(real, tmp_path):
    # 검사기 없는 자리에 스크립트만 복사: 검사기는 실패하고(42 아님) 진짜 CLI가 실행된다.
    bin_dir = tmp_path / "meta" / "harness" / "post_path_guard" / "bin"
    bin_dir.mkdir(parents=True)
    shutil.copy(install.BIN_DIR / "gh", bin_dir / "gh")
    done = _run(
        real, ["issue", "comment", "1", "-b", "at /home/kim/x"], bin_dir=bin_dir
    )
    assert done.returncode == 0 and done.stdout == "fake-out\n"
    assert "[post-path-guard] not checked" in done.stderr
    assert len(_calls(real)) == 1


def test_without_uv_says_so_and_runs_the_real_cli(real, tmp_path):
    done = _run(
        real,
        ["issue", "comment", "1", "-b", "at /home/kim/x"],
        path=f"{install.BIN_DIR}:{real}:{_tools(tmp_path, uv=False)}",
    )
    assert done.returncode == 0
    assert "[post-path-guard] not checked (uv not found)" in done.stderr
    assert len(_calls(real)) == 1


def test_missing_real_cli_is_command_not_found(real, tmp_path):
    done = _run(real, ["--version"], path=f"{install.BIN_DIR}:{_tools(tmp_path)}")
    assert done.returncode == 127 and "gh: command not found" in done.stderr
    assert _calls(real) == []


def test_stand_in_listed_twice_on_path_does_not_loop(real):
    path = f"{install.BIN_DIR}:{install.BIN_DIR}:{real}:{_UV_DIR}:{_SYSTEM}"
    assert _run(real, ["--version"], path=path).returncode == 0
    assert len(_calls(real)) == 1


# ---------- 공격에서 나온 것 (2026-12-14) ----------


def test_dash_argument_does_not_wait_on_a_stdin_that_is_no_pipe(real):
    # Bash 도구의 표준 입력은 끝나지 않는 소켓이다. `-O -`처럼 표준 입력을 뜻하지
    # 않는 `-`에서 그것을 읽으면 멈춘다.
    ours, theirs = socket.socketpair()
    try:
        done = _run(
            real,
            ["release", "download", "v1", "-O", "-"],
            stdin_file=ours.fileno(),
            env={"FAKE_NO_STDIN": "1"},
        )
    finally:
        ours.close()
        theirs.close()
    assert done.returncode == 0 and len(_calls(real)) == 1


@pytest.mark.parametrize(
    "args",
    [
        ["issue", "comment", "1", "--body-file=-"],
        ["issue", "comment", "1", "-F-"],
        ["issue", "comment", "1", "--body-file", "/dev/stdin"],
        ["api", "x", "--input=/dev/fd/0"],
        ["issue", "comment", "1", "-F", "/proc/self/fd/0"],
        ["issue", "comment", "1", "-F", "/dev/fd/00"],
        ["issue", "comment", "1", "--body-file=x/dev/stdinX"],
    ],
)
def test_attached_and_device_stdin_shapes_are_checked(real, args):
    assert _run(real, args, stdin="see /home/kim/x\n").returncode == 42
    assert _calls(real) == []
    assert _run(real, args, stdin="clean\n").returncode == 0
    assert _calls(real)[0]["stdin"] == "clean\n"


def test_another_copy_of_the_stand_in_is_not_taken_for_the_real_cli(real, tmp_path):
    other = tmp_path / "other" / "meta" / "harness" / "post_path_guard"
    shutil.copytree(
        install.BIN_DIR.parent, other, ignore=shutil.ignore_patterns("__pycache__")
    )
    path = f"{other / 'bin'}:{install.BIN_DIR}:{real}:{_UV_DIR}:{_SYSTEM}"
    done = _run(real, ["issue", "list"], path=path, bin_dir=other / "bin")
    assert done.returncode == 0 and len(_calls(real)) == 1


def test_stdin_copy_is_removed(real, tmp_path):
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    env = {"TMPDIR": str(scratch)}
    assert (
        _run(real, ["api", "x", "--input", "-"], stdin="clean", env=env).returncode == 0
    )
    assert (
        _run(
            real, ["api", "x", "--input", "-"], stdin="/home/kim/x", env=env
        ).returncode
        == 42
    )
    # uv가 같은 폴더에 제 잠금 파일을 둔다. mktemp의 사본만 본다.
    assert [p for p in scratch.iterdir() if p.name.startswith("tmp.")] == []


def test_stdin_that_cannot_be_copied_whole_is_not_sent(real, tmp_path):
    done = subprocess.run(
        [
            "bash",
            "-c",
            "ulimit -f 8; head -c 100000 /dev/zero | tr '\\0' a | gh api x --input -",
        ],
        capture_output=True,
        text=True,
        env={
            "PATH": f"{install.BIN_DIR}:{real}:{_UV_DIR}:{_SYSTEM}",
            "HOME": str(tmp_path),
            **_UV_ENV,
        },
        timeout=60,
        check=False,
    )
    assert done.returncode != 0 and "[post-path-guard]" in done.stderr
    assert _calls(real) == []


def test_without_a_temp_folder_stdin_goes_unchecked_and_says_so(real, tmp_path):
    done = _run(
        real,
        ["api", "x", "--input", "-"],
        stdin="see /home/kim/x\n",
        env={"TMPDIR": str(tmp_path / "missing")},
    )
    assert done.returncode == 0 and "[post-path-guard] not checked" in done.stderr
    assert _calls(real)[0]["stdin"] == "see /home/kim/x\n"


def test_callers_descriptor_3_survives(real, tmp_path):
    (tmp_path / "three.txt").write_text("hello", encoding="utf-8")
    done = subprocess.run(
        ["bash", "-c", f"gh api x --input - 3<{tmp_path / 'three.txt'}"],
        input="clean",
        capture_output=True,
        text=True,
        env={
            "PATH": f"{install.BIN_DIR}:{real}:{_UV_DIR}:{_SYSTEM}",
            "HOME": str(tmp_path),
            "FAKE_READ_FD3": "1",
            **_UV_ENV,
        },
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert _calls(real)[0]["fd3"] == "hello" and _calls(real)[0]["stdin"] == "clean"


def test_trailing_empty_path_entry_means_the_current_folder(real, tmp_path):
    here = tmp_path / "here"
    here.mkdir()
    shutil.copy(real / "gh", here / "gh")
    path = f"{install.BIN_DIR}:{_tools(tmp_path)}:"
    done = _run(real, ["--version"], path=path, cwd=here)
    assert done.returncode == 0 and done.stdout == "fake-out\n"


@pytest.mark.parametrize("redirect", ["2>/dev/full", "2>&1 >/dev/null | true"])
def test_block_holds_when_stderr_is_closed(real, tmp_path, redirect):
    done = subprocess.run(
        ["bash", "-c", f"gh issue comment 1 --body /home/kim/x {redirect}"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env={
            "PATH": f"{install.BIN_DIR}:{real}:{_UV_DIR}:{_SYSTEM}",
            "HOME": str(tmp_path),
            **_UV_ENV,
        },
        timeout=60,
        check=False,
    )
    assert _calls(real) == [], done


def test_short_flag_of_more_than_one_byte_still_gets_stdin_checked(real):
    # 로캘이 C이면 셸의 `?`는 한 바이트다. 사본을 뜨는 조건이 글자 수에 기대면 안 된다.
    args = ["issue", "comment", "1", "-é-"]
    done = _run(real, args, stdin="see /home/kim/x\n", env={"LC_ALL": "C"})
    assert done.returncode == 42 and _calls(real) == []


def test_output_to_stdout_by_name_is_not_refused(real):
    args = ["release", "download", "v1", "-O", "/dev/stdout"]
    done = _run(real, args)
    assert done.returncode == 0 and [c["argv"] for c in _calls(real)] == [args]
