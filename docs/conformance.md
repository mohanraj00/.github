# Adopt the conformance rules

## Purpose

The section "Conformance" of the [standard](STANDARD.md#conformance) gives the rules. This page gives the work for each project, its cost and the limits of the check. The adoption issue of each project records its completed steps.

## Steps

| Step | Result | Approval |
|---|---|---|
| 1. The checks run | No change of a specification or of a generated set can pass without its tests. | Level 1 if the PR changes `.github/` |
| 2. The requirement map | Each requirement has a test, an exception with open work, or a duty of another party. | Level 0, because `tests/requirements.json` is not a level 1 path in the eight projects |
| 3. Better tests | The tests find representative faults, and the cost of the suite is known. | Level 0 in most projects |

Step 1 gives the most value for its cost. Do it first in each project. In step 2, start with vazhi and ottam, because their check already compares the clause IDs with the vectors. The other projects use what these two learn.

## Work for each project

The counts are from the main branches on 2026-12-30. The number of entries is an estimate. The first review of a map can find more requirements that need an entry.

| Project | Step 1 | Step 2 | Size |
|---|---|---|---|
| ottam ([#81](https://github.com/mohanraj00/ottam/issues/81)) | Complete for the specification. | Complete. The map has 65 entries: 60 with tests, 3 exceptions with open work and 11 with a duty. An entry can have two forms. If a `reason` names a second duty, change `duty` to a list. | Small |
| vazhi ([#60](https://github.com/mohanraj00/vazhi/issues/60)) | Complete. | Complete. The map has 15 entries: 12 with tests and 8 with a duty. An entry can have two forms. | Small |
| aavanam ([#345](https://github.com/mohanraj00/aavanam/issues/345)) | A test of the specification paths exists. The check of the activation records passes if Git fails, and it does not find an ignored file. | 631 active clause IDs, 503 cited. Add 128 entries, in one PR for each group of contract documents. | Large |
| groundgate ([#973](https://github.com/mohanraj00/groundgate/issues/973)) | Correct the check of the generated set. Add the test of the normative files. | No IDs. At most 54 numbered sections. | Medium |
| nookku ([#865](https://github.com/mohanraj00/nookku/issues/865)) | The same work as groundgate. | No IDs. At most 67 numbered sections. | Medium |
| mugham ([#396](https://github.com/mohanraj00/mugham/issues/396)) | Add the test of the normative files. `docs/COMPATIBILITY.md` is a docs-only path now. | No IDs. About 94 sections in ten contract documents. | Medium |
| entelos ([#326](https://github.com/mohanraj00/entelos/issues/326)) | Add the test of the normative files. The issue also asks for the vector and step identity in the comparison of the three runtimes. | No IDs. About 41 sections in three documents, and the protocol documents. | Large |
| koodam ([#703](https://github.com/mohanraj00/koodam/issues/703)) | First name the normative documents. The evidence gate, holds, compatibility and threat model documents are docs-only paths now. | No IDs. About 55 sections in these four documents. The tests are in five tiers. | Large |

A small size is one PR for each step. A medium size is one or two PRs for step 2. A large size is three PRs or more for step 2.

## The check of the map

Each project adds the check to its own tools. ottam and vazhi extend `conformance/check_set.py`, and aavanam extends `tools/check_spec.py`. There is no shared program now. The common part is small: it compares three lists of IDs. The larger part reads the specification and the tests of one project, and it is different in each project. After ottam and vazhi use the map, decide again if a shared program removes work.

The check has these limits:

- It does not prove that a test observes the requirement. The member `fault` and the code reviewer do this.
- It does not find a normative rule with no ID. If a project counts sections, it also does not find a new rule in an old section. Rule 5 of step 1 is the control for this.
- It proves that a test exists, not that its tier ran it. The CI job of the tier shows a skipped test.
- It does not read the state of the issue of an exception, because the check uses no network.
- It does not find a rule of the project that the author hides in a `duty`. The exact sentence in `text` makes this easy to see, but only the code reviewer finds it.

## Example of a wrong citation

A specification says that the program keeps no data between two calls. One vector cites this clause, but the runner starts a new process for each vector. The map check without an entry passes, because the clause has a citation. The question for the member `fault` finds the error: "Which assertion fails if the program keeps the data of the last call?" No assertion can fail, because there is no second call. Thus the clause needs an entry with a different test.
