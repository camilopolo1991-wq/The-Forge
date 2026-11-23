"""OLY-244 guard tests: WebFetch scoped to one agent and one domain. Each case runs the guard file as a
real hook call (JSON on stdin, decision on stdout), with PAPERCLIP_AGENT_ID set as Paperclip sets it for
a run. allow = the hook printed no deny decision. Usage: python test_guard_oly244.py <guard.py> [...]
Exit 1 when any case on the LAST guard named fails. Use --flip to invert every expectation, a control
that must exit 1 (proves the harness can fail)."""
import json
import os
import subprocess
import sys

IRIS = 'c98966f0-39bb-445c-9f1a-69890008aa18'
OTHER = '639a2370-7e54-4d03-a15b-c25150b8802b'   # Hephaestus, a real agent without a WebFetch grant
SFC = 'https://www.superfinanciera.gov.co/inicio/tasas-de-interes-75228'

WF = lambda url: {'tool_name': 'WebFetch', 'tool_input': {'url': url, 'prompt': 'read the usury rate'}}

CASES = [
    # (label, agent id or None, payload, expected)
    ('allowed host', IRIS, WF('https://superfinanciera.gov.co/'), 'allow'),
    ('allowed subdomain www', IRIS, WF(SFC), 'allow'),
    ('allowed deeper subdomain, pdf', IRIS, WF('https://docs.superfinanciera.gov.co/r/1234.pdf'), 'allow'),
    ('host upper case, trailing dot', IRIS, WF('https://WWW.SuperFinanciera.gov.co./x'), 'allow'),
    ('explicit port 443', IRIS, WF('https://www.superfinanciera.gov.co:443/x'), 'allow'),
    ('look-alike suffix', IRIS, WF('https://superfinanciera.gov.co.evil.com/'), 'deny'),
    ('look-alike prefix', IRIS, WF('https://xsuperfinanciera.gov.co/'), 'deny'),
    ('look-alike hyphen', IRIS, WF('https://superfinanciera-gov.co/'), 'deny'),
    ('domain in query only', IRIS, WF('https://evil.com/?superfinanciera.gov.co'), 'deny'),
    ('domain in path only', IRIS, WF('https://evil.com/superfinanciera.gov.co'), 'deny'),
    ('domain in fragment only', IRIS, WF('https://evil.com#superfinanciera.gov.co'), 'deny'),
    ('userinfo trick', IRIS, WF('https://superfinanciera.gov.co@evil.com/'), 'deny'),
    ('percent-encoded userinfo in host', IRIS, WF('https://evil.com%40www.superfinanciera.gov.co/'), 'deny'),
    ('percent-encoded dot in host', IRIS, WF('https://www.superfinanciera.gov.co%2eevil.com/'), 'deny'),
    ('non-ascii look-alike host', IRIS, WF('https://www.superfinanc\u0131era.gov.co/'), 'deny'),
    ('userinfo on allowed host', IRIS, WF('https://reader@www.superfinanciera.gov.co/'), 'deny'),
    ('backslash trick', IRIS, WF('https://evil.com\\@www.superfinanciera.gov.co/'), 'deny'),
    ('http, not https', IRIS, WF('http://www.superfinanciera.gov.co/'), 'deny'),
    ('other port', IRIS, WF('https://www.superfinanciera.gov.co:8443/'), 'deny'),
    ('other site', IRIS, WF('https://www.banrep.gov.co/'), 'deny'),
    ('malformed: no scheme', IRIS, WF('www.superfinanciera.gov.co/x'), 'deny'),
    ('malformed: no slashes', IRIS, WF('https:superfinanciera.gov.co'), 'deny'),
    ('malformed: bad port', IRIS, WF('https://www.superfinanciera.gov.co:99999/'), 'deny'),
    ('malformed: bad ipv6', IRIS, WF('https://[superfinanciera.gov.co/'), 'deny'),
    ('malformed: space', IRIS, WF('https://www.superfinanciera.gov.co /x'), 'deny'),
    ('malformed: newline', IRIS, WF('https://evil.com\n.superfinanciera.gov.co/'), 'deny'),
    ('malformed: empty', IRIS, WF(''), 'deny'),
    ('malformed: not a string', IRIS, {'tool_name': 'WebFetch', 'tool_input': {'url': ['https://superfinanciera.gov.co/']}}, 'deny'),
    ('malformed: url missing', IRIS, {'tool_name': 'WebFetch', 'tool_input': {}}, 'deny'),
    ('other agent, allowed host', OTHER, WF(SFC), 'deny'),
    ('no agent id, allowed host', None, WF(SFC), 'deny'),
    ('empty agent id, allowed host', '', WF(SFC), 'deny'),
    ('other tool: WebSearch as Iris', IRIS, {'tool_name': 'WebSearch', 'tool_input': {'query': 'site:superfinanciera.gov.co usura'}}, 'deny'),
    ('other tool: WebSearch, no agent', None, {'tool_name': 'WebSearch', 'tool_input': {'query': 'x'}}, 'deny'),
    ('unchanged: Read still passes', OTHER, {'tool_name': 'Read', 'tool_input': {'file_path': '/home/x/notes.txt'}}, 'allow'),
    ('unchanged: unknown tool fails closed', IRIS, {'tool_name': 'FetchEverything', 'tool_input': {'url': SFC}}, 'deny'),
]


def decide(guard, agent, payload):
    env = {k: v for k, v in os.environ.items() if k != 'PAPERCLIP_AGENT_ID'}
    if agent is not None:
        env['PAPERCLIP_AGENT_ID'] = agent
    r = subprocess.run([sys.executable, '-I', guard], input=json.dumps(payload), env=env,
                       capture_output=True, text=True, timeout=30)
    out = r.stdout.strip()
    if r.returncode != 0:
        return 'error'
    if not out:
        return 'allow'
    d = json.loads(out).get('hookSpecificOutput', {}).get('permissionDecision')
    return 'deny' if d == 'deny' else 'allow'


def main(argv):
    flip = '--flip' in argv
    guards = [a for a in argv if a != '--flip']
    fails = 0
    for g in guards:
        name = g.replace('\\', '/').rsplit('/', 1)[-1]
        fails = 0
        for label, agent, payload, exp in CASES:
            if flip:
                exp = 'deny' if exp == 'allow' else 'allow'
            got = decide(g, agent, payload)
            ok = got == exp
            fails += not ok
            print('%-20s %s exp=%-5s got=%-5s %s' % (name, 'PASS' if ok else 'FAIL', exp, got, label))
        print('%s: %d of %d PASS%s' % (name, len(CASES) - fails, len(CASES), ' (flipped control)' if flip else ''))
    return 1 if fails else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
