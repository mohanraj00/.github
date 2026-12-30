#!/usr/bin/env python3
"""The shared PR gates: cross-review, security-review and acceptance, the classify step of ci-ok, and the gate job of the Claude review.

The caller workflow runs this file from the base branch of the project, through the composite action in this folder.
It never checks out or runs PR code. It reads the PR from the GitHub API and the project config from the base checkout.
It uses the standard library only, and it calls no host other than the GitHub API.
"""
import argparse
import ast
import base64
import codecs
from datetime import datetime, timezone
from fnmatch import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path
import posixpath
import re
import sys
import tarfile
import time
import tokenize
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
from claude_review import FAILED, MARKER as CLAUDE_MARKER, REQUESTS as CLAUDE_REQUESTS, request_kind as claude_request_kind  # noqa: E402

API = 'https://api.github.com'
# GitHub lists at most 3000 files for a PR. A longer list is security relevant and level 1.
PAGES = 30
# The compare API lists at most 300 files.
COMPARE_FILES = 300
FORK_LINES = 400
CHECKS = ['cross-review', 'security-review', 'acceptance', 'classify', 'claude-review']
# The standard allows at most this number of reviews of one kind for each PR. The review-cap-lifted label lifts it for one head and base.
CLAUDE_CAP = 3
# The cap of "@codex review" requests from an admin on one PR. The review-cap-lifted label lifts it for one head and base.
CODEX_CAP = 3
CODEX_REQUEST = re.compile(r'\s*@codex review\s*(?:\n|$)', re.I)
CAP_LABEL = 'review-cap-lifted'
SECURITY_REQUEST = re.compile(r'\s*@codex security review\s*$', re.I)
# The title of the notice that holds the review cost line. tools/review_cost.py reads this notice.
COST = 'review-cost'
COST_CHECKS = ['cross-review', 'security-review', 'acceptance']

# The Codex GitHub integration posts as this app. A user cannot post as an app.
CODEX = 'chatgpt-codex-connector[bot]'
# The workflow token posts as this user. A fork PR cannot post as this user, but a writer can. Thus the gates trust writers.
BOT = 'github-actions[bot]'
# A writer can post as BOT from a workflow on a branch. An issue_comment run always uses the workflow of the default branch,
# so the gates accept a Claude marker only from an issue_comment run of this workflow.
CLAUDE_WORKFLOW = '.github/workflows/claude-review.yml'
# A project keeps exact copies of these files of UPSTREAM, at the SHA that its gates action pins.
# The paths come from "Adopt the gates in a project" in README.md. The workflow copy differs only in the pin.
UPSTREAM = 'mohanraj00/.github'
COPIES = {'docs/STANDARD.md': 'docs/STANDARD.md', 'tools/claude_review.py': 'gates/claude_review.py',
          CLAUDE_WORKFLOW: 'docs/claude-review.yml', '.github/dependabot.yml': 'docs/dependabot.yml'}
# An action bump of Dependabot changes only the SHA and the version comment of a uses line.
DEPENDABOT = 'dependabot[bot]'
USES = re.compile(rb'(\s*(?:-\s+)?uses:\s+)([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@([0-9a-f]{40}) # (v?[0-9][0-9A-Za-z.+-]*)(\r?\n)?')
PIN_FILE = '.github/workflows/gates.yml'
# A listed .py file that changes only the text of its docstrings needs no security review. The gate reads the head tree from
# the tarball and stops at these limits. A larger tree needs a review.
TARBALL_BYTES = 64 * 1024 * 1024
TREE_BYTES = 256 * 1024 * 1024
TREE_FILES = 20000
# A docstring is code if a file of the head tree reads it. A Python file that names one of these reads docstrings or
# source files, runs text as code, makes the help text of a command or a grammar from the docstrings, or publishes them
# as docs. The names are
# modules and functions, so a new function of the module "inspect" or "ast" also counts.
DOC_NAMES = {'getdoc', 'get_docstring', 'getcomments', 'getsource', 'getsourcelines', 'findsource', 'getsourcefile', 'getfile',
             'getabsfile', 'getmodule', 'get_source', 'get_data', '__loader__', 'linecache', 'pydoc', 'doctest', 'click',
             'typer', 'fire', 'docopt', 'ply', 'find_spec', 'get_filename', 'importlib', 'pkgutil', 'inspect', 'ast',
             'tokenize', 'runpy', 'zipimport', 'exec', 'eval', 'compile', '__import__', 'sphinx', 'pdoc', 'mkdocstrings',
             'griffe', 'dis', 'marshal', 'help', 'vars', 'globals', 'locals', 'dir', 'getmembers', 'getmembers_static',
             '__getattribute__', '__getstate__', '__reduce__', '__reduce_ex__', 'copyreg', '_getframe', 'currentframe',
             'gc', 'get_referents', 'get_referrers', 'ctypes', 'traceback', 'extract_stack', 'walk_stack',
             # A metaclass gets the namespace of a class, and the namespace holds __doc__.
             '__prepare__', 'add_metaclass', 'with_metaclass', 'new_class', 'prepare_class',
             # A captured warning gives the source file of the code that gives it.
             'catch_warnings', 'showwarning', 'formatwarning', 'captureWarnings', 'WarningMessage',
             # These tools find or read the source file of a module by its name.
             'modulefinder', 'ModuleFinder', 'find_module', 'find_loader', 'imp', 'pyclbr', 'py_compile', 'compileall',
             'pkg_resources', 'meta_path', 'path_hooks', 'path_importer_cache', 'FileFinder', 'SourceFileLoader',
             'tabnanny', 'symtable', 'builtins',
             # A hook of the interpreter gets each event, for example the path of each source file that an import
             # opens.
             'addaudithook', 'audit', 'settrace', 'setprofile', 'monitoring', 'register_callback', 'call_tracing',
             '_current_frames', 'meta_path',
             # A decoder can unpack a reader from a text file, for example "base64 -d run.txt | sh".
             'base64', 'binascii', 'zlib', 'gzip', 'bz2', 'lzma', 'zstd', 'compression', 'zipfile', 'tarfile',
             'unpack_archive', 'pickle', 'shelve', 'fromhex', 'codecs', 'rot13', 'rot_13', 'uu', 'quopri', 'gunzip',
             'zcat', 'bzcat', 'xzcat', 'unxz', 'unzstd', 'zstdcat', 'xxd', 'unzip', 'uudecode', 'base32', 'basenc',
             'openssl', 'tar', 'bzip2', 'xz', '7z', 'cpio',
             # A transcoder can decode a reader from text in another encoding, for example "iconv -f UTF-7 run.txt | sh".
             'iconv', 'uconv', 'recode', 'piconv', 'enconv', 'native2ascii', 'konwert', 'dd', 'encodings',
             # This tuple of functools holds the string '__doc__'.
             'WRAPPER_ASSIGNMENTS',
             # The bytecode cache holds a copy of each docstring.
             'pycache_prefix', 'cache_from_source', 'source_from_cache', 'cache_tag',
             # These standard APIs return a docstring: unittest gives the docstring of a test, cmd.Cmd prints the
             # docstring of a command, and XML-RPC introspection returns the docstring of a method.
             'shortDescription', '_testMethodDoc', 'getDescription', 'do_help', 'system_methodHelp',
             'register_introspection_functions', 'DocXMLRPCServer', 'DocXMLRPCRequestHandler', 'idlelib',
             # A test runner prints the docstring of each test in verbose mode, for example "python -m unittest -v".
             'unittest', 'TextTestRunner', 'TestProgram', 'nose', 'nose2', 'green', 'trial', 'testtools', 'stestr',
             'subunit',
             # functools copies the docstring of a function to its wrapper, and a __setattr__ or a __set__ method can
             # get the copy.
             'wraps', 'update_wrapper', 'cached_property', '__setattr__', '__set__',
             # A debugger, a tracer or a report tool finds a module by its dotted name and prints its source lines.
             'trace', 'tracemalloc', 'pdb', 'bdb', 'ipdb', 'pudb', 'trepan', 'IPython', 'ultratb', 'rich',
             'stackprinter', 'better_exceptions', 'pytest', 'coverage',
             # A report tool can print the source lines near a frame, for example cgitb.text(info, context=5), so it
             # can print a docstring on its own line.
             'cgitb', 'tbtools', 'werkzeug', 'sentry_sdk', 'raven', 'rollbar', 'bugsnag', 'loguru', 'pretty_errors',
             'tbvaccine', 'stack_data', 'executing', 'varname', 'icecream', 'snoop', 'birdseye', 'pysnooper',
             'heartrate', 'viztracer', 'hunter', 'friendly_traceback',
             # A profiler gives the source file of each function that it profiles, for example FunctionProfile.file_name
             # of pstats.
             'cProfile', 'profile', 'pstats', '_lsprof', 'get_stats_profile', 'func_profiles', 'FunctionProfile', 'yappi',
             'pyinstrument', 'line_profiler', 'memory_profiler', 'scalene', 'py_spy', 'austin',
             # An exception hook or a log call with exc_info prints the source file of each frame.
             'excepthook', 'unraisablehook', 'exc_info', 'stack_info', 'last_exc', 'last_value', 'last_type',
             'print_exception', 'print_exc', 'format_exception', 'format_exc', 'print_last', 'print_stack',
             'format_stack', 'print_tb', 'format_tb', 'extract_tb', 'walk_tb', 'showsyntaxerror',
             'default_exception_handler', 'call_exception_handler', 'context_line', 'context_lines', 'pre_context', 'post_context',
             # The interpreter records the source file and line of the code that makes a coroutine, for example in
             # cr_origin.
             'set_coroutine_origin_tracking_depth', 'get_coroutine_origin_tracking_depth'}
# The plain names of DOC_NAMES, with no leading or trailing underscore, for example dir. The rules also find such a name
# with other underscores, for example __dir__.
BARE_NAMES = {x for x in DOC_NAMES if x == x.strip('_')}
# These attributes give the source file of a module, for example "store.__file__" or "find_spec(name).origin", or the
# code object of a function, for example "f.__code__.co_consts[0]", which is the docstring, or the namespace of a
# module, which holds __doc__, for example "store.__dict__", "f.__globals__" or the globals of a frame. An attribute or a string
# with one of these names counts in each file.
ORIGIN_NAMES = {'__file__', '__spec__', '__cached__', '__path__', 'origin', '__code__', 'co_consts', 'co_code', 'gi_code',
                'cr_code', 'f_code', '__dict__', '__globals__', '__builtins__', 'f_globals', 'f_locals', 'f_builtins', 'f_back',
                'gi_frame', 'cr_frame', 'ag_frame', 'tb_frame', '__closure__', 'cell_contents', 'co_filename',
                '__traceback__', 'pathname', 'metaclass', '__class__', 'cr_origin', 'ag_code', '_source_traceback'}
# A script gets the path of its own source file from the command line, for example "open(sys.argv[0])", or from a
# warning that it gives, for example "WarningMessage.filename". The names count only in a changed listed file, as a
# bare __file__ does.
SELF_NAMES = {'argv', 'orig_argv', 'filename', 'warnings'}
# In a file that is not Python and not a doc, these words can read a docstring or a source file, for example
# "pytest --doctest-modules". A file system can ignore case, for example "PYDOC src.auth.store", so the words match in
# each case.
DOC_WORDS = re.compile(rb'__doc__|getdoc|get_docstring|getcomments|getsource|get_source|findsource|getabsfile|linecache|pydoc'
                       rb'|doctest|__file__|__spec__|__code__|co_consts|find_spec|importlib|pkgutil|inspect|runpy'
                       # A stack dump gives the source file of each frame, also in a compound name such as
                       # faulthandler.dump_traceback or format_traceback.
                       rb'|traceback|faulthandler|dump_c_stack'
                       # A docs generator publishes the docstrings, for example Sphinx autodoc or mkdocstrings.
                       rb'|sphinx|autodoc|automodule|autoclass|autofunction|automethod|autosummary|pdoc|mkdocstrings|griffe'
                       # A shell can run Python, for example python3 -c "vars(store)". Thus each name of the Python
                       # rules is also a word, at word boundaries, so the two lists cannot drift apart.
                       rb'|\b(?:' + b'|'.join(re.escape(x.encode()) for x in sorted(DOC_NAMES | ORIGIN_NAMES)) + rb')\b'
                       # A plain name with leading or trailing underscores is the same reader, for example __dir__.
                       rb'|\b_+(?:' + b'|'.join(re.escape(x.encode()) for x in sorted(BARE_NAMES)) + rb')_*\b'
                       rb'|\b(?:' + b'|'.join(re.escape(x.encode()) for x in sorted(BARE_NAMES)) + rb')_+\b',
                       re.IGNORECASE)
# The signatures of a zip file, at any place, and of other compressed files, at the start.
ZIP = re.compile(rb'PK\x03\x04|PK\x05\x06|PK\x06\x06')
COMPRESSED = (b'\x1f\x8b', b'BZh', b'\xfd7zXZ\x00', b'\x28\xb5\x2f\xfd', b"7z\xbc\xaf\x27\x1c")
# A .gitattributes file with one of these attributes changes the bytes that a checkout writes. A .lfsconfig file sets
# the LFS store.
CHECKOUT = re.compile(rb'filter|working-tree-encoding|ident|lfs', re.IGNORECASE)
# Python copies each docstring into the bytecode cache, for example __pycache__/store.cpython-314.pyc. An ignore file
# lists these paths, but no program runs it.
CACHE_WORDS = re.compile(rb'__pycache__|\.py[co]\b|pycache_prefix|cache_from_source|cache_tag', re.IGNORECASE)
IGNORE_FILES = {'.gitignore', '.dockerignore', '.hgignore', '.npmignore'}
# A text in one of these encodings can hide a reader in ASCII or in bytes that are not ASCII, for example UTF-7, a
# Unicode escape or an EBCDIC code page.
ENCODED = re.compile(rb'utf[-_ ]?7|\bu7\b|unicode[-_ ]?1[-_ ]?1|unicode[-_ ]?escape|ebcdic|\b(?:cs)?(?:cp|ibm)[-_ ]?\d{2,5}\b',
                     re.IGNORECASE)
# A log record gives the source file of the code that logs, for example "%(filename)s" of logging.Formatter or
# record.filename. Thus these fields count in each file, also in the str.format and string.Template styles.
LOG_FIELDS = re.compile(rb'%\(\s*(?:filename|pathname|module)\s*\)|\{\s*(?:filename|pathname|module)\s*[!:}]'
                        rb'|\$\{?(?:filename|pathname|module)\b')
# A Windows volume can give a file a short name, for example LONGFI~1.PY or LO1A2B~1.PY, so a reader can open a listed
# file with no part of its name. Thus each short name in a file fails closed.
SHORT_NAME = re.compile(rb"[\w$#&@!%^(){}'`-]~\d")
# The encodings that decode each ASCII byte to the same character, so the word rules read the text as Python reads it.
# The names are in lower case, with "_" in place of "-" and of a space.
PLAIN_CODECS = {'utf_8', 'utf8', 'u8', 'utf_8_sig', 'ascii', 'us_ascii', 'latin_1', 'latin1', 'iso_8859_1',
                'iso8859_1', 'l1'}
# A file with one of these extensions, or with a #! line of Python, is Python. The #! line must run Python directly: a
# path to python, or /usr/bin/env and python, and one optional group of flags with no argument. A line such as
# '#!/usr/bin/env -S sh -c ... python' names python, but it runs a shell, so it does not match.
PYTHON = re.compile(rb'#! ?(?:/usr/bin/env +|(?:/[\w.+-]+)+/)python[0-9.]*(?: -[BdEIOPqsSuv]+)? *(?:\n|\Z)')
# Python and a shell run a file with each name, so the gate reads each doc and each config.
# These files name paths. The project config names its boundary files. If such a file parses as Python, it can have only
# literal values, for example JSON.
PATH_DATA = {'.github/gates.json', 'CODEOWNERS', '.github/CODEOWNERS', 'docs/CODEOWNERS', '.gitattributes', '.gitignore'}
PIN = re.compile(rb'(mohanraj00/\.github/gates@)([0-9a-f]{40})(?![0-9A-Za-z])')
# The pr-policy form is the record of the aavanam and entelos gates before this action.
RECORD = re.compile(r'<!-- (?:gates|pr-policy):approval label=(\S+) head=([0-9a-f]{40}) base=(\S+) -->')
STATE = re.compile(r'<!-- codex-review-state:v1 (.*?) -->')
SECURITY_STATE = re.compile(r'<!-- codex-security-review:v1 (.*?) -->')
# Codex names the commit with 10 hex digits. A shorter prefix is easier to match with a different commit.
REVIEWED = re.compile(r'\*\*Reviewed commit:\*\* `([0-9a-f]{10,40})`')
CLEAN = re.compile(r'^Security review completed\. No security issues were found in this pull request\.$', re.M)
BRANCH = re.compile(r'^(claude|codex|agy)/')
# The completion time of the code review in the Codex summary table. The summary changes in place, so its updated_at
# time can come from a later security review.
CLAUDE_FAILED = re.compile(re.escape(FAILED) + r'\n\nHead: ([0-9a-f]{40})$')
CODE_TIME = re.compile(r'\*\*Code Review\*\* \|[^\n]*?<relative-time datetime="([^"]+)">')
# A label that an admin added in the last FRESH seconds can have a record that a parallel run did not post yet.
# A run waits at most WAIT seconds for that record.
FRESH = 300
WAIT = 120
# Codex posts the security receipt a few seconds before it writes the final status. The gate waits at most this time.
STATUS_WAIT = 60
# The run of the labeled event posts the record, and the Actions queue can delay that run. Thus an admin label with no
# record newer than its labeled event is pending, and the gate does not remove it, for at most PENDING seconds.
# A pending label does not count as an approval. After PENDING seconds with no record, the label is stale.
PENDING = 6 * 3600

# Each check binds an approval record to these labels when the owner adds the label.
BIND = {
    'acceptance': ('accepted', 'ready-for-review'),
    'security-review': ('security-reviewed',),
    'cross-review': ('cross-reviewed', CAP_LABEL),
    'classify': (),
    'claude-review': (),
}


def anywhere(patterns):
    """Return each pattern at the root and at any directory depth."""
    return [x for p in patterns for x in (p, '*/' + p)]


# fnmatch lets * match /, so a pattern that ends in /* also matches deeper paths.
MANIFESTS = ['go.mod', 'go.sum', 'go.work', 'go.work.sum', 'package.json', 'package-lock.json', 'npm-shrinkwrap.json',
             'pnpm-lock.yaml', 'yarn.lock', 'bun.lockb', 'pyproject.toml', 'uv.lock', 'poetry.lock', 'Pipfile',
             'Pipfile.lock', 'requirements*.txt', 'setup.py', 'setup.cfg', 'Cargo.toml', 'Cargo.lock', 'Gemfile',
             'Gemfile.lock', 'Chart.lock', 'flake.lock']
# The instruction files that a harness loads from a checkout, with their local and override forms.
INSTRUCTIONS = [name + form for name in ('AGENTS', 'CLAUDE', 'GEMINI') for form in ('.md', '.local.md', '.override.md')]
AGENT_FILES = INSTRUCTIONS + ['SKILL.md']
# The bare name is also on the list, because a symbolic link with that name can point to a directory.
AGENT_CONFIG = [x for name in ('.agents', '.claude', '.codex') for x in (name, name + '/*')] + ['.mcp.json']
GEMINI_CONFIG = ['.gemini', '.gemini/*']
# The shared categories of the security review trigger. The project config adds its sources and boundary files.
SHARED_SECURITY = (['.github/*', 'CONSTITUTION.md', 'docs/STANDARD.md', 'docs/REVIEW.md', 'SECURITY.md']
                   + anywhere(AGENT_FILES) + anywhere(AGENT_CONFIG + GEMINI_CONFIG) + anywhere(MANIFESTS))
# The level 1 paths in all projects. The project config adds its gate tools and its added level 1 paths.
SHARED_LEVEL1 = (['.github/*', 'CONSTITUTION.md', 'docs/STANDARD.md']
                 + anywhere(INSTRUCTIONS) + anywhere(AGENT_CONFIG) + anywhere(MANIFESTS))
# Text that needs a review and the owner, but is no input of a build or of a test of the project suite. The names are exact.
# A project whose tests read one of these files adds it to code.
GOVERNANCE_TEXT = ('CONSTITUTION.md', 'docs/STANDARD.md')
# The category of each shared security pattern, in the order of the check.
SHARED_CATEGORIES = [('GitHub config', ['.github/*']),
                     ('standard document', ['CONSTITUTION.md', 'docs/STANDARD.md', 'docs/REVIEW.md', 'SECURITY.md']),
                     ('agent instructions', anywhere(AGENT_FILES)),
                     ('agent config', anywhere(AGENT_CONFIG + GEMINI_CONFIG)),
                     ('dependency manifest', anywhere(MANIFESTS))]
CONFIG_KEYS = ['code', 'security_sources', 'not_security', 'boundaries', 'level1', 'generated', 'docstring_only']


class GateError(Exception):
    """A format or data problem. The gate fails closed."""


def show(text):
    """Return text with control characters escaped, so that a file name cannot write a workflow command."""
    return json.dumps(str(text))[1:-1]


def markdown(text):
    """Return text with the Markdown characters escaped, so that a file name cannot add a link or a table to the job summary."""
    return re.sub(r'([\\`*_{}\[\]()<>#+!|~&-])', r'\\\1', text)


def load_config(path):
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeError) as error:
        raise GateError('Cannot read the project config %s on the base branch: %s' % (path, error))
    return parse_config(text, '%s on the base branch' % path)


def parse_config(text, path):
    """Return the checked config of the JSON text. path names the config in the error texts."""
    try:
        data = json.loads(text)
    except ValueError as error:
        raise GateError('Cannot read the project config %s: %s' % (path, error))
    if not isinstance(data, dict) or data.get('version') != 1:
        raise GateError('The project config %s must be a JSON object with "version": 1.' % path)
    unknown = sorted(set(data) - set(CONFIG_KEYS) - {'version'})
    if unknown:
        raise GateError('The project config %s has unknown keys: %s.' % (path, ', '.join(unknown)))
    config = {}
    for key in CONFIG_KEYS:
        value = data.get(key, [])
        if not isinstance(value, list) or not all(isinstance(x, str) and x for x in value):
            raise GateError('The key "%s" of the project config %s must be a list of path patterns.' % (key, path))
        config[key] = value
    return config


# The caller checks out the base SHA of the PR, and that SHA changes only when the PR syncs. Thus the gates also read the
# config at the tip of the base branch and use the stricter of the two. A key in ADD_KEYS adds a control, so the gates use
# the union of the two lists. A key in REMOVE_KEYS removes a control, so the gates use the paths that are on both lists.
GATES_CONFIG = '.github/gates.json'
ADD_KEYS = ('code', 'security_sources', 'boundaries', 'level1')
REMOVE_KEYS = ('not_security', 'generated', 'docstring_only')
CONFIG_CHECKS = ('classify', 'acceptance', 'security-review')


def current_config(gh, config, pr):
    """Return (config, lines). The config has the levels of the base SHA and of the tip of the base branch.
    An old base SHA thus cannot drop a path that the current config adds to a list."""
    branch = pr['base']['ref']
    found = gh.content(gh.repo, GATES_CONFIG, branch)
    where = '%s at the tip of the base branch %s' % (GATES_CONFIG, show(branch))
    if found is None:
        raise GateError('The gate cannot read %s.' % where)
    try:
        text = found[1].decode('utf-8')
    except UnicodeError as error:
        raise GateError('Cannot read the project config %s: %s' % (where, error))
    tip = parse_config(text, where)
    if tip == config:
        return config, []
    merged = {key: config[key] + [x for x in tip[key] if x not in config[key]] for key in ADD_KEYS}
    merged.update({key: [x for x in config[key] if x in tip[key]] for key in REMOVE_KEYS})
    return merged, ['The %s is not the same as the config at the base SHA of the PR. The gate uses the stricter value of each key. '
                    'Sync the PR with the base branch to use only the current config.' % where]


def match(path, patterns):
    return any(fnmatch(path, x) for x in patterns)


def on_list(path, patterns):
    """Return True if a pattern matches the path, also with no regard to the letter case and the Unicode form.
    A harness on a file system that ignores the letter case also loads agents.md. Use this only for a list that adds
    a control, because it matches more paths than match()."""
    return match(path, patterns) or match(fold(path), [fold(x) for x in patterns])


def classify(config, paths):
    """Return the listed paths of each kind. paths holds both ends of each move.
    docs_only decides only the start of the project suite. The security and level1 lists decide the reviews and the level."""
    security = [x for x in paths if on_list(x, SHARED_SECURITY) or on_list(x, config['boundaries'])
                or (on_list(x, config['security_sources']) and not match(x, config['not_security']))]
    level1 = [x for x in paths if on_list(x, SHARED_LEVEL1) or on_list(x, config['level1'])]
    code = [x for x in paths if on_list(x, config['code'])]
    other = [x for x in paths if x not in code and (x in GOVERNANCE_TEXT or (x not in security and x not in level1))]
    return {'security': security, 'level1': level1, 'code': code,
            'docs_only': bool(paths) and len(other) == len(paths)}


def category(config, path):
    """Return the category of a listed path, in the order of the classify check."""
    for name, patterns in SHARED_CATEGORIES:
        if on_list(path, patterns):
            return name
    return 'project boundary' if on_list(path, config['boundaries']) else 'project security source'


def described(config, paths):
    return ', '.join('%s (%s)' % (show(x), category(config, x)) for x in paths)


class GitHub:
    """The GitHub API calls of the gates. Each error stops the gate."""

    def __init__(self, repo, number, token):
        self.repo, self.number, self.token = repo, number, token

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(API + path, method=method, data=data, headers={
            'Authorization': 'Bearer ' + self.token, 'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28', 'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b'null')

    def pages(self, path):
        """Return (items, complete)."""
        items = []
        for page in range(1, PAGES + 1):
            batch = self.call('GET', '%s%sper_page=100&page=%d' % (path, '&' if '?' in path else '?', page))
            if not isinstance(batch, list):
                raise GateError('The GitHub API did not give a list for %s.' % path)
            items += batch
            if len(batch) < 100:
                return items, True
        return items, False

    def all_pages(self, path):
        items, complete = self.pages(path)
        if not complete:
            raise GateError('The PR has more items than the gate reads at %s.' % path)
        return items

    def graphql(self, query, **variables):
        data = self.call('POST', '/graphql', {'query': query, 'variables': variables})
        if not isinstance(data, dict) or data.get('errors') or not isinstance(data.get('data'), dict):
            raise GateError('The GitHub GraphQL API gave an error: %s' % show((data or {}).get('errors')))
        return data['data']

    def pr(self):
        return self.call('GET', '/repos/%s/pulls/%d' % (self.repo, self.number))

    def files(self):
        """Return (files, complete). Each file is {path, previous, lines}."""
        items, complete = self.pages('/repos/%s/pulls/%d/files' % (self.repo, self.number))
        return [{'path': x['filename'], 'previous': x.get('previous_filename'), 'status': x.get('status'),
                 'lines': x.get('additions', 0) + x.get('deletions', 0)} for x in items], complete

    def comments(self):
        return self.all_pages('/repos/%s/issues/%d/comments' % (self.repo, self.number))

    def base_changed_at(self):
        events = self.all_pages('/repos/%s/issues/%d/events' % (self.repo, self.number))
        return max([''] + [x['created_at'] for x in events if x.get('event') == 'base_ref_changed'])

    def linked_issues(self):
        owner, name = self.repo.split('/', 1)
        data = self.graphql('''query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    closingIssuesReferences(first: 10) { nodes { number state repository { nameWithOwner }
      labels(first: 100) { nodes { name } } } } } } }''', owner=owner, name=name, number=self.number)
        nodes = data['repository']['pullRequest']['closingIssuesReferences']['nodes']
        return [{'number': x['number'], 'open': x['state'] == 'OPEN', 'repo': x['repository']['nameWithOwner'],
                 'labels': [y['name'] for y in x['labels']['nodes']]} for x in nodes]

    def label_order(self, issue):
        """Return the label names of the issue in the order that they were added."""
        events = self.all_pages('/repos/%s/issues/%d/events' % (self.repo, issue))
        events.sort(key=lambda x: (x['created_at'], x['id']))
        return [x['label']['name'] for x in events if x.get('event') == 'labeled' and x.get('label')]

    def open_codex_threads(self):
        owner, name = self.repo.split('/', 1)
        data = self.graphql('''query($owner: String!, $name: String!, $number: Int!) {
  repository(owner: $owner, name: $name) { pullRequest(number: $number) {
    reviewThreads(first: 100) { pageInfo { hasNextPage }
      nodes { isResolved comments(first: 1) { nodes { author { login } } } } } } } }''',
                            owner=owner, name=name, number=self.number)
        threads = data['repository']['pullRequest']['reviewThreads']
        if threads['pageInfo']['hasNextPage']:
            raise GateError('The PR has more review threads than the gate reads.')
        return sum(1 for x in threads['nodes'] if not x['isResolved'] and x['comments']['nodes']
                   and (x['comments']['nodes'][0]['author'] or {}).get('login') in (CODEX, CODEX[:-5]))

    def reviews(self):
        return self.all_pages('/repos/%s/pulls/%d/reviews' % (self.repo, self.number))

    def is_admin(self, login):
        """Only a user with the admin role can approve. A triage or write user can add labels, but not approve."""
        data = self.call('GET', '/repos/%s/collaborators/%s/permission' % (self.repo, urllib.parse.quote(login, safe='')))
        return data.get('permission') == 'admin'

    def last_labeled(self, issue, label, kind='labeled'):
        """Return (login, time) of the last event of this kind (labeled or unlabeled) for the label on the issue or PR, or None."""
        events = self.all_pages('/repos/%s/issues/%d/events' % (self.repo, issue))
        events.sort(key=lambda x: (x['created_at'], x['id']))
        found = [x for x in events if x.get('event') == kind and (x.get('label') or {}).get('name') == label]
        return ((found[-1].get('actor') or {}).get('login'), found[-1]['created_at']) if found else None

    def now(self):
        return datetime.now(timezone.utc)

    def sleep(self, seconds):
        time.sleep(seconds)

    def resolve(self, commit):
        """Return the full SHA of a commit prefix, or None if the prefix is unknown or names more than one object."""
        try:
            data = self.call('GET', '/repos/%s/commits/%s' % (self.repo, commit))
        except urllib.error.HTTPError as error:
            if error.code in (404, 409, 422):
                return None
            raise
        sha = (data or {}).get('sha') or ''
        return sha if re.fullmatch(r'[0-9a-f]{40}', sha) and sha.startswith(commit) else None

    def workflow_run(self, run_id):
        """Return the workflow run, or None if it does not exist."""
        try:
            data = self.call('GET', '/repos/%s/actions/runs/%s' % (self.repo, run_id))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
        return data if isinstance(data, dict) else None

    def merge_base(self, base, head):
        """Return the current merge base of the base branch and the head, or None."""
        data = self.call('GET', '/repos/%s/compare/%s...%s' % (self.repo, urllib.parse.quote(base, safe='/'), head))
        sha = ((data or {}).get('merge_base_commit') or {}).get('sha') or ''
        return sha if re.fullmatch(r'[0-9a-f]{40}', sha) else None

    def compare(self, old, new):
        """Return (old is an ancestor of new, changed paths, complete)."""
        data = self.call('GET', '/repos/%s/compare/%s...%s' % (self.repo, old, new))
        files = data.get('files') or []
        paths = [p for x in files for p in [x['filename']] + ([x['previous_filename']] if x.get('previous_filename') else [])]
        return data.get('status') in ('ahead', 'identical'), paths, len(files) < COMPARE_FILES

    def content(self, repo, path, ref):
        """Return (blob SHA, bytes) of the file at the commit, or None if the file does not exist."""
        try:
            data = self.call('GET', '/repos/%s/contents/%s?ref=%s' % (repo, urllib.parse.quote(path), urllib.parse.quote(ref, safe='')))
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise
        if not isinstance(data, dict) or data.get('type') != 'file' or data.get('encoding') != 'base64':
            raise GateError('The GitHub API did not give the content of %s.' % show(path))
        return data['sha'], base64.b64decode(data['content'])

    def on_main(self, repo, commit):
        """Return True if the commit is on the main branch of the repository."""
        data = self.call('GET', '/repos/%s/compare/%s...main' % (repo, commit))
        return data.get('status') in ('ahead', 'identical')

    def mode(self, ref, path):
        """Return the Git mode of the file at the commit, for example 100644 or 100755, or None if it does not exist."""
        folder, name = posixpath.split(path)
        tree = self.call('GET', '/repos/%s/git/trees/%s' % (self.repo, urllib.parse.quote('%s:%s' % (ref, folder), safe='/:')))
        if not isinstance(tree, dict) or tree.get('truncated') or not isinstance(tree.get('tree'), list):
            raise GateError('The GitHub API did not give the Git tree of %s at %s.' % (show(folder or '.'), ref[:12]))
        return next((x.get('mode') for x in tree['tree'] if x.get('path') == name and x.get('type') == 'blob'), None)

    def parents(self, commit):
        """Return the parent SHAs of the commit, in order."""
        data = self.call('GET', '/repos/%s/commits/%s' % (self.repo, commit))
        return [x.get('sha') for x in (data or {}).get('parents') or []]

    def tree_files(self, ref):
        """Return {path: bytes} for each file of the tree at the commit. The tarball of the commit gives all files in one call."""
        request = urllib.request.Request(API + '/repos/%s/tarball/%s' % (self.repo, ref), headers={
            'Authorization': 'Bearer ' + self.token, 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read(TARBALL_BYTES + 1)
        if len(data) > TARBALL_BYTES:
            raise GateError('The tarball of %s is larger than %d bytes.' % (ref[:12], TARBALL_BYTES))
        found, links, total = {}, {}, 0
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            # The limit counts each entry, also the folders and the links.
            for count, member in enumerate(archive, 1):
                if count > TREE_FILES:
                    raise GateError('The tree of %s has more than %d files.' % (ref[:12], TREE_FILES))
                if member.islnk():
                    raise GateError('The tree of %s has a hard link.' % ref[:12])
                if member.issym():
                    links[member.name.split('/', 1)[-1]] = member.linkname
                    continue
                if not member.isfile():
                    continue
                total += member.size
                if total > TREE_BYTES:
                    raise GateError('The tree of %s is larger than %d bytes.' % (ref[:12], TREE_BYTES))
                # The first part of each name is the top folder of the tarball.
                found[member.name.split('/', 1)[-1]] = archive.extractfile(member).read()
        raw = dict(found)
        # A file system can ignore the case of a name or change its Unicode form. Then two paths of the tree can be one
        # file in a checkout, so this fails closed.
        names = {}
        for path in list(found) + list(links):
            key = fold(path)
            if key in names:
                raise GateError('The paths %s and %s of the tree of %s can be one file in a checkout.' % (
                    show(names[key]), show(path), ref[:12]))
            names[key] = path
        # A link gets the content of its target in the tree, so the reader check reads it with the rules of the link path.
        # A link with no target file fails closed, because a file system can find the target in another case, for
        # example "payload -> SRC/AUTH/STORE.PY".
        for path in links:
            target, hops = path, 0
            while target in links and hops <= len(links):
                target, hops = posixpath.normpath(posixpath.join(posixpath.dirname(target), links[target])), hops + 1
            if target in found:
                found[path] = found[target]
            elif target in ('.', '/') or target.startswith(('../', '/')) or target == '..' or \
                    any(x.startswith(target + '/') for x in list(found) + list(links)):
                # A link to a folder gives a second name to each file in it, for example payload/store.py for
                # "payload -> src/auth". A link out of the tree can come back into it. Both fail closed.
                raise GateError('The link %s goes to a folder or out of the tree of %s.' % (show(path), ref[:12]))
            else:
                raise GateError('The link %s has no target file in the tree of %s.' % (show(path), ref[:12]))
        # The tarball omits a file with the export-ignore attribute, and it has no submodule. Thus the Git tree must
        # agree with the tarball, so that no file can hide a reader.
        tree = self.call('GET', '/repos/%s/git/trees/%s?recursive=1' % (self.repo, ref))
        if not isinstance(tree, dict) or tree.get('truncated') or not isinstance(tree.get('tree'), list):
            raise GateError('The GitHub API did not give the full Git tree of %s.' % ref[:12])
        if any(x.get('type') == 'commit' for x in tree['tree']):
            raise GateError('The tree of %s has a submodule.' % ref[:12])
        missing = sorted({x.get('path') for x in tree['tree'] if x.get('type') == 'blob'} - set(found) - set(links))
        if missing:
            raise GateError('The tarball of %s does not have %s, for example by export-ignore.' % (ref[:12], show(missing[0])))
        # The tarball can change the bytes of a file, for example by export-subst or an eol rule. Thus each file and link
        # of the tarball must have the blob SHA of the Git tree.
        for item in tree['tree']:
            path = item.get('path')
            if item.get('type') != 'blob':
                continue
            link = item.get('mode') == '120000'
            if link != (path in links):
                raise GateError('The tarball of %s gives %s as a different kind of file.' % (ref[:12], show(path)))
            if blob_sha(links[path].encode() if link else raw[path]) != item.get('sha'):
                raise GateError('The tarball of %s changes %s, for example by export-subst.' % (ref[:12], show(path)))
        return found

    def post_comment(self, body):
        self.call('POST', '/repos/%s/issues/%d/comments' % (self.repo, self.number), {'body': body})

    def remove_label(self, label):
        try:
            self.call('DELETE', '/repos/%s/issues/%d/labels/%s' % (self.repo, self.number, urllib.parse.quote(label, safe='')))
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise


def record_body(label, head, base):
    return ('<!-- gates:approval label=%s head=%s base=%s -->\nThe `%s` label applies to head %s on base `%s` only. '
            'A new head or base needs the label again.' % (label, head, base, label, head[:12], base))


def read_records(comments):
    """Return [(label, head, base, time)] from the approval records of the workflow bot, oldest first."""
    return [(label, head, base, item.get('created_at') or '') for item in comments
            if (item.get('user') or {}).get('login') == BOT
            for label, head, base in RECORD.findall(item.get('body') or '')]


def stamp(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


def after(item, changed, field='created_at'):
    return bool(item.get(field)) and (not changed or stamp(item[field]) > stamp(changed))


def bound_heads(gh, label, labels, base):
    """Return (heads, pending) for a label on the PR. heads holds the heads of its records on this base, oldest first.
    A record counts only if an admin added the label last, and only if the record is newer than that labeled event.
    Thus an old record does not count after a user removes the label and adds it again.
    pending is true if an admin added the label in the last PENDING seconds, and no record of the label for any head
    or base is newer than that labeled event. Then the run of the labeled event did not post its record yet, so do not
    remove the label. A record for a different head or base shows that the run posted its record, so the label is stale."""
    if label not in labels:
        return [], False
    last = gh.last_labeled(gh.number, label)
    if not last or not gh.is_admin(last[0] or ''):
        return [], False
    waited = 0
    while True:
        records = [(h, b) for name, h, b, t in read_records(gh.comments()) if name == label and t and stamp(t) >= stamp(last[1])]
        heads = [h for h, b in records if b == base]
        age = (gh.now() - stamp(last[1])).total_seconds()
        if records or age >= FRESH or waited >= WAIT:
            return heads, not records and age < PENDING
        gh.sleep(10)
        waited += 10


def blocks(gh, issue, label, labels):
    """Return true if a blocking label applies. Only an admin can clear it: after a removal by another user, it still applies."""
    if label in labels:
        return True
    removed = gh.last_labeled(issue, label, 'unlabeled')
    return bool(removed) and not gh.is_admin(removed[0] or '')


def label_state(gh, label, labels, current):
    """Return (valid, stale). The label is valid only with a record for the current head and base. A stale label is removed."""
    heads, pending = bound_heads(gh, label, labels, current[1])
    valid = current[0] in heads
    return valid, label in labels and not valid and not pending


def codex_security(comments, changed):
    """Return ([(commit, clean)] oldest first, [format errors]) from the Codex security receipts after the last base change."""
    results, errors = [], []
    for item in comments:
        body = item.get('body') or ''
        if (item.get('user') or {}).get('login') != CODEX or 'Codex Security Review' not in body or not after(item, changed):
            continue
        commit = REVIEWED.search(body)
        if commit:
            results.append((commit.group(1), bool(CLEAN.search(body))))
        else:
            # An unreadable receipt stays in the order, so an older clean receipt cannot pass after it.
            results.append((None, False))
            errors.append('A Codex security receipt has no "Reviewed commit" line. The receipt format changed.')
    return results, errors


def codex_security_state(comments, changed):
    """Return (commit, status, findings) from the latest Codex summary with a security review after the last base change, or None.
    The status is "completed" only if each record of the summary says so. An unreadable record gives (None, "unreadable", False)."""
    latest = None
    for item in comments:
        body = item.get('body') or ''
        if (item.get('user') or {}).get('login') != CODEX or not after(item, changed, 'updated_at'):
            continue
        records = []
        try:
            found = SECURITY_STATE.search(body)
            if found:
                data = json.loads(found.group(1))
                records.append((data['headSha'], data['status'], False))
            found = STATE.search(body)
            data = json.loads(found.group(1)).get('security_review') if found else None
            if data and data.get('commit_sha'):
                records.append((data['commit_sha'], data['status'], data.get('has_any_findings') is True))
            if any(not re.fullmatch('[0-9a-f]{40}', x[0]) for x in records) or len({x[0] for x in records}) > 1:
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            records = [(None, 'unreadable', False)]
        if not records:
            continue
        status = next((str(x[1]) for x in records if x[1] != 'completed'), 'completed')
        if latest is None or stamp(item['updated_at']) >= stamp(latest[0]):
            latest = (item['updated_at'], (records[0][0], status, any(x[2] for x in records)))
    return latest[1] if latest else None


def codex_code(comments, changed):
    """Return (the code_review data of the latest Codex summary after the last base change, or None, [format errors])."""
    latest, errors = None, []
    for item in comments:
        if (item.get('user') or {}).get('login') != CODEX or not after(item, changed, 'updated_at'):
            continue
        found = STATE.search(item.get('body') or '')
        if not found:
            continue
        try:
            data = json.loads(found.group(1))
            review = data['code_review']
            if (not isinstance(review, dict) or not isinstance(review.get('commit_sha'), (str, type(None)))
                    or not isinstance(review.get('status'), (str, type(None)))
                    or not isinstance(review.get('has_any_findings'), (bool, type(None)))):
                raise ValueError
            if changed and review.get('commit_sha'):
                # The code review must be newer than the base change, not only the summary.
                done = CODE_TIME.search(item['body'])
                if not done:
                    raise ValueError
                if stamp(done.group(1)) <= stamp(changed):
                    review = dict(review, commit_sha=None, status=None)
        except (ValueError, KeyError, TypeError):
            # An unreadable summary stays in the order, so an older summary cannot pass after it.
            review = None
            errors.append('The codex-review-state:v1 data or the code review time has an unknown format. The format changed.')
        if latest is None or stamp(item['updated_at']) >= stamp(latest[0]):
            latest = (item['updated_at'], review)
    return (latest[1] if latest else None), errors


def trusted_run(gh, pr, run_id, item):
    """Return True if a completed issue_comment run of the Claude workflow on the default branch posted the comment.
    The comment time must be in the time of the run."""
    run = gh.workflow_run(run_id)
    default = ((pr.get('base') or {}).get('repo') or {}).get('default_branch')
    if not run or not default or run.get('path') != CLAUDE_WORKFLOW or run.get('event') != 'issue_comment':
        return False
    if run.get('head_branch') != default or run.get('status') != 'completed':
        return False
    start, end, posted = run.get('run_started_at'), run.get('updated_at'), item.get('created_at')
    return bool(start and end and posted) and stamp(start) <= stamp(posted) <= stamp(end)


def run_claims(comments):
    """Return (the comments of the workflow bot, {run ID: the number of markers that name it})."""
    bot = [item for item in comments if (item.get('user') or {}).get('login') == BOT]
    claims = {}
    for item in bot:
        for marker in CLAUDE_MARKER.findall(item.get('body') or ''):
            claims[marker[4]] = claims.get(marker[4], 0) + 1
    return bot, claims


def claude_results(gh, pr, comments, changed, kind):
    """Return [(head, findings)] oldest first from the Claude workflow comments of this kind after the last base change.
    A marker counts only if its run is trusted, no other comment names the same run, and its base is the current merge base.
    The merge base does not change when a commit merges into the base branch, so an open PR keeps its review."""
    bot, claims = run_claims(comments)
    results, current = [], []
    for item in bot:
        if not after(item, changed):
            continue
        body = item.get('body') or ''
        for found_kind, head, base, findings, run in CLAUDE_MARKER.findall(body):
            if found_kind != kind or claims[run] != 1:
                continue
            if not current:
                current.append(gh.merge_base(pr['base']['ref'], pr['head']['sha']))
            if base == current[0] and trusted_run(gh, pr, run, item):
                results.append((head, findings))
        # A failed review names no kind. It stops an older clean review of the same head for each kind.
        failed = CLAUDE_FAILED.match(body)
        if failed:
            results.append((failed.group(1), 'unknown'))
    return results


def builder_of(gh, pr):
    """Return (builder or None, source). The first agent label of the linked issue wins, then the branch prefix."""
    for issue in gh.linked_issues():
        if issue['repo'] != gh.repo:
            continue
        present = set(issue['labels'])
        for name in gh.label_order(issue['number']):
            if name.startswith('agent:') and name in present:
                return name[6:], 'the label %s of issue #%d' % (name, issue['number'])
        break
    prefix = BRANCH.match(pr['head']['ref'] or '')
    if prefix:
        return prefix.group(1), 'the branch prefix %s/' % prefix.group(1)
    return None, 'no agent label and no harness branch prefix'


def codex_requests(gh, comments):
    """Return the number of "@codex review" requests on the PR from a user with the admin role.
    A request from another user does not count, so a fork contributor cannot use the cap to stop a PR."""
    admins = {}
    for item in comments:
        login = (item.get('user') or {}).get('login') or ''
        if login and CODEX_REQUEST.match(item.get('body') or '') and login not in admins:
            admins[login] = gh.is_admin(login)
    return sum(1 for item in comments if CODEX_REQUEST.match(item.get('body') or '')
               and admins.get((item.get('user') or {}).get('login') or ''))


def review_cost(gh, pr, comments):
    """Return the review cost line of the PR. Each count holds only the request comments of a user with the admin role,
    as the cap does. The hours go from the PR open time to this gate run."""
    admins = {}

    def count(test):
        found = [item for item in comments if test((item.get('body') or '').strip())]
        for item in found:
            login = (item.get('user') or {}).get('login') or ''
            if login and login not in admins:
                admins[login] = gh.is_admin(login)
        return sum(1 for item in found if admins.get((item.get('user') or {}).get('login') or ''))
    texts = {x.lower() for x in CLAUDE_REQUESTS.values()}
    hours = (gh.now() - stamp(pr['created_at'])).total_seconds() / 3600
    return '%s v1 codex=%d security=%d claude=%d hours=%.1f' % (
        COST, codex_requests(gh, comments), count(SECURITY_REQUEST.match), count(lambda x: x.lower() in texts), hours)


def cross_review(gh, pr, comments, changed):
    labels = {x['name'] for x in pr['labels']}
    head, base = pr['head']['sha'], pr['base']['ref']
    builder, source = builder_of(gh, pr)
    valid, stale = label_state(gh, 'cross-reviewed', labels, (head, base))
    lifted, cap_stale = label_state(gh, CAP_LABEL, labels, (head, base))
    lines, drop = [], (['cross-reviewed'] if stale else []) + ([CAP_LABEL] if cap_stale else [])
    if builder in (None, 'claude'):
        name = 'No harness' if builder is None else 'Claude Code'
        lines.append('Builder: %s, from %s. The code reviewer is the Codex app.' % (name, source))
        count = codex_requests(gh, comments)
        if count > CODEX_CAP and not lifted:
            if valid:
                return True, lines + ['The cross-reviewed label applies to head %s.' % head[:12]], drop
            lines.append('The PR has %d "@codex review" requests. The cap is %d for each PR.' % (count, CODEX_CAP))
            if cap_stale:
                lines.append('The %s label has no approval record for head %s on base %s. The owner adds the label again.' % (CAP_LABEL, head[:12], base))
            elif CAP_LABEL in labels:
                lines.append('The %s label has no approval record yet. The run of the labeled event posts it, and the queue can '
                             'delay that run. That run checks the PR again.' % CAP_LABEL)
            lines.append('Codex review cap reached. Examine the approach and report to the owner.')
            return False, lines, drop
        if count > CODEX_CAP:
            lines.append('The %s label applies to head %s, so the cap of %d requests does not apply.' % (CAP_LABEL, head[:12], CODEX_CAP))
        review, errors = codex_code(comments, changed)
        lines += errors
        if review and review['commit_sha'] == head and review['status'] == 'completed':
            found = review.get('has_any_findings')
            if found is False:
                return True, lines + ['The Codex code review of head %s found no issues.' % head[:12]], drop
            # A null findings value gets the same thread rule as true, so an open Codex thread always fails.
            left = gh.open_codex_threads()
            if not left:
                if found is True:
                    return True, lines + ['The Codex code review of head %s has findings, and each Codex thread is resolved.' % head[:12]], drop
                return True, lines + ['The Codex code review of head %s gives no findings value, and no Codex thread is open.' % head[:12]], drop
            lines.append('The Codex code review of head %s has %d unresolved threads. Fix each finding, or write the reason and resolve the thread.' % (head[:12], left))
        else:
            lines.append('No completed Codex code review of head %s. Post "@codex review" with "Head: %s" on the next line.' % (head[:12], head[:7]))
    elif builder in ('codex', 'agy'):
        lines.append('Builder: %s, from %s. The code reviewer is the Claude workflow.' % (builder, source))
        results = [findings for commit, findings in claude_results(gh, pr, comments, changed, 'code') if commit == head]
        if results and results[-1] == '0':
            return True, lines + ['The Claude code review of head %s found no issues.' % head[:12]], drop
        if results:
            lines.append('The latest Claude code review of head %s gives %s findings. Fix them and ask again.' % (head[:12], results[-1]))
        else:
            lines.append('No Claude code review of head %s. Ask for it with the request text in docs/REVIEW.md.' % head[:12])
    else:
        lines.append('Builder: unknown value "%s", from %s.' % (show(builder), source))
    if valid:
        return True, lines + ['The cross-reviewed label applies to head %s.' % head[:12]], drop
    if stale:
        lines.append('The cross-reviewed label has no approval record for head %s on base %s. Review the current change, then add the label again.' % (head[:12], base))
    lines.append('The cross-review check needs a clean review of head %s from the other harness, or the cross-reviewed label for an agy or owner review.' % head[:12])
    return False, lines, drop


def blob_sha(data):
    """Return the Git blob SHA of the bytes."""
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def pin_change(before, after):
    """Return the new SHA if the file changes only the SHA in its pin lines, else None. Each file is (blob SHA, bytes) or None."""
    if not before or not after:
        return None
    old, new = before[1].splitlines(True), after[1].splitlines(True)
    if len(old) != len(new):
        return None
    shas = set()
    for a, b in zip(old, new):
        if a != b:
            if PIN.sub(rb'\1', a) != PIN.sub(rb'\1', b):
                return None
            shas |= {x[1].decode() for x in PIN.findall(b)}
    return shas.pop() if len(shas) == 1 else None


def copy_check(gh, pr, listed):
    """Return (proved lines, None) if each listed path is a proved copy or a proved pin change, else (None, reason).
    The old pin comes from the base branch. The copies must agree with UPSTREAM at the new pin, by the Git blob SHA."""
    head, base = pr['head']['sha'], pr['base']['sha']
    found = gh.content(gh.repo, PIN_FILE, base)
    pins = {x[1].decode() for x in PIN.findall(found[1])} if found else set()
    if len(pins) != 1:
        return None, 'The base branch has no single pin of the gates action in %s.' % PIN_FILE
    changes = {}
    for path in listed:
        if path not in COPIES:
            changes[path] = pin_change(gh.content(gh.repo, path, base), gh.content(gh.repo, path, head))
            if not changes[path]:
                return None, '%s is not a copy or a pin change.' % show(path)
    pin = changes.get(PIN_FILE, pins.pop())
    if set(changes.values()) - {pin}:
        return None, 'The pin changes do not all name %s.' % pin[:12]
    if not gh.on_main(UPSTREAM, pin):
        return None, 'The pin %s is not on main of %s.' % (pin[:12], UPSTREAM)
    proved = ['%s: the pin changes to %s, on main of %s.' % (show(x), pin[:12], UPSTREAM) for x in changes]
    for path in listed:
        if path in COPIES:
            copy, source = gh.content(gh.repo, path, head), gh.content(UPSTREAM, COPIES[path], pin)
            if not copy or not source:
                return None, 'Cannot read %s or %s of %s at %s.' % (show(path), COPIES[path], UPSTREAM, pin[:12])
            expected = blob_sha(PIN.sub(rb'\g<1>' + pin.encode(), source[1])) if path == CLAUDE_WORKFLOW else source[0]
            if copy[0] != expected:
                return None, '%s is not an exact copy of %s of %s at %s.' % (show(path), COPIES[path], UPSTREAM, pin[:12])
            proved.append('%s: an exact copy of %s of %s at %s.' % (show(path), COPIES[path], UPSTREAM, pin[:12]))
    return proved, None


def bump_line(a, b):
    """Return the action name if the two lines differ only in the SHA and the version comment of one uses line, else None."""
    old, new = USES.fullmatch(a), USES.fullmatch(b)
    if not old or not new or old.group(1, 2, 5) != new.group(1, 2, 5) or old.group(3) == new.group(3):
        return None
    return new.group(2).decode()


def bump_check(gh, pr, files):
    """Return (proved lines, None) if the PR is an action bump of Dependabot, else (None, reason).
    Each changed file keeps its lines, and each changed line changes only the SHA and the version comment of a uses line."""
    head, base = pr['head']['sha'], pr['base']['sha']
    proved = []
    for item in files:
        path = item['path']
        if item.get('status') != 'modified' or item.get('previous'):
            return None, '%s is not a modified file with the same path.' % show(path)
        before, after = gh.content(gh.repo, path, base), gh.content(gh.repo, path, head)
        if not before or not after:
            return None, 'Cannot read %s at the base or the head.' % show(path)
        old, new = before[1].splitlines(True), after[1].splitlines(True)
        if len(old) != len(new):
            return None, '%s adds or removes lines.' % show(path)
        for number, (a, b) in enumerate(zip(old, new), 1):
            if a != b:
                action = bump_line(a, b)
                if not action:
                    return None, '%s line %d is not only a new SHA and version of a uses line.' % (show(path), number)
                proved.append('%s line %d: %s gets a new SHA and version.' % (show(path), number, show(action)))
    if not proved:
        return None, 'The PR changes no uses line.'
    return proved, None


def code_tree(data):
    """Return the ast dump of the Python source without its docstrings. A docstring is the first statement of a module,
    class or function, if the statement is only a string constant. The tree has no comments."""
    tree = ast.parse(data)
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                node.body = node.body[1:]
    return ast.dump(tree)


def docstring_starts(tree):
    """Return the start (line, column) of each docstring in the tree."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add((first.value.lineno, first.value.col_offset))
    return found


def docstring_nodes(tree):
    """Return (owner, constant) for each docstring in the tree, in the order of ast.walk."""
    found = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.append((node, first.value))
    return found


# After a docstring, a line can have only spaces and a comment.
LINE_END = re.compile(rb'[ \t\f]*(?:#[^\r\n]*)?\r?')


def traceback_reason(before, after):
    """Return the reason if a changed docstring can show in a traceback or a warning, else None. A traceback prints
    the lines of the instruction that fails. The instruction that makes a class has the lines of all of the class
    statement, for example when __init_subclass__ fails. Another instruction can share a line with a docstring, for
    example 'def run(): "Run."; fail()'. Thus a changed docstring cannot be the docstring of a class, and its lines
    can have no other code. A compile warning also prints its source line, so the head can give no warning."""
    old, new = docstring_nodes(ast.parse(before)), docstring_nodes(ast.parse(after))
    if len(old) != len(new):
        return 'adds or removes a docstring'
    # Python prints the source line of a compile warning, for example of an invalid escape such as \\q in a docstring.
    with warnings.catch_warnings(record=True) as found:
        warnings.simplefilter('always')
        try:
            compile(after, '<listed file>', 'exec', dont_inherit=True)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
            return 'does not compile at the head (%s)' % type(error).__name__
    # Only a warning of the compile counts. Other code can give a warning at the same time, for example a ResourceWarning.
    found = [x for x in found if x.filename == '<listed file>']
    if found:
        return 'gives a compile warning (%s), and Python prints its source line' % found[0].category.__name__
    # The ast rows count a line break \r as one line, and the split below does not.
    if re.search(rb'\r(?!\n)', after):
        return 'has a line break \\r with no \\n'
    lines = after.split(b'\n')
    for (_, was), (owner, node) in zip(old, new):
        if was.value == node.value:
            continue
        if isinstance(owner, ast.ClassDef):
            return 'changes the docstring of the class %s, and a traceback of the class statement prints it' % owner.name
        first, last = lines[node.lineno - 1], lines[node.end_lineno - 1]
        if first[:node.col_offset].strip(b' \t\f') or not LINE_END.fullmatch(last[node.end_col_offset:]):
            return 'has a changed docstring on a line with other code, and a traceback can print the line'
    return None


def text_without_docstrings(data):
    """Return the source encoding and the source text, with a mark in place of each docstring. Thus each byte outside
    the docstrings must stay the same: each comment, each line break, each backslash and each space. A tool can read a
    comment and its physical line, for example "# nosec" or a "# /// script" block, so no comment can move or change.
    The mark is a null character, and Python source cannot contain one."""
    docs = docstring_starts(ast.parse(data))
    encoding = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
    # Strict UTF-8 gives one text for one byte string, so equal text is equal bytes. Another encoding, for example
    # unicode_escape, can give equal text for different bytes, and a tool can read the bytes. It fails closed.
    if encoding not in ('utf-8', 'utf-8-sig'):
        raise ValueError('the source encoding %s is not UTF-8' % encoding)
    text = data.decode(encoding)
    starts = [0]
    for line in re.split(r'(?<=\n)', text):
        starts.append(starts[-1] + len(line))
    spans = []
    for token in tokenize.tokenize(io.BytesIO(data).readline):
        # The ast column counts UTF-8 bytes. The token column counts characters.
        if token.type == tokenize.STRING and (token.start[0], len(token.line[:token.start[1]].encode())) in docs:
            start, end = starts[token.start[0] - 1] + token.start[1], starts[token.end[0] - 1] + token.end[1]
            # A line break other than \n can move the rows of tokenize. Then the span is wrong, and the check fails.
            if text[start:end] != token.string:
                raise ValueError('the docstring position is not clear')
            spans.append((start, end))
    for start, end in reversed(spans):
        text = text[:start] + '\0' + text[end:]
    return encoding, text


def literal_tree(tree):
    """Return True if the tree has only literal values, for example the tree of a JSON file."""
    return all(isinstance(node, (ast.Module, ast.Expr, ast.Constant, ast.Dict, ast.List, ast.Tuple, ast.Set, ast.Load,
                                 ast.UnaryOp, ast.USub)) or (isinstance(node, ast.Name) and node.id in ('true', 'false', 'null'))
               for node in ast.walk(tree))


def doc_reader(path, data, changed, files):
    """Return the reason if the file can read a docstring, else None. A bare __doc__ or __file__ names its own module
    only, so it counts only in a changed file. A string that contains the name of a changed file can open it. Python
    can run a file with each name, so each file that parses gets the Python rules. Each file that is not Python also
    gets the word rules, because a shell can run a doc or a config. Only a file of PATH_DATA can name a listed file."""
    # The gate cannot read a compressed file. Python runs a zip file, also after a #! line, for example a .pyz app.
    if ZIP.search(data) or data.startswith(COMPRESSED):
        return 'is an archive or a compressed file'
    # A file that is not text can hold a packed reader in a form that the gate cannot read, for example zlib data.
    if not is_text(data):
        return 'is not UTF-8, UTF-16 or UTF-32 text'
    # A checkout can write other bytes than the blob. A Git LFS pointer gets the object of the LFS store, and a filter,
    # a working-tree-encoding or an ident attribute changes the bytes. The gate reads only the blob.
    if data.startswith(b'version https://git-lfs.github.com/spec/'):
        return 'is a Git LFS pointer'
    if posixpath.basename(path) in ('.gitattributes', '.lfsconfig') and CHECKOUT.search(data):
        return 'changes the bytes of a checkout'
    # A .py file with a #! line of another program, for example #!/bin/sh, is not only Python.
    python = (path.endswith(('.py', '.pyw')) and not data.startswith(b'#!')) or PYTHON.match(data)
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        if python:
            return 'does not parse at the head (%s)' % type(error).__name__
        tree = None
    if tree is not None and not (path in PATH_DATA and literal_tree(tree)):
        reason = python_reader(tree, changed, files)
        if reason:
            return reason
    # The tree of a Python file has no comments, but another program can read a comment, for example "#include" of
    # cpp. Thus the word rules also read the comments of a Python file.
    texts, where = ([python_comments(data)], ' in a comment') if python else (text_forms(data), '')
    if any(DOC_WORDS.search(x) for x in texts):
        return 'names a docstring reader' + where
    if posixpath.basename(path) not in IGNORE_FILES and any(CACHE_WORDS.search(x) for x in texts):
        return 'names the bytecode cache' + where
    if any(ENCODED.search(x) for x in texts):
        return 'names an encoding that can hide a reader' + where
    if any(SHORT_NAME.search(x) for x in texts):
        return 'names a Windows short name' + where
    if any(LOG_FIELDS.search(x) for x in texts):
        return 'names a log record field of the source file' + where
    if path in PATH_DATA:
        return None
    name = file_name_in(files, texts)
    if name:
        return 'names the file %s%s' % (show(name), where)
    name = glob_name_in(files, texts) if posixpath.basename(path) not in IGNORE_FILES else None
    return 'names the file %s with a wildcard%s' % (show(name), where) if name else None


def python_comments(data):
    """Return the comments of the Python source, one on each line. If the source does not tokenize, return all of it."""
    try:
        return b'\n'.join(x.string.encode('utf-8') for x in tokenize.tokenize(io.BytesIO(data).readline)
                          if x.type == tokenize.COMMENT)
    except (tokenize.TokenError, SyntaxError, ValueError, UnicodeDecodeError):
        return data


def fold(text):
    """Return the text in one case and one Unicode form. A file system can ignore the case of a name, for example on
    Windows, or change its Unicode form, for example on macOS."""
    return unicodedata.normalize('NFKC', unicodedata.normalize('NFKC', text).casefold())


def file_name_in(files, forms):
    """Return the first name of files that is in one of the byte forms, in each case and Unicode form, else None."""
    texts = [fold(x.decode('utf-8', 'replace')) for x in forms]
    return next((x for x in sorted(files) if any(fold(x) in y for y in texts)), None)


# A shell word: a run of characters with no space, quote or shell operator.
SHELL_WORD = re.compile(r'[^\s\'"`;|&<>()=]+')
# A list mark at the start of a line, for example "* item" in a doc or " * text" in a block comment, is not a glob.
LIST_MARK = re.compile(r'(?m)^[ \t]*(?:#[ \t]*)?[*+-][ \t]+')


def glob_part(part):
    """Return a regex for the shell glob, with more matches than the shell gives. A brace with a comma, for example
    {a,b}, matches each text."""
    out, index = '', 0
    while index < len(part):
        char = part[index]
        end = part.find(']', index + 2) if char == '[' else part.find('}', index + 1) if char == '{' else -1
        if char == '*':
            out += '.*'
        elif char == '?':
            out += '.'
        elif char == '[' and end > 0:
            body = part[index + 1:end]
            out += '[' + ('^' + body[1:] if body.startswith('!') else body).replace('\\', '\\\\') + ']'
            index = end
        elif char == '{' and end > 0 and ',' in part[index:end]:
            out += '.*'
            index = end
        else:
            out += re.escape(char)
        index += 1
    return out


def glob_name_in(files, forms):
    """Return the first name of files that a shell glob in one of the byte forms can match, else None. A launcher
    such as "sh src/auth/*.py" runs a listed file with no full name of it. The last part of each glob must not match
    the name, in each case and Unicode form."""
    names = sorted(files)
    for form in forms:
        text = LIST_MARK.sub(' ', fold(form.decode('utf-8', 'replace')))
        for word in SHELL_WORD.findall(text):
            # A block comment mark such as /* or /** is not a glob. A word of only * is a product in most languages, for
            # example "a * b", so it does not count.
            if not re.search(r'[*?\[{]', word) or re.fullmatch(r'/\*+|\*+/|\*+', word):
                continue
            part = word.rstrip('/').rsplit('/', 1)[-1]
            try:
                pattern = re.compile(glob_part(part), re.DOTALL)
            except re.error:
                pattern = re.compile('.*', re.DOTALL)
            name = next((x for x in names if pattern.fullmatch(fold(x))), None)
            if name:
                return name
    return None


def is_text(data):
    """Return True if the bytes are UTF-8 text, or UTF-16 or UTF-32 text with a BOM."""
    for bom, encoding in ((codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'), (codecs.BOM_UTF16_LE, 'utf-16'),
                          (codecs.BOM_UTF16_BE, 'utf-16'), (b'', 'utf-8')):
        if data.startswith(bom):
            try:
                data.decode(encoding)
                return True
            except UnicodeDecodeError:
                pass
    return False


def text_forms(data):
    """Return the forms of the file for the word rules, in UTF-8. A UTF-16 or UTF-32 script, for example a PowerShell
    script, has a NUL byte between its characters, and it can have no BOM. Thus the forms are the bytes, the bytes with
    no NUL byte, and the text in each UTF-16 and UTF-32 byte order. A file name that is not ASCII, for example é.py, is
    in UTF-8 only in the last forms."""
    forms = [data, data.replace(b'\0', b'')]
    if b'\0' in data or data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        for encoding in ('utf-16-le', 'utf-16-be', 'utf-32-le', 'utf-32-be'):
            forms.append(data.decode(encoding, 'replace').encode('utf-8', 'replace'))
    return forms


def metaclass_name(node):
    """Return True if the expression or the name is type or a metaclass, for example abc.ABCMeta."""
    name = node if isinstance(node, str) else node.id if isinstance(node, ast.Name) else \
        node.attr if isinstance(node, ast.Attribute) else ''
    return name == 'type' or name.endswith(('Meta', 'Metaclass', 'MetaClass', 'EnumType'))


def python_reader(tree, changed, files):
    """Return the reason if the Python tree can read a docstring, else None."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == '__doc__':
            return 'reads __doc__ of an object'
        if isinstance(node, ast.Constant) and node.value == '__doc__':
            return 'names __doc__ in a string'
        if isinstance(node, ast.ImportFrom) and any(x.name == '__doc__' for x in node.names):
            return 'imports __doc__ of a module'
        if isinstance(node, ast.Name) and node.id == '__doc__' and changed:
            return 'reads its own __doc__'
        # A class can put a descriptor in __doc__, for example "__doc__ = Recorder()", and it then gets a copied
        # docstring.
        if isinstance(node, ast.Name) and node.id == '__doc__' and isinstance(node.ctx, ast.Store):
            return 'sets __doc__'
        if isinstance(node, ast.Name) and node.id == '__file__' and changed:
            return 'names its own source file'
        if isinstance(node, ast.Attribute) and node.attr in ORIGIN_NAMES:
            return 'reads %s of an object' % node.attr
        # A log call such as logger.exception prints the traceback, and a keyword can give a reader to a call, for
        # example log.error(text, exc_info=True).
        if isinstance(node, ast.Attribute) and node.attr == 'exception':
            return 'reads exception of an object'
        if isinstance(node, ast.keyword) and (node.arg or '').strip('_') in DOC_NAMES | BARE_NAMES:
            return 'names %s in a keyword' % node.arg
        # A log record, a warning and a stack frame summary give their source file in filename.
        if isinstance(node, ast.Attribute) and node.attr == 'filename':
            return 'reads filename of an object'
        # A metaclass gets the namespace of each class that uses it, also of a subclass with no metaclass keyword. A
        # metaclass is a subclass of type, for example "class Runner(type)", or the result of a call with three
        # arguments, for example 'type("Runner", (type,), {"__new__": run})'.
        if isinstance(node, ast.ClassDef) and any(metaclass_name(x) for x in node.bases):
            return 'defines a metaclass'
        if isinstance(node, ast.Call) and len(node.args) == 3 and metaclass_name(node.func):
            return 'makes a class with a metaclass'
        # A name can be a second name for a metaclass, for example "from builtins import type as factory" or
        # "factory = type(int)". Thus each use of type or of a metaclass name counts, and so does a base that is a call.
        if isinstance(node, ast.ClassDef) and any(isinstance(x, ast.Call) for x in node.bases):
            return 'has a base that is a call'
        found = [x for x in ([node] if isinstance(node, (ast.Name, ast.Attribute)) else
                             [y.name.split('.')[-1] for y in node.names] if isinstance(node, (ast.Import, ast.ImportFrom))
                             else []) if metaclass_name(x)]
        if found:
            return 'names a metaclass'
        # A class pattern reads an attribute with no ast.Attribute, for example "case object(__doc__=text)".
        found = ({'__doc__'} | ORIGIN_NAMES) & set(node.kwd_attrs if isinstance(node, ast.MatchClass) else
                                                    [node.arg] if isinstance(node, ast.keyword) else [])
        if found:
            return 'reads %s in a pattern or a keyword' % sorted(found)[0]
        # A decode can get a reader from text in another encoding, for example b'...'.decode('utf-7') or
        # open(path, encoding='cp037'). Thus each encoding of a decode must be a literal of PLAIN_CODECS.
        codec = decode_codec(node)
        if codec is not None:
            name = codec.value.lower().replace('-', '_').replace(' ', '_') if isinstance(codec, ast.Constant) and \
                isinstance(codec.value, str) else None
            if not (isinstance(codec, ast.Constant) and codec.value is None) and name not in PLAIN_CODECS:
                return 'decodes text with an encoding that is not UTF-8, ASCII or Latin-1'
        if isinstance(node, ast.Constant) and node.value in ORIGIN_NAMES:
            return 'names %s in a string' % node.value
        if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            # Compare bytes, with each name in UTF-8. A str value can have a lone surrogate. A bytes value can be UTF-16
            # or UTF-32 text, so it gets the same forms as a file.
            raw = node.value if isinstance(node.value, bytes) else node.value.encode('utf-8', 'surrogatepass')
            forms = text_forms(raw) if isinstance(node.value, bytes) else [raw]
            # A command string can name the file at each place, for example "cat src/auth/store.py | sh".
            name = file_name_in(files, forms)
            if name:
                return 'names the file %s' % show(name)
            # A string can give a reader to a tool, for example pytest.main(["--doctest-modules"]).
            if any(CACHE_WORDS.search(x) for x in forms):
                return 'names the bytecode cache in a string'
            if any(DOC_WORDS.search(x) for x in forms):
                return 'names a docstring reader in a string'
            # A call that the decode rule does not know can get the encoding from a string, for example
            # Path.read_text("utf-7").
            if any(ENCODED.search(x) for x in forms):
                return 'names an encoding that can hide a reader in a string'
            if any(SHORT_NAME.search(x) for x in forms):
                return 'names a Windows short name in a string'
            if any(LOG_FIELDS.search(x) for x in forms):
                return 'names a log record field of the source file in a string'
            name = glob_name_in(files, forms)
            if name:
                return 'names the file %s with a wildcard' % show(name)
        # A def also counts, for example "def __prepare__(name, bases)" of a metaclass.
        names = ([node.id] if isinstance(node, ast.Name) else [node.attr] if isinstance(node, ast.Attribute)
                 else [node.name] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                 else [x.name for x in node.names] if isinstance(node, ast.Import)
                 else [x.name for x in node.names] + [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
        if changed and set(names) & SELF_NAMES:
            return 'names its own source file in %s' % sorted(set(names) & SELF_NAMES)[0]
        # A name with other leading or trailing underscores is the same reader, for example __dir__ for dir.
        found = {y for x in names for y in (x.split('.')[0], x.split('.')[0].strip('_'))} & (DOC_NAMES | BARE_NAMES)
        if found:
            return 'names %s' % sorted(found)[0]
        # A name that contains a reader word is also a reader, for example xdoctest or doctest_module. The rules above
        # check a bare __doc__ or __file__, which names its own module.
        word = next((x for x in names if x not in ('__doc__', '__file__') and DOC_WORDS.search(x.encode())), None)
        if word:
            return 'names %s' % word
    return None


def decode_codec(node):
    """Return the encoding node of a call that can decode text, else None. This includes a keyword "encoding" of each
    call, the first argument of a decode method, and the encoding argument of str, open, fdopen, TextIOWrapper and the
    read_text and open methods of pathlib."""
    if not isinstance(node, ast.Call):
        return None
    for keyword in node.keywords:
        if keyword.arg == 'encoding' or keyword.arg is None:
            return keyword.value
    name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) \
        else ''
    index = {'decode': 0, 'str': 1, 'TextIOWrapper': 1, 'open': 3, 'fdopen': 3, 'read_text': 0}.get(name)
    # Path.open has no file argument, so its encoding is the third argument.
    if name == 'open' and isinstance(node.func, ast.Attribute) and not (isinstance(node.func.value, ast.Name) and
                                                                         node.func.value.id in ('io', 'os', 'builtins')):
        index = 2
    if index is not None and len(node.args) > index:
        return node.args[index]
    if index is not None and any(isinstance(x, ast.Starred) for x in node.args):
        return node.args[-1]
    return None


def line_form(data):
    """Return the bytes with each line break \\r\\n as \\n."""
    return data.replace(b'\r\n', b'\n')


def docstring_check(gh, pr, listed, files):
    """Return (proved lines, None) if each listed path is a .py file that changes only the text of its docstrings, else
    (None, reason). The file keeps its path. The tree of the base and the merge are equal after the docstrings go.
    No file of the merge tree reads a docstring. The merge is the test merge commit of GitHub, with the parents base
    and head, so the check also reads the files that the base branch has and the head does not have."""
    head, base, merge = pr['head']['sha'], pr['base']['sha'], pr.get('merge_commit_sha') or ''
    if not re.fullmatch(r'[0-9a-f]{40}', merge) or gh.parents(merge) != [base, head]:
        return None, 'GitHub has no test merge commit of the base %s and the head %s.' % (base[:12], head[:12])
    status = {x['path']: x for x in files}
    proved, merged = [], {}
    for path in listed:
        item = status.get(path)
        if not path.endswith('.py'):
            return None, '%s is not a .py file.' % show(path)
        if not item or item.get('status') != 'modified' or item.get('previous'):
            return None, '%s is not a modified file with the same path.' % show(path)
        before, after = gh.content(gh.repo, path, base), gh.content(gh.repo, path, merge)
        if not before or not after:
            return None, 'Cannot read %s at the base or the head.' % show(path)
        if before[1] == after[1]:
            return None, '%s changes no byte, so the change is not a docstring change.' % show(path)
        mode = gh.mode(base, path)
        # The contents API reads the target of a link, so a listed link can change its target with no byte change.
        if mode not in ('100644', '100755') or gh.mode(merge, path) != mode:
            return None, '%s changes its file mode, or it is not a regular file.' % show(path)
        # A #! line of another program, for example #!/bin/sh, runs the docstring as shell code. A shell runs an
        # executable file with no #! line. Thus the file must be Python when it runs.
        if (after[1].startswith(b'#!') or mode == '100755') and not PYTHON.match(after[1]):
            return None, '%s can run as a program that is not Python.' % show(path)
        try:
            same = code_tree(before[1]) == code_tree(after[1])
            text = text_without_docstrings(before[1]) == text_without_docstrings(after[1])
        except (SyntaxError, ValueError, RecursionError, MemoryError, tokenize.TokenError, LookupError) as error:
            return None, '%s does not parse at the base or the head (%s).' % (show(path), type(error).__name__)
        if not same:
            return None, '%s changes code, not only docstrings.' % show(path)
        if not text:
            return None, '%s changes a byte outside the docstrings, or adds or removes a docstring.' % show(path)
        reason = traceback_reason(before[1], after[1])
        if reason:
            return None, '%s %s.' % (show(path), reason)
        proved.append('%s: only the text of docstrings changes.' % show(path))
        merged[path] = after[1]
    if not proved:
        return None, 'No listed path changed.'
    basenames = {posixpath.basename(x) for x in listed}
    for path, data in sorted(gh.tree_files(merge).items()):
        # The tarball gives a link the bytes of its target. A link or a copy of a listed file is a second name for it,
        # for example "sh payload" for "payload -> src/auth/store.py".
        # A checkout can change the line breaks with no attribute, for example by core.autocrlf, so the bytes are
        # compared with each \r\n as \n.
        alias = next((x for x in sorted(merged) if x != path and line_form(merged[x]) == line_form(data)), None)
        if alias:
            return None, '%s has the bytes of %s, so a docstring can be code.' % (show(path), show(alias))
        reason = doc_reader(path, data, path in listed, basenames)
        if reason:
            return None, '%s %s, so a docstring can be code.' % (show(path), reason)
    return proved, None


def state_problem(state, clean, head):
    """Return (status, line) if the Codex summary does not agree with the clean receipt, or None.
    The summary counts if it is about the commit of the receipt or about the current head. Then it must say "completed" with
    no finding. Codex posts a review with findings as a PR review, so the receipts do not show it."""
    if not clean or state is None:
        return None
    commit, status, findings = state
    if commit and not commit.startswith(clean) and commit != head:
        return None
    if status == 'completed' and not findings:
        return None
    where = 'commit %s' % commit[:12] if commit else 'an unknown commit'
    if findings:
        return status, ('The Codex summary says that the security review of %s has findings, so the clean receipt does not count. '
                        'Fix them, or write the answer on the PR and ask the owner to add the security-reviewed label.' % where)
    if status == 'running':
        return status, ('The Codex security review of %s is in progress. If its result is clean, the gate runs again.' % where)
    return status, ('The Codex summary gives the status "%s" for the security review of %s, so the clean receipt does not count. '
                    'Ask for the security review one more time.' % (show(status), where))


def security_review(gh, config, pr, paths, complete, comments, changed, files=()):
    """Return (passed, lines, drop, summary). The summary is one line that tells the agent if a security review is necessary."""
    labels = {x['name'] for x in pr['labels']}
    head, base = pr['head']['sha'], pr['base']['ref']
    forced = blocks(gh, gh.number, 'security-needed', labels)
    listed = classify(config, paths)['security']
    if complete and not listed and not forced:
        return True, ['No listed path changed.'], [], 'Security review: not needed. No listed path changed.'
    lines = []
    if complete and not forced and (pr.get('user') or {}).get('login') == DEPENDABOT:
        # An action bump of Dependabot needs no review. The PR stays level 1, so the owner reads the SHAs before the merge.
        try:
            proved, reason = bump_check(gh, pr, files)
        except (OSError, GateError, KeyError, TypeError, ValueError) as error:
            proved, reason = None, 'The bump check failed closed (%s: %s).' % (type(error).__name__, show(error))
        if proved:
            return (True, ['The PR is an action bump of %s. No review is necessary.' % DEPENDABOT] + proved, [],
                    'Security review: not needed. The PR is a proved action bump.')
        lines.append('Bump check: ' + reason)
    if complete and not forced:
        # An exact copy of the gate files and a pin change need no new review. The review of UPSTREAM covers them.
        try:
            proved, reason = copy_check(gh, pr, listed)
        except (OSError, GateError, KeyError, TypeError, ValueError) as error:
            proved, reason = None, 'The copy check failed closed (%s: %s).' % (type(error).__name__, show(error))
        if proved:
            return (True, ['Each listed path is a proved copy or pin change. No review is necessary.'] + proved, [],
                    'Security review: not needed. Each listed path is a proved copy or pin change.')
        lines.append('Copy check: ' + reason)
        # A change of only the docstring text in listed .py files needs no review. The code does not change. The owner
        # turns this on for each path in "docstring_only" of the project config, after the owner confirms that no tool
        # of the project reads those docstrings. The config comes from the base branch, so a PR cannot turn it on. The
        # proof below is a second layer: it finds the usual readers, but no list of names can find each reader.
        if config['docstring_only']:
            outside = next((x for x in listed if not match(x, config['docstring_only'])), None)
            if outside:
                proved, reason = None, '%s is not in "docstring_only" of the project config.' % show(outside)
            else:
                try:
                    proved, reason = docstring_check(gh, pr, listed, files)
                except (OSError, GateError, KeyError, TypeError, ValueError, tarfile.TarError) as error:
                    proved, reason = None, 'The docstring check failed closed (%s: %s).' % (type(error).__name__, show(error))
            if proved:
                return (True, ['Each listed path changes only the text of docstrings. No review is necessary.'] + proved, [],
                        'Security review: not needed. Only docstrings changed in a listed path.')
            lines.append('Docstring check: ' + reason)
    if not complete:
        lines.append('The PR has more files than GitHub lists, so the change is security relevant.')
    if listed:
        lines.append('Listed paths: ' + ', '.join(show(x) for x in listed))
    if forced:
        lines.append('The security-needed label requires a security review of the current head.')
    # For each clean review of an earlier commit: (full SHA, the listed paths of the later commits, or None if no compare is valid).
    seen = {}

    def covers(commit):
        """A review of an earlier commit stays valid if the later commits touch no listed path.
        A Codex receipt names a prefix. The gate resolves it to one full SHA, so a commit with the same prefix does not match."""
        full = commit if len(commit) == 40 else gh.resolve(commit)
        if not full:
            return False
        if full == head:
            return True
        if forced:
            return False
        ancestor, later, complete = gh.compare(full, head)
        touched = classify(config, later)['security'] if ancestor and complete else None
        seen.setdefault(commit, (full, touched))
        return touched == []

    def name(commit):
        return 'head %s' % head[:12] if head.startswith(commit) else 'commit %s, and the later commits touch no listed path' % commit[:12]

    def summary(clean):
        """Tell the agent what the next security review must cover."""
        if clean and head.startswith(clean):
            return 'Security review: the clean review of head %s is valid.' % head[:12]
        if clean and clean in seen:
            full, touched = seen[clean]
            if touched == []:
                return 'Security review: the clean review is still valid. The commits after %s touch no listed path.' % full[:12]
            if touched:
                return 'Security review: needed. The commits after the clean review of %s change: %s.' % (full[:12], described(config, touched))
        if forced:
            return 'Security review: needed. The security-needed label requires a review of head %s.' % head[:12]
        if not complete:
            return 'Security review: needed. The PR has more files than GitHub lists.'
        return 'Security review: needed. The PR changes: %s.' % described(config, listed)

    results, errors = codex_security(comments, changed)
    clean = results[-1][0] if results and results[-1][0] and results[-1][1] else None
    problem, waited = state_problem(codex_security_state(comments, changed), clean, head), 0
    while clean and problem and problem[0] == 'running' and waited < STATUS_WAIT:
        gh.sleep(10)
        waited += 10
        comments = gh.comments()
        results, errors = codex_security(comments, changed)
        clean = results[-1][0] if results and results[-1][0] and results[-1][1] else None
        problem = state_problem(codex_security_state(comments, changed), clean, head)
    lines += errors
    if clean and problem:
        # A receipt with no issue is not sufficient if the summary of Codex does not agree with it.
        lines.append(problem[1])
        clean = None
    if clean and covers(clean):
        return True, lines + ['The Codex security review of %s found no security issues.' % name(clean)], [], summary(clean)
    # A Claude security result is advisory. It never passes the gate. The owner reads it and adds the security-reviewed label.
    # A Codex result with open findings stops the advisory line too.
    codex_open = bool(results) and bool(results[-1][0]) and not results[-1][1]
    claude = claude_results(gh, pr, comments, changed, 'security')
    if not codex_open and claude and claude[-1][1] == '0' and covers(claude[-1][0]):
        lines.append('The Claude security review of %s found no security issues. This result is advisory. '
                     'The owner adds the security-reviewed label after the owner reads the review.' % name(claude[-1][0]))
    drop = []
    if 'security-reviewed' in labels:
        bound, pending = bound_heads(gh, 'security-reviewed', labels, base)
        if bound and covers(bound[-1]):
            return True, lines + ['The security-reviewed label applies to %s.' % name(bound[-1])], [], summary(bound[-1])
        lines.append('The security-reviewed label has no approval record that covers head %s on base %s. Review the current change, then add the label again.' % (head[:12], base))
        drop = [] if pending else ['security-reviewed']
        if not clean and bound:
            clean = bound[-1]
    if results and results[-1][0] and not results[-1][1]:
        lines.append('The latest Codex security review has open findings. Fix them and ask again, or write the answer on the PR and ask the owner to add the security-reviewed label.')
    lines.append('Post "@codex security review" as a separate comment. The check passes when the Codex security review of head %s finds no security issues, or when the owner adds the security-reviewed label.' % head[:12])
    return False, lines, drop, summary(clean)


def sections(text):
    """Return {heading: text} for each "## " heading."""
    found, heading = {}, None
    for line in text.replace('\r\n', '\n').split('\n'):
        if line.startswith('## '):
            heading = line[3:].strip()
            found[heading] = []
        elif heading is not None:
            found[heading].append(line)
    return {k: '\n'.join(v).strip() for k, v in found.items()}


def template_errors(template, body):
    """Return the template sections that the PR description does not fill."""
    want, have = sections(template), sections(body or '')
    return [k for k, v in want.items() if not have.get(k) or have[k] == v]


def approved(gh, head):
    """Return True if an admin approved the head with a GitHub review after the last base change.
    The latest review of each user decides. A comment review does not change an approval, as in GitHub.
    A dismissed review has the state DISMISSED, so it does not count."""
    changed = gh.base_changed_at()
    latest = {}
    for item in sorted(gh.reviews(), key=lambda x: (x.get('submitted_at') or '', x.get('id') or 0)):
        login = (item.get('user') or {}).get('login')
        if login and item.get('state') in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'):
            latest[login] = item
    return any(x['state'] == 'APPROVED' and x.get('commit_id') == head and after(x, changed, 'submitted_at')
               and gh.is_admin(login) for login, x in latest.items())


def from_fork(gh, pr):
    return (pr['head'].get('repo') or {}).get('full_name') != gh.repo


def fork_line(pr):
    return 'This PR comes from the fork %s.' % show((pr['head'].get('repo') or {}).get('full_name') or 'that GitHub deleted')


def stage2(gh, labels, head, base):
    """Return (approved, stale) for stage 2 of "Fork PRs": the owner approval of the current head and base.
    An admin review with the state APPROVED for the head, or the ready-for-review label with its approval record, is
    an approval. stale is true if the label has no record for the current head and base, so the label must go."""
    ready, stale = label_state(gh, 'ready-for-review', labels, (head, base))
    return ready or approved(gh, head), stale


def acceptance(gh, config, pr, files, complete, template):
    labels = {x['name'] for x in pr['labels']}
    head, base = pr['head']['sha'], pr['base']['ref']
    fork = from_fork(gh, pr)
    paths = [p for x in files for p in [x['path']] + ([x['previous']] if x['previous'] else [])]
    level1 = classify(config, paths)['level1']
    lines, problems, drop = [], [], []
    if fork:
        lines.append(fork_line(pr) + ' Stage 1 of "Fork PRs" applies.')
        issues = gh.linked_issues()
        accepted = [x for x in issues if x['open'] and x['repo'] == gh.repo and 'accepted' in x['labels']
                    and not blocks(gh, x['number'], 'decision', set(x['labels']))]
        if not any(gh.is_admin((gh.last_labeled(x['number'], 'accepted') or ('', ''))[0] or '') for x in accepted):
            problems.append('Link an open issue that has the label accepted and not the label decision. An admin must add the accepted label.')
        lines_changed = sum(x['lines'] for x in files if not match(x['path'], config['generated']))
        if not complete:
            problems.append('The PR has more files than GitHub lists.')
        elif lines_changed > FORK_LINES:
            problems.append('The PR changes %d lines without generated files. The limit is about %d.' % (lines_changed, FORK_LINES))
        valid, stale = label_state(gh, 'accepted', labels, (head, base))
        if stale:
            drop.append('accepted')
        if (level1 or not complete) and not valid:
            problems.append('The PR changes protected paths. The owner must approve them with the accepted label on the PR.')
        missing = template_errors(template, pr.get('body'))
        if missing:
            problems.append('Fill these sections of the PR template: ' + ', '.join(missing) + '.')
        ready, stale = stage2(gh, labels, head, base)
        if stale:
            drop.append('ready-for-review')
            lines.append('A push after the owner review removes the ready-for-review label.')
        # Stage 2: the owner approves the current head. A review does not start this gate, so the fail text gives the rerun step.
        if not ready:
            problems.append('Stage 2 needs an owner approval of head %s on base %s. The owner reads the diff, then adds the '
                            'ready-for-review label, or approves the PR and runs the failed acceptance job again, for example '
                            'with gh run rerun <run-id> --failed.' % (head[:12], show(base)))
    owner = []
    if level1:
        owner.append('level 1 paths changed: ' + ', '.join(show(x) for x in level1))
    if not complete:
        owner.append('the PR has more files than GitHub lists')
    if blocks(gh, gh.number, 'owner-needed', labels):
        owner.append('the PR has the owner-needed label')
    if owner:
        problems.append('This PR is level 1 (%s). The owner merges this PR with the admin bypass, so auto-merge cannot merge it.' % '; '.join(owner))
    if problems:
        return False, lines + problems, drop
    return True, lines + ['Level 0: no level 1 path, no owner-needed label%s.' % (', and the fork checks and the owner approval pass' if fork else '')], drop


def claude_markers(gh, pr, comments, kind):
    """Return [(head, base, comment)] oldest first for each trusted Claude marker of this kind on the PR, for each base.
    A marker is trusted if no other comment names its run, and its run is trusted."""
    bot, claims = run_claims(comments)
    return [(head, base, item) for item in bot for found, head, base, _, run in CLAUDE_MARKER.findall(item.get('body') or '')
            if found == kind and claims[run] == 1 and trusted_run(gh, pr, run, item)]


def claude_request(gh, pr, comments, changed, kind):
    """The gate job of the Claude review. It runs before the review job, and it has no secret.
    For a fork PR, it needs the stage 2 approval of acceptance. It applies the request rules of the standard: one review
    of each kind for each head and merge base, and at most CLAUDE_CAP reviews of each kind for each PR, unless the
    review-cap-lifted label has a record for the current head and base."""
    labels = {x['name'] for x in pr['labels']}
    head, base = pr['head']['sha'], pr['base']['ref']
    lines, problems = [], []
    if from_fork(gh, pr):
        lines.append(fork_line(pr))
        if not stage2(gh, labels, head, base)[0]:
            problems.append('Stage 2 needs an owner approval of head %s on base %s before a review. The owner reads the diff, '
                            'then adds the ready-for-review label or approves the PR. Then ask for the review again.' % (head[:12], show(base)))
    markers = claude_markers(gh, pr, comments, kind)
    if len(markers) >= CLAUDE_CAP:
        # The owner label lifts the cap for one head and base, with the same record rule as the Codex cap.
        # The gate job has read permissions only, so it does not remove a stale label. cross-review removes it.
        if label_state(gh, CAP_LABEL, labels, (head, base))[0]:
            lines.append('The %s label applies to head %s, so the cap of %d reviews does not apply.' % (CAP_LABEL, head[:12], CLAUDE_CAP))
        else:
            problems.append('The PR has %d trusted Claude %s reviews. The cap is %d for each PR. Examine the approach, then '
                            'report to the owner.' % (len(markers), kind, CLAUDE_CAP))
    current = gh.merge_base(base, head)
    if not current:
        problems.append('The gate cannot get the merge base of head %s and base %s.' % (head[:12], show(base)))
    elif any(h == head and b == current and after(item, changed) for h, b, item in markers):
        problems.append('A trusted Claude %s review of head %s on the current merge base is on the PR. Ask one time for '
                        'each head.' % (kind, head[:12]))
    if problems:
        return False, lines + problems, {}
    # The review job reviews only this head on this base and merge base. Thus the approval binds the reviewed code.
    return True, lines + ['The Claude %s review of head %s can start.' % (kind, head[:12])], {
        'head': head, 'base': base, 'merge_base': current}


def request_kind(event):
    """Return the kind of the Claude request in the comment, or None. The first line decides: see claude_review.request_kind."""
    return claude_request_kind((event.get('comment') or {}).get('body'))


def run(check, gh, event, config, template=''):
    """Return (passed, lines, outputs). This function makes all of its network calls through gh."""
    if check == 'classify':
        config, notes = current_config(gh, config, gh.pr())
        files, complete = gh.files()
        paths = [p for x in files for p in [x['path']] + ([x['previous']] if x['previous'] else [])]
        # Only an edit of governance text is text. If one of these files comes, goes or moves, the project jobs run.
        edits = all(x.get('status') == 'modified' for x in files if {x['path'], x['previous']} & set(GOVERNANCE_TEXT))
        docs = complete and edits and classify(config, paths)['docs_only']
        return True, notes + ['Docs-only change.' if docs else 'The project jobs run.'], {'docs_only': str(docs).lower(), 'code': str(not docs).lower()}
    outputs = {}
    label = (event.get('label') or {}).get('name')
    # Only an admin label makes a record. A label from another user has no record, so the gate removes it.
    sender = (event.get('sender') or {}).get('login') or ''
    if event.get('action') == 'labeled' and label in BIND[check] and sender and gh.is_admin(sender):
        # The labeled event holds the head and base at the time of the label, not at the time of this run.
        old = event['pull_request']
        head, base = old['head']['sha'], old['base']['ref']
        gh.post_comment(record_body(label, head, base))
    comments = gh.comments()
    pr = gh.pr()
    if check == 'claude-review':
        # The gate job has read permissions only, so it never drops a label.
        kind = request_kind(event)
        if kind is None:
            # The workflow starts for each comment that names @claude. Other text passes with no kind, and the other jobs skip.
            return True, ['The comment is not a Claude review request.'], {'kind': ''}
        passed, lines, outputs = claude_request(gh, pr, comments, gh.base_changed_at(), kind)
        return passed, lines, ({**outputs, 'kind': kind} if passed else outputs)
    notes = []
    if check in CONFIG_CHECKS:
        config, notes = current_config(gh, config, pr)
    if check == 'acceptance':
        files, complete = gh.files()
        passed, lines, drop = acceptance(gh, config, pr, files, complete, template)
    else:
        changed = gh.base_changed_at()
        if check == 'cross-review':
            passed, lines, drop = cross_review(gh, pr, comments, changed)
        else:
            files, complete = gh.files()
            paths = [p for x in files for p in [x['path']] + ([x['previous']] if x['previous'] else [])]
            passed, lines, drop, summary = security_review(gh, config, pr, paths, complete, comments, changed, files)
            outputs = {'summary': summary}
    for name in drop:
        gh.remove_label(name)
    return passed, notes + lines, outputs


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('check', choices=CHECKS)
    args = parser.parse_args(argv)
    outputs = {}
    request = ''
    try:
        event = json.loads(Path(os.environ['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'))
        workspace = Path(os.environ.get('GITHUB_WORKSPACE') or '.')
        # The gate job of the Claude review has no checkout, and it reads no project config.
        config = None if args.check == 'claude-review' else load_config(workspace / '.github' / 'gates.json')
        if args.check == 'claude-review':
            issue = event.get('issue') or {}
            if 'comment' not in event or not issue.get('pull_request'):
                raise GateError('The claude-review check runs only for an issue_comment event on a PR.')
            request = request_kind(event) or ''
            gh = GitHub(event['repository']['full_name'], int(issue['number']), os.environ['GITHUB_TOKEN'])
            passed, lines, outputs = run(args.check, gh, event, None)
        elif 'pull_request' not in event:
            if args.check != 'classify':
                raise GateError('The %s check runs only for a pull_request_target event.' % args.check)
            passed, lines, outputs = True, ['No PR: the project jobs run.'], {'docs_only': 'false', 'code': 'true'}
        else:
            template = ''
            if args.check == 'acceptance':
                try:
                    template = (workspace / '.github' / 'pull_request_template.md').read_text(encoding='utf-8')
                except (OSError, UnicodeError) as error:
                    raise GateError('Cannot read the PR template on the base branch: %s' % error)
            gh = GitHub(event['repository']['full_name'], int(event['pull_request']['number']), os.environ['GITHUB_TOKEN'])
            passed, lines, outputs = run(args.check, gh, event, config, template)
            if passed and args.check in COST_CHECKS:
                # The cost line is a record only. A failure to make it does not change the result of the gate.
                try:
                    cost = review_cost(gh, gh.pr(), gh.comments())
                except (OSError, GateError, KeyError, TypeError, ValueError) as error:
                    print('::warning title=%s::No review cost line (%s: %s).' % (COST, type(error).__name__, show(error)))
                else:
                    print('::notice title=%s::%s' % (COST, cost))
                    if os.environ.get('GITHUB_STEP_SUMMARY'):
                        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
                            out.write(cost + '\n')
    except urllib.error.HTTPError as error:
        passed, lines = False, ['The GitHub API gave HTTP %d for %s. The gate fails closed.' % (error.code, show(error.url))]
    except (urllib.error.URLError, OSError) as error:
        passed, lines = False, ['The GitHub API call failed: %s. The gate fails closed.' % show(error)]
    except GateError as error:
        passed, lines = False, [show(error) + ' The gate fails closed.']
    except (KeyError, TypeError, ValueError) as error:
        passed, lines = False, ['The gate got data in an unknown format (%s: %s). The gate fails closed.' % (type(error).__name__, show(error))]
    if args.check == 'claude-review' and not passed:
        # The post job of the Claude review posts this reason. An output value has one line.
        outputs = {'reason': ' '.join(lines).replace('\r', ' ').replace('\n', ' '), 'kind': request}
    if os.environ.get('GITHUB_OUTPUT') and outputs:
        with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as out:
            for key, value in outputs.items():
                out.write('%s=%s\n' % (key, value))
    if os.environ.get('GITHUB_STEP_SUMMARY') and outputs.get('summary'):
        with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
            out.write(markdown(outputs['summary']) + '\n')
    print('\n'.join(lines))
    if outputs.get('summary'):
        print(outputs['summary'])
    if not passed:
        print('::error title=%s::%s' % (args.check, lines[-1]))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
