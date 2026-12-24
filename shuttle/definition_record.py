"""Canonical phase-one definitions and run pins; no store, clock or keys.

The digest covers the entire author-supplied JSON object, including extension
fields. Log timestamps and publication receipts are outside that object.
Cryptographic binding of these records is phase two, not a property of v1.
"""
from __future__ import annotations

import hashlib
import json
import re
from urllib.parse import urlsplit

from . import model

MAX_DEFINITION_BYTES = 128 * 1024
MAX_PARAMETERS = 64


class DefinitionRefused(model.WorkflowError):
    """An absent, ambiguous or changed definition cannot advance a run."""


class DefinitionUnknown(DefinitionRefused):
    """The registry's answer was incomplete: evidence of nothing, about no record."""


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DefinitionRefused('duplicate JSON member in definition or parameters')
        result[key] = value
    return result


def decode(raw: str) -> dict:
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > MAX_DEFINITION_BYTES:
        raise DefinitionRefused('definition exceeds the bounded JSON size')
    try:
        value = json.loads(raw, object_pairs_hook=_pairs,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (ValueError, RecursionError) as exc:
        raise DefinitionRefused('definition is not unambiguous finite JSON') from exc
    if not isinstance(value, dict):
        raise DefinitionRefused('definition must be a JSON object')
    return value


def canonical(raw: dict) -> str:
    if not isinstance(raw, dict):
        raise DefinitionRefused('definition must be a JSON object')
    try:
        text = json.dumps(raw, sort_keys=True, separators=(',', ':'), ensure_ascii=True,
                          allow_nan=False)
        value = decode(text)
        model.parse_definition(value)
    except (ValueError, TypeError, RecursionError) as exc:
        raise DefinitionRefused('definition is not valid finite workflow JSON') from exc
    for key in ('name', 'version'):
        if not isinstance(value.get(key), str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}', value[key]):
            raise DefinitionRefused(f'published definition needs a safe string {key}')
    declarations = value.get('parameters', {})
    if (not isinstance(declarations, dict) or len(declarations) > MAX_PARAMETERS
            or any(not isinstance(k, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', k)
                   or not isinstance(v, str) or not _iri(v) for k, v in declarations.items())):
        raise DefinitionRefused('parameter declarations must map safe names to class IRIs')
    return text


def digest(raw: dict) -> str:
    return hashlib.sha256(canonical(raw).encode('ascii')).hexdigest()


def checked_digest(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise DefinitionRefused('definition digest must be 64 lowercase hexadecimal characters')
    return value


def _iri(value) -> bool:
    if not isinstance(value, str) or len(value) > 2048 or re.search(r'[\s<>"{}|^`\\]', value):
        return False
    try:
        parsed = urlsplit(value)
        return bool(parsed.scheme and (parsed.netloc or parsed.path))
    except ValueError:
        return False


def parameters(raw: dict, supplied: dict) -> dict:
    declared = raw.get('parameters', {})
    if not isinstance(supplied, dict) or set(supplied) != set(declared):
        raise DefinitionRefused('run parameters must exactly match the definition declarations')
    if any(not _iri(v) for v in supplied.values()):
        raise DefinitionRefused('run parameter values must be absolute entity IRIs')
    return dict(supplied)


def pin(raw: dict, expected: str, supplied: dict) -> dict:
    checked_digest(expected)
    if digest(raw) != expected:
        raise DefinitionRefused('definition content changed: pinned digest mismatch')
    return {'definition': raw['name'], 'definition_version': raw['version'],
            'definition_digest': expected, 'parameters': parameters(raw, supplied)}
