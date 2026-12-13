# post_path_guard 대리 실행 파일을 로컬 GitLab 테스트 환경(실인스턴스)의 glab으로 검증하는 통합 테스트
"""`bin/glab`을 거친 실제 게시 테스트.

meta/infra/gitlab/의 온디맨드 환경이 떠 있을 때만 실행된다 — state.env가 없으면
전체 skip이다. 실행: `meta/infra/gitlab/run.sh uv run --directory meta pytest -m gitlab`.

가짜 CLI로는 볼 수 없는 것을 본다: 진짜 glab이 대리 실행 파일 아래에서 인자,
파일, 표준 입력을 그대로 받아 글을 올리는가, 막힌 호출은 인스턴스에 아무것도
남기지 않는가. 만든 이슈는 정리하지 않는다 — 환경이 run.sh teardown으로 일회성이다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

import pytest

from harness.post_path_guard import install

# `or` 폴백: 빈 문자열 TMPDIR도 /tmp로 — 셸의 ${TMPDIR:-/tmp}(run.sh)와 동일 의미론.
_STATE_DIR = Path(os.environ.get("TMPDIR") or "/tmp") / "atom-gitlab-infra"
_STATE_FILE = _STATE_DIR / "state.env"
_TIMEOUT = 60

pytestmark = [
    pytest.mark.gitlab,
    pytest.mark.skipif(
        not _STATE_FILE.exists(),
        reason="GitLab 테스트 환경 없음 — meta/infra/gitlab/run.sh로 기동",
    ),
]


@pytest.fixture(scope="module")
def gitlab() -> dict:
    """state.env를 읽고 격리된 설정 폴더로 glab 로그인을 마친 상태(smoke.sh의 레시피)."""
    if shutil.which("glab") is None:
        pytest.fail("glab CLI is not installed — cannot run the integration tests")
    raw = _STATE_FILE.read_text(encoding="utf-8")
    parsed = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    host = parsed["GITLAB_TESTENV_URL"].removeprefix("http://")
    env = {
        **os.environ,
        "GLAB_CONFIG_DIR": str(_STATE_DIR / "glab-pytest-post-path-guard"),
        "GLAB_SEND_TELEMETRY": "false",
        "GITLAB_HOST": host,
        "PATH": f"{install.BIN_DIR}{os.pathsep}{os.environ['PATH']}",
    }
    env.pop("ATOM_PATH_REVIEWED", None)
    login = subprocess.run(
        ["glab", "auth", "login", "--hostname", host, "--token", parsed["GITLAB_TESTENV_TOKEN"],
         "--api-protocol", "http", "--git-protocol", "http"],
        cwd=_STATE_DIR, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=_TIMEOUT, check=False,
    )  # fmt: skip
    if login.returncode != 0:
        pytest.fail(f"glab auth login 실패 (stale state.env 가능성):\n{login.stderr}")
    project = parsed["GITLAB_TESTENV_PROJECT"]
    return {
        "env": env,
        "project": project,
        "api": f"{parsed['GITLAB_TESTENV_URL']}/api/v4/projects/"
        f"{urllib.parse.quote(project, safe='')}",
        "path": f"projects/{urllib.parse.quote(project, safe='')}",
        "token": parsed["GITLAB_TESTENV_TOKEN"],
    }


def _glab(gitlab, args, *, stdin=None, extra_env=None):
    return subprocess.run(
        ["glab", *args],
        cwd=_STATE_DIR,
        env={**gitlab["env"], **(extra_env or {})},
        input=stdin,
        stdin=None if stdin is not None else subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=_TIMEOUT,
        check=False,
    )


def _get(gitlab, path):
    request = urllib.request.Request(
        f"{gitlab['api']}{path}", headers={"PRIVATE-TOKEN": gitlab["token"]}
    )
    with urllib.request.urlopen(request, timeout=10) as response:
        return json.load(response)


def _issue_by_title(gitlab, title):
    found = _get(gitlab, f"/issues?search={urllib.parse.quote(title)}&in=title")
    return [issue for issue in found if issue["title"] == title]


def test_glab_resolves_to_the_stand_in(gitlab):
    assert shutil.which("glab", path=gitlab["env"]["PATH"]) == str(
        install.BIN_DIR / "glab"
    )


def test_clean_posts_arrive_as_written(gitlab, tmp_path):
    title = f"post-path-guard clean {uuid.uuid4().hex[:8]}"
    body = "first line\nsecond with `code` and $dollar"
    created = _glab(
        gitlab,
        ["issue", "create", "-R", gitlab["project"], "-t", title, "-d", body, "--yes"],
    )
    assert created.returncode == 0, created.stderr
    (issue,) = _issue_by_title(gitlab, title)
    assert issue["description"] == body
    notes = f"{gitlab['path']}/issues/{issue['iid']}/notes"

    by_flag = _glab(
        gitlab,
        ["issue", "note", str(issue["iid"]), "-R", gitlab["project"], "-m", "by flag"],
    )
    assert by_flag.returncode == 0, by_flag.stderr

    note_file = tmp_path / "note.md"
    note_file.write_text("from a file\nline two", encoding="utf-8")
    by_file = _glab(gitlab, ["api", notes, "-X", "POST", "-F", f"body=@{note_file}"])
    assert by_file.returncode == 0, by_file.stderr

    by_stdin = _glab(
        gitlab,
        [
            "api",
            notes,
            "-X",
            "POST",
            "-H",
            "Content-Type: application/json",
            "--input",
            "-",
        ],
        stdin=json.dumps({"body": "from standard input"}),
    )
    assert by_stdin.returncode == 0, by_stdin.stderr

    stored = {note["body"] for note in _get(gitlab, f"/issues/{issue['iid']}/notes")}
    assert {"by flag", "from a file\nline two", "from standard input"} <= stored


def test_a_path_stops_the_post_and_nothing_is_created(gitlab, tmp_path):
    title = f"post-path-guard dirty {uuid.uuid4().hex[:8]}"
    args = [
        "issue",
        "create",
        "-R",
        gitlab["project"],
        "-t",
        title,
        "-d",
        "see /home/kim/x.py",
        "--yes",
    ]
    blocked = _glab(gitlab, args)
    assert blocked.returncode == 42
    assert "[post-path-guard] blocked: 1 local path" in blocked.stderr
    assert _issue_by_title(gitlab, title) == []

    released = _glab(gitlab, args, extra_env={"ATOM_PATH_REVIEWED": "1"})
    assert released.returncode == 0, released.stderr
    (issue,) = _issue_by_title(gitlab, title)
    assert issue["description"] == "see /home/kim/x.py"

    note_file = tmp_path / "note.md"
    note_file.write_text("in /tmp/x.sh\n", encoding="utf-8")
    notes = f"{gitlab['path']}/issues/{issue['iid']}/notes"
    before = len(_get(gitlab, f"/issues/{issue['iid']}/notes"))
    assert (
        _glab(
            gitlab, ["api", notes, "-X", "POST", "-F", f"body=@{note_file}"]
        ).returncode
        == 42
    )
    stdin_post = _glab(
        gitlab,
        [
            "api",
            notes,
            "-X",
            "POST",
            "-H",
            "Content-Type: application/json",
            "--input",
            "-",
        ],
        stdin=json.dumps({"body": "in /tmp/x.sh"}),
    )
    assert stdin_post.returncode == 42
    assert len(_get(gitlab, f"/issues/{issue['iid']}/notes")) == before
