# SessionStart 훅 본체: 세션의 PATH 맨 앞에 대리 실행 파일 폴더를 넣는다
"""post-path-guard 설치기.

Claude Code는 SessionStart 훅에 `CLAUDE_ENV_FILE`을 주고, 그 파일에 적힌 셸
문장을 세션의 모든 Bash 호출 앞에 실행한다. 여기에 `bin/`을 PATH 앞에 두는
한 줄을 넣으면 그 세션에서 `gh`·`glab`은 대리 실행 파일로 풀린다.

SessionStart는 시작·재개·압축 때마다 다시 돌고 파일은 그대로 남으므로(실측
2026-12-13), 같은 줄이 이미 있으면 넣지 않는다.
"""

from __future__ import annotations

import shlex
import sys
from collections.abc import Mapping
from pathlib import Path

BIN_DIR = Path(__file__).resolve().parent / "bin"


def path_line(bin_dir: Path) -> str:
    """PATH 앞에 `bin_dir`을 두는 셸 문장 한 줄."""
    return f'export PATH={shlex.quote(str(bin_dir))}:"$PATH"'


def run(env: Mapping[str, str]) -> int:
    """env 파일에 PATH 줄을 넣는다.

    Args:
        env: 환경 변수. `CLAUDE_ENV_FILE`을 읽는다.

    Returns:
        0. `CLAUDE_ENV_FILE`이 없거나(SessionStart 밖) 파일을 쓰지 못하면 한 줄
        알리고 1(비차단 경고).
    """
    target = env.get("CLAUDE_ENV_FILE")
    if not target:
        print(
            "[post-path-guard] not installed (CLAUDE_ENV_FILE is not set)",
            file=sys.stderr,
        )
        return 1
    line = path_line(BIN_DIR)
    try:
        path = Path(target)
        existing = path.read_text(encoding="utf-8") if path.exists() else ""
        if line in existing.splitlines():
            return 0
        lead = "" if not existing or existing.endswith("\n") else "\n"
        with path.open("a", encoding="utf-8") as handle:
            handle.write(f"{lead}{line}\n")
    except (OSError, ValueError) as exc:
        print(f"[post-path-guard] not installed ({exc})", file=sys.stderr)
        return 1
    return 0
