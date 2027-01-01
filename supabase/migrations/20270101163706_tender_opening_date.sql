-- Some issuers only specify a calendar day. Do not invent a time of day.
ALTER TABLE tender.offers ADD COLUMN IF NOT EXISTS opens_on date
    CHECK (opens_on IS NULL OR opens IS NULL);
