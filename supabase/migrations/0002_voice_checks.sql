-- Scores for translated messages. Row level security on, no policies: server only.
CREATE TABLE voice_checks (
	id SERIAL NOT NULL, 
	language VARCHAR(10) NOT NULL, 
	kind VARCHAR(10) NOT NULL, 
	seconds FLOAT NOT NULL, 
	heard VARCHAR(10) NOT NULL, 
	meaning VARCHAR(10) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
alter table voice_checks enable row level security;
