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
        self.assertIn('workflows: [Claude review, Gates]', RERUN)
        self.assertIn('actions/workflows/gates.yml/runs', RERUN)
        self.assertNotIn('actions/checkout', RERUN)

    def test_the_rerun_skips_a_claude_run_that_was_skipped(self):
        condition = jobs(RERUN)['rerun'].split('if: >-\n', 1)[1].split('\n    runs-on:', 1)[0]
        condition = ' '.join(condition.split())
        self.assertIn("github.event_name == 'workflow_run' && github.event.workflow_run.name != 'Gates' && "
                      "github.event.workflow_run.conclusion != 'skipped'", condition)
        branches = condition.split(' || (github.event_name == ')
        self.assertEqual(len(branches), 3)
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
RECEIPT = {'user': {'login': 'chatgpt-codex-connector[bot]'}, 'body': '<!-- codex-review-receipt:v1 -->',
           'created_at': '2026-12-30T02:40:00Z', 'updated_at': '2026-12-30T02:40:00Z'}
with open(os.environ['FAKE_LOG'], 'a') as log:
    log.write(' '.join(args) + '\\n')
if args[:2] == ['run', 'watch']:
    sys.exit(state.get('watch_exit', {}).get(args[2], 0))
path = [a for a in args[1:] if a.startswith('repos/')][0]
if path in state.get('fail', []):
    sys.exit(1)
found = re.search(r'actions/runs/(\\d+)$', path)
if found and found.group(1) in state.get('reviews', {}):
    sys.exit(subprocess.run(['jq', '-r', args[args.index('--jq') + 1]], input=json.dumps(state['reviews'][found.group(1)]), text=True).returncode)
if args[-1] == '.status':
    print(state.get('status_now', 'completed'))
    sys.exit(0)
if 'run_started_at' in args[-1]:
    print(state.get('run_started', '2026-12-30T02:33:00Z'))
    sys.exit(0)
if '-X' in args:
    sys.exit(0)
if 'jobs' in path or '/comments' in path or ('state=open' in path and state.get('heads')):  # the real filter reads the list of the API
    if '/jobs' in path:
        value = state.get('jobs', [{'conclusion': 'failure', 'started_at': '2026-12-30T02:34:00Z'}])
        value = {'jobs': value[re.search(r'runs/(\\d+)/jobs', path).group(1)] if isinstance(value, dict) else value}
    elif '/comments' in path:
        since = re.search(r'since=([^&]+)', path).group(1)
        value = [x for x in state.get('comments', [RECEIPT]) if x['updated_at'] >= since]
    else:
        value = [{'number': int(n), 'head': {'sha': sha}} for n, sha in state['heads'].items()]
        if '--paginate' not in args:  # the API gives one page
            value = value[:state.get('page', 100)]
    sys.exit(subprocess.run(['jq', '-r', args[args.index('--jq') + 1]], input=json.dumps(value), text=True).returncode)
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

    def run_step(self, state, pr='7', gate_head=''):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            for name, text in (('gh', FAKE_GH), ('timeout', FAKE_TIMEOUT)):
                (folder / name).write_text(text)
                (folder / name).chmod(0o755)
            (folder / 'state.json').write_text(json.dumps(state))
            (folder / 'step.sh').write_text(step(RERUN))
            env = dict(os.environ, PATH='%s:%s' % (folder, os.environ['PATH']), REPO='o/r', PR=pr, GATE_HEAD=gate_head,
                       GH_TOKEN='x', FAKE_STATE=str(folder / 'state.json'), FAKE_LOG=str(folder / 'log'))
            done = subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', str(folder / 'step.sh')],
                                  env=env, capture_output=True, text=True, timeout=60)
            log = (folder / 'log').read_text() if (folder / 'log').exists() else ''
        return done, log

    def state(self, status, conclusion='', **extra):
        result = {'open': ['7'], 'pulls': {'7': 'abc'}, 'runs': {'abc': [gate_run(11, status)]}, 'conclusion': {'11': conclusion}}
        result.update(extra)
        return result

    def test_a_run_with_no_started_job_is_skipped_with_no_wait(self):
        waiting = {'status': 'queued', 'conclusion': None}
        passed = {'status': 'completed', 'conclusion': 'success'}  # a new attempt also lists the jobs that passed before
        for status in ('queued', 'waiting', 'pending', 'requested'):
            for name, jobs in (('no job', []), ('jobs in the queue', [waiting, waiting]), ('a job that passed', [passed, waiting])):
                with self.subTest(status=status, name=name):
                    done, log = self.run_step(self.state(status, jobs=jobs))
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn('Gate run 11 of PR 7 is %s, and no job' % status, done.stdout)
                    self.assertNotIn('run watch', log)
                    self.assertNotIn('timeout', log)
                    self.assertNotIn('-X POST', log)

    def test_a_queued_run_with_a_started_job_runs_again_after_the_wait(self):
        # One job read the comments before the result came, and another job keeps the run in the queue (#97).
        waiting = {'status': 'queued', 'conclusion': None}
        for name, job in (('a failed job', {'status': 'completed', 'conclusion': 'failure'}),
                          ('a job in progress', {'status': 'in_progress', 'conclusion': None})):
            with self.subTest(name=name):
                done, log = self.run_step(self.state('queued', 'failure', jobs=[job, waiting]))
                self.assertEqual(done.returncode, 0, done.stderr)
                lines = log.splitlines()
                watch = [n for n, line in enumerate(lines) if line.startswith('run watch 11 ')]
                again = [n for n, line in enumerate(lines) if '-X POST repos/o/r/actions/runs/11/rerun-failed-jobs' in line]
                self.assertEqual((len(watch), len(again)), (1, 1), log)
                self.assertLess(watch[0], again[0])
                self.assertIn('timeout 180', log)

    def test_a_queued_run_that_does_not_complete_in_time_is_not_run_again(self):
        jobs = [{'status': 'completed', 'conclusion': 'failure'}, {'status': 'queued', 'conclusion': None}]
        done, log = self.run_step(self.state('queued', jobs=jobs, watch_exit={'11': 124}))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('is still in progress', done.stdout)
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
        self.assertIn('Gate run 13 of PR 7 is queued,', done.stdout)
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

    def comment(self, created, login='chatgpt-codex-connector[bot]', body='<!-- codex-review-receipt:v1 -->', updated=None):
        return {'user': {'login': login}, 'body': body, 'created_at': created, 'updated_at': updated or created}

    def failed_job(self, started, conclusion='failure'):
        return {'conclusion': conclusion, 'started_at': started}

    def test_a_job_that_failed_before_the_result_runs_again_after_the_run(self):
        # The times of #84: one job failed, the result came, and a later job kept the run in the queue.
        jobs = [self.failed_job('2026-12-30T03:14:16Z'), self.failed_job('2026-12-30T03:19:29Z'),
                self.failed_job('2026-12-30T03:10:00Z', 'success')]
        state = self.state('completed', 'failure', jobs=jobs, comments=[self.comment('2026-12-30T03:19:12Z')], heads={'7': 'abc', '8': 'def'})
        done, log = self.run_step(state, pr='', gate_head='abc')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs', log)
        self.assertIn('since=2026-12-30T02:59:16Z', log)
        self.assertNotIn('pulls/8', log)

    def test_a_failed_run_with_no_newer_result_does_not_run_again(self):
        # Without this rule, each failed run starts the next run with no end.
        started = '2026-12-30T03:14:16Z'
        old, new = '2026-12-30T03:14:15Z', '2026-12-30T03:19:12Z'
        for name, comments in (('no comment', []), ('an old result', [self.comment(old)]),
                               ('an approval record of the gates', [self.comment(new, 'github-actions[bot]', '<!-- gates:approval label=accepted -->')]),
                               ('a different person', [self.comment(new, 'mallory')]),
                               ('a copy of the Claude marker', [self.comment(new, 'mallory', '<!-- claude-review:v2 kind=code')])):
            with self.subTest(name=name):
                state = self.state('completed', 'failure', jobs=[self.failed_job(started)], comments=comments, heads={'7': 'abc'})
                done, log = self.run_step(state, pr='', gate_head='abc')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('No review result is newer than the failed jobs of gate run 11 of PR 7.', done.stdout)
                self.assertNotIn('-X POST', log)

    def test_a_failed_job_with_no_start_time_uses_the_start_of_the_run(self):
        # GitHub gives a new start time to each new attempt of a run, so the fallback makes no loop (#94).
        result = [self.comment('2026-12-30T03:19:12Z')]
        for name, jobs, run_started, again in (
                ('a result after the start of the run', [self.failed_job(None)], '2026-12-30T03:14:00Z', True),
                ('a result before the start of the run', [self.failed_job(None)], '2026-12-30T03:20:00Z', False),
                ('no job', [], '2026-12-30T03:14:00Z', True),
                ('one job with a start time', [self.failed_job('2026-12-30T03:21:00Z'), self.failed_job(None)], '2026-12-30T03:14:00Z', True),
                ('no start time of the run', [self.failed_job(None)], '', False)):
            with self.subTest(name=name):
                state = self.state('completed', 'failure', jobs=jobs, comments=result, heads={'7': 'abc'}, run_started=run_started)
                done, log = self.run_step(state, pr='', gate_head='abc')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertNotIn('error', done.stderr)
                self.assertEqual('-X POST' in log, again)

    def test_a_valid_start_time_is_used_before_the_start_of_the_run(self):
        state = self.state('completed', 'failure', jobs=[self.failed_job('2026-12-30T03:20:00Z')], comments=[self.comment('2026-12-30T03:19:12Z')],
                           heads={'7': 'abc'}, run_started='2026-12-30T03:14:00Z')
        done, log = self.run_step(state, pr='', gate_head='abc')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('-X POST', log)

    def test_a_pr_with_no_start_time_does_not_stop_the_later_prs(self):
        # Two open PRs can have the same head. The first run has no time at all, and the second run has a failed job (#94).
        for run_started in ('', '2026-12-30T03:20:00Z'):
            with self.subTest(run_started=run_started):
                state = self.state('completed', heads={'7': 'abc', '8': 'abc'}, pulls={'7': 'abc', '8': 'def'}, run_started=run_started,
                                   runs={'abc': [gate_run(11, 'completed')], 'def': [gate_run(12, 'completed')]},
                                   comments=[self.comment('2026-12-30T03:19:12Z')],
                                   jobs={'11': [self.failed_job(None)], '12': [self.failed_job('2026-12-30T03:14:16Z')]})
                state['conclusion'] = {'11': 'failure', '12': 'failure'}
                done, log = self.run_step(state, pr='', gate_head='abc')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertNotIn('actions/runs/11/rerun', log)
                self.assertIn('-X POST repos/o/r/actions/runs/12/rerun-failed-jobs', log)

    def test_an_event_of_a_reviewer_always_runs_the_failed_jobs_again(self):
        # One result gives one event, so no time is necessary. Only the end of a gate run can make a loop.
        for pr in ('7', ''):
            with self.subTest(pr=pr):
                done, log = self.run_step(self.state('completed', 'failure', comments=[]), pr=pr)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs', log)
                self.assertNotIn('/comments', log)

    def test_the_codex_summary_that_changes_in_place_is_a_result(self):
        summary = self.comment('2026-12-30T03:10:00Z', body='<!-- codex-pull-request-review-summary -->', updated='2026-12-30T03:19:15Z')
        for started, again in (('2026-12-30T03:14:16Z', True), ('2026-12-30T03:19:16Z', False)):
            with self.subTest(started=started):
                state = self.state('completed', 'failure', jobs=[self.failed_job(started)], comments=[summary], heads={'7': 'abc'})
                self.assertEqual('-X POST' in self.run_step(state, pr='', gate_head='abc')[1], again)

    def test_the_step_reads_each_page_of_the_open_prs(self):
        # The PR of the event is on the second page (#89).
        for name, gate_head, jobs in (('the end of a gate run', 'abc', [self.failed_job('2026-12-30T02:34:00Z')]), ('the end of a Claude run', '', [])):
            with self.subTest(name=name):
                state = self.state('completed', 'failure', jobs=jobs, heads={'8': 'def', '7': 'abc'}, page=1, pulls={'7': 'abc', '8': 'def'})
                done, log = self.run_step(state, pr='', gate_head=gate_head)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs', log)
        for text in (RERUN, OWN_RERUN):
            self.assertEqual(text.count('gh api --paginate "repos/$REPO/pulls?state=open&per_page=100"'), text.count('/pulls?state=open'))

    def test_the_step_reads_each_page_of_the_comments(self):
        self.assertIn('gh api --paginate "repos/$REPO/issues/$pr/comments?since=$since&per_page=100"', step(RERUN))

    def test_a_newer_claude_result_runs_the_jobs_again(self):
        # The gates accept a Claude result only after its review run completes. Thus the end of that run is the time of the result.
        comments = [self.comment('2026-12-30T03:14:10Z', 'github-actions[bot]', '<!-- claude-review:v2 kind=code head=x run=55 -->\nText')]
        for name, started, review, again in (
                ('a job before the comment', '2026-12-30T03:14:00Z', ('completed', '2026-12-30T03:14:30Z'), True),
                ('a job between the comment and the end', '2026-12-30T03:14:16Z', ('completed', '2026-12-30T03:14:30Z'), True),
                ('a job after the end', '2026-12-30T03:14:40Z', ('completed', '2026-12-30T03:14:30Z'), False),
                ('a review run in progress', '2026-12-30T03:14:16Z', ('in_progress', '2026-12-30T03:14:30Z'), False)):
            with self.subTest(name=name):
                state = self.state('completed', 'failure', jobs=[self.failed_job(started)], comments=comments, heads={'7': 'abc'},
                                   reviews={'55': dict(zip(('status', 'updated_at'), review))})
                done, log = self.run_step(state, pr='', gate_head='abc')
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual('-X POST repos/o/r/actions/runs/11/rerun-failed-jobs' in log, again)

    def test_a_refused_rerun_fails_only_if_no_other_job_started_the_run(self):
        for status, code in (('queued', 0), ('completed', 1)):
            with self.subTest(status=status):
                state = self.state('completed', 'failure', status_now=status, fail=['repos/o/r/actions/runs/11/rerun-failed-jobs'])
                self.assertEqual(self.run_step(state)[0].returncode, code)

    def test_a_failed_run_of_an_old_head_starts_nothing(self):
        done, log = self.run_step(self.state('completed', 'failure', heads={'7': 'abc'}), pr='', gate_head='0ld')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('-X POST', log)
        self.assertNotIn('gates.yml/runs', log)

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
        comment, claude, gates = condition[1:-1].split(') || (')
        self.assertEqual(group, "gates-rerun-${{ ((%s) && format('pr-{0}', github.event.issue.number)) || "
                                "((%s) && 'open-prs') || ((%s) && format('pr-{0}', github.event.workflow_run.pull_requests[0].number || "
                                "github.event.workflow_run.head_sha)) || format('skip-{0}', github.run_id) }}" % (comment, claude, gates))
        condition, group = self.condition_and_group(OWN_RERUN)
        comment, gates = condition[1:-1].split(') || (')
        self.assertEqual(group, "gates-rerun-${{ ((%s) && format('pr-{0}', github.event.issue.number)) || "
                                "((%s) && format('pr-{0}', github.event.workflow_run.pull_requests[0].number || "
                                "github.event.workflow_run.head_sha)) || format('skip-{0}', github.run_id) }}" % (comment, gates))

    def test_only_a_failed_gate_run_starts_the_job_again(self):
        for text in (RERUN, OWN_RERUN):
            condition = self.condition_and_group(text)[0]
            self.assertIn("(github.event_name == 'workflow_run' && github.event.workflow_run.name == 'Gates' && "
                          "github.event.workflow_run.conclusion == 'failure')", condition)
            self.assertIn("GATE_HEAD: ${{ github.event.workflow_run.name == 'Gates' && github.event.workflow_run.head_sha || '' }}", text)
        self.assertTrue(CALLER.startswith('name: Gates\n'))
        self.assertIn('    workflows: [Claude review, Gates]\n', RERUN)
        self.assertIn('    workflows: [Gates]\n', OWN_RERUN)

if __name__ == '__main__':
    unittest.main()
