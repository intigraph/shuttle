"""Every fact in the exporter's Turtle, for in-memory graph doubles.

The parser reads the Turtle subset the exporter emits and refuses anything
else, so a predicate can never vanish unnoticed between an export and the
read-back a test judges.
"""
import json
import re

RDF = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#'
RECORD = RDF + 'value'  # the complete exported record
_TOKEN = re.compile(r'''\s*(?:(?P<iri><[^<>"{}|^`\\\s]*>)|(?P<text>"(?:[^"\\\n]|\\.)*")
                        |(?P<word>@prefix|[A-Za-z]\w*:\w*|a\b)|(?P<mark>[;.]))''', re.X)


def parse(turtle):
    """The exporter's Turtle as {(subject, predicate, value, is_iri)}."""
    tokens, at = [], 0
    text = turtle.rstrip()
    while at < len(text):
        match = _TOKEN.match(text, at)
        if not match:
            raise AssertionError(f'fixture cannot read Turtle at {text[at:at + 60]!r}')
        tokens.append((match.lastgroup, match.group(match.lastgroup)))
        at = match.end()
    prefixes, facts = {}, set()

    def node(token):
        kind, raw = token
        if kind == 'iri':
            return raw[1:-1], True
        if kind == 'text':
            return json.loads(raw), False
        if token == ('word', 'a'):
            return RDF + 'type', True
        if kind == 'word' and raw != '@prefix':
            prefix, name = raw.split(':')
            return prefixes[prefix] + name, True
        raise AssertionError(f'fixture expected a term, got {raw!r}')

    stream = iter(tokens)
    for token in stream:
        if token == ('word', '@prefix'):
            name, target, end = next(stream), next(stream), next(stream)
            assert target[0] == 'iri' and end == ('mark', '.'), 'malformed prefix'
            prefixes[name[1].rstrip(':')] = target[1][1:-1]
            continue
        subject, mark = node(token)[0], ('mark', ';')
        while mark == ('mark', ';'):
            predicate, value, mark = node(next(stream))[0], node(next(stream)), next(stream)
            facts.add((subject, predicate, *value))
        assert mark == ('mark', '.'), f'unterminated statement at {mark!r}'
    return facts

