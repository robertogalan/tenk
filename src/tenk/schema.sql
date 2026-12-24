CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS companies (
  cik     integer PRIMARY KEY,
  ticker  text NOT NULL UNIQUE,
  name    text NOT NULL
);

CREATE TABLE IF NOT EXISTS filings (
  accession   text PRIMARY KEY,
  cik         integer NOT NULL REFERENCES companies,
  form        text NOT NULL,
  fiscal_year integer NOT NULL,
  period_end  date NOT NULL,
  filed       date NOT NULL,
  url         text NOT NULL,
  fingerprint text NOT NULL
);

CREATE TABLE IF NOT EXISTS passages (
  id         text PRIMARY KEY,
  accession  text NOT NULL REFERENCES filings ON DELETE CASCADE,
  position   integer NOT NULL,
  item       text NOT NULL,
  heading    text NOT NULL,
  url        text NOT NULL,
  kind       text NOT NULL CHECK (kind IN ('text', 'table')),
  body       text NOT NULL,
  embedding  vector(384) NOT NULL,
  words      tsvector GENERATED ALWAYS AS (to_tsvector('english', heading || ' ' || body)) STORED,
  UNIQUE (accession, position)
);
CREATE INDEX IF NOT EXISTS passages_words ON passages USING gin (words);
CREATE INDEX IF NOT EXISTS passages_embedding ON passages USING hnsw (embedding vector_cosine_ops);

-- One row per figure per filing, so an older value stays visible after a restatement.
CREATE TABLE IF NOT EXISTS facts (
  cik        integer NOT NULL REFERENCES companies,
  concept    text NOT NULL,
  unit       text NOT NULL,
  start_date date,
  end_date   date NOT NULL,
  value      numeric NOT NULL,
  accession  text NOT NULL,
  form       text NOT NULL,
  filed      date NOT NULL,
  UNIQUE NULLS NOT DISTINCT (cik, concept, unit, start_date, end_date, accession)
);

CREATE TABLE IF NOT EXISTS runs (
  id        text PRIMARY KEY,
  created   timestamptz NOT NULL DEFAULT now(),
  question  text NOT NULL,
  model     text NOT NULL,
  status    text NOT NULL,
  result    jsonb,
  usage     jsonb NOT NULL DEFAULT '{}',
  ms        integer NOT NULL DEFAULT 0,
  traces    text[] NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS spans (
  trace_id   text NOT NULL,
  span_id    text NOT NULL,
  parent_id  text,
  name       text NOT NULL,
  started    timestamptz NOT NULL,
  ms         double precision NOT NULL,
  attributes jsonb NOT NULL,
  PRIMARY KEY (trace_id, span_id)
);
