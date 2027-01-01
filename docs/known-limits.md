# Known limits

Release: v2026.12.2.

This page holds each known limit of the gates. A finding that the stop rule of the [standard](STANDARD.md#reviews) does not fix also goes here, with its reason. The threat model of the standard excludes an actor with write access.

## Owner login

The agents use the owner login. Thus GitHub cannot tell if the owner or an agent added a label. The labels `accepted`, `security-reviewed`, `cross-reviewed`, `review-cap-lifted` and `ready-for-review` depend on the rule that agents never add them.

## Count of a model review

The gates trust the finding count of a model review. The Codex security receipt also comes from a model that reads the diff, and the gate accepts it. The count of a Claude review comes from the `findings` field of the structured output of the CLI. A count line in the review text never makes a count. The marker gives `findings=unknown` if the `complete` field is false, or if the text does not agree with the count:

- The text has INCOMPLETE REVIEW.
- A count line in the text, for example `Findings: N`, gives a different number.
- The count is 0, and a line of the text starts with a severity tag or a `path:line` reference.
- The count is 0, and a severity tag P0 to P3 is at any position in the text. Thus a clean review that writes "no P1 defect" also gives `findings=unknown`.

The prompt of the code review says that a nit is not a finding, and that its line starts with `Nit:`. Such a line does not start with a `path:line` reference, so a clean review with a nit gives `findings=0` (#95). If the model writes a nit in a different form, the result can stay `unknown`. This is intended, because the check cannot know if the line is a nit or a defect. A model that writes a defect as a nit gives a false count, as in the next paragraph.

The check reads the text in NFKC form with no format characters. Thus a full-width or a zero-width character cannot hide a signal. This check blocks only a count that does not agree with the text. It does not block prose that describes a defect with no severity tag and no `path:line` reference. It does not block a model that omits a finding or that sets a false count. A prompt injection in the diff can cause these results.

## Count line that a diff can supply (#59, P2)

Release v2026.11.0 and earlier read the count from the first count line of the text, and prose could come before it. Thus a model could repeat a count line from the diff of a fork PR. Release v2026.12.0 fixes this (#59): the count comes only from the structured output. A project keeps the limit until it repins to v2026.12.0 or a later release.

## Base change during a Claude review (#16)

If the base of a PR changes while a Claude review runs, the run does not stop. It uses the OAuth token to the end and posts a review of the old diff. Its marker counts toward the cap of 3. The gates accept the marker only if it names the current merge base. A user with write access can do this on each PR, and the threat model excludes that actor. A fork author can also change the base, but a fork run starts only after the owner approval of the head and base. Thus a fork author can make the one run of an approval useless, but cannot make a marker that a gate accepts.

## Burst of Claude review requests (#19, item 2)

The `gate` job and the concurrency group limit the Claude runs for each PR. A user with write access can still post requests on many PRs in a short time. Each run uses the OAuth token for up to 30 minutes. The threat model excludes that actor, so the gates do not limit the runs across PRs.

## Some pin lines unchanged in the copy check (#22, P2)

If a PR changes only some of the pin lines in `gates.yml`, the copy check uses the SHA of the changed lines as the new pin. The unchanged lines keep the old SHA, so some gates run at the old SHA after the merge. The next copy check then finds two pins on the base branch, and it fails closed. The stop rule does not fix this now, because its severity is P2. The PR is level 1, so the owner reads the pin lines before the merge.

## Pin to an older commit of main (#22, P3)

The copy check accepts each new pin that is on `main` of this repository, also a commit before the old pin. Thus a PR can move a project to an older release of the gates with no security review. The stop rule does not fix this now, because its severity is P3. The PR is level 1, so the owner decides each pin change before the merge.

## Codex request after a pass (#29, P2)

A request comment does not start the gates, and `gates-rerun` runs only a failed job again. Thus if `cross-review` passed for a head, a fourth `@codex review` request for the same head does not change the check. After a push, the gates run again and read the count, so the next head fails at the cap. The stop rule does not fix this now, because its severity is P2 and only the owner login counts as a requester. The standard also allows one request for each head.

## SHA of an action bump (#28)

The bump check does not prove that the new SHA is a release of the named action. GitHub also shows a commit of a fork under the name of the parent repository. Only an actor with write access can push to a Dependabot branch, and the threat model excludes that actor. The PR is level 1, so the owner reads each SHA and its release before the merge.

## Base of an action bump (#28)

The bump check and the copy check read the old file at the tip of the base branch, not at the merge base. If a different PR changes a workflow on the base branch after Dependabot opens its PR, the bump check fails. The gate then needs a security review. This failure is safe. To prove the bump again, comment `@dependabot rebase` on the PR.

## Readers that the docstring check does not find (#43)

The owner decision in `docstring_only` is the control. The reader scan is a second layer, and it cannot be complete: a Python file can read a docstring in more ways than a list of names can find. Thus add a path to `docstring_only` only if no tool, docs build, test or script of the project reads its docstrings. The docstring check finds the usual readers of a docstring or a source file by name. It does not find code that makes the name `__doc__`, a reader name or the path of a listed file at run time. For example, `repr(module)`, `str(module)` and an f-string of a module give the path of its source file at run time, and the scan cannot block `str`. An uncaught exception prints the path of its source file with no reader name, and a launcher can read that path at run time. A glob of only `*`, for example `cd src/auth && sh *`, also does not count, because `a * b` is a product in most languages. It also does not read installed packages, for example a metaclass or a docs tool of a library that the project uses. A change to a file that is not listed needs no security review, so a reader in such a file is not in the threat model of this check. The check reads the base branch when it runs. If a reader merges into the base branch after the check and before the merge of this PR, the check does not see it. The PR is level 1 if it changes a level 1 path, and then the owner reads the change before the merge. The `cross-review` gate does not change, and the PR stays level 1 if it changes a level 1 path.

## Agent files that are not on the shared list (#23)

The shared list holds the instruction and config names of the harnesses that the standard names. It does not hold the files of a different harness, or a file that an instruction file imports. If a project has one of these files, add its path to `level1` and `boundaries` of `.github/gates.json`. A fork PR that changes one of these paths still needs the owner approval of stage 2.

## Comments that name @claude (#38)

GitHub expressions have no regular expressions. Thus the Claude workflow starts its `gate` job for each comment of a writer that contains `@claude`. The `gate` job reads the first line, and for other text it sets no kind, so the `review` and `post` jobs skip. Such a comment uses the concurrency group of the requests. Thus a comment of a writer that names `@claude` can replace a pending request, and that request then posts no comment. Only an actor with write access can do this, and the threat model excludes that actor. Ask again if a request gets no comment.

## Local agy review without a token file (#38)

If the agy login is not in the token file, for example in the macOS keychain, `gates/cross_review.py` cannot run agy in a new HOME. It runs agy with the real HOME and an empty allow list for the session. The global MCP servers and other settings of the user can then load. The prompt tells agy not to use tools, and agy runs with `--sandbox` in an empty directory. The tool prints a line when this occurs.

## Repin keeps the old Claude workflow (#60)

Release v2026.11.0 and earlier had no step in [repin.md](repin.md) to copy `docs/claude-review.yml`. Thus a project that repinned kept its old Claude workflow. The old workflow compares the full comment body, so a request with a `Head:` line starts no review. Release v2026.12.0 adds the copy step to step 4 of [repin.md](repin.md) (#60). A project keeps the limit until it repins with this step.

## Gate run still in progress or in the queue after a result (#68, #84, #97)

GitHub runs the failed jobs of a run again only after the run completes. Thus a gate job can complete with a failure before the review result arrives, while another job of the same run waits for a runner. In release v2026.12.1 and earlier, the failed job then keeps its result. Release v2026.12.2 fixes this: when a gate run fails, `gates-rerun` starts and compares the times of the results and of the failed jobs.

The workflow token of `gates-rerun` starts a run again, and GitHub starts no workflow for most events of this token. Thus the end of such a run does not start `gates-rerun`. In release v2026.12.2 and earlier, a failed job of such a run in the queue keeps its result. After that release, `gates-rerun` waits for a run in the queue if one of its jobs is in progress or failed (#97).

One case stays. `gates-rerun` waits at most 180 seconds for one run. If the workflow token started the run, and the run completes after this time, no job runs it again. If a gate is red after a clean review and the gate run is complete, run its failed jobs again:

```bash
gh run rerun <run-id> --failed
```

The next review result or label change of the PR also starts the gates again.

## Security review that starts after the gate passed (#74)

If a security review of the head starts after `security-review` passed, the check does not become red again. A clean review of an earlier commit can give this pass, if the later commits touch no listed path. Codex posts findings as review threads, and the ruleset requires resolved threads. Thus the author must answer the findings before the merge. Do not merge while a review of the head is in progress.

## Levels of an old PR base (#62, P2)

The caller template [gates-caller.yml](gates-caller.yml) checks out the base SHA of the PR, and that SHA changes only when the PR syncs. Release v2026.11.0 and earlier read `.github/gates.json` only at that commit. Thus a PR with an old base kept the old levels. Release v2026.12.0 fixes this (#62): `classify`, `acceptance` and `security-review` also read `gates.json` at the tip of the base branch. They use the union of `code`, `security_sources`, `boundaries` and `level1`, and the paths that are on both lists of `not_security`, `generated` and `docstring_only`. A project keeps the limit until it repins to v2026.12.0 or a later release.

The result of a check can change when the base branch moves, also with no change to the PR. If the config at the tip changes after a gate run, the check result stays the same until the gates run again. The gates run again at each push, edit (also a base change) and label change of the PR. Issue #66 tracks this limit. Until the fix, after a `gates.json` change merges, run the gate jobs again on each open PR.
