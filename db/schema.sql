-- FraudLens curated query layer (PostgreSQL).
-- Raw data stays in S3. These tables hold only small, query-ready results:
-- reviewer features, model scores, aggregates, evidence rows, pipeline stats and chat history.

DROP VIEW  IF EXISTS v_reviewer CASCADE;
DROP TABLE IF EXISTS reviewer_scores, reviewer_features, product_stats, store_stats,
                     monthly_trends, flagged_reviews, pipeline_stats CASCADE;

CREATE TABLE reviewer_features (
    reviewer_id               TEXT PRIMARY KEY,
    n_reviews                 INTEGER NOT NULL,
    span_days                 INTEGER,
    reviews_per_day           DOUBLE PRECISION,
    max_reviews_one_day       INTEGER,
    avg_rating                DOUBLE PRECISION,
    rating_std                DOUBLE PRECISION,
    pct_five_star             DOUBLE PRECISION,
    pct_one_star              DOUBLE PRECISION,
    verified_ratio            DOUBLE PRECISION,
    avg_abs_dev_from_product  DOUBLE PRECISION,
    dup_text_ratio            DOUBLE PRECISION,
    avg_review_len            DOUBLE PRECISION,
    avg_helpful_votes         DOUBLE PRECISION,
    n_stores                  INTEGER,
    top_store_share           DOUBLE PRECISION,
    first_review_date         DATE,
    last_review_date          DATE
);

CREATE TABLE reviewer_scores (
    reviewer_id          TEXT PRIMARY KEY REFERENCES reviewer_features(reviewer_id),
    anomaly_score        DOUBLE PRECISION NOT NULL,   -- higher = easier to isolate = more unusual
    anomaly_rank         INTEGER NOT NULL,            -- 1 = most unusual
    anomaly_pct          DOUBLE PRECISION NOT NULL,   -- percentile, 100 = most unusual
    model_flag           BOOLEAN NOT NULL,            -- in the top N percent by anomaly score
    rule_burst           BOOLEAN NOT NULL,
    rule_extreme_ratings BOOLEAN NOT NULL,
    rule_low_verified    BOOLEAN NOT NULL,
    rule_duplicate_text  BOOLEAN NOT NULL,
    rule_high_volume     BOOLEAN NOT NULL,
    n_rules              INTEGER NOT NULL,
    is_flagged           BOOLEAN NOT NULL,            -- model_flag OR 2+ rules
    reasons              TEXT
);
CREATE INDEX ix_scores_rank ON reviewer_scores (anomaly_rank);
CREATE INDEX ix_scores_flagged ON reviewer_scores (is_flagged);

CREATE TABLE product_stats (
    parent_asin               TEXT PRIMARY KEY,
    product_title             TEXT,
    store                     TEXT,
    main_category             TEXT,
    listed_avg_rating         DOUBLE PRECISION,
    price                     DOUBLE PRECISION,
    n_reviews                 INTEGER,
    avg_rating                DOUBLE PRECISION,
    n_flagged_reviews         INTEGER,
    n_flagged_reviewers       INTEGER,
    unverified_share          DOUBLE PRECISION,
    avg_rating_unflagged_only DOUBLE PRECISION,
    flagged_share             DOUBLE PRECISION,
    rating_inflation          DOUBLE PRECISION   -- avg rating minus avg rating without flagged reviewers
);
CREATE INDEX ix_product_store ON product_stats (store);

CREATE TABLE store_stats (
    store               TEXT PRIMARY KEY,
    n_products          INTEGER,
    n_reviews           INTEGER,
    avg_rating          DOUBLE PRECISION,
    n_flagged_reviews   INTEGER,
    n_flagged_reviewers INTEGER,
    unverified_share    DOUBLE PRECISION,
    flagged_share       DOUBLE PRECISION
);

CREATE TABLE monthly_trends (
    review_month      TEXT PRIMARY KEY,   -- 'YYYY-MM'
    n_reviews         INTEGER,
    n_flagged_reviews INTEGER,
    n_reviewers       INTEGER,
    unverified_share  DOUBLE PRECISION,
    avg_rating        DOUBLE PRECISION,
    flagged_share     DOUBLE PRECISION
);

CREATE TABLE flagged_reviews (
    reviewer_id       TEXT REFERENCES reviewer_features(reviewer_id),
    parent_asin       TEXT,
    product_title     TEXT,
    store             TEXT,
    rating            DOUBLE PRECISION,
    verified_purchase BOOLEAN,
    helpful_vote      INTEGER,
    review_date       DATE,
    title             TEXT,
    text_snippet      TEXT
);
CREATE INDEX ix_flagged_reviews_reviewer ON flagged_reviews (reviewer_id);

CREATE TABLE pipeline_stats (
    name  TEXT PRIMARY KEY,   -- e.g. s01_cleaning_stats, s03_score_summary, s03b_sanity_check
    value JSONB NOT NULL
);

-- Chat history is kept across reloads (not dropped above)
CREATE TABLE IF NOT EXISTS chat_sessions (
    id         BIGSERIAL PRIMARY KEY,
    session_id TEXT NOT NULL,
    role       TEXT NOT NULL,       -- 'user' | 'assistant'
    content    TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Convenience view the agent uses most: features + scores in one row per reviewer
CREATE VIEW v_reviewer AS
SELECT f.*, s.anomaly_score, s.anomaly_rank, s.anomaly_pct, s.model_flag, s.n_rules, s.is_flagged,
       s.rule_burst, s.rule_extreme_ratings, s.rule_low_verified, s.rule_duplicate_text, s.rule_high_volume,
       s.reasons
FROM reviewer_features f JOIN reviewer_scores s USING (reviewer_id);

-- Grants for the read-only agent role (the role itself is created once by db/setup_roles.sql)
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'fraudlens_reader') THEN
    GRANT USAGE ON SCHEMA public TO fraudlens_reader;
    GRANT SELECT ON ALL TABLES IN SCHEMA public TO fraudlens_reader;
    REVOKE SELECT ON chat_sessions FROM fraudlens_reader;
  END IF;
END $$;
