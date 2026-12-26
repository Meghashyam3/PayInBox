CREATE TABLE inbox_events (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	gateway TEXT NOT NULL, 
	gateway_event_id TEXT NOT NULL, 
	event_type TEXT NOT NULL, 
	raw_body TEXT NOT NULL, 
	reason TEXT, 
	error TEXT, 
	payload JSONB, 
	status TEXT DEFAULT 'pending' NOT NULL, 
	attempts INTEGER DEFAULT '0' NOT NULL, 
	replay_count INTEGER DEFAULT '0' NOT NULL, 
	received_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	processed_at TIMESTAMP WITH TIME ZONE, 
	redacted_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	UNIQUE (gateway, gateway_event_id), 
	CHECK (status IN ('pending','processed','ignored','failed')), 
	CHECK (attempts >= 0 AND replay_count >= 0)
);
CREATE INDEX ix_inbox_status ON inbox_events (status, received_at);
CREATE INDEX ix_inbox_received ON inbox_events (received_at);
CREATE INDEX ix_inbox_pending ON inbox_events (next_attempt_at) WHERE status = 'pending';
CREATE INDEX ix_inbox_type ON inbox_events (event_type, received_at);
CREATE TABLE orders (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	gateway TEXT NOT NULL, 
	gateway_order_id TEXT NOT NULL, 
	version INTEGER DEFAULT '1' NOT NULL, 
	last_event_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	status TEXT, 
	paid_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	UNIQUE (gateway, gateway_order_id), 
	CHECK (status IS NULL OR status = 'paid')
);
CREATE TABLE payments (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	gateway TEXT NOT NULL, 
	gateway_payment_id TEXT NOT NULL, 
	version INTEGER DEFAULT '1' NOT NULL, 
	last_event_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	state TEXT, 
	amount_minor BIGINT, 
	currency CHAR(3), 
	last_reconciled_at TIMESTAMP WITH TIME ZONE, 
	gateway_order_id TEXT, 
	method TEXT, 
	amount_refunded_minor BIGINT DEFAULT '0' NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (gateway, gateway_payment_id), 
	CHECK (amount_minor IS NULL OR amount_minor >= 0), 
	CHECK (amount_refunded_minor >= 0), 
	CHECK (state IS NULL OR state IN ('failed','authorized','captured','refunded'))
);
CREATE INDEX ix_payment_reconcile ON payments (last_reconciled_at NULLS FIRST, created_at) WHERE state IN ('failed', 'authorized');
CREATE INDEX ix_payment_order ON payments (gateway, gateway_order_id);
CREATE TABLE reconciliation_runs (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	trigger TEXT NOT NULL, 
	started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	finished_at TIMESTAMP WITH TIME ZONE, 
	status TEXT NOT NULL, 
	examined INTEGER DEFAULT '0' NOT NULL, 
	repaired INTEGER DEFAULT '0' NOT NULL, 
	conflicts INTEGER DEFAULT '0' NOT NULL, 
	errors INTEGER DEFAULT '0' NOT NULL, 
	api_calls INTEGER DEFAULT '0' NOT NULL, 
	abort_reason TEXT, 
	PRIMARY KEY (id), 
	CHECK (trigger IN ('schedule','manual')), 
	CHECK (status IN ('running','completed','aborted'))
);
CREATE TABLE findings (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	run_id UUID NOT NULL, 
	entity_type TEXT NOT NULL, 
	entity_id UUID NOT NULL, 
	finding_type TEXT NOT NULL, 
	local_state TEXT, 
	gateway_state TEXT, 
	action TEXT NOT NULL, 
	evidence JSONB NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CHECK (entity_type IN ('payment','refund')), 
	CHECK (finding_type IN ('repaired','conflict','not_found','error')), 
	CHECK (action IN ('applied_transition','none')), 
	FOREIGN KEY(run_id) REFERENCES reconciliation_runs (id)
);
CREATE INDEX ix_findings_run ON findings (run_id);
CREATE INDEX ix_findings_type_created ON findings (finding_type, created_at);
CREATE TABLE refunds (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	gateway TEXT NOT NULL, 
	gateway_refund_id TEXT NOT NULL, 
	version INTEGER DEFAULT '1' NOT NULL, 
	last_event_at TIMESTAMP WITH TIME ZONE, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	state TEXT, 
	amount_minor BIGINT, 
	currency CHAR(3), 
	last_reconciled_at TIMESTAMP WITH TIME ZONE, 
	gateway_payment_id TEXT NOT NULL, 
	payment_id UUID, 
	PRIMARY KEY (id), 
	UNIQUE (gateway, gateway_refund_id), 
	CHECK (amount_minor IS NULL OR amount_minor >= 0), 
	FOREIGN KEY(payment_id) REFERENCES payments (id), 
	CHECK (state IS NULL OR state IN ('pending','processed','failed'))
);
CREATE INDEX ix_refund_payment ON refunds (gateway, gateway_payment_id);
CREATE INDEX ix_refund_reconcile ON refunds (last_reconciled_at NULLS FIRST, created_at) WHERE state = 'pending';
CREATE TABLE state_transitions (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	entity_type TEXT NOT NULL, 
	entity_id UUID NOT NULL, 
	inbox_event_id UUID, 
	finding_id UUID, 
	source TEXT NOT NULL, 
	from_state TEXT, 
	to_state TEXT, 
	outcome TEXT NOT NULL, 
	reason_code TEXT NOT NULL, 
	decided_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CHECK (outcome IN ('applied','ignored')), 
	CHECK (source IN ('webhook','reconciliation')), 
	CHECK ((source = 'webhook' AND inbox_event_id IS NOT NULL) OR (source = 'reconciliation' AND finding_id IS NOT NULL)), 
	FOREIGN KEY(inbox_event_id) REFERENCES inbox_events (id), 
	CONSTRAINT fk_transition_finding FOREIGN KEY(finding_id) REFERENCES findings (id)
);
CREATE INDEX ix_transition_entity ON state_transitions (entity_type, entity_id, decided_at);
CREATE UNIQUE INDEX uq_applied_webhook ON state_transitions (inbox_event_id, entity_type, entity_id) WHERE outcome = 'applied' AND source = 'webhook';
CREATE INDEX ix_transition_inbox ON state_transitions (inbox_event_id);
CREATE TABLE deliveries (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	transition_id UUID NOT NULL, 
	envelope_id UUID DEFAULT gen_random_uuid() NOT NULL, 
	payload JSONB NOT NULL, 
	status TEXT DEFAULT 'pending' NOT NULL, 
	attempt_seq INTEGER DEFAULT '0' NOT NULL, 
	attempts INTEGER DEFAULT '0' NOT NULL, 
	next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	locked_until TIMESTAMP WITH TIME ZONE, 
	lease_token UUID, 
	dead_reason TEXT, 
	last_error TEXT, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	delivered_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CHECK (status IN ('pending','succeeded','dead')), 
	CHECK (attempts >= 0), 
	UNIQUE (transition_id), 
	FOREIGN KEY(transition_id) REFERENCES state_transitions (id), 
	UNIQUE (envelope_id)
);
CREATE INDEX ix_delivery_status ON deliveries (status, created_at);
CREATE INDEX ix_delivery_pending ON deliveries (next_attempt_at) WHERE status = 'pending';
CREATE TABLE delivery_attempts (
	id UUID DEFAULT gen_random_uuid() NOT NULL, 
	delivery_id UUID NOT NULL, 
	attempt_number INTEGER NOT NULL, 
	attempted_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	status_code INTEGER, 
	duration_ms INTEGER, 
	response_snippet TEXT, 
	error TEXT, 
	outcome TEXT NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (delivery_id, attempt_number), 
	FOREIGN KEY(delivery_id) REFERENCES deliveries (id) ON DELETE CASCADE
);
CREATE INDEX ix_delivery_attempt ON delivery_attempts (delivery_id, attempt_number);
