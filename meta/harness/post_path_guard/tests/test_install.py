# post_path_guard 설치기(SessionStart 훅 본체)와 대리 실행 파일의 배치 테스트
"""설치기와 `bin/` 파일의 상태 테스트."""

from __future__ import annotations

import os
import shutil
import subprocess

import pytest

from harness.post_path_guard import install

GH = install.BIN_DIR / "gh"
GLAB = install.BIN_DIR / "glab"


def test_no_env_file_warns(capsys):
    assert install.run({}) == 1
    assert "[post-path-guard] not installed" in capsys.readouterr().err


def test_line_is_written_once(tmp_path):
    env_file = tmp_path / "env.sh"
    env = {"CLAUDE_ENV_FILE": str(env_file)}
    for _ in range(3):
        assert install.run(env) == 0
    assert (
        env_file.read_text(encoding="utf-8")
        == install.path_line(install.BIN_DIR) + "\n"
    )


def test_line_is_appended_after_other_content(tmp_path):
    env_file = tmp_path / "env.sh"
    env_file.write_text("export A=1", encoding="utf-8")
    assert install.run({"CLAUDE_ENV_FILE": str(env_file)}) == 0
    assert env_file.read_text(encoding="utf-8").splitlines() == [
        "export A=1",
        install.path_line(install.BIN_DIR),
    ]


def test_unwritable_target_warns_and_does_not_raise(tmp_path, capsys):
    assert install.run({"CLAUDE_ENV_FILE": str(tmp_path)}) == 1
    assert "[post-path-guard] not installed" in capsys.readouterr().err


def test_sourced_line_puts_the_stand_in_first(tmp_path):
    env_file = tmp_path / "env.sh"
    install.run({"CLAUDE_ENV_FILE": str(env_file)})
    out = subprocess.run(
        ["bash", "-c", f'. "{env_file}"; command -v gh; command -v glab'],
        capture_output=True,
        text=True,
        check=True,
    )
    assert out.stdout.split() == [str(GH), str(GLAB)]


def test_stand_ins_are_executable_and_identical():
    # 실행 비트가 빠지면 셸은 이 파일을 건너뛰고 진짜 CLI를 실행한다(조용한 꺼짐).
    assert os.access(GH, os.X_OK) and os.access(GLAB, os.X_OK)
    assert GH.read_bytes() == GLAB.read_bytes()
    assert b"\r" not in GH.read_bytes()


@pytest.mark.skipif(
    os.environ.get("CLAUDECODE") != "1",
    reason="Claude Code 세션 밖 — PATH 설치는 세션 안에서만 확인된다",
)
def test_gh_resolves_to_a_stand_in_inside_a_session():
    # 다른 체크아웃(worktree)의 대리 실행 파일이어도 된다: 세션이 시작한 곳의 것이 실린다.
    tail = ("harness", "post_path_guard", "bin")
    for name in ("gh", "glab"):
        found = shutil.which(name)
        assert found is not None and tuple(found.split(os.sep)[-4:-1]) == tail, (
            f"`{name}` resolves to {found!r}, not to the post-path-guard stand-in: "
            "the guard is off in this session. Restart the session (the "
            "SessionStart hook installs it)."
        )
