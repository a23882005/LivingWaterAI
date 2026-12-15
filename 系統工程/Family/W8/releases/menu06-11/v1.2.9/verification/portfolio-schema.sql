
CREATE TABLE family_member_identity(client_id TEXT PRIMARY KEY, family_alias TEXT NOT NULL);
CREATE TABLE portfolio_account(client_id,account_key, PRIMARY KEY(client_id,account_key));
CREATE TABLE portfolio_instrument(client_id,instrument_key,ticker,exchange_code,quote_currency,
    PRIMARY KEY(client_id,instrument_key));
CREATE TABLE portfolio_event(client_id,event_id,event_kind,event_occurred_at_utc,received_at_utc,
    source_kind,source_namespace,source_reference,evidence_state,event_state,payload_hash,account_key,
    instrument_key,created_at_utc,PRIMARY KEY(client_id,event_id));
CREATE TABLE portfolio_event_change(client_id,event_id,change_no,entity_kind,entity_key,field_name,
    before_state,before_value,after_state,after_value,value_type,currency_code,source_reference,recorded_at_utc,
    PRIMARY KEY(client_id,event_id,change_no));
CREATE TABLE portfolio_position(client_id,account_key,instrument_key,as_of_utc,quantity_decimal,
    cost_state,cost_source_kind,position_source_kind,position_source_reference,recorded_at_utc,
    PRIMARY KEY(client_id,account_key,instrument_key,as_of_utc));
CREATE TABLE portfolio_snapshot_run(client_id,run_id,as_of_utc,version_no,run_state,data_state,
    source_kind,source_reference,created_at_utc,sealed_at_utc,content_hash,PRIMARY KEY(client_id,run_id));
CREATE TABLE portfolio_snapshot_item(client_id,run_id,item_no,domain_code,entity_key,field_key,
    value_state,value_type,value_text,unit,source_observed_at_utc,source_kind,source_reference,
    recorded_at_utc,PRIMARY KEY(client_id,run_id,item_no));
CREATE TABLE portfolio_snapshot_lineage(client_id,run_id,item_no,origin_domain,origin_record_key,
    origin_effective_at_utc,origin_received_at_utc,origin_source_reference,origin_evidence_state,
    PRIMARY KEY(client_id,run_id,item_no));
CREATE TABLE funding_assignment(client_id TEXT,assignment_id TEXT,source_id TEXT,funding_domain_key TEXT,
                account_key TEXT,currency_code TEXT,assigned_minor INTEGER,assignment_state TEXT,
                cash_snapshot_id TEXT,cash_as_of_utc TEXT,evaluation_id TEXT);
