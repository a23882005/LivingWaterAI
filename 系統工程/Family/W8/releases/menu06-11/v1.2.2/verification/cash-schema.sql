CREATE TABLE currency_registry (
  currency_code TEXT PRIMARY KEY CHECK(length(currency_code)=3 AND currency_code GLOB '[A-Z][A-Z][A-Z]'),
  minor_digits INTEGER NOT NULL CHECK(typeof(minor_digits)='integer' AND minor_digits BETWEEN 0 AND 9),
  source_reference TEXT NOT NULL CHECK(length(trim(source_reference)) BETWEEN 1 AND 240),
  verified_at_utc TEXT NOT NULL CHECK(length(verified_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',verified_at_utc)=verified_at_utc),
  data_state TEXT NOT NULL CHECK(data_state='VERIFIED')
) WITHOUT ROWID;

CREATE TABLE cash_account_scope (
  client_id TEXT NOT NULL,
  account_key TEXT NOT NULL,
  currency_code TEXT NOT NULL,
  account_currency_state TEXT NOT NULL CHECK(account_currency_state IN ('MATCHED','ADDITIONAL_CURRENCY_VERIFIED','UNKNOWN')),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
  source_reference TEXT,
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,account_key,currency_code),
  FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(currency_code) REFERENCES currency_registry(currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CHECK((account_currency_state='UNKNOWN' AND source_kind='NOT_PROVIDED' AND source_reference IS NULL)
    OR (account_currency_state IN ('MATCHED','ADDITIONAL_CURRENCY_VERIFIED') AND source_kind<>'NOT_PROVIDED' AND length(trim(COALESCE(source_reference,'')))>0))
) WITHOUT ROWID;

CREATE TABLE cash_balance_snapshot (
  cash_snapshot_id TEXT PRIMARY KEY CHECK(length(trim(cash_snapshot_id)) BETWEEN 1 AND 120),
  client_id TEXT NOT NULL, account_key TEXT NOT NULL, currency_code TEXT NOT NULL,
  as_of_utc TEXT NOT NULL CHECK(length(as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc),
  version INTEGER NOT NULL CHECK(typeof(version)='integer' AND version>0),
  source_snapshot_id TEXT NOT NULL CHECK(length(trim(source_snapshot_id)) BETWEEN 1 AND 240),
  reported_cash_minor INTEGER CHECK(reported_cash_minor IS NULL OR typeof(reported_cash_minor)='integer'),
  reported_cash_basis TEXT NOT NULL CHECK(reported_cash_basis IN ('GROSS_BEFORE_PAYABLE','NET_OF_PENDING_PAYABLE','UNKNOWN')),
  normalized_settled_minor INTEGER CHECK(normalized_settled_minor IS NULL OR typeof(normalized_settled_minor)='integer'),
  pending_receivable_minor INTEGER CHECK(pending_receivable_minor IS NULL OR (typeof(pending_receivable_minor)='integer' AND pending_receivable_minor>=0)),
  pending_payable_minor INTEGER CHECK(pending_payable_minor IS NULL OR (typeof(pending_payable_minor)='integer' AND pending_payable_minor>=0)),
  reserved_minor INTEGER CHECK(reserved_minor IS NULL OR (typeof(reserved_minor)='integer' AND reserved_minor>=0)),
  payable_netting_evidence TEXT,
  nonoverlap_evidence TEXT,
  data_state TEXT NOT NULL CHECK(data_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
  source_reference TEXT,
  reconciled_at_utc TEXT CHECK(reconciled_at_utc IS NULL OR (length(reconciled_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',reconciled_at_utc)=reconciled_at_utc)),
  UNIQUE(client_id,account_key,currency_code,as_of_utc,source_snapshot_id),
  FOREIGN KEY(client_id,account_key,currency_code) REFERENCES cash_account_scope(client_id,account_key,currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CHECK((reported_cash_basis='UNKNOWN' AND normalized_settled_minor IS NULL)
     OR (reported_cash_basis='GROSS_BEFORE_PAYABLE' AND reported_cash_minor IS NOT NULL AND normalized_settled_minor=reported_cash_minor)
     OR (reported_cash_basis='NET_OF_PENDING_PAYABLE' AND reported_cash_minor IS NOT NULL AND pending_payable_minor IS NOT NULL AND normalized_settled_minor IS NOT NULL AND payable_netting_evidence IS NOT NULL AND CASE WHEN reported_cash_minor>9223372036854775807-pending_payable_minor THEN 0 ELSE normalized_settled_minor=reported_cash_minor+pending_payable_minor END)),
  CHECK(data_state<>'VERIFIED' OR (source_kind<>'NOT_PROVIDED' AND length(trim(COALESCE(source_reference,'')))>0 AND reconciled_at_utc IS NOT NULL AND reported_cash_minor IS NOT NULL AND normalized_settled_minor IS NOT NULL AND pending_receivable_minor IS NOT NULL AND pending_payable_minor IS NOT NULL AND reserved_minor IS NOT NULL AND length(trim(COALESCE(nonoverlap_evidence,'')))>0 AND (reported_cash_basis<>'NET_OF_PENDING_PAYABLE' OR length(trim(COALESCE(payable_netting_evidence,'')))>0)))
) WITHOUT ROWID;

CREATE TABLE funding_source (
  client_id TEXT NOT NULL,
  source_id TEXT NOT NULL CHECK(length(trim(source_id)) BETWEEN 1 AND 120),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('CASH_DEPOSIT','TRANSFER_IN','PLANNED_CONTRIBUTION','PENDING_RECEIPT','UNKNOWN_SOURCE','OTHER')),
  source_state TEXT NOT NULL CHECK(source_state IN ('CONFIRMED_IN_ACCOUNT','PLANNED','PENDING_RECEIPT','UNKNOWN','NEEDS_REVIEW','BLOCKED')),
  account_key TEXT,
  currency_code TEXT,
  amount_minor INTEGER CHECK(amount_minor IS NULL OR (typeof(amount_minor)='integer' AND amount_minor>=0)),
  source_reference TEXT,
  as_of_utc TEXT CHECK(as_of_utc IS NULL OR (length(as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc)),
  evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,source_id),
  FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(currency_code) REFERENCES currency_registry(currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,account_key,currency_code) REFERENCES cash_account_scope(client_id,account_key,currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CHECK((account_key IS NULL AND currency_code IS NULL) OR (account_key IS NOT NULL AND currency_code IS NOT NULL)),
  CHECK(source_state<>'CONFIRMED_IN_ACCOUNT' OR (account_key IS NOT NULL AND currency_code IS NOT NULL AND amount_minor IS NOT NULL AND evidence_state='VERIFIED' AND length(trim(COALESCE(source_reference,'')))>0 AND as_of_utc IS NOT NULL))
) WITHOUT ROWID;

CREATE TABLE funding_evaluation (
  client_id TEXT NOT NULL,
  evaluation_id TEXT NOT NULL CHECK(length(trim(evaluation_id)) BETWEEN 1 AND 120),
  account_key TEXT NOT NULL,
  currency_code TEXT NOT NULL,
  cash_snapshot_id TEXT NOT NULL,
  cash_as_of_utc TEXT NOT NULL CHECK(length(cash_as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',cash_as_of_utc)=cash_as_of_utc),
  evaluation_state TEXT NOT NULL CHECK(evaluation_state IN ('VERIFIED','NEEDS_REVIEW','BLOCKED')),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,evaluation_id),
  UNIQUE(client_id,evaluation_id,account_key,currency_code,cash_snapshot_id,cash_as_of_utc),
  FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(currency_code) REFERENCES currency_registry(currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(cash_snapshot_id) REFERENCES cash_balance_snapshot(cash_snapshot_id) ON UPDATE RESTRICT ON DELETE RESTRICT
) WITHOUT ROWID;

CREATE VIEW cash_available_view AS
SELECT s.cash_snapshot_id,s.client_id,s.account_key,s.currency_code,s.as_of_utc,s.version,
 s.reported_cash_minor,s.reported_cash_basis,s.normalized_settled_minor,
 s.pending_receivable_minor,s.pending_payable_minor,s.reserved_minor,
 CASE WHEN s.data_state='VERIFIED' AND s.reported_cash_basis IN ('GROSS_BEFORE_PAYABLE','NET_OF_PENDING_PAYABLE')
       AND s.nonoverlap_evidence IS NOT NULL AND s.pending_payable_minor IS NOT NULL AND s.reserved_minor IS NOT NULL
       AND NOT EXISTS(SELECT 1 FROM cash_balance_snapshot x WHERE x.client_id=s.client_id AND x.account_key=s.account_key AND x.currency_code=s.currency_code AND x.as_of_utc=s.as_of_utc AND (x.reported_cash_minor IS NOT s.reported_cash_minor OR x.pending_payable_minor IS NOT s.pending_payable_minor OR x.reserved_minor IS NOT s.reserved_minor OR x.reported_cash_basis<>s.reported_cash_basis))
       AND length(trim(COALESCE(s.nonoverlap_evidence,'')))>0
       AND (s.reported_cash_basis<>'NET_OF_PENDING_PAYABLE' OR length(trim(COALESCE(s.payable_netting_evidence,'')))>0)
      THEN CASE
        WHEN s.normalized_settled_minor<=0 THEN 0
        WHEN s.normalized_settled_minor<=s.pending_payable_minor THEN 0
        WHEN s.normalized_settled_minor-s.pending_payable_minor<=s.reserved_minor THEN 0
        ELSE s.normalized_settled_minor-s.pending_payable_minor-s.reserved_minor
      END END AS available_minor,
 CASE WHEN s.data_state<>'VERIFIED' OR s.reported_cash_basis='UNKNOWN' OR length(trim(COALESCE(s.nonoverlap_evidence,'')))=0
        OR (s.reported_cash_basis='NET_OF_PENDING_PAYABLE' AND length(trim(COALESCE(s.payable_netting_evidence,'')))=0)
        OR s.pending_payable_minor IS NULL OR s.reserved_minor IS NULL OR s.normalized_settled_minor IS NULL
        OR EXISTS(SELECT 1 FROM cash_balance_snapshot x WHERE x.client_id=s.client_id AND x.account_key=s.account_key AND x.currency_code=s.currency_code AND x.as_of_utc=s.as_of_utc AND (x.reported_cash_minor IS NOT s.reported_cash_minor OR x.pending_payable_minor IS NOT s.pending_payable_minor OR x.reserved_minor IS NOT s.reserved_minor OR x.reported_cash_basis<>s.reported_cash_basis))
      THEN 'NEEDS_REVIEW'
      WHEN s.normalized_settled_minor<0 THEN 'NEGATIVE_BALANCE_REVIEW'
      ELSE 'VERIFIED' END AS available_state
FROM cash_balance_snapshot s;

CREATE VIEW funding_planning_view AS
SELECT a.client_id,a.assignment_id,a.source_id,a.funding_domain_key,d.purpose_code,
       a.account_key,a.currency_code,a.assigned_minor,a.assignment_state,
       CASE WHEN a.assignment_state<>'ALLOCATED' THEN a.assignment_state
            WHEN d.domain_state='ACTIVE' AND d.purpose_code='INVESTMENT_CANDIDATE'
             AND s.source_state='CONFIRMED_IN_ACCOUNT' AND s.evidence_state='VERIFIED'
             AND s.account_key=a.account_key AND s.currency_code=a.currency_code
             AND s.amount_minor IS NOT NULL
             AND e.evaluation_state='VERIFIED' AND v.available_state='VERIFIED'
             AND (SELECT COALESCE(SUM(a2.assigned_minor),0) FROM funding_assignment a2 WHERE a2.client_id=a.client_id AND a2.source_id=a.source_id AND a2.assignment_state='ALLOCATED')<=s.amount_minor
             AND (SELECT COALESCE(SUM(a2.assigned_minor),0) FROM funding_assignment a2 WHERE a2.client_id=a.client_id AND a2.account_key=a.account_key AND a2.currency_code=a.currency_code AND a2.cash_snapshot_id=a.cash_snapshot_id AND a2.cash_as_of_utc=a.cash_as_of_utc AND a2.assignment_state='ALLOCATED')<=v.available_minor
            THEN 'ELIGIBLE_FOR_PLANNING' ELSE 'BLOCKED' END AS planning_status,
       a.cash_snapshot_id,a.cash_as_of_utc,v.available_minor AS cash_pool_available_minor,
       'NONE' AS trade_authorization
FROM funding_assignment a
JOIN funding_domain d ON d.client_id=a.client_id AND d.funding_domain_key=a.funding_domain_key
JOIN funding_source s ON s.client_id=a.client_id AND s.source_id=a.source_id
JOIN funding_evaluation e ON e.client_id=a.client_id AND e.evaluation_id=a.evaluation_id
JOIN cash_available_view v ON v.cash_snapshot_id=a.cash_snapshot_id AND v.client_id=a.client_id
 AND v.account_key=a.account_key AND v.currency_code=a.currency_code AND v.as_of_utc=a.cash_as_of_utc;

CREATE TRIGGER cash_scope_parent_guard BEFORE INSERT ON cash_account_scope
WHEN NOT EXISTS(SELECT 1 FROM portfolio_account a WHERE a.client_id=NEW.client_id AND a.account_key=NEW.account_key)
BEGIN SELECT RAISE(ABORT,'WORK13-09_INVALID_CLIENT_OR_ACCOUNT'); END;

CREATE TRIGGER cash_scope_no_replace BEFORE INSERT ON cash_account_scope
WHEN EXISTS(SELECT 1 FROM cash_account_scope x WHERE x.client_id=NEW.client_id AND x.account_key=NEW.account_key AND x.currency_code=NEW.currency_code)
BEGIN SELECT RAISE(ABORT,'WORK13-09_SCOPE_IMMUTABLE'); END;

CREATE TRIGGER cash_snapshot_parent_guard BEFORE INSERT ON cash_balance_snapshot
WHEN NOT EXISTS(SELECT 1 FROM cash_account_scope s WHERE s.client_id=NEW.client_id AND s.account_key=NEW.account_key AND s.currency_code=NEW.currency_code)
BEGIN SELECT RAISE(ABORT,'WORK13-09_INVALID_SNAPSHOT_PARENT'); END;

CREATE TRIGGER cash_scope_no_update BEFORE UPDATE ON cash_account_scope
BEGIN SELECT RAISE(ABORT,'WORK13-09_SCOPE_IMMUTABLE'); END;

CREATE TRIGGER cash_scope_no_delete BEFORE DELETE ON cash_account_scope
BEGIN SELECT RAISE(ABORT,'WORK13-09_SCOPE_IMMUTABLE'); END;

CREATE TRIGGER cash_snapshot_no_update BEFORE UPDATE ON cash_balance_snapshot
BEGIN SELECT RAISE(ABORT,'WORK13-09_SNAPSHOT_IMMUTABLE'); END;

CREATE TRIGGER cash_snapshot_no_delete BEFORE DELETE ON cash_balance_snapshot
BEGIN SELECT RAISE(ABORT,'WORK13-09_SNAPSHOT_IMMUTABLE'); END;

CREATE TRIGGER trg_funding_source_update_guard
BEFORE UPDATE ON funding_source
WHEN EXISTS (SELECT 1 FROM funding_assignment a WHERE a.client_id=OLD.client_id AND a.source_id=OLD.source_id
 AND NEW.account_key IS NOT NULL AND (a.account_key<>NEW.account_key OR a.currency_code<>NEW.currency_code))
 OR (NEW.source_state='CONFIRMED_IN_ACCOUNT' AND NEW.evidence_state='VERIFIED'
     AND COALESCE((SELECT SUM(a.assigned_minor) FROM funding_assignment a WHERE a.client_id=OLD.client_id AND a.source_id=OLD.source_id AND a.assignment_state='ALLOCATED'),0)>COALESCE(NEW.amount_minor,0))
BEGIN SELECT RAISE(ABORT,'funding source update conflicts with existing assignments'); END;

CREATE TRIGGER trg_funding_evaluation_verified_insert
BEFORE INSERT ON funding_evaluation
WHEN NEW.evaluation_state='VERIFIED' AND NOT EXISTS (
 SELECT 1 FROM cash_available_view v WHERE v.cash_snapshot_id=NEW.cash_snapshot_id
 AND v.client_id=NEW.client_id AND v.account_key=NEW.account_key AND v.currency_code=NEW.currency_code
 AND v.as_of_utc=NEW.cash_as_of_utc AND v.available_state='VERIFIED' AND v.available_minor IS NOT NULL AND v.available_minor>=0
)
BEGIN SELECT RAISE(ABORT,'evaluation requires exact VERIFIED nonnegative cash snapshot'); END;

CREATE TRIGGER trg_funding_evaluation_snapshot_match
BEFORE INSERT ON funding_evaluation
WHEN NOT EXISTS (SELECT 1 FROM cash_balance_snapshot s WHERE s.cash_snapshot_id=NEW.cash_snapshot_id
 AND s.client_id=NEW.client_id AND s.account_key=NEW.account_key AND s.currency_code=NEW.currency_code AND s.as_of_utc=NEW.cash_as_of_utc)
BEGIN SELECT RAISE(ABORT,'evaluation snapshot identity mismatch'); END;

CREATE TRIGGER trg_funding_evaluation_verified_update
BEFORE UPDATE ON funding_evaluation
WHEN NEW.evaluation_state='VERIFIED' AND NOT EXISTS (
 SELECT 1 FROM cash_available_view v WHERE v.cash_snapshot_id=NEW.cash_snapshot_id
 AND v.client_id=NEW.client_id AND v.account_key=NEW.account_key AND v.currency_code=NEW.currency_code
 AND v.as_of_utc=NEW.cash_as_of_utc AND v.available_state='VERIFIED' AND v.available_minor IS NOT NULL AND v.available_minor>=0
)
BEGIN SELECT RAISE(ABORT,'evaluation requires exact VERIFIED nonnegative cash snapshot'); END;

CREATE TRIGGER trg_funding_evaluation_snapshot_match_update
BEFORE UPDATE ON funding_evaluation
WHEN NOT EXISTS (SELECT 1 FROM cash_balance_snapshot s WHERE s.cash_snapshot_id=NEW.cash_snapshot_id
 AND s.client_id=NEW.client_id AND s.account_key=NEW.account_key AND s.currency_code=NEW.currency_code AND s.as_of_utc=NEW.cash_as_of_utc)
BEGIN SELECT RAISE(ABORT,'evaluation snapshot identity mismatch'); END;