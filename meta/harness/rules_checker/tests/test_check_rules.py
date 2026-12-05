# rules_checker의 정상 경로와 실패 경로를 픽스처로 검증하는 테스트
"""rules_checker 테스트.

가짜 저장소(tmp_path)를 만들어 정상 규칙과 각 위반 유형(필드 누락, 잘못된
enum, 깨진 YAML, 없는 배포 대상, 미배포 선언, 미검증 그릇 거부, 템플릿
드리프트, 인벤토리 커버리지)을 검증하고, 마지막에 실제 저장소의 규칙이
전부 통과하는지 통합 확인한다.

인벤토리 검사가 check_rules에 연결되어 있으므로 모든 픽스처는 정합한
meta/README.md를 가져야 한다. 이를 개별 테스트에 떠넘기지 않도록 make_repo가
골격을 만들고 write_rule이 규칙 행을 자동으로 채운다. 인벤토리 자체를 다루는
테스트는 write_inventory로 파일을 통째로 써서 원하는 상태(위반 상태든, 포맷
내성을 보는 정합 상태든)를 명시적으로 구성한다.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness.rules_checker import check_rules as check_rules_module
from harness.rules_checker.check_rules import (
    HOOK_COMMAND_BLOCKING,
    HOOK_COMMAND_NON_BLOCKING,
    INVENTORY_ROW_RE,
    _active_lines,
    _import_lines,
    check_rules,
    find_repo_root,
)

# 인벤토리 골격. 표 헤더 셀에는 백틱을 쓰지 않는다(항목으로 오인되므로).
# 마커 주석은 헬퍼가 행을 끼워 넣는 위치이며 추출 대상이 아니다.
RULES_MARKER = "<!-- rules-end -->"
ARTIFACTS_MARKER = "<!-- artifacts-end -->"
INVENTORY_SKELETON = (
    "# fixture inventory\n\n"
    "## Rules\n\n"
    "| id | notes |\n| --- | --- |\n"
    f"{RULES_MARKER}\n\n"
    "## Functional artifacts\n\n"
    "| name | notes |\n| --- | --- |\n"
    f"{ARTIFACTS_MARKER}\n"
)


def rule_violations(root: Path) -> list[str]:
    """인벤토리 보류 안내·동기화 파일 부재 위반을 뺀 위반 목록을 돌려준다.

    규칙 위반이 있으면 인벤토리 검사가 미뤄지고 그 사실이 위반으로 따라붙고,
    baseline 파일을 지우는 픽스처는 부재 위반이 따라붙는다. 규칙 검사 자체를
    다루는 테스트가 매번 그것까지 세면 불필요한 결합이 생기므로 걸러낸다 —
    보류 동작은 test_inventory_deferred_while_a_rule_is_violating 계열에,
    부재 위반은 test_missing_template_is_reported·
    test_missing_root_claude_md_is_reported·
    test_both_sync_files_missing_are_reported에 있다. 부재 필터는
    부재 위반의 고유 문구로만
    거른다 — "does not exist" 류 범용 문구로 거르면 규칙 쪽 missing-target
    위반까지 걸러진다.
    """
    return [
        v
        for v in check_rules(root)
        if "coverage was not checked" not in v
        and "template sync target is missing" not in v
    ]


def make_repo(tmp_path: Path) -> Path:
    """meta/rules/ 골격·빈 인벤토리·동기화 baseline을 가진 가짜 저장소를 만든다.

    동기화 파일(루트 CLAUDE.md·child 템플릿) 부재가 위반이므로(#38) import
    없는 동기화된 baseline 쌍을 기본 제공한다 — 부재 자체를 다루는 테스트는
    baseline을 명시적으로 지우고, import를 쓰는 테스트는 deploy_claude_md로
    양쪽을 함께 쓴다.

    Args:
        tmp_path: pytest가 제공하는 임시 디렉토리.

    Returns:
        가짜 저장소 루트 경로.
    """
    (tmp_path / "meta" / "rules").mkdir(parents=True)
    (tmp_path / "meta" / "README.md").write_text(INVENTORY_SKELETON, encoding="utf-8")
    (tmp_path / "CLAUDE.md").write_text("# fixture claude\n", encoding="utf-8")
    template = tmp_path / "meta" / "templates" / "CLAUDE.template.md"
    template.parent.mkdir(parents=True)
    template.write_text("# fixture template\n", encoding="utf-8")
    return tmp_path


def deploy_claude_md(root: Path, *imports: str) -> None:
    """루트 CLAUDE.md와 child 템플릿에 같은 import 목록을 함께 쓴다.

    한쪽에만 쓰면 템플릿 동기화 드리프트 위반이 따라붙으므로, import를 쓰는
    green-path 테스트는 이 헬퍼로 두 파일을 동기 상태로 유지한다.
    """
    text = "".join(f"{line}\n" for line in imports)
    (root / "CLAUDE.md").write_text(text, encoding="utf-8")
    (root / "meta" / "templates" / "CLAUDE.template.md").write_text(
        text, encoding="utf-8"
    )


def write_inventory(root: Path, text: str) -> None:
    """인벤토리를 통째로 덮어쓴다.

    자동 유지되는 골격 대신 원하는 상태를 직접 구성할 때 쓴다 — 위반 상태든,
    포맷 내성을 보는 정합 상태든.
    """
    (root / "meta" / "README.md").write_text(text, encoding="utf-8")


def _add_inventory_row(root: Path, marker: str, name: str) -> None:
    """마커 바로 앞에 항목 행 하나를 끼워 넣는다."""
    path = root / "meta" / "README.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace(marker, f"| `{name}` | fixture |\n{marker}"), encoding="utf-8"
    )


def list_artifact(root: Path, name: str) -> None:
    """인벤토리의 Functional artifacts 표에 아티팩트를 등재한다."""
    _add_inventory_row(root, ARTIFACTS_MARKER, name)


def make_role(root: Path, relative: str, text: str) -> Path:
    """.claude/agents/ 아래에 파일 하나를 만든다(하위 디렉토리 포함)."""
    path = root / ".claude" / "agents" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def role_definition(name: str) -> str:
    """frontmatter에 name을 가진 최소 역할 정의 본문을 돌려준다."""
    return f"---\nname: {name}\ndescription: fixture role\n---\n\nbody\n"


def list_role(root: Path, name: str) -> None:
    """인벤토리 끝에 Agent roles 섹션(없으면 만든다)과 역할 행을 덧붙인다."""
    path = root / "meta" / "README.md"
    text = path.read_text(encoding="utf-8")
    if "## Agent roles\n" not in text:
        text += "\n## Agent roles\n\n| name | behavior |\n| --- | --- |\n"
    path.write_text(text + f"| `{name}` | fixture |\n", encoding="utf-8")


def write_rule(root: Path, name: str, body: str) -> Path:
    """meta/rules/ 아래에 규칙 파일을 만들고 인벤토리에 등재한다.

    체커와 동일하게 README.md는 규칙이 아니므로 등재하지 않는다.
    """
    path = root / "meta" / "rules" / name
    path.write_text(body, encoding="utf-8")
    if name != "README.md":
        _add_inventory_row(root, RULES_MARKER, path.stem)
    return path


def make_harness_package(root: Path, name: str) -> None:
    """import·`python -m` 실행이 가능한 하니스 패키지 디렉토리를 만든다."""
    package = root / "meta" / "harness" / name
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "__main__.py").write_text("", encoding="utf-8")


def make_infra_stack(root: Path, name: str) -> None:
    """인프라 스택 디렉토리를 만든다."""
    (root / "meta" / "infra" / name).mkdir(parents=True, exist_ok=True)


def claude_md_rule(rule_id: str, deployed_to: str) -> str:
    """deployed-to를 지정한 claude-md 규칙 본문을 만든다.

    valid_rule이 위임하는 공용 frontmatter 템플릿이다(#42) — #38 pin 테스트
    전용이 아니므로 여기를 고치면 모든 claude-md 픽스처의 형태가 바뀐다.
    """
    return (
        f"---\nid: {rule_id}\ntier: principle\nenforce: claude-md\n"
        f"deployed-to: {deployed_to}\n---\n\nbody\n"
    )


def valid_rule(rule_id: str) -> str:
    """유효한 claude-md 규칙 본문을 만든다.

    claude_md_rule에 위임한다 — frontmatter 템플릿을 두 헬퍼가 독립 보유하면
    스키마 변경 시 한쪽만 고쳐져 서로 다른 규칙 형태를 검사하게 된다(#42).
    """
    return claude_md_rule(rule_id, "CLAUDE.md")


def test_valid_rule_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    assert check_rules(root) == []


def test_readme_is_excluded(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    # frontmatter 없는 README가 있어도 위반이 아니어야 한다.
    write_rule(root, "README.md", "# not a rule\n")
    assert check_rules(root) == []


def test_missing_required_field(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "no-target.md",
        "---\nid: no-target\ntier: principle\nenforce: claude-md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "missing required field" in violations[0]
    assert "deployed-to" in violations[0]


def test_missing_tier_field(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "no-tier.md",
        "---\nid: no-tier\nenforce: claude-md\ndeployed-to: CLAUDE.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "missing required field" in violations[0]
    assert "tier" in violations[0]


def test_invalid_tier_enum(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "bad-tier.md",
        "---\nid: bad-tier\ntier: law\nenforce: claude-md\ndeployed-to: CLAUDE.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "invalid tier value 'law'" in violations[0]


@pytest.mark.parametrize(
    ("field_lines", "expected"),
    [
        ("tier: {a: b}\nenforce: claude-md", "invalid tier value"),
        ("tier: convention\nenforce: {a: b}", "invalid enforce value"),
    ],
    ids=["tier", "enforce"],
)
def test_non_string_enum_is_invalid_not_a_crash(
    tmp_path: Path, field_lines: str, expected: str
) -> None:
    # 비문자열(비해시형) tier/enforce는 `in VALID_*` 멤버십에서 TypeError로
    # 새지 않고 기존 invalid-value 메시지로 깨끗하게 보고돼야 한다(#43).
    # enforce 케이스는 PR #93 R1 F6 — fuzz의 유일한 비문자열 케이스는 tier에서
    # 조기 return해 enforce 가드가 미핀이었다(mutation 생존 실측).
    root = make_repo(tmp_path)
    write_rule(
        root,
        "bad-enum.md",
        f"---\nid: bad-enum\n{field_lines}\ndeployed-to: CLAUDE.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert expected in violations[0]
    assert "internal checker error" not in violations[0]


def test_invalid_enforce_enum(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "bad-enum.md",
        "---\nid: bad-enum\ntier: convention\nenforce: cron\ndeployed-to: CLAUDE.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "invalid enforce value 'cron'" in violations[0]


def test_broken_yaml_reported_not_raised(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "broken.md", "---\nid: [unclosed\n---\n")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "invalid YAML" in violations[0]


def test_duplicate_frontmatter_key_is_rejected(tmp_path: Path) -> None:
    # #38: safe_load의 last-win은 사람이 보는 선언과 checker 판정을 어긋나게
    # 한다(enforce: hook 뒤 enforce: claude-md가 claude-md로 침묵 통과).
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-rule.md",
        "---\nid: my-rule\ntier: convention\nenforce: hook\n"
        "enforce: claude-md\ndeployed-to: CLAUDE.md\n---\n\nbody\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "invalid YAML in frontmatter" in violations[0]
    assert "enforce" in violations[0]


def test_anchor_alias_frontmatter_still_parses(tmp_path: Path) -> None:
    # 커스텀 로더가 표준 YAML 기능(앵커/별칭)을 깨지 않는지 방어 핀.
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-rule.md",
        "---\nid: &a my-rule\ntier: convention\nenforce: claude-md\n"
        "deployed-to: CLAUDE.md\nnote: *a\n---\n\nbody\n",
    )
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    assert check_rules(root) == []


def test_id_filename_mismatch(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "actual-name.md", valid_rule("other-name"))
    deploy_claude_md(root, "@meta/rules/actual-name.md")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "does not match filename stem" in violations[0]


def test_missing_deploy_target(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    (root / "CLAUDE.md").unlink()  # baseline 제거 — 대상 부재 시나리오
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "does not exist" in violations[0]


def test_declared_but_not_deployed(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    (root / "CLAUDE.md").write_text("# no import here\n", encoding="utf-8")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "declared but not actually deployed" in violations[0]


def test_claude_md_arbitrary_file_is_rejected(tmp_path: Path) -> None:
    # #38: import가 실재해도 루트 CLAUDE.md가 아니면 배포가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", claude_md_rule("my-rule", "docs/notes.md"))
    (root / "docs").mkdir()
    (root / "docs" / "notes.md").write_text(
        "@meta/rules/my-rule.md\n", encoding="utf-8"
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "exactly 'CLAUDE.md'" in violations[0]


def test_claude_md_pin_does_not_mask_missing_target(tmp_path: Path) -> None:
    # pin 위반이 존재 검사를 가리지 않는다(skill 형태 검사와 대칭).
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", claude_md_rule("my-rule", "docs/missing.md"))
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("exactly 'CLAUDE.md'" in v for v in violations)
    assert any("does not exist" in v for v in violations)


def test_claude_md_dot_slash_variant_is_rejected(tmp_path: Path) -> None:
    # raw 문자열 비교라 논리적 동치 표기도 거부한다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", claude_md_rule("my-rule", "./CLAUDE.md"))
    (root / "CLAUDE.md").write_text("# base\n", encoding="utf-8")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "exactly 'CLAUDE.md'" in violations[0]


def test_claude_md_absolute_variant_is_rejected(tmp_path: Path) -> None:
    # 절대경로 표기는 pin과 bad_path 둘 다 걸린다 — 누적 보고 확인.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", claude_md_rule("my-rule", "/CLAUDE.md"))
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("exactly 'CLAUDE.md'" in v for v in violations)
    assert any("repo-root-relative" in v for v in violations)


# 활성 줄 스캐너의 동결 문법 코퍼스(#38, PR #75의 _SEGMENT_CORPUS 패턴).
# 각 항목: (텍스트, imp가 활성 독립 import로 인정되는가, 라벨). 라벨은 실패
# 메시지용이자 케이스의 계약 설명이다 — 모델 밖 구문 확장 요구는 결함이
# 아니라 문서화된 한계로 triage한다(스캐너 docstring 참조).
_SCANNER_IMP = "@meta/rules/my-rule.md"
_SCANNER_CORPUS = [
    (f"{_SCANNER_IMP}\n", True, "독립 활성 줄은 인정"),
    (f"# head\n\n{_SCANNER_IMP}\n", True, "다른 활성 줄과 공존해도 인정"),
    (f"<!-- {_SCANNER_IMP} -->\n", False, "단일 줄 주석 속은 불인정"),
    ("@meta/rules/my<!-- x -->-rule.md\n", False, "스팬 공백 치환이 토큰 융합 차단"),
    (f"<!--\n{_SCANNER_IMP}\n-->\n", False, "여러 줄 주석 속은 불인정"),
    (
        f"<!-- start\n{_SCANNER_IMP}\nend -->\n{_SCANNER_IMP}\n",
        True,
        "주석 종료 후 독립 줄은 활성",
    ),
    (f"<!--\nc\n-->{_SCANNER_IMP}\n", False, "닫는 줄 잔여는 활성이나 독립 줄은 아님"),
    (f"```\n{_SCANNER_IMP}\n```\n", False, "``` 펜스 속은 불인정"),
    (f"```python\n{_SCANNER_IMP}\n```\n", False, "info string 펜스도 동일"),
    (f"~~~\n{_SCANNER_IMP}\n~~~\n", False, "~~~ 펜스 속은 불인정"),
    (f"```\nx\n~~~\n{_SCANNER_IMP}\n```\n", False, "~~~는 ``` 펜스를 닫지 못함"),
    (f"```\n{_SCANNER_IMP}\n", False, "미종결 펜스는 EOF까지 비활성(fail-safe)"),
    (f"<!--\n```\n-->\n{_SCANNER_IMP}\n", True, "주석 안 펜스 마커는 펜스를 열지 않음"),
    (
        f"```\n<!--\n```\n{_SCANNER_IMP}\n",
        True,
        "펜스 안 <!--는 주석으로 전이하지 않음",
    ),
    (f"    {_SCANNER_IMP}\n", False, "들여쓰기 줄(코드 블록)은 불인정"),
    (f"see {_SCANNER_IMP} in\n", False, "인라인 언급은 불인정"),
    (f"{_SCANNER_IMP}@meta/rules/other.md\n", False, "무공백 연접은 불일치로 수렴"),
]


def test_active_import_scanner_corpus() -> None:
    for text, expected, label in _SCANNER_CORPUS:
        assert (_SCANNER_IMP in _import_lines(text)) == expected, label


def test_scanner_same_line_comment_keeps_remainder_active() -> None:
    # 같은 줄 개폐 주석은 스팬만 죽고 앞뒤 텍스트는 활성으로 남는다.
    joined = "\n".join(_active_lines("a <!-- x --> b"))
    assert "a" in joined and "b" in joined
    assert "x" not in joined


def test_claude_md_fenced_import_is_not_deployed(tmp_path: Path) -> None:
    # #38 지점 배선(probe p2b 승격): 펜스 속 import는 배포가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    (root / "CLAUDE.md").write_text(
        "```\n@meta/rules/my-rule.md\n```\n", encoding="utf-8"
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "declared but not actually deployed" in violations[0]


def test_claude_md_commented_import_is_not_deployed(tmp_path: Path) -> None:
    # #38 지점 배선(probe p2a 승격): 주석 처리된 import는 배포가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    (root / "CLAUDE.md").write_text(
        "<!-- @meta/rules/my-rule.md -->\n", encoding="utf-8"
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "declared but not actually deployed" in violations[0]


def test_fused_import_line_lands_as_violations(tmp_path: Path) -> None:
    # 융합 토큰의 하류 착지: 스캐너 집합에는 들어가지만 규칙의 import 줄과
    # 같지 않아 미배포로, 레지스트리에 없어 양쪽 동기화 파일에서 고아로 잡힌다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md@meta/rules/other.md")
    violations = rule_violations(root)
    assert len(violations) == 3
    undeployed = [v for v in violations if "declared but not actually deployed" in v]
    assert len(undeployed) == 1
    assert undeployed[0].startswith(f"{Path('meta') / 'rules' / 'my-rule.md'}:")
    orphans = sorted(v for v in violations if "orphan rule import" in v)
    assert [v.split(":")[0] for v in orphans] == [
        "CLAUDE.md",
        str(Path("meta") / "templates" / "CLAUDE.template.md"),
    ]
    assert all("'@meta/rules/my-rule.md@meta/rules/other.md'" in v for v in orphans)


def test_unverifiable_vessels_are_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 강화 사양: 검증 미구현 그릇은 통과가 아니라 거부. 세 그릇 모두 검증이
    # 구현된 뒤에는 정상 경로로 도달할 수 없으므로, 가상 그릇을 허용 enum에
    # 주입해 방어 분기가 살아 있는지 확인한다.
    monkeypatch.setattr(
        check_rules_module,
        "VALID_ENFORCE",
        {*check_rules_module.VALID_ENFORCE, "webhook"},
    )
    root = make_repo(tmp_path)
    (root / "CLAUDE.md").write_text("anything\n", encoding="utf-8")
    write_rule(
        root,
        "future-rule.md",
        "---\nid: future-rule\ntier: convention\nenforce: webhook\n"
        "deployed-to: CLAUDE.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "is not implemented" in violations[0]


def hook_rule(
    rule_id: str,
    blocking: str | None = "true",
    deployed_to: str = ".claude/settings.json",
) -> str:
    """hook 규칙 본문을 만든다. blocking=None이면 필드를 뺀다."""
    blocking_line = f"blocking: {blocking}\n" if blocking is not None else ""
    return (
        f"---\nid: {rule_id}\ntier: convention\nenforce: hook\n"
        f"deployed-to: {deployed_to}\n{blocking_line}---\n\nbody\n"
    )


def hook_settings(*commands: str) -> str:
    """주어진 커맨드들로 훅 하나짜리 settings JSON을 만든다."""
    return json.dumps(
        {"hooks": {"PreToolUse": [{"hooks": [{"command": c} for c in commands]}]}}
    )


def canonical_command(module: str, blocking: bool = True) -> str:
    """정본 템플릿에서 훅 커맨드를 만든다 — 픽스처가 상수와 드리프트하지 않게."""
    template = HOOK_COMMAND_BLOCKING if blocking else HOOK_COMMAND_NON_BLOCKING
    return template.replace("{module}", module)


def write_settings(root: Path, settings_text: str, *, encoding: str = "utf-8") -> None:
    """.claude/settings.json을 쓴다. 디렉터리는 관대하게, 파일 충돌은 시끄럽게.

    `.claude/`를 만드는 픽스처가 여럿이라 디렉터리 생성은 어느 순서로도 허용한다.
    반면 settings.json은 소유자가 하나여야 한다 — 관대하게 덮어쓰면 앞선 소비자의
    산출물이 조용히 사라지고, 그 테스트는 절반만 검사한 채 통과한다(#109, PR #105).

    검사를 쓰기보다 먼저 하는 것이 이 헬퍼의 계약이다. 순서가 뒤집히면 예외를 던져도
    파일은 이미 날아간 뒤다.

    Raises:
        FileExistsError: settings.json이 이미 있을 때. 메시지가 대안을 지목한다.
    """
    (root / ".claude").mkdir(exist_ok=True)
    target = root / ".claude" / "settings.json"
    if target.exists():
        raise FileExistsError(
            f"{target} is already written — combine commands into one file with "
            "hook_settings(*commands), or write the second file as settings.local.json"
        )
    target.write_text(settings_text, encoding=encoding)


def make_hook_deployment(root: Path, rule_id: str, settings_text: str) -> None:
    """hook 규칙의 배포 대상(settings + 실행 가능한 harness 패키지)을 만든다."""
    write_settings(root, settings_text)
    make_harness_package(root, rule_id.replace("-", "_"))


def test_valid_hook_rule_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(canonical_command("harness.my_guard"))
    make_hook_deployment(root, "my-guard", settings)
    assert check_rules(root) == []


def test_valid_non_blocking_hook_rule_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard", blocking="false"))
    settings = hook_settings(canonical_command("harness.my_guard", blocking=False))
    make_hook_deployment(root, "my-guard", settings)
    assert check_rules(root) == []


def test_hook_rule_with_broken_settings_json(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(root, "my-guard", "{not json")
    violations = rule_violations(root)
    # per-rule의 정밀 메시지 + 스윕의 검증 불가 보고(면제 없음 — 최종 게이트 리뷰).
    assert len(violations) == 2
    assert any("is not valid JSON" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)


def test_hook_rule_without_module_reference(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(root, "my-guard", '{"hooks": {}}')
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "harness.my_guard" in violations[0]
    assert "declared but not actually deployed" in violations[0]


def test_hook_local_settings_is_rejected(tmp_path: Path) -> None:
    # #190: 이슈에 기록된 재현 — 배선이 정본이고 파일이 있어도
    # settings.local.json은 커밋되지 않는 저장소라 hook vessel이 아니다.
    root = make_repo(tmp_path)
    local = ".claude/settings.local.json"
    write_rule(root, "my-guard.md", hook_rule("my-guard", deployed_to=local))
    (root / ".claude").mkdir()
    (root / local).write_text(
        hook_settings(canonical_command("harness.my_guard")), encoding="utf-8"
    )
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "exactly '.claude/settings.json'" in violations[0]


def test_hook_pin_skips_wiring_checks(tmp_path: Path) -> None:
    # 핀 없이는 모듈 미참조도 함께 보고됐을 내용물이다.
    root = make_repo(tmp_path)
    local = ".claude/settings.local.json"
    write_rule(root, "my-guard.md", hook_rule("my-guard", deployed_to=local))
    (root / ".claude").mkdir()
    (root / local).write_text("{}", encoding="utf-8")
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "exactly '.claude/settings.json'" in violations[0]


def test_hook_pin_skips_json_load(tmp_path: Path) -> None:
    # 핀 위반 대상은 per-rule 분기가 열지 않는다 — 깨진 JSON의 per-rule 보고
    # ("deployed-to target ... is not valid JSON")가 없어야 한다. 스윕은 그
    # 파일을 ruled 집합으로 계속 읽으므로 스윕 쪽 보고 하나는 남는다.
    root = make_repo(tmp_path)
    other = ".claude/other.json"
    write_rule(root, "my-guard.md", hook_rule("my-guard", deployed_to=other))
    (root / ".claude").mkdir()
    (root / other).write_text("{not json", encoding="utf-8")
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)
    assert not any("deployed-to target" in v and "JSON" in v for v in violations)


def test_hook_pin_skips_template_check(tmp_path: Path) -> None:
    # 핀 위반 대상 안의 비정본 커맨드는 per-rule 템플릿 비교("does not match
    # the canonical ... wrapper")를 받지 않는다. 스윕의 형태 보고만 남는다.
    root = make_repo(tmp_path)
    other = ".claude/other.json"
    write_rule(root, "my-guard.md", hook_rule("my-guard", deployed_to=other))
    (root / ".claude").mkdir()
    (root / other).write_text(
        hook_settings("python -m harness.my_guard"), encoding="utf-8"
    )
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("matches neither canonical wrapper" in v for v in violations)
    assert not any("does not match the canonical" in v for v in violations)


def test_hook_pin_does_not_mask_missing_target(tmp_path: Path) -> None:
    # 핀 위반이 존재 검사를 가리지 않는다(claude-md 핀과 대칭).
    root = make_repo(tmp_path)
    write_rule(
        root, "my-guard.md", hook_rule("my-guard", deployed_to=".claude/other.json")
    )
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any(
        "deployed-to target '.claude/other.json' does not exist" in v
        for v in violations
    )


def test_hook_dot_slash_variant_is_rejected(tmp_path: Path) -> None:
    # raw 문자열 비교라 논리적 동치 표기도 거부한다(claude-md 핀과 대칭).
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-guard.md",
        hook_rule("my-guard", deployed_to="./.claude/settings.json"),
    )
    make_hook_deployment(
        root, "my-guard", hook_settings(canonical_command("harness.my_guard"))
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "exactly '.claude/settings.json'" in violations[0]


def test_hook_rule_without_harness_package(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    write_settings(root, hook_settings(canonical_command("harness.my_guard")))
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "does not exist" in violations[0]
    assert "meta/harness/my_guard/" in violations[0]


def test_hook_package_without_init_is_rejected(tmp_path: Path) -> None:
    # #38: __init__.py는 메타층 패키지 규약 — 근거 서술의 SSOT는 검사 지점 주석.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(
        root, "my-guard", hook_settings(canonical_command("harness.my_guard"))
    )
    (root / "meta" / "harness" / "my_guard" / "__init__.py").unlink()
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "__init__.py" in violations[0]


def test_hook_package_without_main_is_rejected(tmp_path: Path) -> None:
    # __main__.py는 python -m 진입점 — 근거 서술의 SSOT는 검사 지점 주석.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(
        root, "my-guard", hook_settings(canonical_command("harness.my_guard"))
    )
    (root / "meta" / "harness" / "my_guard" / "__main__.py").unlink()
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "__main__.py" in violations[0]


def test_hook_rule_with_legacy_exec_command_fails(tmp_path: Path) -> None:
    # #31의 원형: exec 배선은 uv 자체 exit 2를 차단으로 흘린다 — 형태 위반.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    legacy = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.my_guard; fi'
    )
    make_hook_deployment(root, "my-guard", hook_settings(legacy))
    violations = rule_violations(root)
    # 규칙별 형태 검사와 역방향 스윕이 독립적으로 각자 잡는다 — 위반 2건.
    assert len(violations) == 2
    assert any("canonical blocking wrapper" in v for v in violations)
    # 위반 메시지만으로 복붙 수정이 가능해야 한다 — 기대 정본을 그대로 담는다.
    assert any(canonical_command("harness.my_guard") in v for v in violations)


def test_hook_rule_shape_must_match_blocking_value(tmp_path: Path) -> None:
    # blocking: false 규칙에 차단형 래퍼가 배선되면 형태 위반이다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard", blocking="false"))
    settings = hook_settings(canonical_command("harness.my_guard", blocking=True))
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "canonical non-blocking wrapper" in violations[0]


def test_hook_rule_without_blocking_field(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard", blocking=None))
    settings = hook_settings(canonical_command("harness.my_guard"))
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "must declare 'blocking: true | false'" in violations[0]


def test_hook_rule_with_non_bool_blocking(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard", blocking="maybe"))
    settings = hook_settings(canonical_command("harness.my_guard"))
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "'blocking' must be a boolean" in violations[0]


def test_blocking_on_non_hook_rule_is_rejected(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-rule\ntier: principle\nenforce: claude-md\n"
        "deployed-to: CLAUDE.md\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-rule.md", body)
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "'blocking' is only valid for hook rules" in violations[0]


def test_hook_rule_module_mention_outside_command_is_not_deployed(
    tmp_path: Path,
) -> None:
    # hooks 구조 밖의 언급은 배포가 아니다 — v1 substring 검사와의 차이.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = '{"hooks": {}, "note": "python -m harness.my_guard"}'
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "declared but not actually deployed" in violations[0]


def test_hook_rule_prefix_module_is_not_a_reference(tmp_path: Path) -> None:
    # harness.my_guard는 harness.my_guard_v2 커맨드의 참조로 오인되면 안 된다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(canonical_command("harness.my_guard_v2"))
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert any("declared but not actually deployed" in v for v in violations)


def test_hook_rule_referenced_twice_all_canonical_passes(tmp_path: Path) -> None:
    # 복수 matcher/이벤트 배선은 정당하다 — 전부 정본이면 통과(리뷰 완화).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    command = canonical_command("harness.my_guard")
    make_hook_deployment(root, "my-guard", hook_settings(command, command))
    assert check_rules(root) == []


def test_hook_rule_referenced_twice_one_legacy_fails(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    legacy = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.my_guard; fi'
    )
    settings = hook_settings(canonical_command("harness.my_guard"), legacy)
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    # 정본 커맨드는 통과하고, 구식 커맨드만 per-rule 형태 검사와 스윕이 각각 잡는다.
    assert len(violations) == 2
    assert any("canonical blocking wrapper" in v for v in violations)


def test_sweep_flags_unruled_harness_hook(tmp_path: Path) -> None:
    # 규칙 파일 없는 harness 훅도 정본 형태여야 한다 — 역방향 스윕.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    rogue = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.rogue; fi'
    )
    settings = hook_settings(canonical_command("harness.my_guard"), rogue)
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "harness.rogue" in violations[0]
    assert "matches neither canonical wrapper" in violations[0]
    # 위반 메시지만으로 복붙 수정이 가능해야 한다 — 렌더링된 정본을 담는다.
    assert canonical_command("harness.rogue") in violations[0]


def test_sweep_runs_without_any_hook_rule(tmp_path: Path) -> None:
    # settings.json은 hook 규칙이 하나도 없어도 무조건 스윕 대상이다(리뷰
    # 발견: 자식이 규칙을 지우면 구식 배선이 무검증으로 남던 구멍).
    root = make_repo(tmp_path)
    legacy = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.rogue; fi'
    )
    write_settings(root, hook_settings(legacy))
    violations = check_rules(root)
    assert len(violations) == 1
    assert "harness.rogue" in violations[0]
    assert "matches neither canonical wrapper" in violations[0]


def test_sweep_covers_settings_local_json(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(
        root, "my-guard", hook_settings(canonical_command("harness.my_guard"))
    )
    legacy = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.local_rogue; fi'
    )
    (root / ".claude" / "settings.local.json").write_text(
        hook_settings(legacy), encoding="utf-8"
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "settings.local.json" in violations[0]
    assert "harness.local_rogue" in violations[0]


def test_sweep_catches_python3_variant(tmp_path: Path) -> None:
    # `python -m` 리터럴이 아닌 변형 표기도 -m 앵커로 잡는다(리뷰 발견).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    variant = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python3 -m harness.rogue; fi'
    )
    settings = hook_settings(canonical_command("harness.my_guard"), variant)
    make_hook_deployment(root, "my-guard", settings)
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "harness.rogue" in violations[0]


def test_sweep_allows_canonical_submodule_entrypoint(tmp_path: Path) -> None:
    # 하위모듈 진입점은 스윕에서 허용 — 정본 래핑이면 통과(리뷰 발견:
    # 캡처 잘림으로 검사 불충족이던 케이스).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(
        canonical_command("harness.my_guard"),
        canonical_command("harness.my_tool.cli"),
    )
    make_hook_deployment(root, "my-guard", settings)
    assert check_rules(root) == []


def test_sweep_ignores_harness_like_paths(tmp_path: Path) -> None:
    # `-m` 호출이 아닌 경로성 문자열(meta/harness.txt)은 모듈 참조가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(
        canonical_command("harness.my_guard"), "cat meta/harness.txt"
    )
    make_hook_deployment(root, "my-guard", settings)
    assert check_rules(root) == []


def test_ruled_hook_variant_spelling_gets_shape_violation(tmp_path: Path) -> None:
    # ruled hook의 python3 변형은 오해 소지 있는 "does not reference"가 아니라
    # 정확한 형태 위반으로 잡힌다(감지 확대의 개선점 핀).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    variant = canonical_command("harness.my_guard").replace("python -m", "python3 -m")
    make_hook_deployment(root, "my-guard", hook_settings(variant))
    violations = rule_violations(root)
    assert len(violations) == 2  # per-rule 형태 위반 + 스윕
    assert any("does not match the canonical blocking wrapper" in v for v in violations)


def test_absolute_deployed_to_is_rejected_not_crash(tmp_path: Path) -> None:
    # 절대경로 deployed-to는 위반으로 보고되고 체커는 죽지 않는다(리뷰 발견:
    # relative_to의 ValueError로 전체 체커 사망). 경로 위반이 경로 무관 검사
    # (패키지 실존)를 가리지도 않는다(리뷰 2R).
    root = make_repo(tmp_path)
    outside = tmp_path / "outside-settings.json"
    outside.write_text(
        hook_settings(canonical_command("harness.my_guard")), encoding="utf-8"
    )
    body = (
        "---\nid: my-guard\ntier: convention\nenforce: hook\n"
        f"deployed-to: {outside}\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    # 절대경로는 hook 핀(#190)에도 걸린다 — claude-md 절대경로 테스트와 같은 누적.
    assert len(violations) == 3
    assert any("repo-root-relative" in v for v in violations)
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("does not exist" in v for v in violations)


@pytest.mark.parametrize(
    ("deployed_to", "expected_count", "expect_path_violation"),
    [
        # 개수는 동시 발동의 명시 계산이다(제미나이 G4) — 이 표의 표기는
        # 전부 claude-md pin("exactly 'CLAUDE.md'")도 위반이라 함께 발동한다.
        ("C:/x", 2, False),  # 문법 + pin — 드라이브 문자(콜론)
        ("..\\x", 2, False),  # 문법 + pin — 백슬래시 .. (posix 스크린 밖)
        ("a\\b.json", 2, False),  # 문법 + pin — 내부 백슬래시
        ("folder:name.md", 2, False),  # 순수 문법 — 절대경로 검사와 독립 발동
        ("/folder:name.md", 3, True),  # 문법 + 절대경로 동시 발동 — 누적 핀
    ],
    ids=[
        "drive-colon",
        "backslash-dotdot",
        "inner-backslash",
        "pure-colon",
        "colon-plus-absolute",
    ],
)
def test_non_posix_deployed_to_is_rejected(
    tmp_path: Path, deployed_to: str, expected_count: int, expect_path_violation: bool
) -> None:
    # 백슬래시·콜론은 POSIX 스크린이 못 보는 Windows 재해석 표기(드라이브
    # 문자, 백슬래시 구분자)의 원료다 — 표기 단위 방어 대신 문법에서 원천
    # 거부하는 설계다(#94, PR #93의 세 층 추격 종결).
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", claude_md_rule("my-rule", deployed_to))
    violations = rule_violations(root)
    assert len(violations) == expected_count
    assert any("must not contain backslashes or colons" in v for v in violations)
    assert not any("internal checker error" in v for v in violations)
    has_path_violation = any(
        "must be a repo-root-relative path inside" in v for v in violations
    )
    assert has_path_violation == expect_path_violation


@pytest.mark.parametrize(
    ("enum_lines", "expected"),
    [
        ("tier: bogus\nenforce: hook", "invalid tier value"),
        ("tier: convention\nenforce: webhook", "invalid enforce value"),
    ],
    ids=["tier", "enforce"],
)
def test_enum_error_does_not_mask_grammar(
    tmp_path: Path, enum_lines: str, expected: str
) -> None:
    # enum 오류의 조기 return이 deployed-to 스크린을 가리면, 스윕이 "per-rule
    # 검사가 위반 보고"를 전제로 배제한 대상이 한 실행 동안 아무에게도
    # 보고되지 않는다(PR #95 R1 F3) — 두 위반이 한 실행에 함께 나와야 한다.
    # 이 parametrize가 check_rule_file의 스크린-게이트 순서를 tier·enforce
    # 게이트 각각에 핀한다(R3: enforce 절반이 미핀인 채 주석이 핀을
    # 주장했다 — 핀 주장은 주석이 아니라 테스트가 담는다).
    root = make_repo(tmp_path)
    body = (
        f"---\nid: my-guard\n{enum_lines}\n"
        "deployed-to: hooks\\settings.json\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any(expected in v for v in violations)
    assert any("must not contain backslashes or colons" in v for v in violations)


def test_missing_field_does_not_mask_grammar(tmp_path: Path) -> None:
    # F3 수정의 나머지 절반 핀(PR #95 R2): missing-field return이 신선한
    # 리스트 반환으로 되돌아가면 스크린 위반이 침묵 소멸한다(revert 시
    # 스위트 green 실측). 스크린이 필드 누락 조기 return보다 먼저 도는 순서
    # 보장은 주석이 아니라 이 테스트가 핀한다.
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-guard\nenforce: hook\n"
        "deployed-to: hooks\\settings.json\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("must not contain backslashes or colons" in v for v in violations)
    assert any("missing required field(s): tier" in v for v in violations)


def test_bad_grammar_does_not_mask_blocking_and_package(tmp_path: Path) -> None:
    # 문법 위반 + blocking 부재 + 패키지 부재 → 셋 다 한 번에 보고
    # (test_bad_path_does_not_mask_blocking_and_package 미러의 문법 위반판).
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-guard\ntier: convention\nenforce: hook\n"
        "deployed-to: settings\\my.json\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    # + hook 핀(#190): 비표준 경로는 핀에도 걸린다.
    assert len(violations) == 4
    assert any("must not contain backslashes or colons" in v for v in violations)
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("must declare 'blocking" in v for v in violations)
    assert any("'meta/harness/my_guard/' does not exist" in v for v in violations)


def test_bad_path_does_not_mask_blocking_and_package(tmp_path: Path) -> None:
    # 경로 위반 + blocking 부재 + 패키지 부재 → 셋 다 한 번에 보고(리뷰
    # 2R에서 hook 분기의 조기 return 가림 패턴을 제거한 경위의 시나리오).
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-guard\ntier: convention\nenforce: hook\n"
        "deployed-to: /abs/settings.json\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    # + hook 핀(#190): 비표준 경로는 핀에도 걸린다.
    assert len(violations) == 4
    assert any("repo-root-relative" in v for v in violations)
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("must declare 'blocking" in v for v in violations)
    assert any("'meta/harness/my_guard/' does not exist" in v for v in violations)


def test_non_object_settings_does_not_mask_package(tmp_path: Path) -> None:
    # 비객체 settings 위반이 패키지 부재를 가리면 안 된다(리뷰 2R).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    write_settings(root, "[]")
    violations = rule_violations(root)
    assert len(violations) == 3
    assert any("is not a JSON object" in v for v in violations)
    assert any("does not exist" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)


def test_broken_rule_plus_corrupt_settings_both_reported(tmp_path: Path) -> None:
    # frontmatter가 깨진 hook 규칙 + 깨진 settings 조합 — 규칙별 검사가 조기
    # 종료해도 스윕이 검증 불가를 보고해야 한다(최종 게이트 리뷰: 면제 전제
    # 붕괴로 아무도 보고하지 않던 침묵 통과).
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-guard\ntier: bogus\nenforce: hook\n"
        "deployed-to: .claude/settings.json\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    write_settings(root, "{not json")
    violations = rule_violations(root)
    assert any("invalid tier" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)


def write_legacy_wiring(root: Path) -> None:
    """스윕이 잡아야 할 구식(exec) harness.legacy 배선을 settings에 심는다.

    #43에서 세 테스트의 복붙을 걷어내며 뽑아낸 공용 셋업이다.
    """
    legacy = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.legacy; fi'
    )
    write_settings(root, hook_settings(legacy))


class _Boom(Exception):
    """영역 가드 probe 전용 예외 — 프로덕션 코드가 이름으로 지목할 수 없다.

    사망 부류 방어 가드는 예외 타입이 아니라 영역을 감싼다. 그 성질을 검사하려면
    어떤 except 절도 지목할 수 없는 타입을 던져야 하는데, RecursionError 같은
    stdlib 타입은 그 성질을 오늘만 만족한다 — 탐지 대상인 축소
    (except RecursionError)가 그 타입을 그대로 지목할 수 있기 때문이다. 테스트
    모듈에만 사는 이름은 프로덕션 코드가 지목할 방법이 없으므로 같은 성질을
    구성상 갖는다(#140).

    Exception을 상속하는 이유는 가드에 **잡혀야** 하기 때문이다. blocklog의
    _Timeout은 방향이 반대로, except Exception을 **빠져나가려고** BaseException을
    쓴다(blocklog/tests/test_blocklog.py).

    실입력이 진짜 예외를 내는 형제 테스트(깨진 symlink의 OSError, 비UTF-8의
    UnicodeDecodeError)는 이 클래스를 쓰지 않는다 — 실제로 발생했던 회귀를
    재현하는 쪽이라 몽키패치로 바꾸면 커버리지가 후퇴한다.
    """


class _BoomStrDies(Exception):
    """__str__이 _Boom을 내는 probe 예외(#204).

    서술 단계에서 나는 예외도 프로덕션 코드가 지목할 수 없는 타입이어야 _describe의
    except 축소가 드러난다(_Boom docstring 참조).
    """

    def __str__(self) -> str:
        raise _Boom("str dies")


class _NameDiesMeta(type):
    """__name__ 읽기가 _Boom을 내는 메타클래스 — _describe의 2차 폴백을 겨냥한다(#204)."""

    @property
    def __name__(cls) -> str:  # type: ignore[override]
        raise _Boom("name dies")


class _BoomNameDies(Exception, metaclass=_NameDiesMeta):
    """type(exc).__name__ 읽기가 _Boom을 내는 probe 예외(#204)."""


class _Nameless:
    """__name__ 없는 호출 가능 객체 — 표준 라이브러리의 Mock·partial과 같은 부류.

    가드가 메시지를 만들며 함수 객체의 속성을 조회하면, 원래 예외를 처리하는
    도중에 AttributeError가 나 check_rules를 탈출한다(#143). 그 부류를 이
    클래스 하나로 대표한다 — unittest.mock을 새로 임포트하지 않고, 무엇을
    재현하는지가 이름에 드러난다. 인스턴스에 __name__이 없는 것은 구성상
    보장된다: type.__name__은 type의 getset 디스크립터라 인스턴스 조회
    경로(instance → class → MRO)에 없다.
    """

    def __call__(self, root: Path) -> list[str]:
        raise _Boom("simulated pathological repo check")


def test_broken_rule_file_does_not_kill_the_sweep(tmp_path: Path) -> None:
    # 규칙 파일 하나가 안 읽혀도(깨진 symlink) 스윕의 배선 위반은 살아야
    # 한다(최종 게이트 리뷰: 스윕 전체가 internal error 하나로 뭉개지던 가림).
    root = make_repo(tmp_path)
    try:
        # 능력 probe는 항상-새로운 전용 경로에서 한다 — 실제 픽스처 생성까지
        # try로 감싸면 능력과 무관한 OSError(픽스처 드리프트의 FileExistsError
        # 등)도 조용히 skip으로 수렴해 이 핀 자체가 은퇴한다(PR #93 R1).
        (tmp_path / "symlink-probe").symlink_to(tmp_path / "missing")
    except OSError:
        # symlink 생성이 특권인 플랫폼(Developer Mode 없는 Windows, 제한된
        # CI 컨테이너)에서는 에러가 아니라 능력 부재 skip이다(#43).
        pytest.skip("symlink creation is not permitted on this platform")
    (root / "meta" / "rules" / "broken.md").symlink_to(root / "nonexistent.md")
    write_legacy_wiring(root)
    violations = rule_violations(root)
    # per-rule 방어의 보고인지(스윕 붕괴 메시지가 아니라) 규칙 경로로 앵커한다.
    # 기대 경로는 rel(relative_to) 렌더링이라 Path로 조립한다 — 구현과 같은
    # 방식으로 조립해 구분자 하드코딩을 피한다(#94).
    expected = f"{Path('meta') / 'rules' / 'broken.md'}: internal checker error"
    assert any(expected in v for v in violations)
    assert any("harness.legacy" in v for v in violations)


def test_non_utf8_rule_file_does_not_kill_the_sweep(tmp_path: Path) -> None:
    # 비UTF-8 규칙 파일(UnicodeDecodeError — OSError가 아님)도 스윕을 뭉개면
    # 안 된다(탈출 관찰 라운드: OSError만 잡던 가드가 같은 가림을 재발시킴).
    root = make_repo(tmp_path)
    (root / "meta" / "rules" / "badenc.md").write_bytes(b"\xbe\xbe\xbe")
    write_legacy_wiring(root)
    violations = rule_violations(root)
    expected = f"{Path('meta') / 'rules' / 'badenc.md'}: internal checker error"
    assert any(expected in v for v in violations)
    assert any("harness.legacy" in v for v in violations)


def test_pathological_rule_yaml_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 파싱 중 예외(YAML 중첩의 RecursionError — OSError도 UnicodeDecodeError도
    # 아님)도 스윕을 뭉개면 안 된다(탈출 관찰 2R: 가드가 예외 타입만 넓히고
    # 영역을 안 넓혀 같은 가림이 세 번째 재발). 8000중첩 `[`로 PyYAML의
    # 재귀 한계를 실제로 때리는 방식은 구현 세부 의존이라 파서가 반복
    # 구현으로 바뀌면 공허 통과한다(#43) — 마커를 심은 파일에서만 직접
    # raise하는 monkeypatch로, 가드가 예외 타입이 아니라 파싱 영역을
    # 감싸는지를 구현 독립적으로 검사한다. 실입력 심중첩을 실제 파서에 먹이는 커버리지는
    # 이 재작성으로 의도적으로 내려놓았다 — 파서 교체 후 예외 대신 hang하는
    # 부류는 미방어(수용된 트레이드오프, PR #93 R1 F5).
    root = make_repo(tmp_path)
    (root / "meta" / "rules" / "deep.md").write_text(
        "---\nid: deep\nexplode-marker: true\n---\n", encoding="utf-8"
    )
    real_parse = check_rules_module.parse_frontmatter

    def exploding_parse(text: str) -> tuple[dict | None, str | None]:
        if "explode-marker" in text:
            raise _Boom("simulated pathological frontmatter")
        return real_parse(text)

    monkeypatch.setattr(check_rules_module, "parse_frontmatter", exploding_parse)
    write_legacy_wiring(root)
    violations = rule_violations(root)
    # "run은 red" 절반(internal error 보고)도 함께 단정한다 — 규칙이 조용히
    # 건너뛰어지는 회귀를 이 테스트만 놓치면 안 된다(최종 게이트 R6).
    expected = (
        f"{Path('meta') / 'rules' / 'deep.md'}: internal checker error"
        " — _Boom: simulated pathological frontmatter"
    )
    assert expected in violations
    assert any("harness.legacy" in v for v in violations)


def test_raising_str_exception_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 가드에 잡힌 예외의 str()이 다시 예외를 내면 핸들러 안에서 죽어 탈출하던
    # 부류(#204, PR #203 커밋 전 공격). 하니스 배선 위반은 살아야 한다.
    root = make_repo(tmp_path)
    (root / "meta" / "rules" / "loud.md").write_text(
        "---\nid: loud\nstr-dies-marker: true\n---\n", encoding="utf-8"
    )
    real_parse = check_rules_module.parse_frontmatter

    def exploding_parse(text: str) -> tuple[dict | None, str | None]:
        if "str-dies-marker" in text:
            raise _BoomStrDies()
        return real_parse(text)

    monkeypatch.setattr(check_rules_module, "parse_frontmatter", exploding_parse)
    write_legacy_wiring(root)
    violations = rule_violations(root)
    expected = (
        f"{Path('meta') / 'rules' / 'loud.md'}: internal checker error — _BoomStrDies:"
    )
    assert expected in violations
    assert any("harness.legacy" in v for v in violations)


def test_nameless_exception_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1차 폴백이 읽는 type(exc).__name__ 자체가 예외를 내는 부류(#204, PR #205
    # 라운드 1 F3). 서술은 상수로 떨어지고 하니스 배선 위반은 살아야 한다.
    root = make_repo(tmp_path)
    (root / "meta" / "rules" / "nameless.md").write_text(
        "---\nid: nameless\nname-dies-marker: true\n---\n", encoding="utf-8"
    )
    real_parse = check_rules_module.parse_frontmatter

    def exploding_parse(text: str) -> tuple[dict | None, str | None]:
        if "name-dies-marker" in text:
            raise _BoomNameDies()
        return real_parse(text)

    monkeypatch.setattr(check_rules_module, "parse_frontmatter", exploding_parse)
    write_legacy_wiring(root)
    violations = rule_violations(root)
    expected = (
        f"{Path('meta') / 'rules' / 'nameless.md'}: internal checker error"
        " — undescribable exception"
    )
    assert expected in violations
    assert any("harness.legacy" in v for v in violations)


def test_pathological_settings_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # settings 파일 하나의 파싱 사망(_load_settings 분류 밖 예외 — 심중첩
    # JSON의 RecursionError 등)이 스윕 전체를 뭉개면 안 된다(PR #93 R1 F1:
    # 규칙 파일에 세 번 닫은 "하나가 전체를 가림" 클래스가 settings 대상
    # 쪽에 열려 있었다). 대상별 가드가 다른 대상의 배선 위반을 보존해야
    # 한다. 실입력(100k 중첩 [)으로 json 내부의 RecursionError를 때리는
    # 방식은 CPython 구현 세부 의존이라, 형제 YAML 테스트와 같은 고도(R1
    # F5)로 대상 파일에서만 직접 raise하는 monkeypatch를 써 가드가 영역을
    # 감싸는지 검사한다(R2 F4). 기대 메시지는 rel 렌더링이라 Path로 조립한다
    # — 구현과 같은 방식으로 조립해 구분자 하드코딩을 피한다(R2 F2).
    root = make_repo(tmp_path)
    write_legacy_wiring(root)
    (root / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")
    real_load = check_rules_module._load_settings

    def exploding_load(path: Path) -> tuple[dict | None, str | None]:
        if path.name == "settings.local.json":
            raise _Boom("simulated pathological settings")
        return real_load(path)

    monkeypatch.setattr(check_rules_module, "_load_settings", exploding_load)
    violations = check_rules(root)
    expected = f"{Path('.claude') / 'settings.local.json'}: internal checker error"
    assert any(expected in v for v in violations)
    assert any("harness.legacy" in v for v in violations)


@pytest.mark.parametrize(
    ("crashing", "surviving"),
    [
        # 첫 원소가 죽으면 두 번째가 내는 배선 위반이 앵커다.
        ("check_template_sync", "harness.legacy"),
        # 두 번째가 죽으면 첫 원소가 내는 고아 import 위반이 앵커다. 이
        # 방향이 없으면 루프를 풀어 두 번째 호출을 가드 밖으로 빼내는
        # 리팩터가 스위트를 통째로 green으로 통과한다 — 가드가 지키던
        # check_hook_wiring이 무방비가 되는데도(PR #141 R1에서 재현).
        ("check_hook_wiring", "orphan rule import '@meta/rules/ghost.md'"),
    ],
    ids=["template-sync", "hook-wiring"],
)
def test_crashing_repo_check_does_not_kill_the_sweep(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    crashing: str,
    surviving: str,
) -> None:
    # repo-level 검사 하나가 죽어도 나머지 repo 검사와 인벤토리는 살아야
    # 한다(#106: 세 변환 지점 중 per-rule 루프에만 핀이 있었고 repo-check
    # 루프 가드는 무커버였다). 두 원소를 각각 터뜨려, 루프가 break/return
    # 없이 계속되는지와 두 호출 모두 가드 안에 있는지를 함께 본다.
    # ghost import는 hook-wiring 케이스의 앵커를 만들려고 심는다 — 규칙
    # 파일이 없으므로 rule_violations는 여전히 비고, 세 번째 단정이 살아
    # 있다.
    root = make_repo(tmp_path)
    write_legacy_wiring(root)
    deploy_claude_md(root, "@meta/rules/ghost.md")

    def crashing_check(root: Path) -> list[str]:
        raise _Boom(f"simulated pathological {crashing}")

    monkeypatch.setattr(check_rules_module, crashing, crashing_check)
    # rule_violations() 헬퍼를 쓰면 안 된다 — 그 헬퍼가 거르는
    # "coverage was not checked"가 아래 세 번째 단정이 찾는 문자열이라,
    # 헬퍼로 바꾸는 순간 그 단정이 동어반복이 된다.
    violations = check_rules(root)
    # 지점 이름과 예외 타입을 한 위반 안에서 본다 — any()를 둘로 쪼개면
    # 서로 다른 위반이 각각을 만족시켜 진단 정보가 빠져도 green이 된다.
    assert any(
        f"internal checker error in {crashing}" in v and "_Boom" in v
        for v in violations
    )
    assert any(surviving in v for v in violations)
    # 변환 오류가 rule_violations로 새면 인벤토리가 통째로 미뤄져 커버리지
    # 검사가 조용히 사라진다 — 메시지는 정상이라 위 두 단정은 통과한다.
    # 겨냥한 회귀는 그것 하나다. 픽스처가 바뀌어 이 문구가 나올 수 없게
    # 되면 이 줄은 죽은 핀이 된다(#43에서 겪은 공허화의 재발 경로).
    assert not any("coverage was not checked" in v for v in violations)


def test_crashing_inventory_check_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 인벤토리 검사가 죽어도 그 앞에서 이미 모인 위반은 살아야 한다(#106:
    # 인벤토리 가드도 무커버였다). 이 가드는 규칙 위반이 0일 때만 도달하는
    # else 가지에 있으므로 픽스처는 규칙 파일 없는 make_repo 그대로 두고,
    # 앵커는 규칙이 아니라 repo-level인 check_hook_wiring이 내는
    # harness.legacy 위반으로 잡는다 — 규칙 위반으로 앵커하면 보류 가지로
    # 새어 이 테스트가 통째로 공허해진다.
    root = make_repo(tmp_path)
    write_legacy_wiring(root)

    def check_inventory(root: Path) -> list[str]:
        raise _Boom("simulated pathological inventory")

    monkeypatch.setattr(check_rules_module, "check_inventory", check_inventory)
    violations = check_rules(root)
    assert any(
        "internal checker error in check_inventory" in v and "_Boom" in v
        for v in violations
    )
    # 가드가 append가 아니라 return/치환으로 바뀌면 앞선 위반이 증발한다.
    assert any("harness.legacy" in v for v in violations)


def test_nameless_repo_check_does_not_kill_the_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 가드는 메시지를 만들 때 함수 객체의 속성을 읽으면 안 된다(#143). 읽으면
    # __name__ 없는 객체가 바인딩됐을 때 핸들러가 원래 예외를 처리하다 죽어
    # 탈출하고, 그게 이 가드가 막으려는 traceback 사망이다. 형제 테스트들은
    # 파생 복귀를 메시지 불일치로 잡지만, 탈출 자체를 재현하는 건 여기뿐이다.
    # 인벤토리 보류 단정은 형제(A)에 단일 소스로 두고 여기서 중복하지 않는다.
    root = make_repo(tmp_path)
    write_legacy_wiring(root)

    monkeypatch.setattr(check_rules_module, "check_template_sync", _Nameless())
    violations = check_rules(root)
    # "_Boom" 연접은 장식이 아니다 — 인스턴스 대신 클래스를 바인딩하는 실수는
    # TypeError를 내는데, 이 연접이 그걸 조용한 통과가 아니라 실패로 만든다.
    assert any(
        "internal checker error in check_template_sync" in v and "_Boom" in v
        for v in violations
    )
    assert any("harness.legacy" in v for v in violations)


def test_skill_missing_target_does_not_mask_shape(tmp_path: Path) -> None:
    # 대상 파일 부재가 SKILL.md 형태 위반을 가리면 안 된다(탈출 관찰 라운드:
    # bad_path만 고치고 missing-target 경로에 같은 가림이 남아 있었다).
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: docs/my-style.md\n---\n",
    )
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("must be a SKILL.md under .claude/skills/" in v for v in violations)
    assert any("does not exist" in v for v in violations)


def test_skill_bad_path_does_not_mask_shape(tmp_path: Path) -> None:
    # skill 그릇의 경로 위반이 SKILL.md 형태 위반을 가리면 안 된다(최종 게이트
    # 리뷰: 가림 부류의 skill 잔재).
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: /abs/not-a-skill.txt\n---\n\nbody\n"
    )
    write_rule(root, "my-style.md", body)
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("repo-root-relative" in v for v in violations)
    assert any("must be a SKILL.md under .claude/skills/" in v for v in violations)


def test_unreadable_settings_is_a_violation_not_a_crash(tmp_path: Path) -> None:
    # 읽기 불가 settings는 traceback이 아니라 위반이다(리뷰 2R: per-rule
    # read_text가 OSError 미포착으로 체커 사망).
    # 전제(mode 000이 읽기를 막는다)는 플랫폼 프록시가 아니라 능력 probe로
    # 확인한다 — geteuid 기반 skipif는 수집 시점 사망(#43)을 거쳐 "geteuid
    # 없음 = 모드 비트 미지원"이라는 미검증 가정까지 왔던 경로다(PR #93
    # R1-R2). probe는 root(000도 읽힘)와 비POSIX 플랫폼을 같은 사유로 자연
    # 포섭한다 — symlink probe(R1 F4)와 같은 고도.
    # 000 잔재는 원복하지 않는다(R3에서 "청소 방해" 주장이 사실이 아닌 과잉
    # 방어로 판명된 경위 — POSIX 삭제는 디렉토리 권한 소관).
    probe = tmp_path / "mode-probe"
    probe.write_text("x", encoding="utf-8")
    probe.chmod(0o000)
    try:
        probe.read_text(encoding="utf-8")
        readable = True
    except OSError:
        readable = False
    if readable:
        pytest.skip("mode 000 does not prevent reading in this environment")
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(canonical_command("harness.my_guard"))
    make_hook_deployment(root, "my-guard", settings)
    (root / ".claude" / "settings.json").chmod(0o000)
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("cannot be read" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)


def test_utf16_settings_reported_as_encoding_problem(tmp_path: Path) -> None:
    # UnicodeDecodeError는 ValueError의 하위라 "is not valid JSON"으로
    # 오분류되던 케이스 — 디코드가 실패하는 파일에 사실과 다른 진단을
    # 내는 대신 인코딩 문제를 그대로 부른다(#42). 스윕도 같은 분류를 쓴다.
    # write_text의 utf-16은 BOM을 앞세워 UTF-8 디코드가 실패하는 형태다 —
    # BOM 없는 UTF-16LE는 디코드가 우연히 성공해 이 분류 밖(문서화된 한계,
    # _load_settings docstring 참조).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    write_settings(
        root, hook_settings(canonical_command("harness.my_guard")), encoding="utf-16"
    )
    make_harness_package(root, "my_guard")
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any(
        "deployed-to target '.claude/settings.json' is not valid UTF-8" in v
        for v in violations
    )
    assert any(
        "cannot verify hook wiring — file is not valid UTF-8" in v for v in violations
    )


def test_sweep_reports_unruled_corrupt_settings(tmp_path: Path) -> None:
    # hook 규칙이 없는 무조건 대상의 깨진 settings는 조용히 통과하면 안 된다
    # (리뷰 2R: 아무도 대신 보고하지 않는 조합이 green으로 새던 구멍).
    root = make_repo(tmp_path)
    write_settings(root, "{not json")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "cannot verify hook wiring" in violations[0]


def test_sweep_catches_attached_m_spelling(tmp_path: Path) -> None:
    # `-mharness.x` 붙여쓰기는 유효한 인터프리터 호출 — 스윕이 잡아야 한다(리뷰 2R).
    root = make_repo(tmp_path)
    attached = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -mharness.rogue; fi'
    )
    write_settings(root, hook_settings(attached))
    violations = check_rules(root)
    assert len(violations) == 1
    assert "harness.rogue" in violations[0]


def test_dotdot_deployed_to_is_not_swept(tmp_path: Path) -> None:
    # ..로 저장소를 탈출하는 deployed-to는 스윕 대상에서 배제된다(리뷰 2R:
    # relative_to는 어휘적이라 ..를 통과시켜 저장소 밖 파일을 검사하던 구멍).
    root = make_repo(tmp_path / "repo")
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    rogue = (
        "if command -v uv >/dev/null 2>&1; then exec uv run --directory "
        '"$CLAUDE_PROJECT_DIR/meta" python -m harness.outside_rogue; fi'
    )
    (sibling / "settings.json").write_text(hook_settings(rogue), encoding="utf-8")
    body = (
        "---\nid: my-guard\ntier: convention\nenforce: hook\n"
        "deployed-to: ../sibling/settings.json\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    violations = rule_violations(root)
    # 경로 위반 + hook 핀(#190) + 패키지 부재만 — 밖 파일(outside_rogue)의
    # 위반이 나오면 안 된다.
    assert len(violations) == 3
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert not any("outside_rogue" in v for v in violations)


def test_backslash_deployed_to_is_not_swept(tmp_path: Path) -> None:
    # 비POSIX 문법 deployed-to는 스윕 대상에서 배제된다(#94) — 보고는 per-rule
    # 문법 위반이 맡고, 곁의 무조건 대상(settings.json) 스윕은 살아야 한다
    # (test_dotdot_deployed_to_is_not_swept 미러).
    root = make_repo(tmp_path)
    body = (
        "---\nid: my-guard\ntier: convention\nenforce: hook\n"
        "deployed-to: hooks\\settings.json\nblocking: true\n---\n\nbody\n"
    )
    write_rule(root, "my-guard.md", body)
    write_legacy_wiring(root)
    violations = rule_violations(root)
    # 문법 위반 + hook 핀(#190) + 패키지 부재(per-rule) + legacy 배선(스윕) = 4건.
    assert len(violations) == 4
    assert any("must not contain backslashes or colons" in v for v in violations)
    assert any("exactly '.claude/settings.json'" in v for v in violations)
    assert any("harness.legacy" in v for v in violations)


def test_sweep_flags_multi_module_command(tmp_path: Path) -> None:
    # 한 커맨드가 harness 모듈 두 개를 참조하면 첫 토큰 기준 오보고 대신
    # "모듈별 분리" 안내를 낸다(리뷰 2R).
    root = make_repo(tmp_path)
    compound = "python -m harness.a && python -m harness.b"
    write_settings(root, hook_settings(compound))
    violations = check_rules(root)
    assert len(violations) == 1
    assert "multiple harness modules" in violations[0]
    assert "harness.a" in violations[0] and "harness.b" in violations[0]


def test_checker_never_raises_on_malformed_inputs(tmp_path: Path) -> None:
    """사망 부류 방어의 퍼즈성 검사 — 깨진 입력 대표 케이스가 위반으로 나오는지.

    지점 단위 방어(ValueError → 고침 → PermissionError)가 반복 실패한 부류라
    전역 변환으로 돌아선 경위(#40 리뷰 2R).
    """
    cases = [
        # (규칙 본문, settings 내용 — None이면 파일 없음)
        (
            (
                "---\nid: my-guard\ntier: convention\nenforce: hook\n"
                "deployed-to: /abs/x\nblocking: true\n---\n\nbody\n"
            ),
            None,
        ),
        (
            (
                "---\nid: my-guard\ntier: convention\nenforce: hook\n"
                "deployed-to: ../up/x\nblocking: true\n---\n\nbody\n"
            ),
            None,
        ),
        (
            (
                "---\nid: my-guard\ntier: convention\nenforce: hook\n"
                "deployed-to: .claude/settings.json\nblocking: [list]\n---\n\nbody\n"
            ),
            "{not json",
        ),
        (
            (
                "---\nid: my-guard\ntier: convention\nenforce: hook\n"
                "deployed-to: .claude/settings.json\nblocking: true\n---\n\nbody\n"
            ),
            '{"hooks": 42}',
        ),
        (
            (
                "---\nid: my-guard\ntier: convention\nenforce: hook\n"
                "deployed-to: .claude/settings.json\nblocking: true\n---\n\nbody\n"
            ),
            '{"hooks": {"PreToolUse": [{"hooks": [{"command": 42}]}]}}',
        ),
        (
            (
                "---\nid: [1, 2]\ntier: {a: b}\nenforce: hook\n"
                "deployed-to: 5\nblocking: yes\n---\n\nbody\n"
            ),
            "[]",
        ),
    ]
    for i, (rule_body, settings_text) in enumerate(cases):
        root = make_repo(tmp_path / str(i))
        write_rule(root, "my-guard.md", rule_body)
        if settings_text is not None:
            write_settings(root, settings_text)
        # 위반이 나오되 전역 방어(internal error)로 넘어진 것이면 안 된다 —
        # isinstance(list) 단언은 전역 변환이 무조건 보장하는 동어반복이라
        # 케이스 하나가 내부에서 죽어도 green이었다(#43). 여기서는 "깨끗한
        # 위반으로 보고됐다"만 본다(위반 내용은 범위 밖).
        violations = check_rules(root)
        assert violations, f"case {i}: expected violations"
        assert not any("internal checker error" in v for v in violations), (
            f"case {i}: {violations}"
        )


def test_missing_blocking_does_not_mask_other_defects(tmp_path: Path) -> None:
    # blocking 부재가 같은 규칙의 다른 결함(패키지 부재)을 가리면 안 된다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard", blocking=None))
    write_settings(root, hook_settings(canonical_command("harness.my_guard")))
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("must declare 'blocking" in v for v in violations)
    assert any("does not exist" in v for v in violations)


@pytest.mark.parametrize("payload", ["[]", "null"], ids=["array", "null"])
def test_non_object_settings_is_rejected(tmp_path: Path, payload: str) -> None:
    # 파싱은 성공하지만 객체가 아닌 settings는 전용 메시지로 보고하고, 스윕도
    # 예외 없이 함께 보고한다. array: "does not reference"로 오도하던 케이스(리뷰
    # 발견). null: parsed의 None 겸용 sentinel이 만든 침묵 통과 회귀(최종
    # 게이트 리뷰). 단언이 동일한 쌍이라 parametrize로 묶는다(#43 — 두 벌
    # 유지 시 한쪽만 고쳐지는 부분 편집 드리프트).
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(root, "my-guard", payload)
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("is not a JSON object" in v for v in violations)
    assert any("cannot verify hook wiring" in v for v in violations)


def test_sweep_ignores_non_harness_commands(tmp_path: Path) -> None:
    # meta 소관 밖(자식 프로젝트의 자체 훅)은 스윕이 건드리지 않는다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    settings = hook_settings(
        canonical_command("harness.my_guard"), "npx prettier --check ."
    )
    make_hook_deployment(root, "my-guard", settings)
    assert check_rules(root) == []


def skill_rule(rule_id: str, skill_name: str = "my-skill") -> str:
    """유효한 skill 규칙 본문을 만든다."""
    return (
        f"---\nid: {rule_id}\ntier: convention\nenforce: skill\n"
        f"deployed-to: .claude/skills/{skill_name}/SKILL.md\n---\n\nbody\n"
    )


def make_skill_deployment(root: Path, skill_name: str, skill_text: str) -> None:
    """skill 규칙의 배포 대상(SKILL.md)을 만든다."""
    skill_dir = root / ".claude" / "skills" / skill_name
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(skill_text, encoding="utf-8")


def test_write_settings_refuses_a_second_owner(tmp_path: Path) -> None:
    # settings.json의 소유자는 하나여야 한다. 관대하게 덮어쓰면 앞선 소비자의
    # 산출물이 사라진 채 그 테스트가 절반만 검사하고 통과한다 — PR #105가
    # 반려된 형태다(#109).
    root = make_repo(tmp_path)
    settings_file = root / ".claude" / "settings.json"
    write_settings(root, "SENTINEL-A")
    # 단정은 with 블록 밖에 둔다. 안에 두면 호출 뒤 코드가 도달 불가가 되고
    # pytest는 경고하지 않아 이 테스트 자체가 공허해진다.
    with pytest.raises(FileExistsError) as excinfo:
        write_settings(root, "SENTINEL-B")
    # 메시지는 문구가 아니라 대안의 식별자로 앵커한다 — 다듬어도 빨개지면 안 된다.
    assert "hook_settings" in str(excinfo.value)
    # 이 단정이 실질이다. 타입과 메시지만 보면 "먼저 쓰고 그다음 raise"하는
    # 구현도 통과하는데, 그건 파일이 이미 날아간 뒤다. 두 sentinel을 같은
    # 인코딩으로 쓰는 이유는 섞으면 실패가 단정이 아니라 UnicodeDecodeError로
    # 나서 진단 문구가 원인을 말해주지 않기 때문이다.
    assert settings_file.read_text(encoding="utf-8") == "SENTINEL-A"


def test_skill_and_hook_deployments_compose(tmp_path: Path) -> None:
    # skill 배포가 .claude를 부모로 먼저 만들어도 hook 배포가 얹힌다(#109).
    # 고유 커버리지가 아니라 진단 국소성이 이 테스트의 값이다 —
    # test_inventory_full_fixture_passes가 같은 조합을 실행하지만 그건 인벤토리
    # 테스트라, 조합이 깨지면 원인에서 한 단계 떨어진 곳에서 넘어진다.
    root = make_repo(tmp_path)
    settings = hook_settings(canonical_command("harness.my_guard"))
    make_skill_deployment(root, "my-skill", "meta/rules/my-style.md\n")
    make_hook_deployment(root, "my-guard", settings)
    settings_file = root / ".claude" / "settings.json"
    assert settings_file.read_text(encoding="utf-8") == settings


def test_valid_skill_rule_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-style.md", skill_rule("my-style"))
    make_skill_deployment(root, "my-skill", "Apply meta/rules/my-style.md here.\n")
    assert check_rules(root) == []


def test_skill_rule_outside_skills_dir(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: docs/SKILL.md\n---\n",
    )
    (root / "docs").mkdir()
    (root / "docs" / "SKILL.md").write_text(
        "meta/rules/my-style.md\n", encoding="utf-8"
    )
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "must be a SKILL.md under .claude/skills/" in violations[0]


def test_skill_rule_target_not_skill_md(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: .claude/skills/my-skill/readme.md\n---\n",
    )
    skill_dir = root / ".claude" / "skills" / "my-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "readme.md").write_text("meta/rules/my-style.md\n", encoding="utf-8")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "must be a SKILL.md under .claude/skills/" in violations[0]


def test_skill_rule_without_reference(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-style.md", skill_rule("my-style"))
    make_skill_deployment(root, "my-skill", "No reference here.\n")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "does not reference" in violations[0]
    assert "meta/rules/my-style.md" in violations[0]


def test_skill_nested_path_is_rejected(tmp_path: Path) -> None:
    # #38 당시 확인된 Claude Code의 skill 로딩 위치 밖 — 죽은 배포로 거부.
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: .claude/skills/nested/deep/SKILL.md\n---\n",
    )
    skill_dir = root / ".claude" / "skills" / "nested" / "deep"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("meta/rules/my-style.md\n", encoding="utf-8")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "must be a SKILL.md under .claude/skills/" in violations[0]


def test_skill_shallow_path_is_rejected(tmp_path: Path) -> None:
    # 얕은 쪽 경계(.claude/skills/SKILL.md, 3파트)도 스킬 위치가 아니다 —
    # parts[:2]+name 검사만으로는 통과하던 실존 구멍(#38 4R 리뷰).
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        "---\nid: my-style\ntier: convention\nenforce: skill\n"
        "deployed-to: .claude/skills/SKILL.md\n---\n",
    )
    skills_dir = root / ".claude" / "skills"
    skills_dir.mkdir(parents=True, exist_ok=True)
    (skills_dir / "SKILL.md").write_text("meta/rules/my-style.md\n", encoding="utf-8")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "must be a SKILL.md under .claude/skills/" in violations[0]


def test_skill_commented_reference_is_not_deployed(tmp_path: Path) -> None:
    # #38 지점 배선(probe p2d 승격): 주석 속 참조는 배포가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-style.md", skill_rule("my-style"))
    make_skill_deployment(root, "my-skill", "<!-- meta/rules/my-style.md -->\n")
    violations = rule_violations(root)
    assert len(violations) == 1
    assert "does not reference" in violations[0]


def write_template(root: Path, text: str) -> None:
    """child 템플릿 파일을 만들거나 baseline을 덮어쓴다."""
    template = root / "meta" / "templates" / "CLAUDE.template.md"
    template.parent.mkdir(parents=True, exist_ok=True)
    template.write_text(text, encoding="utf-8")


def test_template_in_sync_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_template(root, "@meta/rules/my-rule.md\n")
    assert check_rules(root) == []


def test_template_missing_import(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_template(root, "# no imports\n")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "missing '@meta/rules/my-rule.md'" in violations[0]


def test_template_stale_import(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_template(root, "@meta/rules/my-rule.md\n@meta/rules/removed-rule.md\n")
    violations = check_rules(root)
    # 지워진 규칙의 잔존 import는 드리프트(stale)이자 고아(#91)다.
    assert len(violations) == 2
    assert any(
        "stale" in v and "'@meta/rules/removed-rule.md'" in v for v in violations
    )
    assert any("orphan rule import" in v for v in violations)


def test_template_fenced_import_counts_as_missing(tmp_path: Path) -> None:
    # #38 지점 배선(probe p2c 승격): 템플릿 쪽 펜스 속 import는 집합에 없다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_template(root, "```\n@meta/rules/my-rule.md\n```\n")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "missing '@meta/rules/my-rule.md'" in violations[0]


def test_root_commented_import_counts_as_stale(tmp_path: Path) -> None:
    # #38 지점 배선(반대 방향): 루트 쪽이 주석이면 규칙 미배포 + 템플릿 stale.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    (root / "CLAUDE.md").write_text(
        "<!-- @meta/rules/my-rule.md -->\n", encoding="utf-8"
    )
    write_template(root, "@meta/rules/my-rule.md\n")
    violations = rule_violations(root)
    assert len(violations) == 2
    assert any("declared but not actually deployed" in v for v in violations)
    assert any("absent from root" in v for v in violations)


def test_orphan_import_in_root_is_reported(tmp_path: Path) -> None:
    # #91: 실존 규칙이 없는 import는 고아다 — 드리프트와 별개로 보고.
    root = make_repo(tmp_path)
    (root / "CLAUDE.md").write_text("@meta/rules/ghost.md\n", encoding="utf-8")
    violations = check_rules(root)
    assert len(violations) == 2
    assert any("orphan rule import '@meta/rules/ghost.md'" in v for v in violations)
    assert any("missing" in v for v in violations)


def test_orphan_import_on_both_sides_is_reported(tmp_path: Path) -> None:
    # #91의 침묵 케이스: 양쪽에 남은 고아는 sync가 통과시킨다 — 고아 검사만이
    # 잡는다. 파일별 보고라 2건(복붙 수정 가능 메시지 관례).
    root = make_repo(tmp_path)
    deploy_claude_md(root, "@meta/rules/ghost.md")
    violations = check_rules(root)
    assert len(violations) == 2
    assert all("orphan rule import '@meta/rules/ghost.md'" in v for v in violations)


def test_traversal_import_is_orphan(tmp_path: Path) -> None:
    # 리뷰 R1: ..로 meta/rules/ 밖 실존 파일을 가리키는 import는 파일 존재
    # 검사를 통과했었다 — 레지스트리 대조는 통과시키지 않는다.
    root = make_repo(tmp_path)
    deploy_claude_md(root, "@meta/rules/../../CLAUDE.md")
    violations = check_rules(root)
    assert len(violations) == 2
    assert all("orphan rule import" in v for v in violations)


def test_non_rule_file_import_is_orphan(tmp_path: Path) -> None:
    # 리뷰 R1: meta/rules/README.md는 실존하지만 규칙이 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "README.md", "# not a rule\n")
    deploy_claude_md(root, "@meta/rules/README.md")
    violations = check_rules(root)
    assert len(violations) == 2
    assert all("orphan rule import" in v for v in violations)


def test_missing_template_is_reported(tmp_path: Path) -> None:
    # #38: 템플릿 부재의 유일한 감시자가 이 검사다 — 초록 통과 금지.
    root = make_repo(tmp_path)
    (root / "meta" / "templates" / "CLAUDE.template.md").unlink()
    violations = check_rules(root)
    assert len(violations) == 1
    assert "template sync target is missing" in violations[0]
    assert "CLAUDE.template.md" in violations[0]


def test_missing_root_claude_md_is_reported(tmp_path: Path) -> None:
    # 루트 쪽 부재도 여기서 직접 보고한다 — claude-md 규칙이 하나도 없으면
    # per-rule 검사의 backstop이 성립하지 않으므로(이중 보고 수용 패턴).
    root = make_repo(tmp_path)
    (root / "CLAUDE.md").unlink()
    violations = check_rules(root)
    assert len(violations) == 1
    assert "template sync target is missing" in violations[0]
    assert "CLAUDE.md" in violations[0]


def test_both_sync_files_missing_are_reported(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    (root / "CLAUDE.md").unlink()
    (root / "meta" / "templates" / "CLAUDE.template.md").unlink()
    violations = check_rules(root)
    assert len(violations) == 2
    assert all("template sync target is missing" in v for v in violations)


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # 항목으로 인정되는 형태: 행 첫 셀의 백틱 이름 하나.
        ("| `my-rule` | note |", ["my-rule"]),
        ("|   `my-rule`   | aligned with padding |", ["my-rule"]),
        ("| `rules_checker` | underscores are names too |", ["rules_checker"]),
        # 표 헤더와 구분선은 항목이 아니다 (헤더 셀에 백틱을 쓰지 않는 규약).
        ("| id | tier | vessel |", []),
        ("| --- | --- | --- |", []),
        # 뒤 컬럼의 백틱 토큰은 이름이 아니다 — 문자 집합을 통과하더라도.
        ("| `my-rule` | mentions `ghost-token` |", ["my-rule"]),
        ("| `my-rule` | note | `ghost-token` |", ["my-rule"]),
        ("| `commit-guard` | `ATOM_COMMIT_OVERRIDE=1` |", ["commit-guard"]),
        # 첫 셀이어도 문자 집합 밖이면 이름이 아니다.
        ("| `Not-A-Name` | uppercase |", []),
        ("| `run.sh` | dots are not allowed |", []),
        # 표 행이 아닌 산문 속 백틱도 이름이 아니다.
        ("see `ghost-token` in the prose", []),
    ],
)
def test_inventory_row_pattern(line: str, expected: list[str]) -> None:
    # 인벤토리의 포맷 계약(첫 셀만 이름, 소문자 케밥/스네이크)을 명세한다.
    assert INVENTORY_ROW_RE.findall(line) == expected


def test_inventory_full_fixture_passes(tmp_path: Path) -> None:
    # 다섯 종류를 모두 담아 통과 경로에서 backing 제외가 실제로 작동함을 본다.
    root = make_repo(tmp_path)
    # 규칙이 뒷받침하는 스킬/하니스는 규칙 표가 커버하므로 아티팩트가 아니다.
    write_rule(root, "my-style.md", skill_rule("my-style"))
    make_skill_deployment(root, "my-skill", "meta/rules/my-style.md\n")
    write_rule(root, "my-guard.md", hook_rule("my-guard"))
    make_hook_deployment(
        root, "my-guard", hook_settings(canonical_command("harness.my_guard"))
    )
    # 규칙이 없는 셋은 전부 아티팩트 표에 실려야 한다.
    make_skill_deployment(root, "helper-skill", "functional skill\n")
    make_harness_package(root, "toolbox")
    make_infra_stack(root, "sandbox")
    for name in ("helper-skill", "toolbox", "sandbox"):
        list_artifact(root, name)
    assert check_rules(root) == []


def test_inventory_file_missing(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    (root / "meta" / "README.md").unlink()
    violations = check_rules(root)
    assert len(violations) == 1
    assert "inventory is missing" in violations[0]


def test_inventory_missing_rule_row(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_inventory(root, INVENTORY_SKELETON)  # 자동 등재된 행을 지운다
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'my-rule' is missing from the '## Rules' section" in violations[0]


def test_inventory_missing_rules_heading(tmp_path: Path) -> None:
    # 헤딩 자체가 없으면 추출이 빈 집합이 되어 같은 forward 위반으로 드러난다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_inventory(
        root,
        "# inventory\n\n## Functional artifacts\n\n| name | notes |\n| --- | --- |\n",
    )
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'my-rule' is missing from the '## Rules' section" in violations[0]


def test_inventory_stale_rule_row(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    _add_inventory_row(root, RULES_MARKER, "removed-rule")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'## Rules' section lists 'removed-rule'" in violations[0]
    assert "stale" in violations[0]


def test_inventory_missing_functional_skill(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    make_skill_deployment(root, "post-merge", "functional skill\n")
    violations = check_rules(root)
    assert len(violations) == 1
    assert (
        "'post-merge' is missing from the '## Functional artifacts' section"
        in violations[0]
    )


def test_inventory_missing_harness_and_infra(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    make_harness_package(root, "toolbox")
    make_infra_stack(root, "sandbox")
    violations = check_rules(root)
    assert len(violations) == 2
    assert "'sandbox' is missing" in violations[0]
    assert "'toolbox' is missing" in violations[1]


def test_inventory_stale_artifact_row(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    list_artifact(root, "ghost-stack")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'## Functional artifacts' section lists 'ghost-stack'" in violations[0]


def test_inventory_rule_backed_skill_listed_as_artifact(tmp_path: Path) -> None:
    # 단일 분류 불변식: 규칙이 뒷받침하는 스킬은 아티팩트 표에 실리면 안 된다.
    root = make_repo(tmp_path)
    write_rule(root, "my-style.md", skill_rule("my-style"))
    make_skill_deployment(root, "my-skill", "meta/rules/my-style.md\n")
    list_artifact(root, "my-skill")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'## Functional artifacts' section lists 'my-skill'" in violations[0]


@pytest.mark.parametrize(
    "deployed",
    [
        ".claude/skills/my-skill/SKILL.md",
        "./.claude/skills/my-skill/SKILL.md",
        ".claude//skills/my-skill/SKILL.md",
    ],
)
def test_inventory_matches_skill_owner_by_normalized_path(
    tmp_path: Path, deployed: str
) -> None:
    # check_rule_file이 deployed-to를 Path로 해석하므로, 문자열 그대로 비교하면
    # 규칙 검증은 통과하는데 소유권만 어긋나 스킬이 '규칙 없는 아티팩트'로
    # 오분류된다.
    root = make_repo(tmp_path)
    write_rule(
        root,
        "my-style.md",
        f"---\nid: my-style\ntier: convention\nenforce: skill\n"
        f"deployed-to: {deployed}\n---\n",
    )
    make_skill_deployment(root, "my-skill", "meta/rules/my-style.md\n")
    assert check_rules(root) == []


@pytest.mark.parametrize(
    "body",
    [
        # frontmatter 자체가 깨진 경우.
        "---\nid: my-guard\ntier: convention\n",
        # YAML은 정상이지만 필수 필드(enforce)가 빠진 경우.
        "---\nid: my-guard\ntier: convention\ndeployed-to: .claude/settings.json\n---\n",
    ],
)
def test_inventory_deferred_while_a_rule_is_violating(
    tmp_path: Path, body: str
) -> None:
    # 깨진 레지스트리 위에서 분류하면 규칙이 뒷받침하던 하니스를 '규칙 없는
    # 아티팩트'로 오분류해, 고치는 순간 stale이 될 행을 추가하라고 지시하게
    # 된다. 그래서 검사를 미루고, 미룬 사실을 보고한다.
    root = make_repo(tmp_path)
    write_rule(root, "my-guard.md", body)
    make_harness_package(root, "my_guard")
    violations = check_rules(root)
    assert not [v for v in violations if "Functional artifacts" in v]
    assert [v for v in violations if "coverage was not checked" in v]


def test_inventory_deferral_also_holds_unrelated_drift(tmp_path: Path) -> None:
    # 보류의 대가: 규칙이 깨진 동안에는 무관한 아티팩트 드리프트도 보고되지
    # 않는다 — 침묵이 아니라 보류 안내로 드러난다. 규칙을 고친 뒤의 동작은
    # test_inventory_runs_once_the_registry_is_clean에 있다.
    root = make_repo(tmp_path)
    write_rule(root, "broken.md", "---\nid: broken\n")
    make_infra_stack(root, "sandbox")
    violations = check_rules(root)
    assert not [v for v in violations if "'sandbox'" in v]
    assert [v for v in violations if "coverage was not checked" in v]


def test_inventory_runs_once_the_registry_is_clean(tmp_path: Path) -> None:
    # 보류는 한시적이다 — 규칙을 고치면 같은 드리프트가 바로 잡힌다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    make_infra_stack(root, "sandbox")
    violations = check_rules(root)
    assert not [v for v in violations if "coverage was not checked" in v]
    assert [v for v in violations if "'sandbox' is missing" in v]


def test_inventory_not_deferred_by_template_drift(tmp_path: Path) -> None:
    # 템플릿 동기화는 규칙 frontmatter와 무관하므로 보류 사유가 아니다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_template(root, "# no imports\n")
    make_infra_stack(root, "sandbox")
    violations = check_rules(root)
    assert not [v for v in violations if "coverage was not checked" in v]
    assert [v for v in violations if "'sandbox' is missing" in v]


def test_inventory_skill_dir_without_skill_md_is_not_an_artifact(
    tmp_path: Path,
) -> None:
    # SKILL.md가 없으면 스킬이 아니다 — 등재를 요구하지 않아야 한다.
    root = make_repo(tmp_path)
    (root / ".claude" / "skills" / "scratch").mkdir(parents=True)
    assert check_rules(root) == []


def test_inventory_harness_dir_without_init_is_not_an_artifact(tmp_path: Path) -> None:
    # __init__.py가 없으면 하니스 패키지가 아니다 (__pycache__ 등이 여기 걸린다).
    root = make_repo(tmp_path)
    (root / "meta" / "harness" / "scratch").mkdir(parents=True)
    assert check_rules(root) == []


def test_inventory_subheadings_do_not_end_a_section(tmp_path: Path) -> None:
    # 포맷 계약: ### 소제목은 표현일 뿐이며 구간을 끊지 않는다.
    root = make_repo(tmp_path)
    make_infra_stack(root, "sandbox")
    write_inventory(
        root,
        "# inventory\n\n## Rules\n\n| id | notes |\n| --- | --- |\n\n"
        "## Functional artifacts\n\n### Infrastructure\n\n"
        "| name | notes |\n| --- | --- |\n| `sandbox` | grouped under a subheading |\n",
    )
    assert check_rules(root) == []


def test_inventory_uses_the_first_of_duplicated_headings(tmp_path: Path) -> None:
    # 헤딩이 중복되면 첫 번째 구간만 읽는다 — 두 번째 블록은 추출되지 않는다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_inventory(
        root,
        "# inventory\n\n## Rules\n\n| id | notes |\n| --- | --- |\n"
        "| `my-rule` | the first block wins |\n\n"
        "## Rules\n\n| id | notes |\n| --- | --- |\n"
        "| `ghost-rule` | the second block is never read |\n\n"
        "## Functional artifacts\n\n| name | notes |\n| --- | --- |\n",
    )
    assert check_rules(root) == []


def test_inventory_path_as_directory_reports_missing(tmp_path: Path) -> None:
    # 병리 케이스: 같은 경로가 디렉토리면 crash가 아니라 위반으로 보고한다.
    root = make_repo(tmp_path)
    (root / "meta" / "README.md").unlink()
    (root / "meta" / "README.md").mkdir()
    violations = check_rules(root)
    assert len(violations) == 1
    assert "inventory is missing" in violations[0]


def test_inventory_nested_dirs_are_not_artifacts(tmp_path: Path) -> None:
    # 하니스마다 tests/ 하위 패키지가 있으므로 재귀 열거는 유령 항목을 만든다.
    root = make_repo(tmp_path)
    make_harness_package(root, "toolbox")
    make_harness_package(root, "toolbox/tests")
    list_artifact(root, "toolbox")
    assert check_rules(root) == []


def test_inventory_ignores_rows_outside_first_column_and_sections(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_inventory(
        root,
        "# inventory\n\n"
        "| `stray-row` | sits before any section |\n\n"
        "## Rules\n\n| id | notes |\n| --- | --- |\n"
        "| `my-rule` | override marker `ATOM_COMMIT_OVERRIDE=1` in a later cell |\n\n"
        "## Functional artifacts\n\n| name | notes |\n| --- | --- |\n\n"
        "## Notes\n\n| `trailing-row` | sits after the last table |\n",
    )
    assert check_rules(root) == []


def test_inventory_tolerates_table_padding(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    write_inventory(
        root,
        "# inventory\n\n"
        "## Rules\n\n| id | notes |\n| --- | --- |\n"
        "|   `my-rule`   | aligned with padding |\n\n"
        "## Functional artifacts\n\n| name | notes |\n| --- | --- |\n",
    )
    assert check_rules(root) == []


def test_inventory_tolerates_crlf_and_trailing_space(tmp_path: Path) -> None:
    # 헤딩 뒤 공백은 파이썬의 개행 정규화가 걷어내지 않으므로 rstrip이 필요하다.
    root = make_repo(tmp_path)
    write_rule(root, "my-rule.md", valid_rule("my-rule"))
    deploy_claude_md(root, "@meta/rules/my-rule.md")
    body = (root / "meta" / "README.md").read_text(encoding="utf-8")
    body = body.replace("## Rules\n", "## Rules  \n").replace("\n", "\r\n")
    (root / "meta" / "README.md").write_bytes(body.encode("utf-8"))
    assert check_rules(root) == []


def test_inventory_role_listed_passes(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    make_role(root, "debugger.md", role_definition("debugger"))
    list_role(root, "debugger")
    assert check_rules(root) == []


def test_inventory_missing_role_row(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    make_role(root, "debugger.md", role_definition("debugger"))
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'debugger' is missing from the '## Agent roles' section" in violations[0]


def test_inventory_stale_role_row(tmp_path: Path) -> None:
    # .claude/agents/ 자체가 없어도 행이 있으면 stale이다.
    root = make_repo(tmp_path)
    list_role(root, "ghost-role")
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'## Agent roles' section lists 'ghost-role'" in violations[0]


def test_inventory_without_agents_dir_or_heading_passes(tmp_path: Path) -> None:
    # 정의 파일이 0개면 헤딩이 없어도 조용하다(문서화된 한정).
    root = make_repo(tmp_path)
    assert not (root / ".claude" / "agents").exists()
    assert check_rules(root) == []


def test_inventory_nested_role_is_enumerated(tmp_path: Path) -> None:
    # Claude Code는 .claude/agents/를 재귀로 훑으므로 열거도 재귀다.
    root = make_repo(tmp_path)
    make_role(root, "review/reviewer.md", role_definition("reviewer"))
    violations = check_rules(root)
    assert len(violations) == 1
    assert "'reviewer' is missing from the '## Agent roles' section" in violations[0]


def test_inventory_agents_file_without_frontmatter_is_not_a_role(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    make_role(root, "README.md", "# notes kept beside the agents\n")
    assert check_rules(root) == []


def test_inventory_agents_file_without_name_is_not_a_role(tmp_path: Path) -> None:
    root = make_repo(tmp_path)
    make_role(root, "notes.md", "---\ndescription: no name here\n---\n\nbody\n")
    assert check_rules(root) == []


@pytest.mark.parametrize(
    "text",
    [
        "---\nname: broken\ndescription: never closed\n",
        "---\nname: [unbalanced\n---\n",
        "---\n- name\n- broken\n---\n",
    ],
    ids=["unterminated", "invalid-yaml", "not-a-mapping"],
)
def test_inventory_role_with_unparseable_frontmatter_is_a_violation(
    tmp_path: Path, text: str
) -> None:
    # 열린 frontmatter를 못 읽으면 역할인지 판정할 수 없다 — 무시하지 않는다.
    root = make_repo(tmp_path)
    make_role(root, "broken.md", text)
    violations = check_rules(root)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents/broken.md: ")


def test_inventory_listed_role_with_unparseable_frontmatter_keeps_its_row(
    tmp_path: Path,
) -> None:
    # 판정하지 못한 파일의 행을 두고 "존재하지 않는다"고 단정하지 않는다.
    root = make_repo(tmp_path)
    make_role(root, "broken.md", "---\nname: broken\ndescription: a: b\n---\n")
    list_role(root, "broken")
    violations = check_rules(root)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents/broken.md: ")


def test_inventory_unreadable_agents_file_is_one_violation(tmp_path: Path) -> None:
    # 읽지 못한 파일 하나의 위반과, 다른 섹션의 위반이 함께 보고된다.
    root = make_repo(tmp_path)
    make_role(root, "notes.md", "placeholder")
    (root / ".claude" / "agents" / "notes.md").write_bytes(b"# notes \xff\xfe\n")
    make_infra_stack(root, "sandbox")
    violations = check_rules(root)
    assert len(violations) == 2
    assert "'sandbox' is missing" in violations[0]
    assert violations[1].startswith(".claude/agents/notes.md: cannot be read")


def test_inventory_listed_role_behind_a_dangling_symlink_keeps_its_row(
    tmp_path: Path,
) -> None:
    try:
        (tmp_path / "symlink-probe").symlink_to(tmp_path / "missing")
    except OSError:
        pytest.skip("symlink creation is not permitted on this platform")
    root = make_repo(tmp_path)
    make_role(root, "notes.md", "# notes\n")
    (root / ".claude" / "agents" / "ghost.md").symlink_to("missing.md")
    list_role(root, "ghost")
    violations = check_rules(root)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents/ghost.md: cannot be read")


@pytest.mark.parametrize("failure", [PermissionError, FileNotFoundError])
def test_inventory_unlistable_agents_subdirectory_is_one_violation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: type[OSError]
) -> None:
    root = make_repo(tmp_path)
    make_role(root, "review/reviewer.md", role_definition("reviewer"))
    make_role(root, "debugger.md", role_definition("debugger"))
    list_role(root, "reviewer")
    locked = str(root / ".claude" / "agents" / "review")
    real_scandir = os.scandir

    def scandir(path: str) -> object:
        if os.fspath(path) == locked:
            raise failure(13, "cannot scan", locked)
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", scandir)
    violations = check_rules(root)
    assert len(violations) == 2
    assert "'debugger' is missing from the '## Agent roles' section" in violations[0]
    assert violations[1].startswith(".claude/agents/review: cannot be listed")


def test_inventory_unreachable_agents_directory_is_one_violation(
    tmp_path: Path,
) -> None:
    try:
        (tmp_path / "symlink-probe").symlink_to(tmp_path / "missing")
    except OSError:
        pytest.skip("symlink creation is not permitted on this platform")
    locked = tmp_path / "locked"
    (locked / "agents").mkdir(parents=True)
    locked.chmod(0o600)
    try:
        try:
            (locked / "agents").stat()
        except OSError:
            pass
        else:
            pytest.skip("mode 600 does not prevent traversal in this environment")
        root = make_repo(tmp_path)
        (root / ".claude").mkdir(exist_ok=True)
        (root / ".claude" / "agents").symlink_to(locked / "agents")
        list_role(root, "reviewer")
        violations = check_rules(root)
    finally:
        locked.chmod(0o700)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents: cannot be listed")


def test_inventory_role_without_description_is_a_violation(tmp_path: Path) -> None:
    # 행이 있어도 description이 없는 역할 파일은 그 파일의 위반 하나를 낸다.
    root = make_repo(tmp_path)
    make_role(root, "helper.md", "---\nname: helper\n---\n\nbody\n")
    list_role(root, "helper")
    violations = check_rules(root)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents/helper.md: ")
    assert "no description" in violations[0]


def test_inventory_role_name_must_equal_file_stem(tmp_path: Path) -> None:
    # 이름 집합에는 파일명이 들어가므로 행이 있어도 불일치 위반 하나만 남는다.
    root = make_repo(tmp_path)
    make_role(root, "debugger.md", role_definition("bug-finder"))
    list_role(root, "debugger")
    violations = check_rules(root)
    assert len(violations) == 1
    assert violations[0].startswith(".claude/agents/debugger.md: ")
    assert "'bug-finder'" in violations[0]
    assert "'debugger'" in violations[0]


def test_inventory_role_row_under_functional_artifacts_fails_both_ways(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path)
    make_role(root, "debugger.md", role_definition("debugger"))
    list_artifact(root, "debugger")
    violations = check_rules(root)
    assert len(violations) == 2
    assert "'## Functional artifacts' section lists 'debugger'" in violations[0]
    assert "'debugger' is missing from the '## Agent roles' section" in violations[1]


def test_inventory_role_and_artifact_sets_are_not_pooled(tmp_path: Path) -> None:
    # 같은 이름의 역할과 하니스는 각자의 섹션에 행이 있어야 한다.
    root = make_repo(tmp_path)
    make_role(root, "verifier.md", role_definition("verifier"))
    make_harness_package(root, "verifier")
    list_role(root, "verifier")
    violations = check_rules(root)
    assert len(violations) == 1
    assert (
        "'verifier' is missing from the '## Functional artifacts' section"
        in violations[0]
    )


def test_main_maps_violations_to_a_nonzero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 위반을 종료 코드로 옮기는 매핑. 바로 위 테스트는 check_rules()의 반환값만
    # 보고 main()을 지나간다 (PR #137 라운드 1 실측).
    monkeypatch.setattr(check_rules_module, "check_rules", lambda root: ["boom"])
    assert check_rules_module.main() == 1


def test_main_maps_no_violations_to_a_zero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 반대 방향도 함께 핀한다 — 한쪽만 고정하면 게이트가 항상 빨간 회귀를 놓친다.
    monkeypatch.setattr(check_rules_module, "check_rules", lambda root: [])
    assert check_rules_module.main() == 0


def test_real_repo_rules_all_pass() -> None:
    # 통합 확인: 실제 저장소의 규칙이 전부 선언대로 배포되어 있어야 한다.
    assert check_rules(find_repo_root()) == []
