-- Only the backend's DATABASE_URL owner accesses these tables. Never expose
-- this schema to PostgREST. Owner bypass is intentional, including for RLS.
CREATE SCHEMA IF NOT EXISTS tender;
REVOKE ALL ON SCHEMA tender FROM PUBLIC;

CREATE TABLE IF NOT EXISTS tender.runs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  started timestamptz NOT NULL DEFAULT now(),
  finished timestamptz,
  outcome text NOT NULL DEFAULT 'running' CHECK (outcome IN ('running','ok','partial','failed')),
  detail jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS tender_success ON tender.runs(outcome,finished DESC);

CREATE TABLE IF NOT EXISTS tender.sources (
  url text PRIMARY KEY CHECK (url LIKE 'https://%'),
  etag text, modified text, checked timestamptz, digest text,
  links jsonb NOT NULL DEFAULT '[]', extracted jsonb, failure text, retry_after timestamptz
);

CREATE TABLE IF NOT EXISTS tender.offers (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  isin text NOT NULL CHECK (isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'),
  offer_ref text NOT NULL, company text NOT NULL, country char(2) NOT NULL,
  currency char(3) NOT NULL, ticker text, exchange text, zone text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('fixed','auction')),
  price numeric CHECK(price>0), high numeric CHECK(high>=price), final_price numeric CHECK(final_price>0),
  announced date, record_date date, opens timestamptz, closes timestamptz,
  shares bigint CHECK(shares>0), amount numeric CHECK(amount>0),
  tendered bigint CHECK(tendered>=0), accepted bigint CHECK(accepted>=0),
  reported_ratio numeric CHECK(reported_ratio BETWEEN 0 AND 100),
  result boolean NOT NULL DEFAULT false, cancelled boolean NOT NULL DEFAULT false,
  source text NOT NULL, provenance jsonb NOT NULL, verified timestamptz NOT NULL,
  version int NOT NULL DEFAULT 1,
  UNIQUE (isin,offer_ref),
  CHECK (COALESCE(announced::timestamp,opens,closes) IS NOT NULL),
  CHECK (opens IS NULL OR opens<closes),
  CHECK (accepted<=tendered AND accepted<=shares),
  CHECK (NOT (cancelled AND result))
);
CREATE INDEX IF NOT EXISTS tender_dates ON tender.offers(closes DESC,id);
CREATE INDEX IF NOT EXISTS tender_country ON tender.offers(country,closes);
CREATE INDEX IF NOT EXISTS tender_symbols ON tender.offers(ticker);
CREATE TABLE IF NOT EXISTS tender.documents (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  url text NOT NULL, digest text NOT NULL, fetched timestamptz NOT NULL DEFAULT now(),
  proposal jsonb NOT NULL, reason text,
  state text NOT NULL CHECK (state IN ('pending','published','rejected')),
  reviewed_by text, reviewed_at timestamptz, offer_id bigint REFERENCES tender.offers,
  UNIQUE(url,digest)
);
CREATE INDEX IF NOT EXISTS tender_review ON tender.documents(state,id DESC);
CREATE TABLE IF NOT EXISTS tender.versions (
  offer_id bigint REFERENCES tender.offers, version int NOT NULL,
  document_id bigint NOT NULL REFERENCES tender.documents, snapshot jsonb NOT NULL,
  changed text[] NOT NULL, created timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (offer_id,version)
);
CREATE TABLE IF NOT EXISTS tender.alerts (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  offer_id bigint NOT NULL REFERENCES tender.offers, event text NOT NULL,
  occurrence text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
  UNIQUE (offer_id,event,occurrence)
);
CREATE INDEX IF NOT EXISTS tender_alert_time ON tender.alerts(created DESC);
CREATE TABLE IF NOT EXISTS tender.quotes (
  ticker text PRIMARY KEY, price numeric NOT NULL CHECK (price>0), currency char(3) NOT NULL,
  provider text NOT NULL, as_of text, checked timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tender.universe (
  isin text PRIMARY KEY, lei text NOT NULL, company text NOT NULL, venues text[] NOT NULL,
  as_of date NOT NULL
);
CREATE INDEX IF NOT EXISTS tender_lei ON tender.universe(lei);

CREATE TABLE IF NOT EXISTS tender.batches (
  feed text NOT NULL, stamp timestamptz NOT NULL, processed timestamptz NOT NULL DEFAULT now(),
  articles int NOT NULL, candidates int NOT NULL, PRIMARY KEY (feed,stamp)
);
CREATE INDEX IF NOT EXISTS tender_batch_time ON tender.batches(stamp);

CREATE TABLE IF NOT EXISTS tender.reports (
  url text PRIMARY KEY, seen timestamptz NOT NULL, company text NOT NULL,
  lei text NOT NULL, event text NOT NULL, title_hash text NOT NULL,
  UNIQUE(lei,title_hash)
);
CREATE INDEX IF NOT EXISTS tender_report_time ON tender.reports(seen DESC);
CREATE TABLE IF NOT EXISTS tender.administrator (
  singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton), user_id uuid UNIQUE NOT NULL
);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['runs','sources','offers','documents','versions','alerts','quotes',
      'universe','batches','reports','administrator'] LOOP
    EXECUTE format('ALTER TABLE tender.%I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('REVOKE ALL ON tender.%I FROM PUBLIC', t);
  END LOOP;
END $$;
