"""W8 on-demand connector bridge. No credentials, network calls or private IDs.

The ChatGPT executor calls Drive tools between prepare/authorize/verify steps.
A READY request is not a persistence receipt. Same-resource writes must be
serialized by the caller; source rechecking is not a distributed atomic lock.
"""
from dataclasses import dataclass
from pathlib import Path
import hashlib
import json
import fcntl
import os
from stat import S_ISREG
from tempfile import TemporaryDirectory
import re
import secrets
import sqlite3

ACCOUNTS = frozenset(('MOU', 'JO', 'AR', 'LI'))
LIMIT = 64 * 1024 * 1024


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@dataclass(frozen=True)
class Binding:
    account: str
    client_id: str
    file_id: str
    family_alias: str

    def __post_init__(self):
        if self.account not in ACCOUNTS or not self.client_id.startswith('fam_') or len(self.client_id) != 36:
            raise ValueError('INVALID_FAMILY_BINDING')
        if not self.file_id or not self.family_alias:
            raise ValueError('INCOMPLETE_FAMILY_BINDING')


def inspect(path, binding):
    p = Path(path).resolve(strict=True)
    if not p.is_file() or p.stat().st_size > LIMIT:
        raise ValueError('INVALID_DATABASE_FILE')
    # Never upload only the main DB while committed data remains in WAL.
    for suffix in ('-wal', '-journal'):
        sidecar = Path(str(p) + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError('UNSEALED_SQLITE_SIDECAR')
    with p.open('rb') as stream:
        header = stream.read(16)
    if header != b'SQLite format 3\0':
        raise ValueError('INVALID_SQLITE_HEADER')
    with sqlite3.connect(p.as_uri() + '?mode=ro', uri=True) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('INTEGRITY_FAILED')
        if db.execute('PRAGMA foreign_key_check').fetchall():
            raise ValueError('FOREIGN_KEYS_FAILED')
        rows = db.execute('SELECT client_id,family_alias FROM family_member_identity').fetchall()
        if rows != [(binding.client_id, binding.family_alias)]:
            raise PermissionError('FAMILY_IDENTITY_MISMATCH')
    return {'path': str(p), 'sha256': digest(p), 'size': p.stat().st_size}


def seal_working_copy(source, destination):
    """SQLite backup API includes committed WAL; caller must close its writer first.

    Destination is a NEW snapshot. This never modifies or copies over source.
    """
    src, dst = Path(source).resolve(strict=True), Path(destination).resolve()
    if dst.exists() or src == dst:
        raise ValueError('NEW_SEALED_DESTINATION_REQUIRED')
    dst.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(src.as_uri() + '?mode=ro', uri=True) as a:
        with sqlite3.connect(dst) as b:
            a.backup(b)
            b.execute('PRAGMA journal_mode=DELETE')
    return str(dst)


class OnDemandWriteback:
    def __init__(self, binding, require_login):
        self.binding, self.require_login = binding, require_login
        if not callable(require_login):
            raise TypeError('LOGIN_GUARD_REQUIRED')

    def _admit(self):
        account = self.require_login()
        if not isinstance(account, str) or account.upper() != self.binding.account:
            raise PermissionError('FAMILY_PROJECT_ACCOUNT_MISMATCH')

    def prepare(self, original, candidate):
        self._admit()
        before, after = inspect(original, self.binding), inspect(candidate, self.binding)
        return {'status': 'STAGED_NOT_PERSISTED', 'account': self.binding.account,
                'client_id': self.binding.client_id, 'file_id': self.binding.file_id,
                'source': before, 'candidate': after}

    def _plan(self, plan):
        self._admit()
        if (plan['account'], plan['client_id'], plan['file_id']) != (
                self.binding.account, self.binding.client_id, self.binding.file_id):
            raise PermissionError('PLAN_BINDING_MISMATCH')
        for part in ('source', 'candidate'):
            current = inspect(plan[part]['path'], self.binding)
            if current != plan[part]:
                raise ValueError('LOCAL_FILE_CHANGED')

    def docs_writeback(self, staged, document_id, *, checks=()):
        """Bind a staged menu result, including the original 03 receipt format."""
        if staged.get('status') == 'DB_WRITEBACK_REQUIRED' and 'result' in staged:
            staged = staged['result']
        status = staged.get('status')
        review = (status == 'DB_WRITEBACK_REQUIRED' and staged.get('operation') in
                  ('save_holdings_review', 'adopt_holdings_review'))
        if status != 'STAGED_NOT_PERSISTED' and not review:
            raise ValueError('DOCS_WRITEBACK_REQUIRES_STAGED_RESULT')
        plan = dict(staged['writeback_plan'])
        self._plan(plan)
        mode = plan.get('writeback_mode')
        if mode == 'DOCS_SERIALIZED' and plan.get('writeback_document_id') != document_id:
            raise PermissionError('WRONG_WRITEBACK_DOCUMENT')
        if mode not in (None, 'DOCS_SERIALIZED'):
            raise ValueError('INCOMPATIBLE_STAGED_WRITEBACK_MODE')
        plan.update(writeback_mode='DOCS_SERIALIZED', writeback_document_id=document_id)
        readback_checks = [*staged.get('readback_checks', ()), *checks]
        key = staged.get('receipt_key')
        if key is not None:
            if (key['client_id'], key['file_id'], key['operation'], key['request_id']) != (
                    self.binding.client_id, self.binding.file_id, staged['operation'], staged['request_id']):
                raise PermissionError('RECEIPT_BINDING_MISMATCH')
            sql = 'SELECT fingerprint,result FROM _family_io_receipts WHERE subject=? AND request_id=?'
            params = ('account:' + self.binding.account, key['request_id'])
            with sqlite3.connect(Path(plan['candidate']['path']).as_uri() + '?mode=ro', uri=True) as db:
                row = db.execute(sql, params).fetchone()
            if row is None or row[0] != key['fingerprint'] or json.loads(row[1]) != staged['business_result']:
                raise ValueError('MUTATION_RECEIPT_MISMATCH')
            readback_checks.append((sql, params, [row]))
        if staged.get('operation') == 'update_life_stage':
            details = staged['business_result']
            stage = details['stage']
            if stage['client_id'] != self.binding.client_id or stage['field_key'] != 'life_stage':
                raise PermissionError('LIFE_STAGE_BINDING_MISMATCH')
            sql = ("SELECT value_text, updated_at_utc FROM personal_profile_attribute "
                   "WHERE client_id=? AND field_key='life_stage' AND value_state='KNOWN'")
            readback_checks.append((sql, (self.binding.client_id,), [(stage['code'], stage['updated_at_utc'])]))
            plan['life_stage_result'] = {'stage': stage, 'change': details['change']}
        return DocsWriteback(self, plan, readback_checks, document_id)

    def authorize_update(self, plan, fresh_remote, backup_remote, backup_file_id,
                         *, candidate_file_uri=None, local_upload_supported=False):
        """Check the source backup and bind the actual connector artifact.

        Current Work tools host-upload absolute local paths. Enable that route
        only after the executor verifies its active tool schema and transport.
        Older executors may still supply a current-turn sediment reference.
        This check remains a preflight, not a distributed compare-and-swap.
        """
        self._plan(plan)
        if plan.get('writeback_mode') == 'DOCS_SERIALIZED':
            return {'status': 'SHARED_DOCS_WRITER_REQUIRED'}
        if plan.get('writeback_mode') == 'SERIALIZED_REVIEW':
            return {'status': 'SHARED_REVIEW_WRITER_REQUIRED'}
        if plan.get('writeback_mode') == 'SERIALIZED_MUTATION':
            return {'status': 'SHARED_DB_WRITER_REQUIRED'}
        return self._connector_update(plan, fresh_remote, backup_remote, backup_file_id,
                                      candidate_file_uri, local_upload_supported)

    def _connector_update(self, plan, fresh_remote, backup_remote, backup_file_id,
                          candidate_file_uri, local_upload_supported):
        if not backup_file_id or backup_file_id == self.binding.file_id:
            raise ValueError('DISTINCT_REMOTE_BACKUP_REQUIRED')
        for path in (fresh_remote, backup_remote):
            if inspect(path, self.binding)['sha256'] != plan['source']['sha256']:
                raise RuntimeError('STALE_SOURCE_OR_BACKUP_MISMATCH')
        if candidate_file_uri is None:
            return {'status': 'CONNECTOR_FILE_REFERENCE_REQUIRED',
                    'backup_file_id': backup_file_id,
                    'candidate_sha256': plan['candidate']['sha256'],
                    'candidate_size': plan['candidate']['size'],
                    'trade_authorization': 'NONE'}
        local = (local_upload_supported is True
                 and isinstance(candidate_file_uri, str)
                 and Path(candidate_file_uri).is_absolute()
                 and candidate_file_uri == plan['candidate']['path'])
        registered = (isinstance(candidate_file_uri, str)
                      and re.fullmatch(r'sediment://file_[A-Za-z0-9_-]+',
                                       candidate_file_uri))
        if not (local or registered):
            raise ValueError('VALID_CONNECTOR_FILE_URI_REQUIRED')
        return {'status': 'READY_NOT_PERSISTED',
                'backup_file_id': backup_file_id,
                'candidate_sha256': plan['candidate']['sha256'],
                'update_file_args': {'fileId': self.binding.file_id,
                    'file_uri': candidate_file_uri,
                    'mime_type': 'application/vnd.sqlite3'}}

    def commit_review(self, plan, backend, lock_dir, checks):
        if plan.get('writeback_mode') != 'SERIALIZED_REVIEW':
            raise ValueError('SERIALIZED_REVIEW_PLAN_REQUIRED')
        return self.commit_shared(plan, backend, lock_dir, checks)

    def commit_shared(self, plan, backend, lock_dir, checks):
        """Commit a staged operation using the same lock for all writes to its file.

        Lock storage must be the same trusted private directory used by all
        writers for this file. The backend must freshly read the supplied ID.
        A connector with only naked file updates cannot be used as another writer.
        """
        self._plan(plan)
        if plan.get('writeback_mode') not in ('SERIALIZED_REVIEW', 'SERIALIZED_MUTATION') or not checks:
            raise ValueError('SERIALIZED_WRITEBACK_PLAN_AND_CHECKS_REQUIRED')
        folder = Path(lock_dir)
        if folder.is_symlink() or not folder.is_dir() or folder.stat().st_mode & 0o077:
            raise PermissionError('PRIVATE_SHARED_WRITER_DIRECTORY_REQUIRED')
        file_id = self.binding.file_id
        key = hashlib.sha256(file_id.encode()).hexdigest() + '.lock'
        fd = os.open(folder / key, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'a+b') as lock, TemporaryDirectory(prefix='family-review-commit-') as work:
            if not S_ISREG(os.fstat(lock.fileno()).st_mode):
                raise PermissionError('INVALID_SHARED_WRITER_LOCK')
            fcntl.flock(lock, fcntl.LOCK_EX)
            self._plan(plan)
            return self._commit_locked(plan, backend, Path(work), checks)

    def _commit_locked(self, plan, backend, work, checks):
        file_id = self.binding.file_id
        context = {'file_id': file_id, 'client_id': self.binding.client_id}
        stage = 'READ_SOURCE'
        backup_id = None
        try:
            original = backend.read(file_id)
            remote = work / 'readback.db'
            remote.write_bytes(original)
            actual = inspect(remote, self.binding)['sha256']
            if actual == plan['candidate']['sha256']:
                stage = 'VERIFY_READBACK'
                return {**self.verify_readback(plan, remote, file_id, checks), 'recovered': True}
            if actual != plan['source']['sha256']:
                return {**context, 'status': 'REVIEW_WRITEBACK_CONFLICT', 'stage': stage}
            stage = 'BACKUP'
            copied_id = backend.backup(file_id)
            if not copied_id or copied_id == file_id:
                raise RuntimeError('DISTINCT_REMOTE_BACKUP_REQUIRED')
            proof = backend.backup_info(copied_id)
            if (proof['source_id'] != file_id or proof['sha256'] != actual
                    or backend.read(copied_id) != original):
                raise RuntimeError('STALE_SOURCE_OR_BACKUP_MISMATCH')
            backup_id = copied_id
            stage = 'RECHECK_SOURCE'
            if backend.read(file_id) != original:
                return {**context, 'status': 'REVIEW_WRITEBACK_CONFLICT', 'stage': stage}
            self._plan(plan)
            candidate = Path(plan['candidate']['path']).read_bytes()
            if hashlib.sha256(candidate).hexdigest() != plan['candidate']['sha256']:
                raise RuntimeError('LOCAL_FILE_CHANGED')
            stage = 'WRITE'
            backend.write(file_id, candidate)
            stage = 'VERIFY_READBACK'
            remote.write_bytes(backend.read(file_id))
            verified = self.verify_readback(plan, remote, file_id, checks)
            return {**verified, 'backup_file_id': backup_id, 'recovered': False}
        except (OSError, RuntimeError, ValueError, KeyError, sqlite3.Error) as error:
            known = {'REMOTE_BYTES_MISMATCH', 'REMOTE_FIELD_MISMATCH', 'STALE_SOURCE_OR_BACKUP_MISMATCH',
                     'DISTINCT_REMOTE_BACKUP_REQUIRED', 'FAMILY_IDENTITY_MISMATCH', 'LOCAL_FILE_CHANGED'}
            detail = str(error)
            return {**context, 'status': 'REVIEW_WRITEBACK_PENDING', 'stage': stage,
                    'issue': detail if detail in known else 'REVIEW_TRANSPORT_OR_CHECK_FAILED',
                    'verified_backup_file_id': backup_id}

    def verify_readback(self, plan, remote, remote_file_id, checks):
        """checks are trusted developer SELECT statements and exact expected rows.

        The remote path MUST be freshly materialized by Drive fetch of file_id,
        not reused from the local candidate. Never call this after a failed fetch.
        """
        self._plan(plan)
        if remote_file_id != self.binding.file_id:
            raise PermissionError('REMOTE_ID_CHANGED')
        p = Path(remote).resolve(strict=True)
        if str(p) in (plan['source']['path'], plan['candidate']['path']):
            raise ValueError('FRESH_REMOTE_READBACK_REQUIRED')
        result = inspect(p, self.binding)
        if result['sha256'] != plan['candidate']['sha256']:
            raise RuntimeError('REMOTE_BYTES_MISMATCH')
        if not checks:
            raise ValueError('FIELD_CHECKS_REQUIRED')
        with sqlite3.connect(p.as_uri() + '?mode=ro', uri=True) as db:
            db.execute('PRAGMA query_only=ON')
            for sql, params, expected in checks:
                if not sql.lstrip().upper().startswith('SELECT '):
                    raise ValueError('READONLY_FIELD_CHECK_REQUIRED')
                if db.execute(sql, params).fetchall() != [tuple(x) for x in expected]:
                    raise ValueError('REMOTE_FIELD_MISMATCH')
        return {'status': 'PERSISTED_REMOTE_VERIFIED', 'file_id': remote_file_id,
                'client_id': self.binding.client_id, 'sha256': result['sha256'],
                'size': result['size'], 'integrity_check': 'ok',
                'foreign_key_errors': 0, 'field_checks': len(checks),
                'trade_authorization': 'NONE'}


class DocsWriteback:
    """Build requests for the native Docs/Drive tools; never perform network I/O.

    Keep one instance per attempt. The trusted executor must freshly read the
    native documents and Drive files between calls. All writers of a ledger must
    use the same dedicated document before this route can be activated.
    """

    def __init__(self, writer, plan, checks, document_id):
        writer._plan(plan)
        if (not re.fullmatch(r'[A-Za-z0-9_-]+', document_id)
                or plan.get('writeback_mode') != 'DOCS_SERIALIZED'
                or plan.get('writeback_document_id') != document_id or not checks):
            raise ValueError('DOCS_WRITEBACK_BINDING_REQUIRED')
        self.writer, self.plan, self.checks = writer, plan, checks
        self.document_id = document_id
        self.free = self.initial_line(writer.binding.file_id)
        self.held = self.free.removesuffix('FREE') + ':'.join((
            'HELD', secrets.token_hex(16), plan['source']['sha256'], plan['candidate']['sha256']))
        self._acquire_revision = None
        self._upload_issued = False
        self._verified = False
        self._closing = False

    @staticmethod
    def initial_line(file_id):
        return f'LW_WRITEBACK_V1:{hashlib.sha256(file_id.encode()).hexdigest()}:FREE'

    def _state(self, document):
        if document.get('documentId') != self.document_id or not document.get('revisionId'):
            raise PermissionError('WRONG_WRITEBACK_DOCUMENT')
        tabs = document.get('tabs', [])
        if len(tabs) != 1:
            raise ValueError('WRITEBACK_DOCUMENT_REQUIRES_ONE_TAB')
        tab = tabs[0]
        body = tab.get('documentTab', tab)['body']['content']
        paragraphs = [item['paragraph'] for item in body if 'paragraph' in item]
        if len(paragraphs) != 1 or not all('paragraph' in item or 'sectionBreak' in item for item in body):
            raise ValueError('WRITEBACK_DOCUMENT_REQUIRES_ONE_LINE')
        line = ''.join(item['textRun']['content'] for item in paragraphs[0]['elements'])
        tab_id = tab.get('tabId') or tab.get('tabProperties', {}).get('tabId')
        if (not tab_id or not line.endswith('\n') or '\n' in line[:-1]
                or not line.startswith(self.free.removesuffix('FREE'))):
            raise ValueError('INVALID_WRITEBACK_DOCUMENT_STATE')
        return document['revisionId'], tab_id, line[:-1]

    def _patch(self, rev, tab_id, before, after):
        return {'document_id': self.document_id,
                'write_control': {'requiredRevisionId': rev},
                'requests': [{'replaceAllText': {'containsText': {'text': before, 'matchCase': True},
                                                 'replaceText': after,
                                                 'tabsCriteria': {'tabIds': [tab_id]}}}]}

    def acquire_args(self, document):
        self.writer._admit()
        if self._acquire_revision is not None:
            raise RuntimeError('WRITEBACK_CLAIM_ALREADY_ISSUED')
        rev, tab, line = self._state(document)
        if line != self.free:
            raise RuntimeError('SHARED_WRITEBACK_BUSY')
        self._acquire_revision = rev
        return self._patch(rev, tab, self.free, self.held)

    def _owned(self, document):
        rev, tab, line = self._state(document)
        if self._acquire_revision is None or rev == self._acquire_revision or line != self.held:
            raise PermissionError('WRITEBACK_CLAIM_NOT_VERIFIED')
        return rev, tab

    def authorize(self, document, fresh_remote, backup_remote, backup_file_id, *,
                  candidate_file_uri=None, local_upload_supported=False):
        self.writer._plan(self.plan)
        if self._upload_issued or self._closing:
            raise RuntimeError('WRITEBACK_ATTEMPT_REQUIRES_READBACK')
        self._owned(document)
        result = self.writer._connector_update(self.plan, fresh_remote, backup_remote, backup_file_id,
                                               candidate_file_uri, local_upload_supported)
        self._upload_issued = result['status'] == 'READY_NOT_PERSISTED'
        return result

    def verify(self, document, remote, remote_file_id):
        if not self._upload_issued:
            raise RuntimeError('WRITEBACK_UPLOAD_NOT_AUTHORIZED')
        self._owned(document)
        detail = self.plan.get('life_stage_result')
        try:
            result = self.writer.verify_readback(self.plan, remote, remote_file_id, self.checks)
        except (FileNotFoundError, RuntimeError, ValueError, sqlite3.DatabaseError):
            if detail is None:
                raise
            return {'status': 'WRITEBACK_RESULT_UNRESOLVED',
                    'text': '存檔結果待核對，將重讀同一份原檔確認。'}
        if detail is not None:
            change = detail['change']
            text = change if change.startswith('首次登記：') else '人生階段已更新：' + change
            result.update(stage=detail['stage'], text=text)
        self._verified = True
        return result

    def release_args(self, document):
        self.writer._admit()
        if self._upload_issued and not self._verified:
            raise RuntimeError('WRITEBACK_RESULT_UNRESOLVED')
        rev, tab = self._owned(document)
        self._closing = True
        return self._patch(rev, tab, self.held, self.free)


def for_project(auth, *, login_account, client_id, file_id, family_alias):
    """Use the same fixed Sources binding and FamilyLogin as read_progress()."""
    if auth.client_id != client_id or auth.user_id.upper() != login_account:
        raise PermissionError('AUTH_BINDING_MISMATCH')
    return OnDemandWriteback(Binding(login_account, client_id, file_id, family_alias), auth.require_login)
