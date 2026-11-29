# atom

Starting from 'A': the root and architectural skeleton for all future projects — orchestrating personal Claude agents, automated harnesses, and modular skillsets.

**Atom** is a meta-repository that acts as the Single Source of Truth (SSOT) for a personal ecosystem of Claude-driven projects. Every new project starts as a clone of atom, inherits its rules, agent configuration, and verification harnesses, and receives later revisions through `git pull upstream main`.

## Goals

Each goal exists because of a recurring, real pain — not an aspiration:

| # | Goal | Pain it removes |
|---|------|-----------------|
| 1 | **Configuration SSOT** — rules, agent roles, skills, hooks, and MCP config are versioned here, once | Corrections trapped in per-project memory; every machine and project configured differently |
| 2 | **Project Bootstrap** — a new project starts fully equipped by cloning this skeleton | Rebuilding structure, settings, and tooling from scratch for every project |
| 3 | **Enforced Quality Loop** — rules are promoted from advice to deterministic checks (harnesses, hooks, CI) | "Done" declared without verification; unrequested changes slipping through |
| 4 | **Session Continuity** — decisions survive across sessions: progress context in issue comments, durable rationale in curated docs | Context and rationale lost between sessions |
| 5 | **Agent Pipelines** — standard workflows chaining agent roles (e.g. implement → review → test → docs) | Manual re-orchestration of proven multi-agent flows |

Open questions (which agent roles, which pipelines, rule migration) are tracked in the issue tracker, not in this file.

## Repository layout

```
├── CLAUDE.md          # guidance for Claude Code in this repo
├── meta/              # the meta layer every child project inherits
│   ├── rules/         #   rule SSOT (frontmatter-declared deployment)
│   ├── templates/     #   CLAUDE.template.md and other scaffolds
│   ├── harness/       #   verification harnesses (one subpackage each)
│   └── infra/         #   on-demand test infrastructure (docker compose stacks)
├── docs/              # curated design docs
└── (child projects add their product layer: services/, infra/, libs/ …)
```

## Getting started — creating a child project

Same-account forks are impossible, and template/import features sever the upstream link (`git pull upstream main` stops working). Use the clone recipe instead — `origin` points wherever the child lives, GitHub or GitLab, while `upstream` stays on atom (git handles mixed-host remotes fine):

```bash
# 0. once per machine: install uv (https://docs.astral.sh/uv/), which runs the meta harnesses, and gh or glab for your forge

# 1. create an empty repository on your forge (e.g. myproject) — no README init
#    (GitLab checks "Initialize repository with a README" by default; uncheck it), then:
git clone https://github.com/Styleefi/atom.git myproject
cd myproject
git remote rename origin upstream
# origin = where the child lives (pick one):
git remote add origin https://github.com/<your-account>/myproject.git
#   or: git remote add origin https://gitlab.example.com/<group>/myproject.git
git push -u origin main
# protect the default branch on the forge (needs `gh auth login` / `glab auth login` for that host):
uv run --directory meta python -m harness.branch_protection apply
uv run --directory meta python -m harness.branch_protection check   # exit 0 = in force

# 2. adapt the skeleton — once step 1's check exits 0, main is protected: do this on a branch and merge it by PR
#    - copy meta/templates/CLAUDE.template.md over the root CLAUDE.md and fill it in
#    - clear atom's session records under docs/ and start your own
#    - rewrite this README for your project

# 3. later, pull rule/harness revisions from atom — on a branch, merged by PR (main is protected once step 1's check exits 0)
#    --no-rebase: your branch and atom have diverged, so a bare `git pull` stops and asks how to reconcile them;
#    merge is the answer — a rebase swaps "yours" and "upstream's" in the conflict guidance below
git pull --no-rebase upstream main
```

CI travels with the clone on either forge: GitHub Actions reads `.github/workflows/harness.yml`, GitLab reads `.gitlab-ci.yml`, and each platform ignores the other's file.

One pipeline-semantics gap is a project setting, not a CI-file concern: GitHub PR workflows check out the **merge result** of source into target, while GitLab MR pipelines default to the source branch tip only — a change that conflicts semantically with the target branch passes on GitLab and fails only after merge. Children on GitLab should enable **merged results pipelines** (project Settings → CI/CD) to match GitHub's verification semantics.

One trigger is hardcoded: GitHub Actions has no trigger-level symbol for the default branch, so `.github/workflows/harness.yml` pins `push: branches: [main]`. A child whose default branch is not `main` must edit that line — `.gitlab-ci.yml` needs no edit, it follows `$CI_DEFAULT_BRANCH`.

The two CI files plus the root `.dual-forge-ci` marker form the dual-forge contract, enforced by the `ci_contract` harness tests on every pytest run. A child that keeps only one forge can opt out — see the opt-out procedure in `meta/README.md`.

Merge conflicts on upstream pulls are expected for the files you replaced: keep **yours** for `CLAUDE.md`, `README.md`, and `docs/`; take **upstream's** for `meta/`, `.claude/`, `.github/`, `.gitlab-ci.yml`, and `.gitattributes`. Exception: if you opted out of one forge, keep your **deletion** of that forge's CI file and of `.dual-forge-ci` (modify/delete conflict → take your deletion side).

## License

[MIT](LICENSE)
