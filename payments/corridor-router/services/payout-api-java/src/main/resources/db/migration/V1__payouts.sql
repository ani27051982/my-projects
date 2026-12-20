-- Author: Animesh Kumar Dubey
CREATE TABLE route (
    route_id       VARCHAR(64) PRIMARY KEY,
    partner        VARCHAR(64)    NOT NULL,
    rail           VARCHAR(32)    NOT NULL,
    corridors      VARCHAR(256)   NOT NULL,
    fee_bps        NUMERIC(8, 2)  NOT NULL,
    fixed_fee      NUMERIC(10, 2) NOT NULL,
    nominal_hours  NUMERIC(6, 2)  NOT NULL,
    max_amount     NUMERIC(18, 2) NOT NULL,
    active         BOOLEAN        NOT NULL DEFAULT TRUE
);

CREATE TABLE payout (
    id                  UUID PRIMARY KEY,
    merchant_id         VARCHAR(64)    NOT NULL,
    idempotency_key     VARCHAR(64)    NOT NULL,
    request_hash        VARCHAR(64)    NOT NULL,
    amount              NUMERIC(18, 2) NOT NULL,
    source_currency     VARCHAR(3)     NOT NULL,
    target_currency     VARCHAR(3)     NOT NULL,
    corridor            VARCHAR(7)     NOT NULL,
    purpose             VARCHAR(16),
    merchant_tier       VARCHAR(16)    NOT NULL,
    beneficiary_name    VARCHAR(140)   NOT NULL,
    beneficiary_account VARCHAR(64)    NOT NULL,
    status              VARCHAR(16)    NOT NULL,
    failure_reason      VARCHAR(256),
    created_at          TIMESTAMPTZ    NOT NULL,
    updated_at          TIMESTAMPTZ    NOT NULL,
    CONSTRAINT payout_idempotency UNIQUE (merchant_id, idempotency_key)
);

CREATE TABLE route_decision (
    id              UUID PRIMARY KEY,
    payout_id       UUID          NOT NULL REFERENCES payout (id),
    attempt_no      INT           NOT NULL,
    policy_version  VARCHAR(64)   NOT NULL,
    mode            VARCHAR(32)   NOT NULL,
    chosen_route    VARCHAR(64)   NOT NULL,
    propensities    TEXT          NOT NULL,
    explored        BOOLEAN       NOT NULL,
    created_at      TIMESTAMPTZ   NOT NULL
);

CREATE TABLE attempt (
    id                 UUID PRIMARY KEY,
    payout_id          UUID          NOT NULL REFERENCES payout (id),
    decision_id        UUID          NOT NULL REFERENCES route_decision (id),
    attempt_no         INT           NOT NULL,
    route_id           VARCHAR(64)   NOT NULL REFERENCES route (route_id),
    status             VARCHAR(16)   NOT NULL,
    partner_reference  VARCHAR(64),
    reason_text        VARCHAR(500),
    iso_reason         VARCHAR(8),
    latency_ms         BIGINT        NOT NULL,
    fee_amount         NUMERIC(18, 2) NOT NULL,
    created_at         TIMESTAMPTZ   NOT NULL
);

CREATE INDEX attempt_payout ON attempt (payout_id);
CREATE INDEX decision_payout ON route_decision (payout_id);

-- Partners and rails mirror the route-policy simulator. Fees and limits are illustrative.
INSERT INTO route (route_id, partner, rail, corridors, fee_bps, fixed_fee, nominal_hours, max_amount) VALUES
 ('atlas-swift',  'atlas-bank',   'SWIFT_GPI', 'INR-EUR,INR-USD,INR-GBP,INR-AED,INR-SGD', 30, 12, 30,  250000),
 ('harbor-swift', 'harbor-fx',    'SWIFT_GPI', 'INR-EUR,INR-USD,INR-GBP,INR-AED,INR-SGD', 18,  6, 36,  250000),
 ('summit-sepa',  'summit-rails', 'SEPA_INST', 'INR-EUR',                                 12,  3,  2,  100000),
 ('meridian-rtp', 'meridian-pay', 'LOCAL_RTP', 'INR-GBP,INR-AED,INR-SGD',                 15,  2,  1,   50000),
 ('orbit-wallet', 'orbit-wallet', 'WALLET',    'INR-USD,INR-AED,INR-SGD',                 25,  1,  0.5, 10000);
