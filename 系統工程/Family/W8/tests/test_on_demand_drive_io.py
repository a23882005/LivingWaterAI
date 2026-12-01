from hashlib import sha256
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from on_demand_drive_io import Binding, DocsWriteback, OnDemandWriteback, inspect, seal_working_copy

class ReviewBackend:
    def __init__(self, file_id, data):
        self.file_id = file_id
        self.files = {file_id: data}
        self.writes = 0
        self.backups = 0
        self.fail_write_ack = False
        self.fail_backup = False
        self.update_on_backup = None
        self.readback_override = None

    def read(self, file_id):
        if file_id == self.file_id and self.writes and self.readback_override is not None:
            return self.readback_override
        return self.files[file_id]

    def backup(self, file_id):
        if self.fail_backup:
            raise OSError('backup unavailable')
        self.backups += 1
        backup_id = f'backup-{self.backups}'
        self.files[backup_id] = self.files[file_id]
        if self.update_on_backup is not None:
            self.files[file_id] = self.update_on_backup
        return backup_id

    def backup_info(self, file_id):
        return {'source_id': self.file_id, 'sha256': sha256(self.files[file_id]).hexdigest()}

    def write(self, file_id, data):
        assert file_id == self.file_id
        self.writes += 1
        self.files[file_id] = data
        if self.fail_write_ack:
            raise OSError('response interrupted')


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.binding=Binding('AR','fam_'+'a'*32,'synthetic-original','Arthur')
        self.io=OnDemandWriteback(self.binding,lambda:'AR')
        self.original=self.root/'original.db'
        with sqlite3.connect(self.original) as c:
            c.executescript('CREATE TABLE family_member_identity(client_id TEXT,family_alias TEXT); CREATE TABLE values_test(n INTEGER);')
            c.execute('INSERT INTO family_member_identity VALUES(?,?)',(self.binding.client_id,'Arthur'))
            c.execute('INSERT INTO values_test VALUES(1)')
        self.candidate=self.root/'candidate.db';shutil.copyfile(self.original,self.candidate)
        with sqlite3.connect(self.candidate) as c:c.execute('UPDATE values_test SET n=2')
        self.plan=self.io.prepare(self.original,self.candidate)
        self.fresh=self.root/'fresh.db';self.backup=self.root/'backup.db';self.remote=self.root/'remote.db'
        shutil.copyfile(self.original,self.fresh);shutil.copyfile(self.original,self.backup);shutil.copyfile(self.candidate,self.remote)
        self.checks=[('SELECT n FROM values_test',(),[(2,)])]
    def tearDown(self):self.tmp.cleanup()
    def test_happy(self):
        uri='sediment://file_unit_generated_artifact'
        args=self.io.authorize_update(self.plan,self.fresh,self.backup,
                                      'synthetic-backup',candidate_file_uri=uri)
        self.assertEqual(args['update_file_args']['file_uri'],uri)
        self.assertEqual(args['status'],'READY_NOT_PERSISTED')
        self.assertEqual(self.io.verify_readback(self.plan,self.remote,'synthetic-original',self.checks)['status'],'PERSISTED_REMOTE_VERIFIED')
    def test_local_path_cannot_be_used_as_connector_uri(self):
        with self.assertRaisesRegex(ValueError,'VALID_CONNECTOR_FILE_URI_REQUIRED'):
            self.io.authorize_update(self.plan,self.fresh,self.backup,
                                     'synthetic-backup',candidate_file_uri=str(self.candidate))
    def test_host_uploaded_candidate_keeps_original_id(self):
        ready=self.io.authorize_update(self.plan,self.fresh,self.backup,
            'synthetic-backup',candidate_file_uri=str(self.candidate),
            local_upload_supported=True)
        self.assertEqual(ready['update_file_args']['file_uri'],str(self.candidate))
        self.assertEqual(ready['update_file_args']['fileId'],self.binding.file_id)
        self.assertEqual(ready['status'],'READY_NOT_PERSISTED')
    def test_docs_writeback_accepts_project_menu_review_result(self):
        for operation in ('save_holdings_review', 'adopt_holdings_review'):
            with self.subTest(operation=operation):
                result = {'status': 'DB_WRITEBACK_REQUIRED', 'operation': operation,
                          'writeback_plan': self.plan, 'readback_checks': self.checks}
                response = {'status': 'DB_WRITEBACK_REQUIRED', 'result': result}
                attempt = self.io.docs_writeback(response, 'review-coordination')
                self.assertEqual(attempt.plan['writeback_mode'], 'DOCS_SERIALIZED')
                self.assertEqual(attempt.document_id, 'review-coordination')
                self.assertEqual(attempt.checks, self.checks)

    def test_host_upload_rejects_another_file_even_identical_bytes(self):
        for path in (self.remote,Path('candidate.db')):
            with self.assertRaisesRegex(ValueError,'VALID_CONNECTOR_FILE_URI_REQUIRED'):
                self.io.authorize_update(self.plan,self.fresh,self.backup,
                    'synthetic-backup',candidate_file_uri=str(path),local_upload_supported=True)
    def test_host_upload_rechecks_candidate_and_original(self):
        for path in (self.candidate,self.fresh):
            with self.subTest(path=path):
                raw=path.read_bytes()
                with sqlite3.connect(path) as c:c.execute('UPDATE values_test SET n=9')
                with self.assertRaises((ValueError,RuntimeError)):
                    self.io.authorize_update(self.plan,self.fresh,self.backup,
                        'synthetic-backup',candidate_file_uri=str(self.candidate),local_upload_supported=True)
                path.write_bytes(raw)
    def test_missing_artifact_reference_is_not_ready_to_write(self):
        waiting=self.io.authorize_update(self.plan,self.fresh,self.backup,'synthetic-backup')
        self.assertEqual(waiting['status'],'CONNECTOR_FILE_REFERENCE_REQUIRED')
        self.assertNotIn('update_file_args',waiting)
        self.assertEqual(waiting['candidate_sha256'],self.plan['candidate']['sha256'])
    def test_four_accounts(self):
        for name in ('MOU','JO','AR','LI'):Binding(name,'fam_'+'a'*32,'synthetic-'+name,name)
    def test_wrong_login(self):
        with self.assertRaises(PermissionError):OnDemandWriteback(self.binding,lambda:'JO').prepare(self.original,self.candidate)
    def test_wrong_identity(self):
        with self.assertRaises(PermissionError):inspect(self.original,Binding('JO','fam_'+'b'*32,'synthetic-other','Joseph'))
    def test_stale_source(self):
        shutil.copyfile(self.candidate,self.fresh)
        with self.assertRaises(RuntimeError):self.io.authorize_update(self.plan,self.fresh,self.backup,'backup')
    def test_wrong_backup(self):
        shutil.copyfile(self.candidate,self.backup)
        with self.assertRaises(RuntimeError):self.io.authorize_update(self.plan,self.fresh,self.backup,'backup')
    def test_no_backup(self):
        with self.assertRaises(ValueError):self.io.authorize_update(self.plan,self.fresh,self.backup,self.binding.file_id)
    def test_changed_candidate(self):
        with sqlite3.connect(self.candidate) as c:c.execute('UPDATE values_test SET n=3')
        with self.assertRaises(ValueError):self.io.authorize_update(self.plan,self.fresh,self.backup,'backup')
    def test_remote_wrong_id(self):
        with self.assertRaises(PermissionError):self.io.verify_readback(self.plan,self.remote,'wrong',self.checks)
    def test_remote_wrong_hash(self):
        shutil.copyfile(self.original,self.remote)
        with self.assertRaises(RuntimeError):self.io.verify_readback(self.plan,self.remote,self.binding.file_id,self.checks)
    def test_remote_wrong_fields(self):
        with self.assertRaises(ValueError):self.io.verify_readback(self.plan,self.remote,self.binding.file_id,[('SELECT n FROM values_test',(),[(3,)])])
    def test_no_fields(self):
        with self.assertRaises(ValueError):self.io.verify_readback(self.plan,self.remote,self.binding.file_id,[])
    def test_local_is_not_remote(self):
        with self.assertRaises(ValueError):self.io.verify_readback(self.plan,self.candidate,self.binding.file_id,self.checks)
    def test_wal_rejected(self):
        Path(str(self.candidate)+'-wal').write_bytes(b'pending')
        with self.assertRaises(ValueError):inspect(self.candidate,self.binding)
    def test_seal_includes_wal(self):
        c=sqlite3.connect(self.candidate);c.execute('PRAGMA journal_mode=WAL');c.execute('UPDATE values_test SET n=4');c.commit()
        out=self.root/'sealed.db';seal_working_copy(self.candidate,out)
        with sqlite3.connect(out) as d:self.assertEqual(d.execute('SELECT n FROM values_test').fetchone(),(4,))
        inspect(out,self.binding);c.close()
    def test_bad_sqlite(self):
        self.remote.write_bytes(b'not sqlite')
        with self.assertRaises(ValueError):inspect(self.remote,self.binding)

    def review_fixture(self):
        self.plan['writeback_mode'] = 'SERIALIZED_REVIEW'
        locks = self.root / 'resource-locks'
        locks.mkdir(mode=0o700)
        return ReviewBackend(self.binding.file_id, self.original.read_bytes()), locks

    def test_t27_and_t28_retry_recovers_verified_commit_without_second_write(self):
        backend, locks = self.review_fixture()
        backend.fail_write_ack = True
        pending = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual((pending['status'], pending['stage']), ('REVIEW_WRITEBACK_PENDING', 'WRITE'))
        result = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual(result['status'], 'PERSISTED_REMOTE_VERIFIED')
        self.assertTrue(result['recovered'])
        self.assertEqual((backend.backups, backend.writes), (1, 1))

    def test_t29_backup_failure_stops_write_and_allows_same_plan_to_resume(self):
        backend, locks = self.review_fixture()
        backend.fail_backup = True
        pending = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual((pending['status'], pending['stage']), ('REVIEW_WRITEBACK_PENDING', 'BACKUP'))
        self.assertEqual(backend.writes, 0)
        backend.fail_backup = False
        self.assertEqual(self.io.commit_review(self.plan, backend, locks, self.checks)['status'],
                         'PERSISTED_REMOTE_VERIFIED')

    def test_t29_external_update_after_backup_blocks_old_candidate(self):
        backend, locks = self.review_fixture()
        with sqlite3.connect(self.fresh) as c:
            c.execute('UPDATE values_test SET n=3')
        backend.update_on_backup = self.fresh.read_bytes()
        outcome = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual((outcome['status'], outcome['stage']), ('REVIEW_WRITEBACK_CONFLICT', 'RECHECK_SOURCE'))
        self.assertEqual(backend.read(self.binding.file_id), backend.update_on_backup)
        self.assertEqual(backend.writes, 0)

    def test_t30_failed_readback_does_not_report_commit_or_write_over_actual_data(self):
        backend, locks = self.review_fixture()
        backend.readback_override = self.original.read_bytes()
        pending = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual((pending['status'], pending['stage'], pending['issue']),
                         ('REVIEW_WRITEBACK_PENDING', 'VERIFY_READBACK', 'REMOTE_BYTES_MISMATCH'))
        backend.readback_override = None
        repaired = self.io.commit_review(self.plan, backend, locks, self.checks)
        self.assertEqual(repaired['status'], 'PERSISTED_REMOTE_VERIFIED')
        self.assertEqual(backend.writes, 1)

    def test_t31_parallel_updates_through_shared_writer_do_not_overwrite(self):
        backend, locks = self.review_fixture()
        with sqlite3.connect(self.fresh) as c:
            c.execute('UPDATE values_test SET n=3')
        other = self.io.prepare(self.original, self.fresh)
        other['writeback_mode'] = 'SERIALIZED_REVIEW'
        start = Barrier(2)
        def apply(job):
            plan, value = job
            separate_writer = OnDemandWriteback(self.binding, lambda: 'AR')
            start.wait(timeout=5)
            return separate_writer.commit_review(plan, backend, locks, [('SELECT n FROM values_test', (), [(value,)])])

        with ThreadPoolExecutor(max_workers=2) as executor:
            out = list(executor.map(apply, [(self.plan, 2), (other, 3)]))
        self.assertCountEqual([r['status'] for r in out], ['PERSISTED_REMOTE_VERIFIED', 'REVIEW_WRITEBACK_CONFLICT'])
        self.assertEqual((backend.backups, backend.writes), (1, 1))
        winner = out.index(next(r for r in out if r['status'] == 'PERSISTED_REMOTE_VERIFIED'))
        self.assertEqual(backend.files[self.binding.file_id], [self.candidate, self.fresh][winner].read_bytes())

    def test_t31_direct_connector_cannot_bypass_serialized_writer(self):
        self.review_fixture()
        result = self.io.authorize_update(self.plan, self.fresh, self.backup, 'backup',
                                          candidate_file_uri=str(self.candidate), local_upload_supported=True)
        self.assertEqual(result, {'status': 'SHARED_REVIEW_WRITER_REQUIRED'})

    def test_docs_writeback_requires_fresh_claim_and_verified_readback(self):
        self.plan.update(writeback_mode='DOCS_SERIALIZED', writeback_document_id='doc-1')
        attempt = DocsWriteback(self.io, self.plan, self.checks, 'doc-1')

        def document(rev, line, doc_id='doc-1'):
            return {'documentId': doc_id, 'revisionId': rev, 'tabs': [{'tabId': 't.0',
                'body': {'content': [{'paragraph': {'elements': [{'textRun': {'content': line + '\n'}}]}}]}}]}

        claim = attempt.acquire_args(document('free-rev', attempt.free))
        replacement = claim['requests'][0]['replaceAllText']
        self.assertEqual(claim['write_control'], {'requiredRevisionId': 'free-rev'})
        self.assertEqual(replacement['tabsCriteria'], {'tabIds': ['t.0']})
        held_line = replacement['replaceText']
        with self.assertRaises(PermissionError):
            attempt.authorize(document('free-rev', held_line), self.fresh, self.backup, 'backup')
        with self.assertRaises(PermissionError):
            attempt.authorize(document('held-rev', held_line, 'another-doc'), self.fresh, self.backup, 'backup')
        other = DocsWriteback(self.io, self.plan, self.checks, 'doc-1')
        with self.assertRaisesRegex(RuntimeError, 'SHARED_WRITEBACK_BUSY'):
            other.acquire_args(document('held-rev', held_line))
        self.assertEqual(self.io.authorize_update(self.plan, self.fresh, self.backup, 'backup'),
                         {'status': 'SHARED_DOCS_WRITER_REQUIRED'})
        owned = document('held-rev', held_line)
        ready = attempt.authorize(owned, self.fresh, self.backup, 'backup',
                                  candidate_file_uri=str(self.candidate), local_upload_supported=True)
        self.assertEqual(ready['update_file_args']['fileId'], self.binding.file_id)
        with self.assertRaisesRegex(RuntimeError, 'WRITEBACK_ATTEMPT_REQUIRES_READBACK'):
            attempt.authorize(owned, self.fresh, self.backup, 'backup')
        with self.assertRaisesRegex(RuntimeError, 'WRITEBACK_RESULT_UNRESOLVED'):
            attempt.release_args(owned)
        with self.assertRaisesRegex(RuntimeError, 'REMOTE_BYTES_MISMATCH'):
            attempt.verify(owned, self.fresh, self.binding.file_id)
        result = attempt.verify(owned, self.remote, self.binding.file_id)
        self.assertEqual(result['status'], 'PERSISTED_REMOTE_VERIFIED')
        release = attempt.release_args(owned)
        self.assertEqual(release['write_control'], {'requiredRevisionId': 'held-rev'})
        self.assertEqual(release['requests'][0]['replaceAllText']['replaceText'], attempt.free)

    def test_docs_writeback_keeps_original_menu_receipt(self):
        result = {'status': 'STORED', 'operation': 'adjust_target', 'version': 2}
        key = {'request_id': 'confirmed-03', 'fingerprint': 'a' * 64, 'operation': 'adjust_target',
               'client_id': self.binding.client_id, 'file_id': self.binding.file_id}
        with sqlite3.connect(self.candidate) as db:
            db.execute('CREATE TABLE _family_io_receipts(subject,request_id,fingerprint,result)')
            db.execute('INSERT INTO _family_io_receipts VALUES(?,?,?,?)',
                       ('account:AR', key['request_id'], key['fingerprint'], json.dumps(result)))
        staged = {'status': 'STAGED_NOT_PERSISTED', 'operation': 'adjust_target',
                  'request_id': key['request_id'], 'receipt_key': key, 'business_result': result,
                  'writeback_plan': self.io.prepare(self.original, self.candidate)}
        attempt = self.io.docs_writeback({'status': 'DB_WRITEBACK_REQUIRED', 'result': staged}, 'doc-1')
        self.assertEqual(attempt.plan['writeback_mode'], 'DOCS_SERIALIZED')
        self.assertEqual(attempt.checks[0][2], [(key['fingerprint'], json.dumps(result))])
        self.assertNotIn('writeback_mode', staged['writeback_plan'])
        source = dict(staged, receipt_key={**key, 'file_id': 'wrong-ledger'})
        with self.assertRaisesRegex(PermissionError, 'RECEIPT_BINDING_MISMATCH'):
            self.io.docs_writeback(source, 'doc-1')
        with self.assertRaisesRegex(ValueError, 'MUTATION_RECEIPT_MISMATCH'):
            self.io.docs_writeback(dict(staged, business_result={**result, 'version': 3}), 'doc-1')


if __name__=='__main__':unittest.main()
