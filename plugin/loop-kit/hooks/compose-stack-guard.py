#!/usr/bin/env python3
"""compose-stack-guard: Fate's one-stack rule as a PreToolUse hook (OLY-490, parent OLY-486).

Rule (Fate, 2026-11-26): one Docker stack on this machine, project "peritia". No second stack
without a card Fate approved. Broken 3 times on 11-26 (peritia-oly379, peritia-t439,
peritia-t442) and WSL (4 GB) hung 3 times.

Decision, Bash tool only:
  A `docker compose` / `docker-compose` call whose subcommand starts containers (up, run, create,
  start, watch, scale) is ALLOWED only when
    (a) it names the project explicitly as peritia: -p peritia, --project-name peritia,
        --project-name=peritia or -pperitia (every such flag in the call, if repeated), or
    (b) the command carries FATE_STACK_OK=OLY-<n> and Paperclip shows a Fate approval on that
        open card: an approval linked to it with status approved and a deciding user, or a
        non-deleted comment written by a user (not an agent) containing FATE_STACK_OK.
  Everything else is denied: another -p value, a -p built from a variable, no -p at all
  (COMPOSE_PROJECT_NAME, a .env file, a -f file's name: key or the folder name would pick the
  project), and any failure to reach Paperclip for (b).
  A -f override with an explicit -p peritia stays in project peritia, so it is allowed.

The hook never echoes the command. Any exception fails closed through _guardlib.main.
Known bypass (a text guard is a net): a script file that calls compose itself, eval of a
variable, docker run, or a client other than docker. Meaningfully harder by accident, not
unreachable.
"""
import json
import os
import re
import sys
import urllib.error
import urllib.request

try:
    _LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_guardlib.py')
    _g = type(sys)('_guardlib')
    _g.__file__ = _LIB
    with open(_LIB, encoding='utf-8') as _fh:
        exec(compile(_fh.read(), _LIB, 'exec'), _g.__dict__)
except Exception:
    print(json.dumps({'hookSpecificOutput': {
        'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
        'permissionDecisionReason': 'compose-stack-guard could not load its library, so it fails closed.'}}))
    sys.exit(0)

PROJECT = 'peritia'
START_VERBS = {'up', 'run', 'create', 'start', 'watch', 'scale'}
PLAIN_VERBS = {'run', 'create', 'start'}
CARD_RE = re.compile(r'\bFATE_STACK_OK=(OLY-\d{1,6})\b')
MARKER = 'FATE_STACK_OK'
TIMEOUT = 5

# docker global options that take a value (docker --context x compose ...)
DOCKER_OPT_VAL = {'-c', '--context', '-H', '--host', '--config', '-l', '--log-level',
                  '--tlscacert', '--tlscert', '--tlskey'}
# compose global options that take a value
COMPOSE_OPT_VAL = {'-p', '--project-name', '-f', '--file', '--env-file', '--project-directory',
                   '--profile', '--ansi', '--progress', '--parallel', '-c', '--context',
                   '-H', '--host', '--log-level'}

DENY_FIX = ('One stack only (Fate, OLY-486): docker compose up/run/create/start needs -p peritia. '
            'Plain docker run/create/start always needs a Fate card. '
            'A second stack needs FATE_STACK_OK=OLY-<n> on a card Fate approved. '
            'Do not respell the command to pass this guard.')


def compose_calls(cmd, depth=0):
    """Yield (project_values, subcommand) for every compose call found in cmd.

    project_values: list of the literal -p / --project-name values, in order.
    A token that itself holds a command (sh -c '...', bash -lc "...", wsl -- bash -c ...) is
    searched again, two levels deep."""
    for seg in _g.split_segments(cmd):
        toks = _g.tokenize(seg)
        for i, tok in enumerate(toks):
            b = _g.base(tok)
            j = None
            if b == 'docker-compose':
                j = i + 1
            elif b == 'docker':
                k = i + 1
                while k < len(toks) and toks[k].startswith('-'):
                    opt = toks[k].split('=', 1)[0]
                    k += 2 if (opt in DOCKER_OPT_VAL and '=' not in toks[k]) else 1
                if k < len(toks) and toks[k] == 'compose':
                    j = k + 1
                else:
                    # plain containers (scope add, Zeus 15:52): docker run/create/start and
                    # docker container run/create/start always need a Fate card.
                    v = toks[k].lower() if k < len(toks) else ''
                    if v == 'container' and k + 1 < len(toks):
                        v = toks[k + 1].lower()
                    if v in PLAIN_VERBS:
                        yield None, 'docker-' + v
                        continue
            if j is not None:
                yield parse_compose(toks, j)
            elif depth < 2 and re.search(r'\s', tok) and ('compose' in tok or 'docker' in tok):
                yield from compose_calls(tok, depth + 1)


def parse_compose(toks, j):
    projects, sub = [], None
    while j < len(toks):
        t = toks[j]
        if t == '--':
            j += 1
            continue
        if t.startswith('--'):
            name, eq, val = t.partition('=')
            if name == '--project-name':
                if eq:
                    projects.append(val)
                    j += 1
                else:
                    projects.append(toks[j + 1] if j + 1 < len(toks) else '')
                    j += 2
                continue
            j += 1 if (eq or name not in COMPOSE_OPT_VAL) else 2
            continue
        if t.startswith('-') and len(t) > 1:
            if t.startswith('-p'):
                if len(t) > 2:
                    projects.append(t[2:].lstrip('='))
                    j += 1
                else:
                    projects.append(toks[j + 1] if j + 1 < len(toks) else '')
                    j += 2
                continue
            j += 2 if t in COMPOSE_OPT_VAL else 1
            continue
        sub = t.lower()
        break
    return projects, sub


def http_json(base, path, key):
    req = urllib.request.Request(base.rstrip('/') + path,
                                 headers={'Authorization': 'Bearer ' + key, 'Accept': 'application/json'})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read(2_000_000).decode('utf-8'))


def fate_approved(card):
    """(True, '') when Paperclip shows a Fate approval on the open card, else (False, why)."""
    base = os.environ.get('PAPERCLIP_API_URL') or 'http://127.0.0.1:3100'
    key = os.environ.get('PAPERCLIP_API_KEY') or ''
    if not key:
        return False, 'no Paperclip key in this session, so card %s cannot be checked' % card
    if not re.match(r'^https?://(127\.0\.0\.1|localhost)(:\d+)?/?$', base):
        return False, 'PAPERCLIP_API_URL is not the local Paperclip, so the card is not checked'
    try:
        issue = http_json(base, '/api/issues/%s' % card, key)
        if not isinstance(issue, dict) or issue.get('identifier') != card:
            return False, 'card %s not found in Paperclip' % card
        if issue.get('status') in ('done', 'cancelled'):
            return False, 'card %s is closed, its approval no longer stands' % card
        approvals = http_json(base, '/api/issues/%s/approvals' % card, key)
        for a in approvals if isinstance(approvals, list) else []:
            if a.get('status') == 'approved' and a.get('decidedByUserId'):
                return True, ''
        comments = http_json(base, '/api/issues/%s/comments' % card, key)
        for c in comments if isinstance(comments, list) else []:
            if (c.get('authorUserId') and not c.get('authorAgentId') and not c.get('deletedAt')
                    and MARKER in (c.get('body') or '')):
                return True, ''
    except urllib.error.HTTPError as exc:
        return False, 'Paperclip answered HTTP %d for card %s' % (exc.code, card)
    except (OSError, ValueError, urllib.error.URLError):
        return False, 'Paperclip could not be reached to check card %s' % card
    return False, 'card %s carries no Fate approval (approved approval, or a comment by Fate with %s)' % (card, MARKER)


def run_pretool():
    d = json.load(sys.stdin)
    if d.get('tool_name') != 'Bash':
        sys.exit(0)
    cmd = (d.get('tool_input') or {}).get('command', '') or ''
    if not isinstance(cmd, str):
        raise TypeError('command is not a string')
    low = cmd.lower()
    if 'compose' not in low and 'docker' not in low:
        sys.exit(0)
    bad = []
    for projects, sub in compose_calls(cmd):
        if projects is None:
            bad.append(sub)
            continue
        if sub not in START_VERBS:
            continue
        if projects and all(p == PROJECT for p in projects):
            continue
        bad.append(sub)
    if not bad:
        sys.exit(0)
    m = CARD_RE.search(cmd)
    if not m:
        _g.out('deny', DENY_FIX)
    ok, why = fate_approved(m.group(1))
    if ok:
        sys.exit(0)
    _g.out('deny', DENY_FIX + ' Card check: ' + why + '.')


if __name__ == '__main__':
    _g.main(run_pretool, 'compose-stack-guard hit an unexpected error (including malformed input), so it fails closed.')
