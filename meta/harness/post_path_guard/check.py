# gh·glab이 보내려는 인자와 파일에서 로컬 절대 경로를 찾아 게시를 멈추는 검사기
"""post-path-guard 검사기.

`bin/gh`, `bin/glab`(PATH 대리 실행 파일)이 진짜 CLI를 실행하기 직전에 이
파일을 부른다: `python -I check.py <cli> <인자...>`. 파일로 불리므로 이 모듈은
`harness`의 다른 모듈을 import하지 않는다(표준 라이브러리만 쓴다).
종료 코드 0이면 대리 실행 파일이 진짜 CLI를 실행하고, EXIT_BLOCK이면 실행하지
않는다. 그 밖의 코드(이 모듈의 예외 포함)는 "검사하지 못함"이고 대리 실행
파일은 진짜 CLI를 그대로 실행한다(규칙 파일의 fail-open 선언).

하위 명령과 플래그의 이름을 읽지 않는다. 모든 인자를 같은 규칙으로 본다.

- 인자(또는 그 일부)가 존재하는 일반 파일을 가리키면 글자는 넘기고 내용을 본다.
- 그 밖의 인자는 글자 그대로 본다.
- 인자가 표준 입력을 가리키면(`-`, `--flag=-`, `-F-`, `key=@-`, `/dev/stdin`)
  표준 입력을 본다(대리 실행 파일이 사본을 넘긴다).
- 파일도 폴더도 아닌 것(FIFO, 프로세스 치환)은 읽으면 내용이 사라지므로 거부한다.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

# 대리 실행 파일이 "실행하지 말 것"으로 읽는 종료 코드. hookio의 차단 sentinel과
# 같은 값이고 같은 이유다: python(1, 2)·uv(2)의 자연 실패와 겹치지 않는다.
EXIT_BLOCK = 42

OVERRIDE_ENV = "ATOM_PATH_REVIEWED"

# 이보다 큰 파일은 본문일 수 없다고 본다. 실측한 본문 한도는 GitHub 65,536자,
# GitLab 1 MiB이고, `--input`의 JSON은 이스케이프로 본문의 여러 배가 될 수 있다.
MAX_BYTES = 8 * 1024 * 1024

MAX_REPORTED = 20
_EXCERPT = 120

# 홈 폴더 꼴: 구분자, home|Users, 구분자, 이름. 앞에 무엇이 붙어 있든 잡는다
# (`C:\Users\…`, `/c/Users/…`, `/var/home/…`, `file:///home/…`).
_HOME = re.compile(r"[/\\](?:home|Users)(?:/|\\{1,2})[\w.$-]+")

# 알려진 루트. 앞 글자 조건은 URL(`https://host/tmp/x`)과 상대 경로(`a/tmp/b`)를
# 거른다. 콜론 뒤(`log:/tmp/x`, `PATH=/usr/bin:/tmp/x`)는 경로의 시작으로 본다. 글자로 적힌 `\n`·`\t`·`\r` 바로 뒤는 줄·칸의 시작으로 본다(JSON 본문).
_ROOTS = re.compile(
    r"(?:(?<![\w./~-])|(?<=\\[ntr]))"
    r"(?:/root/|/tmp/|/var/tmp/|/run/user/|/mnt/[a-z]/|/var/folders/|/private/)[\w.-]"
)

# 홈 경로의 슬래시가 하이픈으로 바뀐 꼴(`-home-<이름>-…`). 낱말 안의 하이픈
# (`at-home-and-away`)은 거른다.
_SLUG = re.compile(r"(?<!\w)-(?:home|Users)-[A-Za-z0-9_]+-")

_PATTERNS = (_HOME, _ROOTS, _SLUG)

# 표준 입력을 가리키는 인자. bin/gh의 case 문과 같은 모양이어야 한다(대리 실행
# 파일이 사본을 뜨는 조건과 검사기가 그것을 읽는 조건이 갈리면 안 된다).
_STDIN_ARG = re.compile(r"(?:.*[=@]|-[^-])?(?:-|/dev/stdin|/dev/fd/0)", re.DOTALL)


@dataclass(frozen=True)
class Hit:
    """찾은 경로 하나.

    Attributes:
        source: 어디서 찾았는가(`argument <n>`, 파일 경로, `stdin`).
        line: 그 글 안의 줄 번호(1부터).
        excerpt: 찾은 자리 둘레의 글자.
    """

    source: str
    line: int
    excerpt: str


@dataclass
class Scan:
    """한 호출의 검사 결과.

    Attributes:
        count: 찾은 경로의 수.
        hits: 그중 보고할 앞쪽 MAX_REPORTED개.
        refused: 일반 파일이 아니어서 읽지 않은 인자들.
    """

    count: int = 0
    hits: list[Hit] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)


def runtime_values(env: Mapping[str, str], repo_root: Path | None) -> tuple[str, ...]:
    """이 기기의 홈 폴더와 저장소 루트 문자열을 돌려준다.

    알려진 루트 목록이 덮지 못하는 배치(`/data/work/…`)를 받친다. 절대 경로가
    아니거나 너무 짧은 값(`/`)은 아무 글에나 걸리므로 뺀다.

    Args:
        env: 환경 변수.
        repo_root: 저장소 루트. 모르면 None.

    Returns:
        글자 그대로 찾을 문자열들.
    """
    values = [env.get("HOME", ""), str(repo_root) if repo_root else ""]
    return tuple(
        v.rstrip("/") for v in values if v.startswith("/") and len(v.rstrip("/")) >= 4
    )


def find_hits(text: str, values: Sequence[str]) -> list[tuple[int, int]]:
    """글에서 로컬 절대 경로의 자리를 찾는다.

    Args:
        text: 검사할 글.
        values: 글자 그대로 찾을 실행 시점 값들.

    Returns:
        겹치는 것을 합친 (시작, 끝) 자리들, 시작 순.
    """
    spans = [m.span() for pattern in _PATTERNS for m in pattern.finditer(text)]
    for value in values:
        # 경로 낱말의 경계에서만: `/root`가 `contents/rootfs`에 걸리면 안 된다.
        literal = re.compile(rf"(?<![\w.~-]){re.escape(value)}(?![\w-])")
        spans.extend(m.span() for m in literal.finditer(text))
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _candidates(arg: str) -> list[str]:
    """인자에서 파일 이름일 수 있는 부분들: 전체, `=` 뒤, `@` 뒤, 짧은 플래그 뒤."""
    out = [arg]
    if "=" in arg:
        out.append(arg.split("=", 1)[1])
    if "@" in arg:
        out.append(arg.split("@", 1)[1])
    if len(arg) > 2 and arg[0] == "-" and arg[1] != "-":
        out.append(arg[2:])
    return [c for c in out if c]


def reads_stdin(arg: str) -> bool:
    """인자가 표준 입력을 가리키는가."""
    return _STDIN_ARG.fullmatch(arg) is not None


def _add_hits(result: Scan, source: str, text: str, values: Sequence[str]) -> None:
    """글에서 찾은 것을 결과에 더한다. 줄 번호와 발췌는 보고할 것만 만든다."""
    spans = find_hits(text, values)
    result.count += len(spans)
    for start, end in spans[: MAX_REPORTED - len(result.hits)]:
        line = text.count("\n", 0, start) + 1
        left = max(text.rfind("\n", 0, start) + 1, start - _EXCERPT // 2)
        right = text.find("\n", end)
        right = min(len(text) if right == -1 else right, end + _EXCERPT // 2)
        result.hits.append(Hit(source, line, text[left:right].strip()))


def _file_text(name: str) -> tuple[bool, str | None]:
    """일반 파일의 내용을 읽는다.

    Returns:
        (읽었는가, 글). 읽지 못하면 (False, None) — 호출자가 인자를 글자로 본다.
        읽었지만 본문일 수 없으면(크거나 NUL) (True, None).
    """
    try:
        if os.path.getsize(name) > MAX_BYTES:
            return True, None
        with open(name, "rb") as handle:
            return True, _text_of(handle.read(MAX_BYTES + 1))
    except OSError:
        return False, None


def _text_of(data: bytes) -> str | None:
    """본문일 수 있는 바이트만 글로 바꾼다. 크거나 NUL이 있으면 None."""
    if len(data) > MAX_BYTES or b"\x00" in data:
        return None
    return data.decode("utf-8", errors="replace")


def scan(args: Sequence[str], stdin: bytes, values: Sequence[str]) -> Scan:
    """한 호출의 모든 인자를 검사한다.

    Args:
        args: CLI 이름을 뺀 인자들.
        stdin: 표준 입력의 사본. 인자가 표준 입력을 가리킬 때만 본다.
        values: 글자 그대로 찾을 실행 시점 값들.

    Returns:
        찾은 경로와 거부한 인자.
    """
    result = Scan()
    stdin_done = False
    for index, arg in enumerate(args, start=1):
        if reads_stdin(arg):
            if not stdin_done:
                stdin_done = True
                text = _text_of(stdin)
                if text is not None:
                    _add_hits(result, "stdin", text, values)
            continue
        existing = next((c for c in _candidates(arg) if os.path.exists(c)), None)
        if existing is not None and not os.path.isdir(existing):
            if os.path.realpath(existing) == os.path.realpath(os.devnull):
                continue
            if not os.path.isfile(existing):
                result.refused.append(existing)
                continue
            was_read, text = _file_text(existing)
            if was_read:
                if text is not None:
                    _add_hits(result, existing, text, values)
                continue
        _add_hits(result, f"argument {index}", arg, values)
    return result


def _report(cli: str, result: Scan, released: str | None) -> str:
    count = result.count
    lines = []
    if result.refused:
        lines.append(
            f"[post-path-guard] blocked: `{cli}` was given a source that is not a "
            "regular file, so its content cannot be checked and passed on. "
            "Write the text to a file and name that file."
        )
        lines.extend(f"  not a regular file: {name}" for name in result.refused)
    if count:
        lines.append(
            f"[post-path-guard] blocked: {count} local path(s) in what `{cli}` "
            "was about to send. Nothing was sent."
        )
        for hit in result.hits:
            lines.append(f"  {hit.source}:{hit.line}: {hit.excerpt}")
        if count > len(result.hits):
            lines.append(f"  ... and {count - len(result.hits)} more")
        lines.append(
            "Cut each path down to the part inside the repository; replace a path "
            "that points outside it with a marker such as <local path>. When the "
            "text is someone else's output recorded verbatim, say at its top what "
            "was cut or replaced."
        )
        if released is not None:
            lines.append(f"{OVERRIDE_ENV}={released} does not match the count above.")
        lines.append(
            "If none of these is a path on a machine (an example, a pattern being "
            f"described), put {OVERRIDE_ENV}={count} before the command."
        )
    return "\n".join(lines)


def decide(
    cli: str,
    args: Sequence[str],
    stdin: bytes,
    env: Mapping[str, str],
    values: Sequence[str],
) -> int:
    """검사하고 종료 코드를 정한다. 막을 때는 이유를 stderr에 쓴다.

    Args:
        cli: 대리하는 CLI의 이름(메시지용).
        args: CLI 이름을 뺀 인자들.
        stdin: 표준 입력의 사본.
        env: 환경 변수(해제 값을 읽는다).
        values: 글자 그대로 찾을 실행 시점 값들.

    Returns:
        0(실행) 또는 EXIT_BLOCK(실행하지 않음).
    """
    result = scan(args, stdin, values)
    released = env.get(OVERRIDE_ENV)
    if not result.refused:
        if not result.count:
            return 0
        if released == str(result.count):
            return 0
    try:
        print(_report(cli, result, released), file=sys.stderr, flush=True)
    except OSError:
        pass  # stderr가 닫혀 있어도 판정은 그대로다: 알리지 못할 뿐 보내지 않는다.
    return EXIT_BLOCK


def main(argv: Sequence[str]) -> int:
    """모듈 진입점. 예외는 한 줄로 알리고 "검사하지 못함"(1)으로 끝낸다."""
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")
    try:
        cli, args = (argv[0], argv[1:]) if argv else ("gh", [])
        stdin = b""
        if any(reads_stdin(arg) for arg in args):
            stdin = sys.stdin.buffer.read(MAX_BYTES + 1)
        repo_root = Path(__file__).resolve().parents[3]
        return decide(
            cli, args, stdin, os.environ, runtime_values(os.environ, repo_root)
        )
    except Exception as exc:  # noqa: BLE001 — 어떤 고장도 게시를 막지 않는다(fail-open)
        try:
            print(
                f"[post-path-guard] internal error: {type(exc).__name__}: {exc}",
                file=sys.stderr,
            )
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    _code = main(sys.argv[1:])
    # 닫힌 stderr를 인터프리터가 끝날 때 다시 비우다 실패하면 종료 코드가 바뀌고,
    # 대리 실행 파일은 그것을 "검사하지 못함"으로 읽는다. 판정 코드를 그대로 낸다.
    try:
        sys.stderr.flush()
    except OSError:
        pass
    os._exit(_code)
