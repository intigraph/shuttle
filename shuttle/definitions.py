"""Quipu definition registry: complete records, immutable digests, no file fallback.

A name/version address has one JSON value. A digest address holds the same
value. We verify both: concurrent conflicting publications become an explicit
ambiguity, never a silently selected winner. Server-side CAS is phase two.
"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import quote

from . import definition_record as dr, quipu_client as qc, publication, model

RDF_VALUE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#value'
DEFINITION = 'https://w3id.org/intigraph/quechua/ns#WorkflowDefinition'
DEFAULT_GRAPH = 'urn:shuttle:definitions'
AGENT_TYPE = 'http://aegis.gastown.local/ontology/AgentType'


def graph() -> str:
    value = os.environ.get('SHUTTLE_DEFINITIONS_GRAPH', DEFAULT_GRAPH)
    if not dr._iri(value):
        raise dr.DefinitionRefused('unsafe definition graph IRI')
    return value


def address(name: str, version: str) -> str:
    for value in (name, version):
        if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', value):
            raise dr.DefinitionRefused('unsafe definition name/version')
    return f'urn:shuttle:definition:{quote(name, safe="")}:{quote(version, safe="")}'


def content_address(digest: str) -> str:
    return 'urn:shuttle:definition:sha256:' + dr.checked_digest(digest)


def _read(iri: str) -> dict | None:
    result = qc.query(f'SELECT ?record WHERE {{ <{iri}> a <{DEFINITION}> ; '
                      f'<{RDF_VALUE}> ?record }} LIMIT 2', graph=graph())
    if (not isinstance(result, dict) or result.get('error') or result.get('truncated') is not False
            or not isinstance(result.get('rows'), list)):
        raise dr.DefinitionUnknown('definition query completeness UNKNOWN')
    rows = result['rows']
    if not rows:
        return None
    if len(rows) != 1 or not isinstance(rows[0], dict) or not isinstance(rows[0].get('record'), str):
        raise dr.DefinitionRefused('definition record is ambiguous or malformed')
    raw = dr.decode(rows[0]['record'])
    dr.canonical(raw)
    return raw


def check_performers(raw: dict) -> None:
    """Require known AgentTypes in ROOT; this grants no execution authority.

    Unknown/incomplete reads refuse. Legacy definitions need no extra query.
    """
    # Validate at the interpolation boundary even for callers with stored JSON.
    performers = {model._parse_performer(raw['name'], t) for t in raw['transitions']}
    for performer in sorted(p for p in performers if p is not None):
        result = qc.query(f'SELECT ?known WHERE {{ <{performer}> a <{AGENT_TYPE}> . '
                          'BIND("AgentType" AS ?known) } LIMIT 2')
        unproven = f'performer {performer!r} is not a proven AgentType in ROOT'
        if (not isinstance(result, dict) or result.get('error')
                or result.get('truncated') is not False):
            raise dr.DefinitionUnknown(unproven)
        if result.get('rows') != [{'known': 'AgentType'}]:
            raise dr.DefinitionRefused(unproven)


def resolve(name: str, version: str, expected: str | None = None) -> dict:
    named = _read(address(name, version))
    if named is None:
        raise dr.DefinitionRefused('published definition not found')
    if (named['name'], named['version']) != (name, version):
        raise dr.DefinitionRefused('published definition identity mismatch')
    actual = dr.digest(named)
    if expected is not None and actual != dr.checked_digest(expected):
        raise dr.DefinitionRefused('definition content changed: pinned digest mismatch')
    stored = _read(content_address(actual))
    if stored is None or dr.canonical(stored) != dr.canonical(named):
        raise dr.DefinitionRefused('definition digest record is missing or changed')
    check_performers(named)
    return named


def turtle(raw: dict) -> str:
    text = dr.canonical(raw)
    literal = json.dumps(text, ensure_ascii=True)
    return '\n'.join(f'<{iri}> a <{DEFINITION}> ; <{RDF_VALUE}> {literal} .'
                     for iri in (address(raw['name'], raw['version']), content_address(dr.digest(raw))))


def publish(raw: dict, *, at: str, actor: str) -> str:
    text = dr.canonical(raw)
    check_performers(raw)
    headers = publication.headers(actor)
    digest = dr.digest(raw)
    named = _read(address(raw['name'], raw['version']))
    if named is not None:
        if dr.canonical(named) != text:
            raise dr.DefinitionRefused('name/version already published with different content')
        resolve(raw['name'], raw['version'], digest)
        return digest
    stored = _read(content_address(digest))
    if stored is not None and dr.canonical(stored) != text:
        raise dr.DefinitionRefused('digest address already contains different content')
    # The graph must already be admitted by its deployment. Never bootstrap it.
    result = qc.post('/knot', {'graph': graph(), 'turtle': turtle(raw),
                              'timestamp': at, 'actor': actor}, headers=headers)
    if result.get('conforms') is not True or type(result.get('tx_id')) is not int:
        raise dr.DefinitionRefused('publication receipt unproven; read back before any retry')
    resolve(raw['name'], raw['version'], digest)
    return digest
