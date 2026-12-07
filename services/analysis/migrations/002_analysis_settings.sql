CREATE TABLE analysis_settings (
    singleton BOOLEAN PRIMARY KEY DEFAULT TRUE CHECK (singleton),
    llm_enabled BOOLEAN NOT NULL DEFAULT FALSE
);

INSERT INTO analysis_settings DEFAULT VALUES;
