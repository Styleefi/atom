# gh·glab이 보내려는 인자와 파일에서 로컬 절대 경로를 찾아 게시를 멈추는 검사기
"""post-path-guard 검사기.

`bin/gh`, `bin/glab`(PATH 대리 실행 파일)이 진짜 CLI를 실행하기 직전에 이
파일을 부른다: `python -I check.py <cli> <인자...>`. 파일로 불리므로 이 모듈은
`harness`의 다른 모듈을 import하지 않는다(표준 라이브러리만 쓴다).
종료 코드 0이면 대리 실행 파일이 진짜 CLI를 실행하고, EXIT_BLOCK이면 실행하지
않는다. 그 밖의 코드(이 모듈의 예외 포함)는 "검사하지 못함"이고 대리 실행
파일은 진짜 CLI를 그대로 실행한다(규칙 파일의 fail-open 선언).

하위 명령과 플래그의 이름을 읽지 않는다. 인자와 파일, 표준 입력을 다루는 사례는
`tests/`에 있다.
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

# 대리 실행 파일이 표준 입력의 사본을 떠서 검사기의 표준 입력으로 줄 때 세운다.
STDIN_ENV = "POST_PATH_GUARD_STDIN"

# 이보다 큰 파일은 본문일 수 없다고 본다. 실측한 본문 한도는 GitHub 65,536자,
# GitLab 1 MiB이고, `--input`의 JSON은 이스케이프로 본문의 여러 배가 될 수 있다.
MAX_BYTES = 8 * 1024 * 1024

MAX_REPORTED = 20
_EXCERPT = 120

# 홈 폴더 꼴: 구분자, home|Users, 구분자, 이름. 앞에 무엇이 붙어 있든 잡는다
# (`C:\Users\…`, `/c/Users/…`, `/var/home/…`, `file:///home/…`).
_HOME = re.compile(r"[/\\](?:home|Users)(?:/|\\{1,2})[\w.$-]+")

# JSON 본문에 글자로 적힌 이스케이프(`\n`, `\u000a`, `\u003e`) 뒤,
# 밑줄 강조(`_/tmp/x_`, `__/tmp/x__`)의 밑줄 뒤.
# `$_/tmp/x`의 밑줄은 변수 이름이다.
_AFTER_ESCAPE = r"(?<=\\[ntr])|(?<=\\u00(?:[01][0-9a-fA-F]|2[267]|3[cCeE]))"
_AFTER_UNDERSCORE = rf"(?:(?<![\w./~$-])|{_AFTER_ESCAPE})_+"
_AFTER_FLAG = r"(?<=(?<![\w./~-])-[A-Za-z])"
_GLUED = f"{_AFTER_ESCAPE}|{_AFTER_UNDERSCORE}"

# 알려진 루트. 앞 글자 조건은 URL(`https://host/tmp/x`)과 상대 경로(`a/tmp/b`)를
# 거른다. 콜론 뒤(`log:/tmp/x`, `PATH=/usr/bin:/tmp/x`)와 `file://` 뒤, 한 글자
# 플래그 뒤(`-o/tmp/x`)는 경로의 시작으로 본다.
_ROOTS = re.compile(
    rf"(?:(?<![\w./~-])|(?<=file://)|{_AFTER_FLAG}|{_GLUED})"
    r"(?:/root/|/tmp/|/var/tmp/|/run/user/|/mnt/[a-z]/|/var/folders/|/private/)[\w.-]"
)

# 홈 경로의 슬래시가 하이픈으로 바뀐 꼴(`-home-<이름>-…`). 낱말 안의 하이픈
# (`at-home-and-away`)은 거른다.
_SLUG = re.compile(rf"(?:(?<!\w)|{_GLUED})-(?:home|Users)-[A-Za-z0-9_]+-")

_PATTERNS = (_HOME, _ROOTS, _SLUG)

_FILE_HEAD = re.compile(r"|@|.*=@|-[A-Za-z]=?|--[\w-]+=")

# JSON 본문에서 슬래시를 적는 다른 꼴. 맞춰 보기 전에 슬래시로 되돌린다.
_ESCAPED_SLASH = re.compile(r"\\/|\\u002[fF]")

_FD_NAME = re.compile(r"/dev/(stdin|stdout|stderr|tty)|/(?:dev|proc/self)/fd/(\d+)")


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
        literal = re.compile(
            rf"(?:(?<![\w.~-])|{_AFTER_FLAG}|{_GLUED}){re.escape(value)}(?![\w-])"
        )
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
    if len(arg) > 2 and arg[0] == "-" and arg[1].isalpha():
        out.append(arg[2:])
    return sorted((c for c in out if c), key=len, reverse=True)


def _descriptor(arg: str) -> str | None:
    """인자의 후보 가운데 호출자의 디스크립터 이름이 있으면 그 종류를 돌려준다.

    Returns:
        "named"(표준 입력이거나 출력·터미널: 열지 않는다),
        "refuse"(그 밖의 디스크립터: 프로세스 치환), 그런 후보가 없으면 None.
    """
    for candidate in _candidates(arg):
        if candidate == "-":
            return "named"
        match = _FD_NAME.fullmatch(candidate)
        if match:
            number = match.group(2)
            return "named" if number is None or int(number) <= 2 else "refuse"
    return None


def _add_hits(result: Scan, source: str, text: str, values: Sequence[str]) -> None:
    """글에서 찾은 것을 결과에 더한다. 줄 번호와 발췌는 보고할 것만 만든다."""
    text = _ESCAPED_SLASH.sub("/", text)
    spans = find_hits(text, values)
    result.count += len(spans)
    for start, end in spans[: MAX_REPORTED - len(result.hits)]:
        line = text.count("\n", 0, start) + 1
        left = max(text.rfind("\n", 0, start) + 1, start - _EXCERPT // 2)
        right = text.find("\n", end)
        right = min(len(text) if right == -1 else right, end + _EXCERPT // 2)
        excerpt = text[left:right].strip()[: 2 * _EXCERPT]
        result.hits.append(Hit(source, line, excerpt))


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


def scan(args: Sequence[str], stdin: bytes | None, values: Sequence[str]) -> Scan:
    """한 호출을 검사한다.

    Args:
        args: CLI 이름을 뺀 인자들.
        stdin: 대리 실행 파일이 뜬 표준 입력의 사본. 뜨지 않았으면 None.
        values: 글자 그대로 찾을 실행 시점 값들.

    Returns:
        찾은 경로와 거부한 인자.
    """
    result = Scan()
    if stdin is not None:
        text = _text_of(stdin)
        if text is not None:
            _add_hits(result, "stdin", text, values)
    for index, arg in enumerate(args, start=1):
        kind = _descriptor(arg)
        if kind == "refuse":
            result.refused.append(arg)
            continue
        source = f"argument {index}"
        if kind is None and _scan_named_file(result, source, arg, values):
            continue
        _add_hits(result, source, arg, values)
    return result


def _scan_named_file(
    result: Scan, source: str, arg: str, values: Sequence[str]
) -> bool:
    """인자의 후보 가운데 읽을 수 있는 일반 파일의 내용을 검사한다."""
    special = None
    found = False
    for candidate in _candidates(arg):
        if not os.path.exists(candidate) or os.path.isdir(candidate):
            continue
        if os.path.isfile(candidate):
            was_read, text = _file_text(candidate)
            if not was_read:
                continue
            if text is not None:
                _add_hits(result, candidate, text, values)
            if not found:
                # 후보는 인자의 끝부분이다.
                head = arg[: len(arg) - len(candidate)]
                spaced = any(ch.isspace() for ch in head)
                named = not spaced and _FILE_HEAD.fullmatch(head)
                _add_hits(result, source, head if named else arg, values)
            found = True
        elif os.path.realpath(candidate) != os.path.realpath(os.devnull):
            special = special or candidate
    if found:
        return True
    if special is not None:
        result.refused.append(special)
        return True
    return False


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
            f"[post-path-guard] blocked: {count} local path(s) in this `{cli}` "
            "call. The real CLI was not run."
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
        if not result.refused:
            if released is not None:
                lines.append(
                    f"{OVERRIDE_ENV}={released} does not match the count above."
                )
            lines.append(
                "If none of these is a path on a machine (an example, a pattern being "
                "described), or the call sends none of them (a clone or download "
                f"destination), put {OVERRIDE_ENV}={count} before the command."
            )
    return "\n".join(lines)


def decide(
    cli: str,
    args: Sequence[str],
    stdin: bytes | None,
    env: Mapping[str, str],
    values: Sequence[str],
) -> int:
    """검사하고 종료 코드를 정한다. 막을 때는 이유를 stderr에 쓴다.

    Args:
        cli: 대리하는 CLI의 이름(메시지용).
        args: CLI 이름을 뺀 인자들.
        stdin: 표준 입력의 사본. 없으면 None.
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
        stdin = None
        if os.environ.get(STDIN_ENV) == "1":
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
