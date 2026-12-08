CREATE TABLE generations_new (generation_id TEXT PRIMARY KEY, application_id TEXT NOT NULL, application_revision INTEGER NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id), template_id TEXT NOT NULL, template_revision INTEGER NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(application_id,application_revision) REFERENCES application_versions(application_id,revision), FOREIGN KEY(template_id,template_revision) REFERENCES template_versions(template_id,revision));
INSERT INTO generations_new SELECT generation_id,application_id,application_revision,snapshot_id,template_id,template_revision,payload_json,created_at FROM generations;
DROP TABLE generations;
ALTER TABLE generations_new RENAME TO generations;
CREATE INDEX generations_by_application ON generations(application_id,application_revision);
ALTER TABLE snapshots ADD COLUMN fact_boundary INTEGER;
ALTER TABLE snapshots ADD COLUMN overrides_json TEXT;
