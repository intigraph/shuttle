"""Required attribution for new governed publication; never synthesize identities."""
import os
import platform
import stat
from . import definition_record as dr


def token():
    path = os.environ.get('SHUTTLE_DEFINITIONS_TOKEN_FILE')
    if not path:
        raise dr.DefinitionRefused('publication requires its separately issued scoped credential file')
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            meta = os.fstat(fd)
            if not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_uid != os.getuid():
                raise dr.DefinitionRefused('scoped credential must be private, regular and owned')
            data = os.read(fd, 4097)
        finally:
            os.close(fd)
        value = data.decode().strip()
        if len(data) > 4096 or not value or any(ord(c)<33 or ord(c)>126 for c in value):
            raise dr.DefinitionRefused('scoped credential is empty or malformed')
        return value
    except (OSError, UnicodeError) as exc:
        raise dr.DefinitionRefused('scoped publication credential unavailable') from exc


def headers(actor):
    harness = os.environ.get('QUIPU_HARNESS')
    if not harness:
        harness = 'claude' if os.environ.get('CLAUDECODE') == '1' else 'codex' if os.environ.get('CODEX_HOME') else None
    session = os.environ.get('QUIPU_SESSION')
    if not session and harness == 'codex':
        session = os.environ.get('CODEX_SESSION_ID') or os.environ.get('CODEX_THREAD_ID')
    if not session and harness == 'claude':
        session = os.environ.get('CLAUDE_CODE_SESSION_ID')
    fields = {'Agent': os.environ.get('QUIPU_AGENT') or os.environ.get('SHANTY_AGENT'),
              'Harness': harness, 'Model': os.environ.get('QUIPU_MODEL') or os.environ.get('SHANTY_MODEL'),
              'Session': session, 'Host': os.environ.get('QUIPU_HOST') or platform.node()}
    if any(not isinstance(v, str) or not v.strip() or any(ord(c)<32 or ord(c)>126 for c in v)
           for v in fields.values()):
        raise dr.DefinitionRefused('publication structured provenance incomplete or unsafe')
    if fields['Agent'] != actor:
        raise dr.DefinitionRefused('publishing agent differs from actual declared context')
    return {'Authorization':'Bearer '+token(), 'X-Quipu-Client':'shuttle', 'X-Quipu-Purpose':'INGEST',
            **{'X-Quipu-'+k:v for k,v in fields.items()}}
