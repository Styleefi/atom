---
id: review-loop
tier: convention
enforce: skill
deployed-to: .claude/skills/review-loop/SKILL.md
---

# Review loop protocol

A fix→review→fix loop on agent-written code does not terminate on its own:
every fix commit is new code, and an adversarial review essentially always
finds something on a non-trivial diff. This protocol gives the loop a
declared severity bar, a ledger, divergence tripwires, and an observed — not
declared — exit. (Origin: PR #40 converged 10→5→4→2→1→0; PR #46 diverged
1→3→7→4 and was reverted. Proposed in #41, sharpened by IgorGanapolsky's
comment there.)

## Scope

Applies to every PR review loop — any review whose findings lead to fixes on
the PR, regardless of review method (multi-agent or single reviewer). One loop
per PR at a time. The loop's review procedure must include a verification
step; "verified" below means a finding passed it (test reproduction is not
required). This rule binds the agent running the loop, never the owner.

## Severity bar

- Before round 1, the ledger carries a declaration of the concrete defect
  classes that count as above-bar for this PR, plus one or two below-bar
  examples. A declared class names two things: its **wrong action** — what
  the artifact under review, or a later session following the diff as
  written, does wrong while a finding in the class stands — and its
  **bound** — a mechanically checkable limit on fixes, such as a test the
  fix must add or a count no fix may raise. Restating an abstract formula,
  or a class missing either part, is not a declaration (Origin: #113).
  Guide: "a finding with a realistic scenario reproducing the defect class
  this PR exists to fix, or an equally harmful malfunction."
- The declaration is authored by a fresh-context subagent (not a fork),
  spawned after the PR has its diff and before the first fix, with the Bar
  declaration prompt below: the agent running the loop fills the prompt's
  slots — the PR's number, merge base, head, the issues its body closes,
  the report cap and its overflow file — and adds nothing to the prompt.
  The agent running the loop does not draft or edit the initial
  declaration; one that lacks the floor's class,
  or that it takes to be no declaration in this section's sense, stops the
  loop before its first fix and returns to the owner, not to a raise.
  (Origin: #151.) See meta/rules/review-loop-spawn-record.md.
- Floor: the declared classes MUST include failure of the PR's purpose (the
  issue it closes, or the PR body's stated goal).
- Scale the bar to the diff's behavior surface, not its line count.
  (Measured: a +1128-line PR, #54, converged in one round while a +210-line
  one, #75, took five — rounds are driven by the inference surface touched
  and by prose-precision findings, not by size.) For a diff that changes no
  runtime behavior, prose-precision findings are above-bar only when they
  would mislead a later session about behavior. For a diff that changes no
  runtime behavior, this behavior gate takes precedence over the
  purpose-failure floor: a prose finding that would not mislead a later
  session about behavior is below-bar even when it is a failure of the
  PR's purpose.
- Triage = matching: a verified finding is above-bar iff its failure
  scenario matches a declared class, subject to the accident test below.
  The bar applies at triage only — never narrow the reviewers' search
  with it.
- When matching a finding whose failure scenario requires a hypothetical
  repo state that a guard artifact (a checker, hook, test, or CI step) is
  expected to defend against — as opposed to a defect that manifests in
  the reviewed code as written — ask first whether that state can arise
  by accident: typo, bad merge resolution, mirrored copy-paste, forgotten
  partial edit. A state producible only by a deliberate, PR-visible act
  is a candidate for a declared scope boundary (Divergence trigger
  section): propose it to the owner instead of triaging it above-bar —
  unless the declared bar explicitly includes deliberate acts, or the
  guard's own documentation names that specific act as in scope to
  detect. Until the owner decides, the finding is recorded in the ledger
  as pending owner decision — counted in the above-bar total, not fixed
  in-PR, and blocking the exit observation as an unresolved case; on
  acceptance the recorded count is corrected downward and later
  trigger-(a) comparisons use the corrected number. (Measured: PR #86
  round 4 nearly added guard code against CI-disabling conditionals — a
  state no accident produces.)
- Raising the bar (adding a class) needs only a ledger entry through round
  2; from round 3 on it requires owner approval. A class added by a raise
  names the same two parts. A serious finding matching no class is handled
  by adding its class, under the same approval requirement; a raise pending
  owner decision blocks the exit observation as an unresolved case. On every
  raise, re-match the ledger's past triage records — findings that now match
  return to the above-bar lane (they join the fix backlog but never the
  divergence count). Lowering the bar, or relaxing a declared bound,
  requires owner approval. Uncertain matches escalate to the owner and
  block the exit observation as an unresolved case.
  Authority over the bar is asymmetric: the agent running the loop never
  authors the initial declaration and may raise on the terms above.
- If a review ran before any declaration, that pass counts retroactively as
  round 1, but the bar and ledger must exist before the first fix, with round
  1's records back-filled.

### Bar declaration prompt

The text below is the prompt of the declaring subagent. The agent running
the loop writes only its angle-bracket slots.

> You author the severity-bar declaration for a review loop on pull or
> merge request `<n>` of this repository — merge base `<base>`, head
> `<head>`.
> Use the five inputs below and consult nothing else about this request:
> not its comments. If you feel you need more, declare from what you have.
>
> 1. The Severity bar section of meta/rules/review-loop.md as it stands
>    at the merge base (`git show <base>:meta/rules/review-loop.md`):
>    what a declaration is, its floor, its behaviour gate.
> 2. The request's title and body.
> 3. Each issue the request's body closes, if any (`<issues>`): its body
>    and every comment.
> 4. The request's diff.
> 5. The files at `<head>`.
>
> Work in this order. (a) From inputs 2 and 3, before reading the diff,
> write one sentence: what this request exists to do, and what it would
> mean for that to fail. That is the purpose-failure class. (b) Read
> inputs 4 and 5 and declare the above-bar classes per input 1, each with
> its wrong action and bound.
>
> Output only this: the purpose sentence; a table with the columns
> class, wrong action, bound, with the purpose-failure class marked in its
> class cell; one or two below-bar examples; a list of every file you
> read and every command you ran; and, if you wrote `<overflow>`, its
> path. No trade-offs, no advice to the loop. Keep the output within
> `<cap>` characters; what does not fit goes to `<overflow>`.

## Rounds

- A round = the passes (each discovery → verification → triage) that
  together review the current scope. A round's passes complete before its
  fixes. A fix may be a commit or an edit the agent makes to the PR title
  or body. A round whose above-bar findings get fixed is a fix round — one
  round no matter how many fixes it takes.
- Scope: every round reviews the PR — its diff, its title and body, and
  its commits' messages.
- Reviewers may read anything; a finding enters the loop iff its causal
  chain includes the PR — including new code that triggers or exposes a
  latent defect ("the root cause is pre-existing" is not an exemption) and
  a sentence the PR's diff leaves untouched and makes false. Defects
  unrelated to the PR do not block this PR and are never fixed in it: one
  worth fixing per the Triage lanes' first question is proposed to the owner
  immediately, even an above-bar-grade one.
- A fix that changes a documented behavior or semantic — or the wording
  that describes one — must, in the same commit, align every live copy
  of that description repo-wide. The sweep is a grep, not a full read:
  search the repository for the description's key phrases and a few
  likely variants, in every natural language the repo writes in (e.g.
  English rules, Korean docstrings), including non-markdown vessels
  (docstrings, comments, skills, templates), then align the hits that
  are copies of that description — historical records (changelogs,
  release notes) and vendored third-party code are exempt. A surviving
  sibling copy is a recurrence waiting to happen. (Measured: PR #86
  fixed one README line while a second copy in the same file returned as
  the next round's finding.)
- A fix stays within every declared bound, each per its own wording; a fix
  that cannot is remade, or the bound is relaxed with owner approval. (Origin:
  #113.)
- A commit in this loop may delete a sentence or its overclaiming clause,
  relocate one verbatim, or rename an identifier. It authors or rewrites a
  sentence — including one written in place of a falsified claim — only after
  a fresh-context subagent (not a fork; never the session's framing) has tried
  and failed to falsify the exact working-tree text and message header to be
  committed: against what it describes, or, for a sentence that requires
  something, by a situation in which following it leaves no compliant action
  or two different ones. What the attack falsifies is disposed of per the next
  bullet; a replacement is attacked once more, and one falsified then is
  deleted, not rewritten. Text the agent writes into the PR title or body in
  this loop passes the same attack before it is posted. A PR title or commit
  subject falsified on its second attack with no clause left standing stops
  the loop before its next fix and returns to the owner. (Origin: #125; #139.)
- A prose claim falsified in this loop — by a finding fixed in this PR or by
  the attack above — is deleted (whole, or its overclaiming clause) or moved
  to where it is held (a test, a constant, the one place that already states
  it); it is not kept by adding a qualifier. (Origin: #125.)
- Every commit the agent makes in this loop — fix, fold, revert or amend —
  carries two git trailers in its message's last paragraph, `Review-loop: PR
  #<n> round <k>` and `Prose: attacked` or `Prose: none`. A commit missing
  either, or authoring a diff sentence no attack covered, is a self-violation
  the next round records.
- A commit the agent makes in this loop carries no message body beyond its
  trailers.

## Ledger

One ledger comment per PR, created before round 1 and updated every round.
It is the loop's single source of truth — a later session resumes from it
alone. It records: the bar declaration verbatim, kept apart from any raise,
with the slot values given, the content of its overflow file if one was
written, and what the declarer reports having read and run; the review
procedure in use (changing it needs owner approval, recorded here); per
round, the HEAD, title and body at its first pass's start and at its last
pass's completion; per round, the answers to the Pass report prompt
below, as returned, and who gave them; per round, the verified findings →
matched class → assigned lane, the above-bar count, the class names each fix
addresses, and per commit the attacking model, whether the message was
attacked, and the sentences falsified, each with its disposal; owner-accepted
trade-offs (one-line rationale, recorded at decision time); proposals to the
owner (Triage lanes), each recorded when made, and the owner's decision on
each, recorded when it comes; links to filed issues. An edit the agent makes
to the PR title or body is recorded like a commit. A local absolute
path in anything recorded here, the verbatim and as-returned items included,
is cut down to the part inside the repository, or replaced by a marker when
it points outside it, and the ledger says where that was done (the
post-path-guard rule stops a post that holds one).

The ledger is edited from a local copy: the agent fetches the comment to a
file, applies the change there, posts the whole file by script, and checks
that the posted comment carries the change by a grep or a count, not by
reading it back whole. Each pass is run by a fresh-context subagent (not a
fork of the session running the loop) spawned by the agent running the loop,
on the model the owner names for that round (default `opus`, whatever the
session's own model); the agent running the loop never picks the model
itself. The pass subagent may itself fork a skill such as `/code-review`.
The subagent writes its whole report, Pass report answers included, to a
file; its return carries that file's path and, as text, only the findings;
the Pass report answers are appended to the ledger from the file. Every
prompt or follow-up the agent running the loop writes to a pass subagent
states a character cap for the report, names a file for whatever the cap
leaves out, and asks for that file's path in the report.

Trade-off acceptance is the owner's decision — the agent only proposes. A
finding matching a recorded trade-off is closed at triage (not counted, not
filed) unless it carries new evidence, which makes it a normal finding.

### Pass report prompt

> 1. What ran this round's review — the exact command or prompt, on which
>    request and head?
> 2. Which model or models was it asked to run on, which did it run on, and
>    from what do you know that?
> 3. What did its context hold before it started, and from what do you know
>    that?
> 4. What did it read — title, body, commit messages (full or subjects),
>    the diff, files — and from what do you know?
> 5. Who verified its findings, and how?

## Triage lanes

Only above-bar findings re-enter the loop as in-PR fixes, with two narrow
exceptions. A below-bar prose finding worth fixing may ride an above-bar fix
when the fix independently requires touching the finding's subject — same
function, same comment block, same paragraph, same table row or list item. A
below-bar finding whose fix is one line — a copy the sweep bullet requires
aligning counts as more — in a file the full PR diff already touches, and
needs no design decision, is fold-sized. A ridden or folded finding is
recorded in the ledger under its commit. Bundled prose is part of the next
round's review surface, and unrelated bundling slows convergence. (Measured: a
comment bundled into a PR #86 fix commit became the next round's finding.)

Two questions, answered in order and recorded in the ledger with their
reasons, decide what happens to a below-bar finding; the second is asked
only of one worth fixing that does not ride, and the first alone applies to
a defect unrelated to the PR. (1) **Is it worth fixing?** A verified
failure scenario or a concrete improvement is necessary, not sufficient;
style preferences and speculation count as neither. One not worth fixing is
recorded with that answer. (2) **How large is the fix?** Fold-sized (above)
is fixed in its own commit after the round's above-bar fix commits, except
in a round with zero above-bar findings, where it is recorded instead;
anything else is proposed to the owner at round end, bundled by defect
class. A proposal — this one, or the Scope bullet's for an unrelated defect
— carries the answers given, the verified scenario or improvement,
provenance (PR, round) and a recommended disposal, file an issue or leave as
is; an issue is created only on a decision to file, per the issue-workflow
rule, its body citing the ledger comment that records the decision. A
proposal without a decision files nothing. (Origin: #125; #217, decisions
recorded on #111.) Duplicate prevention is the issue-duplicate-guard hook's
job.

## Divergence trigger

Stop before the next fix and escalate to the owner when either:

- **(a) quantity** — a fix round's above-bar count does not decrease versus
  the previous fix round. Findings returned by a bar raise do not count here.
- **(b) recurrence** — a defect class recorded as fixed in the ledger is
  found again in a later round.

The escalation report follows the checkpoint format plus: a classification
of what grew (defects introduced by the fix / previously masked defects now
exposed / a bar raise changing the counting basis) and a fix-altitude
diagnosis (repeat instance fixes / class-level defense / structural
redesign / declared scope boundary). In that diagnosis, "write the prose
more precisely" counts as a repeat instance fix, not a class defense (PR
#75 rewrote prose four rounds in a row, each recurrence one layer down;
the class closed only when the convention moved into a test). A declared
scope boundary applies when the defect class lies outside what the artifact
under review is meant to defend — because the artifact cannot detect or
prevent the class by its own means, or because reaching it requires a
deliberate, PR-visible act (Severity bar, accident test); the class may still
be reachable in the world. Closing it means proposing a trade-off (the owner
decides, per the Ledger section) and, once accepted, writing the boundary into
that artifact's own documentation (docstring, README entry) in three parts —
the invariant the artifact holds in that state, stated over what the artifact
itself contains, reads or computes, not over how its input came to be; the
failure direction there (the artifact over-acts, under-acts, or stays silent);
and, last, a citation of the accepting decision (PR or issue link) — and not,
within that declaration, as a list of the triggers that reach the state or of
the outcome per branch (Origin: #125; PR #126 round 2; #164). That declaration
is authored once, through the Rounds section's attack, then frozen: a later
finding against its failure direction is closed by deleting the clause, never
by rewriting — the declaration stays in force with the clause gone; a later
finding against its invariant or its citation, or an attack that falsifies
either, stops the loop before its next fix and returns the boundary to the
owner. Later findings of the class close at triage on the Ledger section's
terms only when that citation is present; new evidence makes them normal
findings again. (PR #86 chased one class down four layers — regex boundary →
token → shell control flow → YAML conditionals — and closed it only this way.)
The trigger mandates the diagnosis, never a particular remedy.

## Checkpoint

When a round yields above-bar findings after three fix rounds have already run
— it would start a fourth — stop before its first fix and report to the owner:
the per-round above-bar trend, remaining above-bar findings, filed issues,
rough cost so far, and the options — continue (optionally scoped, e.g. "fix
these two and stop"), stop and file the residue, or rethink the fix altitude —
with a recommendation. After a "continue", every subsequent fix round needs
the same approval before its fixes begin. If the divergence trigger fires in
the same round, merge both into one report.

## Ending the loop

Exactly two endings:

1. **Observed exit** — never declared. A round scoped per the Rounds section
   — so every fix has been covered by a completed round — run with the
   procedure recorded in the ledger, finds zero above-bar findings and no
   above-bar backlog (including findings returned by a bar raise). The
   observation is valid only if the HEAD, title and body the round's passes
   reviewed are still the PR's when its last pass completes — any new commit,
   whoever pushed it, or any edit to the title or body, invalidates the
   observation (not their findings) and requires a new round. Below-bar
   findings from this round are proposed or recorded per Triage lanes, then
   the loop ends.
2. **Owner decision** — at any point, typically in response to a checkpoint
   or escalation report.

## Tooling

The protocol is tool-agnostic: the review procedure recorded in the ledger
names a round's passes, the part of the scope each reviews, and its tool
(e.g. `/code-review`) — the same throughout the loop.

### Pass prompt opening

A pass launched with the `Agent` tool opens its prompt with the sentence
below; the agent running the loop fills only the angle-bracket slots, and
the rest of the prompt is its own. A skill forked through the `Skill` tool is recorded from
its launch, whatever its prompt, review or not; an inline skill, or a
`/skill` the owner types, is not. See meta/rules/review-loop-spawn-record.md.

> You run a review pass for a review loop on pull or merge request `<n>`
> of this repository — head `<head>`, scope: <what this pass reviews>.
