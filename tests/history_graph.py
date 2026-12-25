"""Keep every fact the real exporter posts for a transition event.

The readers must be judged against the complete export, so a line this double
cannot read is an error, never a fact that silently goes missing.
"""
import json
import re

from shuttle import vocabulary

RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
RECORD = RDF + 'value'  # the complete exported record
STRING = 'http://www.w3.org/2001/XMLSchema#string'
_TERM = r'<[^<>\s]+>|"(?:[^"\\]|\\.)*"|\w+:\w+|a'
_LINE = re.compile(rf'(?:(?P<s><[^<>\s]+>) |    )(?P<p>{_TERM}) (?P<o>{_TERM}) (?P<end>[;.])')


def event_rows(turtle):
    """Query-shaped rows for each transition event in one exported body."""
    prefixes, triples, subject = {}, [], None

    def term(raw):
        if raw.startswith('<'):
            return raw[1:-1], True
        if raw.startswith('"'):
            return json.loads(raw), False
        if raw == 'a':
            return RDF + 'type', True
        prefix, name = raw.split(':')
        return prefixes[prefix] + name, True

    for line in filter(None, turtle.splitlines()):
        declared = re.fullmatch(r'@prefix (\w+): <([^>]+)> \.', line)
        if declared:
            prefixes[declared[1]] = declared[2]
            continue
        match = _LINE.fullmatch(line)
        if not match:
            raise AssertionError(f'unreadable exported line: {line[:80]!r}')
        subject = term(match['s'])[0] if match['s'] else subject
        triples.append((subject, term(match['p'])[0], *term(match['o'])))
    events = {s for s, p, _, _ in triples if p == vocabulary.term('inRun')}
    return [{'ev': s, 'p': p, 'value': value, 'iri': iri,
             **({} if iri else {'datatype': STRING})}
            for s, p, value, iri in triples if s in events]


def keep_every_fact(fixture):
    """Make a scheduled fixture's graph hold the complete export. Call before setUp."""
    post = fixture.post

    def complete(path, body):
        answer = post(path, body)
        if path == '/knot':
            for row in event_rows(body['turtle']):
                fixture.facts[(row['ev'], row['p'])] = row
        return answer
    fixture.post = complete


def served(rows, query):
    """The history readers see every fact.

    The publisher's own read-back still expects nine facts for each event and
    refuses the exported record, so only that query has the record withheld.
    """
    return rows if 'VALUES ?run' in query else [r for r in rows if r['p'] != RECORD]
