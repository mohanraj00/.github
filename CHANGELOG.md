# Changelog

Each release is a tag on `main`. A project repins to the commit of the tag. See [Repin to a release](docs/repin.md).

## Unreleased

- `gates-rerun` does not stop if a failed gate job has no start time. It uses the start time of the gate run, and it continues with the other PRs (#94).
- `gates-rerun` waits for a gate run in the queue if one of its jobs is in progress or failed, and then runs the failed jobs again. Before, a check stayed red after a clean review if the workflow token had started that run (#97).
- A clean Claude review with a nit no longer gives `findings=unknown`. The prompt says that a nit is not a finding, and that its line starts with `Nit:`. The check of the count does not change (#95).

Added repin steps:

1. Copy `docs/gates-rerun.yml` of the new SHA to `.github/workflows/gates-rerun.yml`. The file has no pin, so this step is also correct without a repin.
2. Copy `gates/claude_review.py` of the new SHA to `tools/claude_review.py`.
3. If the `Review guidelines` in `AGENTS.md` give a different form for a nit, change them to the form `Nit:`.

## v2026.12.2 (2026-12-30)

Commit: `078470b3135111b4fbeb4c902c9a928db63b0dcd`.

- `classify` does not start the project jobs for an edit of only `CONSTITUTION.md` or `docs/STANDARD.md`. The two files keep their security review and their level 1. A project whose suite reads one of them adds it to `code` (#85).
- A gate that failed before the review result came runs again when its gate run ends, also if the run was in the queue. The end of a failed gate run now starts `gates-rerun` (#84).
- `gates-rerun` reads each page of the open PRs. Before, it read only the first 100 open PRs (#89).
- The requirement map has a third form, `duty`, for a part of a requirement that another party must do. An entry can have more than one form, and `duty` can be a list. Each present map stays valid (#88, #91).
- `docs/STANDARD.md` has a rule for macOS: a PR runs at most one macOS job. On 2026-12-30 each project obeys it on `main`, so no project changes its `ci.yml` (#92).

Added repin steps:

1. Copy `docs/gates-rerun.yml` of the new SHA to `.github/workflows/gates-rerun.yml`.
2. Copy `docs/STANDARD.md` of the new SHA to `docs/STANDARD.md`. The standard is now Version 9.
3. Compare `docs/REVIEW.md` of the project with the text about the count in `docs/claude-review-workflow.md`.
4. If the project has a requirement map, change each exception for a duty of another party to the form `duty`. This can be a separate PR. If the map uses a list of duties, the check of the project must first accept a list.

## v2026.12.1 (2026-12-30)

Commit: `c45435adf7e54b2116260c8bc490626a097c1bcd`.

- `docs/STANDARD.md` has the section "Conformance", with three adoption steps. A change of only a specification starts the conformance jobs, and the check of a generated set finds a file that Git does not track. A requirement map gives a test or an exception for each requirement (#77).
- `security-review` also reads the status of the Codex security review in the summary comment. A clean receipt no longer passes if the review did not complete, or if a review of the current head has findings or is in progress. The gate waits at most 60 seconds for the final status (#74).
- `gates-rerun` skips a canceled gate run. Before, it could select a canceled run that started in the same second as a failed run, and the check then stayed red after a clean review (#79).
- The local agy review runs if the base has no `CONSTITUTION.md` or no `AGENTS.md`, and it names the missing file (#58).
- `docs/STANDARD.md` no longer has the groundgate exception for the check `outside-pr-paths` (#56).

Added repin steps:

1. Copy `docs/gates-rerun.yml` of the new SHA to `.github/workflows/gates-rerun.yml`. The file has no pin, so this step is also correct without a repin.
2. Copy `docs/STANDARD.md` of the new SHA to `docs/STANDARD.md`.
3. Read the section "Conformance" of `docs/STANDARD.md`. The standard is now Version 8. The copy of the text starts no step. Each project does the steps with its adoption issue. See [Adopt the conformance rules](docs/conformance.md).

## v2026.12.0 (2026-12-06)

Commit: `dbbd1d360cf70ee161b98875034e74327ae1b093`.

- The Claude count comes from the `findings` field of the structured output of the CLI, not from a count line in the review text. A count line that a diff can supply no longer makes a count (#59).
- `classify`, `acceptance` and `security-review` also read `.github/gates.json` at the tip of the base branch. A PR with an old base no longer keeps the old levels (#62).
- `gates-rerun` does not wait for a gate run that has not started, because that run reads the new result when it starts. It waits at most 180 seconds for a run in progress, and one job runs for each PR. Before, a job could hold a runner for 10 minutes while the gate run waited for a runner (#68).

Added repin steps:

1. Copy `gates/claude_review.py` of the new SHA to `tools/claude_review.py`.
2. Copy `docs/claude-review.yml` of the new SHA to `.github/workflows/claude-review.yml`, and keep only the project values. The `Run the review` step now gives `--json-schema` to the CLI. A new `tools/claude_review.py` with the old workflow gives `NO VALID CLAUDE REVIEW` for each review.
3. Copy `docs/gates-rerun.yml` of the new SHA to `.github/workflows/gates-rerun.yml`. The file has no pin, so this step is also correct without a repin.

## v2026.11.0 (2026-11-27)

Commit: `05c2fba15c81b4d3a35ebad71cb5b14dbda050d3`.

- The gates read the Claude count from the first count line (#25).
- The `review-cap-lifted` label lifts the Claude review cap (#41).
- The queue keeps an owner label while it delays its record (#42).
- The security review skips a docstring-only change (#43).
- The "Added level 1 paths" table in `docs/STANDARD.md` has a row for mugham (#24).
- The agent config variants and their letter cases are level 1. `CHANGELOG.md` is not a shared level 1 path (#23).

Added repin steps:

1. Copy `gates/claude_review.py` of the new SHA to `tools/claude_review.py`. This release changes that file (#25).
2. Read the changes in `docs/STANDARD.md`. The standard is now Version 7.
3. If a release step of the project copies `CHANGELOG.md` into the release notes, add `CHANGELOG.md` to `level1` of `.github/gates.json`. See [Shared categories](docs/adopt.md#shared-categories).
