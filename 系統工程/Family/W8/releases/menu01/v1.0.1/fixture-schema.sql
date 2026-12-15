CREATE TABLE account_broker_link (
 client_id TEXT NOT NULL, account_key TEXT NOT NULL, link_no INTEGER NOT NULL CHECK(link_no=1),
 broker_key TEXT, link_state TEXT NOT NULL CHECK(link_state IN ('ACTIVE','INACTIVE','UNKNOWN')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('NOT_PROVIDED','USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT')),
 source_reference TEXT, created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
 PRIMARY KEY(client_id,account_key,link_no),
 FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
 FOREIGN KEY(client_id,broker_key) REFERENCES broker_registry(client_id,broker_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
 CHECK((link_state='UNKNOWN' AND broker_key IS NULL AND source_kind='NOT_PROVIDED' AND source_reference IS NULL)
    OR (link_state IN ('ACTIVE','INACTIVE') AND broker_key IS NOT NULL AND source_kind<>'NOT_PROVIDED' AND length(trim(COALESCE(source_reference,'')))>0))
) WITHOUT ROWID;
CREATE TABLE account_ownership (
 client_id TEXT NOT NULL, account_key TEXT NOT NULL, ownership_no INTEGER NOT NULL CHECK(ownership_no=1),
 owner_client_id TEXT, ownership_state TEXT NOT NULL CHECK(ownership_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('NOT_PROVIDED','USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT')),
 source_reference TEXT, created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
 PRIMARY KEY(client_id,account_key,ownership_no),
 FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
 FOREIGN KEY(owner_client_id) REFERENCES family_member_identity(client_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
 CHECK((ownership_state='VERIFIED' AND owner_client_id=client_id AND source_kind<>'NOT_PROVIDED' AND length(trim(COALESCE(source_reference,'')))>0)
    OR (ownership_state IN ('UNKNOWN','NEEDS_REVIEW') AND owner_client_id IS NULL AND source_kind='NOT_PROVIDED' AND source_reference IS NULL))
) WITHOUT ROWID;
CREATE TABLE broker_registry (
 client_id TEXT NOT NULL, broker_key TEXT NOT NULL CHECK(length(trim(broker_key))>0),
 broker_label TEXT, identity_state TEXT NOT NULL CHECK(identity_state IN ('KNOWN','UNKNOWN')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('NOT_PROVIDED','USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT')),
 source_reference TEXT, created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
 PRIMARY KEY(client_id,broker_key),
 FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
 CHECK((identity_state='KNOWN' AND length(trim(COALESCE(broker_label,'')))>0 AND source_kind<>'NOT_PROVIDED' AND length(trim(COALESCE(source_reference,'')))>0)
    OR (identity_state='UNKNOWN' AND source_kind='NOT_PROVIDED' AND source_reference IS NULL))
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
CREATE TABLE currency_registry (
  currency_code TEXT PRIMARY KEY CHECK(length(currency_code)=3 AND currency_code GLOB '[A-Z][A-Z][A-Z]'),
  minor_digits INTEGER NOT NULL CHECK(typeof(minor_digits)='integer' AND minor_digits BETWEEN 0 AND 9),
  source_reference TEXT NOT NULL CHECK(length(trim(source_reference)) BETWEEN 1 AND 240),
  verified_at_utc TEXT NOT NULL CHECK(length(verified_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',verified_at_utc)=verified_at_utc),
  data_state TEXT NOT NULL CHECK(data_state='VERIFIED')
) WITHOUT ROWID;
CREATE TABLE family_member_identity (
  client_id TEXT NOT NULL PRIMARY KEY
    CHECK(length(client_id) = 36 AND substr(client_id,1,4) = 'fam_' AND
          length(substr(client_id,5)) = 32 AND
          substr(client_id,5) NOT GLOB '*[^0123456789abcdef]*'),
  member_slot INTEGER NOT NULL UNIQUE DEFAULT 1 CHECK(member_slot = 1),
  family_alias TEXT NOT NULL CHECK(length(trim(family_alias)) > 0 AND family_alias = trim(family_alias)),
  family_alias_key TEXT NOT NULL UNIQUE CHECK(length(trim(family_alias_key)) > 0 AND family_alias_key = lower(trim(family_alias))),
  display_name TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK(length(trim(display_name)) > 0),
  display_name_state TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK(display_name_state IN ('UNKNOWN','VERIFIED')),
  member_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK(member_status IN ('UNKNOWN','ACTIVE','INACTIVE','ARCHIVED')),
  identity_evidence_state TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK(identity_evidence_state IN ('UNKNOWN','VERIFIED')),
  identity_source TEXT NOT NULL CHECK(length(trim(identity_source)) > 0),
  identity_source_file_id TEXT NOT NULL CHECK(length(trim(identity_source_file_id)) > 0),
  origin_db_sha256 TEXT NOT NULL CHECK(length(origin_db_sha256) = 64),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc) >= 20),
  updated_at_utc TEXT NOT NULL CHECK(length(updated_at_utc) >= 20),
  CHECK (display_name_state = 'VERIFIED' OR display_name = 'UNKNOWN'),
  CHECK (member_status <> 'ACTIVE' OR identity_evidence_state = 'VERIFIED')
) WITHOUT ROWID;
CREATE TABLE final_target_allocation (
  client_id TEXT NOT NULL,
  target_key TEXT NOT NULL,
  version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no BETWEEN 1 AND 2147483647),
  instrument_key TEXT NOT NULL,
  weight_units INTEGER NOT NULL CHECK(typeof(weight_units)='integer' AND weight_units BETWEEN 1 AND 1000000),
  allocation_state TEXT NOT NULL CHECK(allocation_state IN ('PROPOSED','ACCEPTED')),
  allocation_source_kind TEXT NOT NULL CHECK(allocation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','SYSTEM_SUGGESTED')),
  allocation_source_ref TEXT NOT NULL CHECK(length(trim(allocation_source_ref)) BETWEEN 1 AND 240),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,target_key,version_no,instrument_key),
  FOREIGN KEY(client_id,target_key,version_no) REFERENCES final_target_version(client_id,target_key,version_no) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(client_id,instrument_key) REFERENCES portfolio_instrument(client_id,instrument_key) ON DELETE RESTRICT ON UPDATE RESTRICT
) WITHOUT ROWID;
CREATE TABLE final_target_version (
  client_id TEXT NOT NULL,
  target_key TEXT NOT NULL CHECK(length(target_key) BETWEEN 1 AND 80 AND target_key NOT GLOB '*[^A-Za-z0-9_-]*'),
  version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no BETWEEN 1 AND 2147483647),
  previous_version_no INTEGER CHECK(previous_version_no IS NULL OR (typeof(previous_version_no)='integer' AND previous_version_no >= 1 AND previous_version_no < version_no)),
  lifecycle_state TEXT NOT NULL DEFAULT 'DRAFT' CHECK(lifecycle_state IN ('DRAFT','CONFIRMED')),
  completeness_state TEXT NOT NULL DEFAULT 'INCOMPLETE' CHECK(completeness_state IN ('INCOMPLETE','COMPLETE')),
  origin_kind TEXT NOT NULL CHECK(origin_kind IN ('CLIENT_INPUT','ADVISORY','IMPORT')),
  origin_source_kind TEXT NOT NULL CHECK(origin_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','SYSTEM_SUGGESTED','NOT_PROVIDED')),
  origin_source_ref TEXT CHECK(origin_source_ref IS NULL OR length(trim(origin_source_ref)) BETWEEN 1 AND 240),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  confirmed_by TEXT CHECK(confirmed_by IS NULL OR confirmed_by IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
  confirmation_source_kind TEXT CHECK(confirmation_source_kind IS NULL OR confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
  confirmation_source_ref TEXT CHECK(confirmation_source_ref IS NULL OR length(trim(confirmation_source_ref)) BETWEEN 1 AND 240),
  confirmed_at_utc TEXT CHECK(confirmed_at_utc IS NULL OR (length(confirmed_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc)=confirmed_at_utc)),
  PRIMARY KEY (client_id,target_key,version_no),
  FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(client_id,target_key,previous_version_no) REFERENCES final_target_version(client_id,target_key,version_no) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CHECK((origin_source_kind='NOT_PROVIDED' AND origin_source_ref IS NULL) OR
        (origin_source_kind<>'NOT_PROVIDED' AND origin_source_ref IS NOT NULL)),
  CHECK((lifecycle_state='DRAFT' AND confirmed_by IS NULL AND confirmation_source_kind IS NULL AND confirmation_source_ref IS NULL AND confirmed_at_utc IS NULL)
        OR (lifecycle_state='CONFIRMED' AND completeness_state='COMPLETE' AND confirmed_by IS NOT NULL AND confirmation_source_kind IS NOT NULL AND confirmation_source_ref IS NOT NULL AND confirmed_at_utc IS NOT NULL))
) WITHOUT ROWID;
CREATE TABLE funding_account_domain_link (
  client_id TEXT NOT NULL,
  account_key TEXT NOT NULL,
  funding_domain_key TEXT NOT NULL,
  currency_code TEXT NOT NULL,
  link_state TEXT NOT NULL CHECK(link_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW','BLOCKED')),
  source_reference TEXT,
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,account_key,funding_domain_key,currency_code),
  FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,funding_domain_key) REFERENCES funding_domain(client_id,funding_domain_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,account_key,currency_code) REFERENCES cash_account_scope(client_id,account_key,currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CHECK(link_state<>'VERIFIED' OR length(trim(COALESCE(source_reference,'')))>0)
) WITHOUT ROWID;
CREATE TABLE funding_assignment (
  client_id TEXT NOT NULL,
  assignment_id TEXT NOT NULL CHECK(length(trim(assignment_id)) BETWEEN 1 AND 120),
  source_id TEXT NOT NULL,
  funding_domain_key TEXT NOT NULL,
  evaluation_id TEXT NOT NULL,
  account_key TEXT NOT NULL,
  currency_code TEXT NOT NULL,
  cash_snapshot_id TEXT NOT NULL,
  cash_as_of_utc TEXT NOT NULL CHECK(length(cash_as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',cash_as_of_utc)=cash_as_of_utc),
  assigned_minor INTEGER NOT NULL CHECK(typeof(assigned_minor)='integer' AND assigned_minor>0),
  assignment_state TEXT NOT NULL CHECK(assignment_state IN ('ALLOCATED','CANDIDATE','NEEDS_REVIEW','BLOCKED')),
  source_reference TEXT NOT NULL CHECK(length(trim(source_reference))>0),
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,assignment_id),
  FOREIGN KEY(client_id,source_id) REFERENCES funding_source(client_id,source_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,funding_domain_key) REFERENCES funding_domain(client_id,funding_domain_key) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,evaluation_id,account_key,currency_code,cash_snapshot_id,cash_as_of_utc) REFERENCES funding_evaluation(client_id,evaluation_id,account_key,currency_code,cash_snapshot_id,cash_as_of_utc) ON UPDATE RESTRICT ON DELETE RESTRICT,
  FOREIGN KEY(client_id,account_key,funding_domain_key,currency_code) REFERENCES funding_account_domain_link(client_id,account_key,funding_domain_key,currency_code) ON UPDATE RESTRICT ON DELETE RESTRICT
) WITHOUT ROWID;
CREATE TABLE funding_domain (
  client_id TEXT NOT NULL,
  funding_domain_key TEXT NOT NULL CHECK(length(trim(funding_domain_key)) BETWEEN 1 AND 100),
  purpose_code TEXT NOT NULL CHECK(purpose_code IN ('INVESTMENT_CANDIDATE','LIVING_EXPENSE','PROTECTED','UNASSIGNED')),
  domain_state TEXT NOT NULL CHECK(domain_state IN ('ACTIVE','PLANNED','UNKNOWN','NEEDS_REVIEW','BLOCKED')),
  evidence_reference TEXT,
  created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
  PRIMARY KEY(client_id,funding_domain_key),
  FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
  CHECK(domain_state<>'ACTIVE' OR length(trim(COALESCE(evidence_reference,'')))>0)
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
CREATE TABLE holding_policy_confirmation (
 client_id TEXT NOT NULL,
 account_key TEXT NOT NULL,
 instrument_key TEXT NOT NULL,
 version_no INTEGER NOT NULL,
 confirmer_kind TEXT NOT NULL CHECK(confirmer_kind IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
 confirmer_reference TEXT NOT NULL CHECK(length(trim(confirmer_reference))>0),
 confirmed_at_utc TEXT NOT NULL CHECK(length(confirmed_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc,'0 seconds')=confirmed_at_utc),
 confirmation_source_kind TEXT NOT NULL CHECK(confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
 confirmation_source_reference TEXT NOT NULL CHECK(length(trim(confirmation_source_reference))>0),
 PRIMARY KEY(client_id,account_key,instrument_key,version_no),
 FOREIGN KEY(client_id,account_key,instrument_key,version_no) REFERENCES holding_policy_proposal(client_id,account_key,instrument_key,version_no) ON DELETE RESTRICT ON UPDATE RESTRICT
) WITHOUT ROWID;
CREATE TABLE holding_policy_proposal (
 client_id TEXT NOT NULL,
 account_key TEXT NOT NULL,
 instrument_key TEXT NOT NULL,
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>=1),
 previous_version_no INTEGER,
 policy_code TEXT NOT NULL CHECK(policy_code IN ('HOLD_AS_IS','ADJUSTABLE','UNKNOWN')),
 evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
 source_reference TEXT,
 idempotency_key TEXT CHECK(idempotency_key IS NULL OR length(trim(idempotency_key))>0),
 reason_code TEXT NOT NULL CHECK(reason_code IN ('OWNER_PREFERENCE','PORTFOLIO_REVIEW','OTHER','UNSPECIFIED')),
 created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc,'0 seconds')=created_at_utc),
 effective_at_utc TEXT NOT NULL CHECK(length(effective_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',effective_at_utc,'0 seconds')=effective_at_utc),
 PRIMARY KEY(client_id,account_key,instrument_key,version_no),
 FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
 FOREIGN KEY(client_id,instrument_key) REFERENCES portfolio_instrument(client_id,instrument_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
 CHECK((version_no=1 AND previous_version_no IS NULL) OR (version_no>1 AND previous_version_no=version_no-1)),
 CHECK((source_kind='NOT_PROVIDED' AND source_reference IS NULL AND evidence_state<>'VERIFIED') OR
       (source_kind<>'NOT_PROVIDED' AND source_reference IS NOT NULL AND length(trim(source_reference))>0)),
 CHECK(policy_code<>'ADJUSTABLE' OR evidence_state='VERIFIED')
) WITHOUT ROWID;
CREATE TABLE permission_confirmation (
 client_id TEXT NOT NULL,
 policy_key TEXT NOT NULL,
 version_no INTEGER NOT NULL,
 confirmer_kind TEXT NOT NULL CHECK(confirmer_kind IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
 confirmer_reference TEXT NOT NULL CHECK(length(trim(confirmer_reference))>0),
 confirmed_at_utc TEXT NOT NULL CHECK(length(confirmed_at_utc)=20 AND substr(confirmed_at_utc,11,1)='T' AND substr(confirmed_at_utc,20,1)='Z' AND datetime(confirmed_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc)=confirmed_at_utc),
 confirmation_source_kind TEXT NOT NULL CHECK(confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
 confirmation_source_reference TEXT NOT NULL CHECK(length(trim(confirmation_source_reference))>0),
 PRIMARY KEY(client_id,policy_key,version_no),
 FOREIGN KEY(client_id,policy_key,version_no) REFERENCES permission_policy(client_id,policy_key,version_no)
);
CREATE TABLE permission_policy (
 client_id TEXT NOT NULL,
 policy_key TEXT NOT NULL CHECK(length(policy_key) BETWEEN 1 AND 100),
 version_no INTEGER NOT NULL CHECK(version_no>=1),
 previous_version_no INTEGER,
 scope_code TEXT NOT NULL CHECK(scope_code IN ('CLIENT','ACCOUNT','INSTRUMENT','ACCOUNT_INSTRUMENT')),
 account_key TEXT,
 instrument_key TEXT,
 action_code TEXT NOT NULL CHECK(action_code IN ('NEW_BUY','SELL','ADJUST')),
 decision_code TEXT NOT NULL CHECK(decision_code IN ('ALLOW','DENY','UNKNOWN','REVOKE')),
 effective_at_utc TEXT NOT NULL CHECK(length(effective_at_utc)=20 AND substr(effective_at_utc,11,1)='T' AND substr(effective_at_utc,20,1)='Z' AND datetime(effective_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',effective_at_utc)=effective_at_utc),
 evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
 source_reference TEXT,
 created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND substr(created_at_utc,11,1)='T' AND substr(created_at_utc,20,1)='Z' AND datetime(created_at_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc)=created_at_utc),
 PRIMARY KEY(client_id,policy_key,version_no),
 FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id),
 FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key),
 FOREIGN KEY(client_id,instrument_key) REFERENCES portfolio_instrument(client_id,instrument_key),
 FOREIGN KEY(client_id,policy_key,previous_version_no) REFERENCES permission_policy(client_id,policy_key,version_no),
 CHECK((scope_code='CLIENT' AND account_key IS NULL AND instrument_key IS NULL) OR
       (scope_code='ACCOUNT' AND account_key IS NOT NULL AND instrument_key IS NULL) OR
       (scope_code='INSTRUMENT' AND account_key IS NULL AND instrument_key IS NOT NULL) OR
       (scope_code='ACCOUNT_INSTRUMENT' AND account_key IS NOT NULL AND instrument_key IS NOT NULL)),
 CHECK((version_no=1 AND previous_version_no IS NULL) OR (version_no>1 AND previous_version_no=version_no-1)),
 CHECK((source_kind='NOT_PROVIDED' AND source_reference IS NULL) OR (source_kind!='NOT_PROVIDED' AND (source_reference IS NULL OR length(trim(source_reference))>0))),
 CHECK(evidence_state!='VERIFIED' OR (source_kind!='NOT_PROVIDED' AND source_reference IS NOT NULL AND length(trim(source_reference))>0)),
 CHECK(decision_code!='REVOKE' OR version_no>1)
);
CREATE TABLE portfolio_account (
  client_id TEXT NOT NULL,
  account_key TEXT NOT NULL CHECK(length(account_key) BETWEEN 1 AND 80 AND account_key NOT GLOB '*[^A-Za-z0-9_-]*'),
  account_label TEXT NOT NULL CHECK(length(trim(account_label)) BETWEEN 1 AND 120),
  account_currency TEXT CHECK(account_currency IS NULL OR account_currency GLOB '[A-Z][A-Z][A-Z]'),
  account_state TEXT NOT NULL CHECK(account_state IN ('KNOWN','UNKNOWN')),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
  source_reference TEXT,
  as_of_utc TEXT,
  created_at_utc TEXT NOT NULL,
  PRIMARY KEY(client_id,account_key),
  FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CHECK((account_state='KNOWN' AND account_currency IS NOT NULL AND source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0 AND
       length(as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc)
      OR (account_state='UNKNOWN' AND account_currency IS NULL AND source_kind='NOT_PROVIDED' AND source_reference IS NULL AND as_of_utc IS NULL))
) WITHOUT ROWID;
CREATE TABLE portfolio_instrument (
  client_id TEXT NOT NULL,
  instrument_key TEXT NOT NULL CHECK(length(instrument_key) BETWEEN 1 AND 100 AND instrument_key NOT GLOB '*[^A-Za-z0-9_:.@-]*'),
  instrument_type TEXT NOT NULL CHECK(instrument_type IN ('STOCK','ETF','BOND','FUND','CASH','OTHER','UNKNOWN')),
  ticker TEXT CHECK(ticker IS NULL OR (length(trim(ticker)) BETWEEN 1 AND 40 AND ticker=trim(ticker))),
  exchange_code TEXT CHECK(exchange_code IS NULL OR (length(trim(exchange_code)) BETWEEN 1 AND 30 AND exchange_code=trim(exchange_code))),
  isin TEXT CHECK(isin IS NULL OR (length(isin)=12 AND substr(isin,1,1) GLOB '[A-Z]' AND substr(isin,2,1) GLOB '[A-Z]' AND isin NOT GLOB '*[^A-Z0-9]*')),
  instrument_label TEXT CHECK(instrument_label IS NULL OR length(trim(instrument_label)) BETWEEN 1 AND 160),
  quote_currency TEXT CHECK(quote_currency IS NULL OR quote_currency GLOB '[A-Z][A-Z][A-Z]'),
  identity_state TEXT NOT NULL CHECK(identity_state IN ('KNOWN','UNKNOWN')),
  source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
  source_reference TEXT,
  as_of_utc TEXT,
  created_at_utc TEXT NOT NULL,
  PRIMARY KEY(client_id,instrument_key),
  FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CHECK((identity_state='KNOWN' AND source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0 AND
         length(as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc) IS NOT NULL AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc)
      OR (identity_state='UNKNOWN' AND quote_currency IS NULL AND source_kind='NOT_PROVIDED' AND source_reference IS NULL AND as_of_utc IS NULL AND
          ticker IS NULL AND exchange_code IS NULL AND isin IS NULL AND instrument_label IS NULL AND instrument_type='UNKNOWN'))
) WITHOUT ROWID;
CREATE TABLE portfolio_position (
  client_id TEXT NOT NULL,
  account_key TEXT NOT NULL,
  instrument_key TEXT NOT NULL,
  as_of_utc TEXT NOT NULL CHECK(length(as_of_utc)=20 AND
       strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc) IS NOT NULL AND
       strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc),
  quantity_decimal TEXT NOT NULL CHECK(
       length(quantity_decimal) BETWEEN 1 AND 57 AND
       quantity_decimal NOT GLOB '*[^0-9.]*' AND
       quantity_decimal NOT GLOB '*.*.*' AND
       substr(quantity_decimal,1,1) GLOB '[0-9]' AND
       substr(quantity_decimal,-1,1) GLOB '[0-9]' AND
       (substr(quantity_decimal,1,1)<>'0' OR length(quantity_decimal)=1 OR substr(quantity_decimal,2,1)='.') AND
       (CASE WHEN instr(quantity_decimal,'.')>0 THEN instr(quantity_decimal,'.')-1 ELSE length(quantity_decimal) END) BETWEEN 1 AND 38 AND
       (CASE WHEN instr(quantity_decimal,'.')>0 THEN length(quantity_decimal)-instr(quantity_decimal,'.') ELSE 0 END) <=18 AND
       replace(replace(quantity_decimal,'0',''),'.','') <> ''),
  cost_state TEXT NOT NULL CHECK(cost_state IN ('KNOWN','UNKNOWN')),
  cost_basis_total_decimal TEXT,
  cost_per_unit_decimal TEXT,
  cost_currency TEXT CHECK(cost_currency IS NULL OR cost_currency GLOB '[A-Z][A-Z][A-Z]'),
  cost_source_kind TEXT NOT NULL CHECK(cost_source_kind IN ('NOT_PROVIDED','USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT')),
  cost_source_reference TEXT,
  position_source_kind TEXT NOT NULL CHECK(position_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT')),
  position_source_reference TEXT NOT NULL CHECK(length(trim(position_source_reference))>0),
  recorded_at_utc TEXT NOT NULL,
  PRIMARY KEY(client_id,account_key,instrument_key,as_of_utc),
  FOREIGN KEY(client_id,account_key) REFERENCES portfolio_account(client_id,account_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
  FOREIGN KEY(client_id,instrument_key) REFERENCES portfolio_instrument(client_id,instrument_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
  CHECK((cost_state='UNKNOWN' AND cost_basis_total_decimal IS NULL AND cost_per_unit_decimal IS NULL AND cost_currency IS NULL AND cost_source_kind='NOT_PROVIDED' AND cost_source_reference IS NULL) OR
        (cost_state='KNOWN' AND (cost_basis_total_decimal IS NOT NULL OR cost_per_unit_decimal IS NOT NULL) AND cost_currency IS NOT NULL AND cost_source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(cost_source_reference,'')))>0)),
  CHECK(cost_basis_total_decimal IS NULL OR
       (length(cost_basis_total_decimal) BETWEEN 1 AND 57 AND
        cost_basis_total_decimal NOT GLOB '*[^0-9.]*' AND cost_basis_total_decimal NOT GLOB '*.*.*' AND
        substr(cost_basis_total_decimal,1,1) GLOB '[0-9]' AND substr(cost_basis_total_decimal,-1,1) GLOB '[0-9]' AND
        (substr(cost_basis_total_decimal,1,1)<>'0' OR length(cost_basis_total_decimal)=1 OR substr(cost_basis_total_decimal,2,1)='.') AND
        (CASE WHEN instr(cost_basis_total_decimal,'.')>0 THEN instr(cost_basis_total_decimal,'.')-1 ELSE length(cost_basis_total_decimal) END) BETWEEN 1 AND 38 AND
        (CASE WHEN instr(cost_basis_total_decimal,'.')>0 THEN length(cost_basis_total_decimal)-instr(cost_basis_total_decimal,'.') ELSE 0 END) <=18)),
  CHECK(cost_per_unit_decimal IS NULL OR
       (length(cost_per_unit_decimal) BETWEEN 1 AND 57 AND
        cost_per_unit_decimal NOT GLOB '*[^0-9.]*' AND cost_per_unit_decimal NOT GLOB '*.*.*' AND
        substr(cost_per_unit_decimal,1,1) GLOB '[0-9]' AND substr(cost_per_unit_decimal,-1,1) GLOB '[0-9]' AND
        (substr(cost_per_unit_decimal,1,1)<>'0' OR length(cost_per_unit_decimal)=1 OR substr(cost_per_unit_decimal,2,1)='.') AND
        (CASE WHEN instr(cost_per_unit_decimal,'.')>0 THEN instr(cost_per_unit_decimal,'.')-1 ELSE length(cost_per_unit_decimal) END) BETWEEN 1 AND 38 AND
        (CASE WHEN instr(cost_per_unit_decimal,'.')>0 THEN length(cost_per_unit_decimal)-instr(cost_per_unit_decimal,'.') ELSE 0 END) <=18))
) WITHOUT ROWID;
CREATE TABLE portfolio_snapshot_item (
 client_id TEXT NOT NULL, run_id TEXT NOT NULL, item_no INTEGER NOT NULL CHECK(typeof(item_no)='integer' AND item_no>0),
 domain_code TEXT NOT NULL CHECK(length(trim(domain_code))>0),
 entity_key TEXT NOT NULL CHECK(length(trim(entity_key))>0),
 field_key TEXT NOT NULL CHECK(length(trim(field_key))>0),
 value_state TEXT NOT NULL CHECK(value_state IN ('KNOWN','UNKNOWN','EXPLICIT_NULL')),
 value_type TEXT NOT NULL CHECK(value_type IN ('DECIMAL_TEXT','INTEGER_MINOR','TEXT','BOOLEAN')),
 value_text TEXT, value_integer_minor INTEGER,
 unit TEXT, currency_code TEXT CHECK(currency_code IS NULL OR (length(currency_code)=3 AND currency_code GLOB '[A-Z][A-Z][A-Z]')),
 source_row_key TEXT, source_observed_at_utc TEXT, source_kind TEXT NOT NULL,
 source_reference TEXT, recorded_at_utc TEXT NOT NULL,
 PRIMARY KEY(client_id,run_id,item_no),
 UNIQUE(client_id,run_id,domain_code,entity_key,field_key,unit,currency_code),
 FOREIGN KEY(client_id,run_id) REFERENCES portfolio_snapshot_run(client_id,run_id) ON DELETE RESTRICT,
 CHECK((value_state <> 'KNOWN' AND value_text IS NULL AND value_integer_minor IS NULL)
 OR (value_state='KNOWN' AND value_type='INTEGER_MINOR' AND typeof(value_integer_minor)='integer' AND value_text IS NULL)
 OR (value_state='KNOWN' AND value_type<>'INTEGER_MINOR' AND value_text IS NOT NULL AND value_integer_minor IS NULL))
) WITHOUT ROWID;
CREATE TABLE portfolio_snapshot_lineage (
 client_id TEXT NOT NULL, run_id TEXT NOT NULL, item_no INTEGER NOT NULL,
 origin_domain TEXT NOT NULL, origin_record_key TEXT,
 origin_effective_at_utc TEXT, origin_received_at_utc TEXT,
 origin_record_version TEXT, origin_source_reference TEXT,
 origin_evidence_state TEXT NOT NULL CHECK(origin_evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW','LATE_ARRIVING')),
 PRIMARY KEY(client_id,run_id,item_no),
 FOREIGN KEY(client_id,run_id,item_no) REFERENCES portfolio_snapshot_item(client_id,run_id,item_no) ON DELETE RESTRICT
) WITHOUT ROWID;
CREATE TABLE portfolio_snapshot_run (
 client_id TEXT NOT NULL, run_id TEXT NOT NULL CHECK(length(trim(run_id)) BETWEEN 1 AND 120),
 as_of_utc TEXT NOT NULL CHECK(length(as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',as_of_utc)=as_of_utc),
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>0),
 run_state TEXT NOT NULL CHECK(run_state IN ('DRAFT','SEALED')),
 data_state TEXT NOT NULL CHECK(data_state IN ('VERIFIED','PARTIAL','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(length(trim(source_kind))>0),
 source_reference TEXT, created_at_utc TEXT NOT NULL,
 sealed_at_utc TEXT, content_hash TEXT,
 PRIMARY KEY(client_id,run_id), UNIQUE(client_id,as_of_utc,version_no),
 FOREIGN KEY(client_id) REFERENCES family_member_identity(client_id) ON UPDATE RESTRICT ON DELETE RESTRICT,
 CHECK((run_state='DRAFT' AND sealed_at_utc IS NULL AND content_hash IS NULL)
    OR (run_state='SEALED' AND sealed_at_utc IS NOT NULL AND content_hash IS NOT NULL AND length(content_hash)=64))
) WITHOUT ROWID;
CREATE TABLE protected_funding_claim (
 client_id TEXT NOT NULL,
 protection_key TEXT NOT NULL CHECK(length(trim(protection_key)) BETWEEN 1 AND 120),
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>=1),
 previous_version_no INTEGER,
 account_key TEXT NOT NULL,
 currency_code TEXT NOT NULL,
 cash_snapshot_id TEXT NOT NULL,
 cash_as_of_utc TEXT NOT NULL CHECK(length(cash_as_of_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',cash_as_of_utc,'0 seconds')=cash_as_of_utc),
 funding_source_id TEXT,
 protection_kind TEXT NOT NULL CHECK(protection_kind IN ('LIVING_EXPENSE','PROTECTED')),
 claim_action TEXT NOT NULL CHECK(claim_action IN ('LOCK','RELEASE','UNKNOWN')),
 overlap_mode TEXT NOT NULL CHECK(overlap_mode IN ('ALREADY_IN_RESERVED','ADDITIONAL','UNKNOWN','NOT_APPLICABLE')),
 amount_minor INTEGER CHECK(amount_minor IS NULL OR (typeof(amount_minor)='integer' AND amount_minor>=0)),
 evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
 source_reference TEXT,
 nonoverlap_reference TEXT,
 reason_code TEXT NOT NULL CHECK(reason_code IN ('LIVING_EXPENSE','EMERGENCY_RESERVE','RESTRICTED_USE','OWNER_RELEASE','REVIEW_REQUIRED','OTHER')),
 created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc,'0 seconds')=created_at_utc),
 effective_at_utc TEXT NOT NULL CHECK(length(effective_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',effective_at_utc,'0 seconds')=effective_at_utc),
 PRIMARY KEY(client_id,protection_key,version_no),
 FOREIGN KEY(client_id,account_key,currency_code) REFERENCES cash_account_scope(client_id,account_key,currency_code) ON DELETE RESTRICT ON UPDATE RESTRICT,
 FOREIGN KEY(cash_snapshot_id) REFERENCES cash_balance_snapshot(cash_snapshot_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
 FOREIGN KEY(client_id,funding_source_id) REFERENCES funding_source(client_id,source_id) ON DELETE RESTRICT ON UPDATE RESTRICT,
 CHECK((version_no=1 AND previous_version_no IS NULL) OR (version_no>1 AND previous_version_no=version_no-1)),
 CHECK((claim_action='LOCK' AND amount_minor>0 AND overlap_mode IN ('ALREADY_IN_RESERVED','ADDITIONAL','UNKNOWN'))
       OR (claim_action='RELEASE' AND amount_minor=0 AND overlap_mode='NOT_APPLICABLE')
       OR (claim_action='UNKNOWN' AND amount_minor IS NULL AND overlap_mode='UNKNOWN')),
 CHECK((evidence_state='VERIFIED' AND source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0)
       OR (evidence_state<>'VERIFIED')),
 CHECK((source_kind='NOT_PROVIDED' AND source_reference IS NULL) OR
       (source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0)),
 CHECK(overlap_mode<>'ADDITIONAL' OR (evidence_state='VERIFIED' AND length(trim(coalesce(nonoverlap_reference,'')))>0))
) WITHOUT ROWID;
CREATE TABLE protected_funding_confirmation (
 client_id TEXT NOT NULL, protection_key TEXT NOT NULL, version_no INTEGER NOT NULL,
 confirmer_kind TEXT NOT NULL CHECK(confirmer_kind IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
 confirmer_reference TEXT NOT NULL CHECK(length(trim(confirmer_reference))>0),
 confirmed_at_utc TEXT NOT NULL CHECK(length(confirmed_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc,'0 seconds')=confirmed_at_utc),
 confirmation_source_kind TEXT NOT NULL CHECK(confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
 confirmation_source_reference TEXT NOT NULL CHECK(length(trim(confirmation_source_reference))>0),
 PRIMARY KEY(client_id,protection_key,version_no),
 FOREIGN KEY(client_id,protection_key,version_no) REFERENCES protected_funding_claim(client_id,protection_key,version_no) ON DELETE RESTRICT ON UPDATE RESTRICT
) WITHOUT ROWID;
CREATE TABLE sgov_role_confirmation (
 client_id TEXT NOT NULL,
 account_key TEXT NOT NULL,
 instrument_key TEXT NOT NULL,
 position_as_of_utc TEXT NOT NULL,
 version_no INTEGER NOT NULL,
 confirmer_kind TEXT NOT NULL CHECK(confirmer_kind IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
 confirmer_reference TEXT NOT NULL CHECK(length(trim(confirmer_reference))>0),
 confirmed_at_utc TEXT NOT NULL CHECK(length(confirmed_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc,'0 seconds')=confirmed_at_utc),
 confirmation_source_kind TEXT NOT NULL CHECK(confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
 confirmation_source_reference TEXT NOT NULL CHECK(length(trim(confirmation_source_reference))>0),
 PRIMARY KEY(client_id,account_key,instrument_key,position_as_of_utc,version_no),
 FOREIGN KEY(client_id,account_key,instrument_key,position_as_of_utc,version_no) REFERENCES sgov_role_proposal(client_id,account_key,instrument_key,position_as_of_utc,version_no) ON UPDATE RESTRICT ON DELETE RESTRICT
) WITHOUT ROWID;
CREATE TABLE sgov_role_proposal (
 client_id TEXT NOT NULL,
 account_key TEXT NOT NULL,
 instrument_key TEXT NOT NULL,
 position_as_of_utc TEXT NOT NULL,
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>=1),
 previous_version_no INTEGER,
 role_state TEXT NOT NULL CHECK(role_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 dry_powder_bps INTEGER,
 bond_core_bps INTEGER,
 evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
 source_reference TEXT,
 reason_code TEXT NOT NULL CHECK(length(trim(reason_code)) BETWEEN 1 AND 120),
 created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc,'0 seconds')=created_at_utc),
 effective_at_utc TEXT NOT NULL CHECK(length(effective_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',effective_at_utc,'0 seconds')=effective_at_utc),
 PRIMARY KEY(client_id,account_key,instrument_key,position_as_of_utc,version_no),
 FOREIGN KEY(client_id,account_key,instrument_key,position_as_of_utc) REFERENCES portfolio_position(client_id,account_key,instrument_key,as_of_utc) ON DELETE RESTRICT ON UPDATE RESTRICT,
 CHECK((version_no=1 AND previous_version_no IS NULL) OR (version_no>1 AND previous_version_no=version_no-1)),
 CHECK((role_state='VERIFIED' AND evidence_state='VERIFIED' AND source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0 AND typeof(dry_powder_bps)='integer' AND typeof(bond_core_bps)='integer' AND dry_powder_bps BETWEEN 0 AND 10000 AND bond_core_bps BETWEEN 0 AND 10000 AND dry_powder_bps+bond_core_bps=10000) OR
       (role_state IN ('UNKNOWN','NEEDS_REVIEW') AND dry_powder_bps IS NULL AND bond_core_bps IS NULL)),
 CHECK((source_kind='NOT_PROVIDED' AND source_reference IS NULL AND evidence_state<>'VERIFIED') OR (source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0)),
 CHECK(effective_at_utc>=created_at_utc)
) WITHOUT ROWID;
CREATE TABLE universe_confirmation (
 client_id TEXT NOT NULL,
 universe_code TEXT NOT NULL,
 instrument_key TEXT NOT NULL,
 version_no INTEGER NOT NULL,
 confirmer_kind TEXT NOT NULL CHECK(confirmer_kind IN ('CLIENT','AUTHORIZED_REPRESENTATIVE')),
 confirmer_reference TEXT NOT NULL CHECK(length(trim(confirmer_reference))>0),
 confirmed_at_utc TEXT NOT NULL CHECK(length(confirmed_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',confirmed_at_utc,'0 seconds')=confirmed_at_utc),
 confirmation_source_kind TEXT NOT NULL CHECK(confirmation_source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT')),
 confirmation_source_reference TEXT NOT NULL CHECK(length(trim(confirmation_source_reference))>0),
 PRIMARY KEY(client_id,universe_code,instrument_key,version_no),
 FOREIGN KEY(client_id,universe_code,instrument_key,version_no)
 REFERENCES universe_membership(client_id,universe_code,instrument_key,version_no) ON DELETE RESTRICT ON UPDATE RESTRICT
) WITHOUT ROWID;
CREATE TABLE universe_membership (
 client_id TEXT NOT NULL,
 universe_code TEXT NOT NULL CHECK(universe_code IN ('PERSONAL','RESEARCH','EXCLUSION')),
 instrument_key TEXT NOT NULL,
 version_no INTEGER NOT NULL CHECK(typeof(version_no)='integer' AND version_no>=1),
 previous_version_no INTEGER CHECK(previous_version_no IS NULL OR (typeof(previous_version_no)='integer' AND previous_version_no>=1)),
 membership_code TEXT NOT NULL CHECK(membership_code IN ('IN','OUT','UNKNOWN')),
 effective_at_utc TEXT NOT NULL CHECK(length(effective_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',effective_at_utc,'0 seconds')=effective_at_utc),
 created_at_utc TEXT NOT NULL CHECK(length(created_at_utc)=20 AND strftime('%Y-%m-%dT%H:%M:%SZ',created_at_utc,'0 seconds')=created_at_utc),
 evidence_state TEXT NOT NULL CHECK(evidence_state IN ('VERIFIED','UNKNOWN','NEEDS_REVIEW')),
 source_kind TEXT NOT NULL CHECK(source_kind IN ('USER_PROVIDED','OWNER_VERIFIED','DOCUMENT','AUTHORIZED_IMPORT','NOT_PROVIDED')),
 source_reference TEXT,
 PRIMARY KEY(client_id,universe_code,instrument_key,version_no),
 FOREIGN KEY(client_id,instrument_key) REFERENCES portfolio_instrument(client_id,instrument_key) ON DELETE RESTRICT ON UPDATE RESTRICT,
 CHECK((source_kind='NOT_PROVIDED' AND source_reference IS NULL AND evidence_state<>'VERIFIED') OR
       (source_kind<>'NOT_PROVIDED' AND length(trim(coalesce(source_reference,'')))>0)),
 CHECK((version_no=1 AND previous_version_no IS NULL) OR (version_no>1 AND previous_version_no=version_no-1))
) WITHOUT ROWID;
