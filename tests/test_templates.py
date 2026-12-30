"""The caller templates and the workflows of this repository keep the hardening rules of the project standard."""
from pathlib import Path
import itertools
import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
CALLER = (ROOT / 'docs/gates-caller.yml').read_text()
RERUN = (ROOT / 'docs/gates-rerun.yml').read_text()
OWN_RERUN = (ROOT / '.github/workflows/gates-rerun.yml').read_text()
CI_OK = (ROOT / 'docs/ci-ok.yml').read_text()
WORKFLOWS = {p.relative_to(ROOT).as_posix(): p.read_text() for p in
             sorted((ROOT / '.github/workflows').glob('*.yml')) + sorted((ROOT / 'docs').glob('*.yml'))
             if p.name != 'dependabot.yml'}
DEPENDABOT = (ROOT / 'docs/dependabot.yml').read_text()


def jobs(text):
    """Return {job id: job text}."""
    body = text.split('\njobs:\n', 1)[1]
    parts = re.split(r'^  ([a-z][a-z-]*):\n', body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


class HardeningTest(unittest.TestCase):
    def test_each_workflow_has_no_default_permissions(self):
        for name, text in WORKFLOWS.items():
            with self.subTest(name=name):
                self.assertRegex(text, r'\npermissions: \{\}\n')
                self.assertNotRegex(text, r'\n *paths-ignore:')

    def test_each_job_has_a_timeout_and_its_own_permissions(self):
        for name, text in WORKFLOWS.items():
            for job, body in jobs(text).items():
                with self.subTest(name=name, job=job):
                    self.assertRegex(body, r'\n    timeout-minutes: \d+\n')
                    self.assertRegex(body, r'\n    permissions:')

    def test_each_action_has_a_full_sha_pin(self):
        for name, text in WORKFLOWS.items():
            for ref in re.findall(r'uses: (\S+)', text):
                with self.subTest(name=name, ref=ref):
                    self.assertTrue(ref == './gates' or re.fullmatch(r'[\w.-]+/[\w./-]+@[0-9a-f]{40}', ref), ref)

    def test_each_checkout_keeps_no_credentials(self):
        for name, text in WORKFLOWS.items():
            with self.subTest(name=name):
                self.assertEqual(text.count('uses: actions/checkout@'), text.count('persist-credentials: false'))


class CallerTest(unittest.TestCase):
    def test_the_caller_has_the_three_check_names(self):
        for text in (CALLER, (ROOT / '.github/workflows/gates.yml').read_text()):
            found = jobs(text)
            self.assertEqual(list(found), ['cross-review', 'security-review', 'acceptance'])
            for job, body in found.items():
                with self.subTest(job=job):
                    self.assertTrue(body.startswith('    name: %s\n' % job))
                    self.assertIn('check: %s\n' % job, body)
                    self.assertIn('ref: ${{ github.event.pull_request.base.sha }}', body)

    def test_the_caller_uses_only_pull_request_target(self):
        self.assertRegex(CALLER, r'\non:\n  pull_request_target:\n    types: \[[a-z_, ]+\]\npermissions')
        self.assertNotIn('github.event.pull_request.head', CALLER)
        self.assertIn('mohanraj00/.github/gates@', CALLER)

    def test_the_rerun_starts_only_for_the_reviewers(self):
        for login in ('chatgpt-codex-connector[bot]', 'github-actions[bot]'):
            self.assertIn("github.event.comment.user.login == '%s'" % login, RERUN)
        self.assertIn('workflows: [Claude review]', RERUN)
        self.assertIn('actions/workflows/gates.yml/runs', RERUN)
        self.assertNotIn('actions/checkout', RERUN)

    def test_the_rerun_skips_a_claude_run_that_was_skipped(self):
        condition = jobs(RERUN)['rerun'].split('if: >-\n', 1)[1].split('\n    runs-on:', 1)[0]
        condition = ' '.join(condition.split())
        self.assertIn("github.event_name == 'workflow_run' && github.event.workflow_run.conclusion != 'skipped'", condition)
        branches = condition.split(' || (github.event_name == ')
        self.assertEqual(len(branches), 2)
        self.assertNotIn("event_name == 'workflow_run'", branches[0])
        for login in ('chatgpt-codex-connector[bot]', 'github-actions[bot]'):
            self.assertIn("github.event.comment.user.login == '%s'" % login, branches[0])
        self.assertIn("github.event_name == 'issue_comment'", branches[0])

    def test_ci_ok_collects_the_jobs_and_accepts_a_skipped_job(self):
        found = jobs(CI_OK)
        self.assertIn("if: needs.changes.outputs.code == 'true'", found['test'])
        self.assertNotIn('needs:', found['check'])  # The project check always runs.
        self.assertIn('needs: [changes, check, test]', found['ci-ok'])
        self.assertIn('if: always()', found['ci-ok'])
        self.assertIn('("success", "skipped")', found['ci-ok'])
        self.assertIn('check: classify', found['changes'])


class DependabotTest(unittest.TestCase):
    def test_the_template_has_one_monthly_group_for_all_actions(self):
        body = '\n'.join(x for x in DEPENDABOT.splitlines() if not x.startswith('#'))
        self.assertEqual(body, 'version: 2\nupdates:\n  - package-ecosystem: github-actions\n    directory: /\n'
                               '    schedule:\n      interval: monthly\n    groups:\n      actions:\n        patterns: ["*"]')

    def test_the_template_is_a_copy_path_of_the_gates(self):
        import sys
        sys.path.insert(0, str(ROOT / 'gates'))
        import gate
        self.assertEqual(gate.COPIES['.github/dependabot.yml'], 'docs/dependabot.yml')

    def test_this_repository_uses_the_same_schedule_and_group(self):
        own = (ROOT / '.github/dependabot.yml').read_text()
        self.assertIn('interval: monthly', own)
        self.assertIn('    groups:\n      actions:\n        patterns: ["*"]', own)


FAKE_GH = """#!/usr/bin/env python3
import json, os, re, subprocess, sys
state = json.load(open(os.environ['FAKE_STATE']))
args = sys.argv[1:]
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(' '.join(args) + '\\n')
if args[:2] == ['run', 'watch']:
    sys.exit(state.get('watch_exit', {}).get(args[2], 0))
path = [a for a in args[1:] if a.startswith('repos/')][0]
if path in state.get('fail', []):
    sys.exit(1)
if '-X' in args:
    sys.exit(0)
for pattern, key in ((r'pulls\\?state=open', 'open'), (r'pulls/(\\d+)$', 'pulls'),
                     (r'gates.yml/runs\\?head_sha=(\\w+)', 'runs'), (r'actions/runs/(\\d+)$', 'conclusion')):
    found = re.search(pattern, path)
    if found:
        value = state[key] if key == 'open' else state[key].get(found.group(1), [] if key == 'runs' else '')
        if key == 'runs':  # the real filter of the step reads the list of the API
            jq = subprocess.run(['jq', '-r', args[args.index('--jq') + 1]], input=json.dumps({'workflow_runs': value}), text=True)
            sys.exit(jq.returncode)
        print('\\n'.join(value) if key == 'open' else value)
        break
"""

FAKE_TIMEOUT = """#!/bin/sh
echo "timeout $1" >> "$FAKE_LOG"
shift
exec "$@"
"""


def gate_run(number, status, conclusion=None, created='2026-12-30T02:33:50Z'):
    return {'id': number, 'status': status, 'conclusion': conclusion, 'created_at': created}


def step(text):
    """Return the shell script of the rerun step."""
    return textwrap.dedent(text.split('        run: |\n', 1)[1])


class RerunDryRunTest(unittest.TestCase):
    """Run the step of the rerun template with a fake gh (#68)."""

    def run_step(self, state, pr='7'):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name, text in (('gh', FAKE_GH), ('timeout', FAKE_TIMEOUT)):
                (folder / name).write_text(text)
                (folder / name).chmod(0o755)
            (folder / 'state.json').write_text(json.dumps(state))
            (folder / 'step.sh').write_text(step(RERUN))
            env = dict(os.environ, PATH='%s:%s' % (folder, os.environ['PATH']), REPO='o/r', PR=pr,
                       GH_TOKEN='x', FAKE_STATE=str(folder / 'state.json'), FAKE_LOG=str(folder / 'log'))
            done = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', str(folder / 'step.sh')],
                                  env=env, capture_output=True, text=True, timeout=60)
            log = (folder / 'log').read_text() if (folder / 'log').exists() else ''
        return done, log

    def state(self, status, conclusion='', **extra):
        result = {'open': ['7'], 'pulls': {'7': 'abc'}, 'runs': {'abc': [gate_run(11, status)]}, 'conclusion': {'11': conclusion}}
        result.update(extra)
        return result

    def test_a_queued_run_is_skipped_with_no_wait(self):
        done, log = self.run_step(self.state('queued'))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('Gate run 11 of PR 7 is queued.', done.stdout)
        self.assertNotIn('run watch', log)
        self.assertNotIn('timeout', log)
        self.assertNotIn('-X POST', log)
        self.assertNotIn('actions/runs/11', log)

    def test_each_status_that_did_not_start_is_skipped(self):
        for status in ('waiting', 'pending', 'requested'):
            done, log = self.run_step(self.state(status))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertNotIn('run watch', log)
            self.assertNotIn('-X POST', log)

    def test_a_completed_failed_run_runs_again_with_no_wait(self):
        done, log = self.run_step(self.state('completed', 'failure'))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs', log)
        self.assertNotIn('run watch', log)

    def test_a_run_in_progress_gets_a_short_wait_then_runs_again(self):
        done, log = self.run_step(self.state('in_progress', 'failure'))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('timeout 180\nrun watch 11 -R o/r --interval 15', log)
        self.assertIn('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs', log)

    def test_a_run_still_in_progress_after_the_wait_is_left(self):
        done, log = self.run_step(self.state('in_progress', '', watch_exit={'11': 124}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('Gate run 11 of PR 7 is still in progress.', done.stdout)
        self.assertNotIn('-X POST', log)

    def test_a_passed_run_does_not_run_again(self):
        done, log = self.run_step(self.state('completed', 'success'))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('has no failed job (success)', done.stdout)
        self.assertNotIn('-X POST', log)

    def test_a_head_with_no_gate_run(self):
        state = self.state('queued'); state['runs'] = {}
        done, log = self.run_step(state)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('No gate run for PR 7 at head abc.', done.stdout)
        self.assertNotIn('-X POST', log)

    def test_a_canceled_run_of_the_same_second_is_skipped(self):
        runs = [gate_run(13, 'completed', 'cancelled'), gate_run(12, 'completed', 'failure'),
                gate_run(11, 'completed', 'failure', '2026-12-30T02:33:49Z')]
        for order in itertools.permutations(runs):
            with self.subTest(order=[x['id'] for x in order]):
                state = self.state('completed', runs={'abc': list(order)})
                state['conclusion'] = {'12': 'failure'}
                done, log = self.run_step(state)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('-X POST repos/o/r/actions/runs/12/rerun-failed-jobs', log)
                self.assertEqual(log.count('-X POST'), 1)

    def test_a_newer_queued_run_wins_over_a_failed_run(self):
        runs = [gate_run(12, 'completed', 'failure'), gate_run(13, 'queued')]
        done, log = self.run_step(self.state('', runs={'abc': runs}))
        self.assertIn('Gate run 13 of PR 7 is queued.', done.stdout)
        self.assertNotIn('-X POST', log)

    def test_a_head_with_only_canceled_runs(self):
        done, log = self.run_step(self.state('', runs={'abc': [gate_run(11, 'completed', 'cancelled')]}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('A canceled run does not count.', done.stdout)
        self.assertNotIn('-X POST', log)

    def test_with_no_pr_each_open_pr_is_checked(self):
        state = {'open': ['7', '8'], 'pulls': {'7': 'abc', '8': 'def'}, 'runs': {'abc': [gate_run(11, 'queued')], 'def': [gate_run(12, 'completed', 'failure')]},
                 'conclusion': {'12': 'failure'}}
        done, log = self.run_step(state, pr='')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('-X POST repos/o/r/actions/runs/12/rerun-failed-jobs', log)
        self.assertNotIn('runs/11/rerun', log)

    def test_an_api_error_fails_the_job(self):
        state = self.state('queued', fail=['repos/o/r/actions/workflows/gates.yml/runs?head_sha=abc&event=pull_request_target&per_page=100'])
        done, log = self.run_step(state)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn('-X POST', log)

    def test_this_repository_uses_the_same_step(self):
        self.assertEqual(step(OWN_RERUN), step(RERUN))

    def test_one_job_for_each_pr(self):
        for text in (RERUN, OWN_RERUN):
            job = jobs(text)['rerun']
            self.assertIn('timeout-minutes: 10', job)
            self.assertIn('      cancel-in-progress: true\n', job)
            self.assertNotIn('gh run watch "$run"', step(text).replace('timeout "$wait" gh run watch "$run"', ''))

    def condition_and_group(self, text):
        job = jobs(text)['rerun']
        condition = ' '.join(job.split('if: >-\n', 1)[1].split('\n    runs-on:', 1)[0].split())
        group = ' '.join(job.split('      group: >-\n', 1)[1].split('\n      cancel-in-progress:', 1)[0].split())
        return condition, group

    def test_an_event_that_the_condition_skips_cannot_stop_a_job(self):
        # A skipped event must not share a group with a job that runs. The group repeats each branch of the condition.
        condition, group = self.condition_and_group(RERUN)
        comment, claude = condition[1:-1].split(') || (')
        self.assertEqual(group, "gates-rerun-${{ ((%s) && format('pr-{0}', github.event.issue.number)) || "
                                "((%s) && 'open-prs') || format('skip-{0}', github.run_id) }}" % (comment, claude))
        condition, group = self.condition_and_group(OWN_RERUN)
        self.assertEqual(group, "gates-rerun-${{ (%s && format('pr-{0}', github.event.issue.number)) || "
                                "format('skip-{0}', github.run_id) }}" % condition)

if __name__ == '__main__':
    unittest.main()
