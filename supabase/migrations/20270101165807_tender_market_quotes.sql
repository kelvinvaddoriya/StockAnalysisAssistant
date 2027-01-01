-- Keep the old ticker cache intact for rollback. New prices always identify the security.
CREATE TABLE IF NOT EXISTS tender.market_quotes (
  isin text NOT NULL CHECK (isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'),
  feed text NOT NULL CHECK (feed IN ('daily','intraday')),
  price numeric NOT NULL CHECK (price > 0),
  currency text NOT NULL CHECK (currency = 'EUR'),
  venue text NOT NULL, provider text NOT NULL, indicative boolean NOT NULL,
  as_of timestamptz NOT NULL, checked timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (isin,feed)
);
ALTER TABLE tender.market_quotes ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON tender.market_quotes FROM PUBLIC;
