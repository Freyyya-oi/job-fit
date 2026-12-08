CREATE TABLE workspace_meta (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace_id TEXT NOT NULL UNIQUE,
 schema_version INTEGER NOT NULL CHECK(schema_version>=1), change_sequence INTEGER NOT NULL CHECK(change_sequence>=0), created_at TEXT NOT NULL);
CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, checksum TEXT NOT NULL, applied_at TEXT NOT NULL, tool_version TEXT NOT NULL);
CREATE TABLE requests (request_id TEXT PRIMARY KEY, command TEXT NOT NULL, payload_hash TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('success','rejected')), response_json TEXT NOT NULL CHECK(json_valid(response_json)), created_at TEXT NOT NULL);
CREATE TABLE file_operations (operation_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, payload_hash TEXT NOT NULL,
 kind TEXT NOT NULL, resource_key TEXT NOT NULL, state TEXT NOT NULL CHECK(state IN ('staging','prepared','published','registered','failed','quarantined')),
 manifest_json TEXT NOT NULL CHECK(json_valid(manifest_json)), expected_head_json TEXT NOT NULL CHECK(json_valid(expected_head_json)),
 lease_token TEXT, lease_expires_at TEXT, error_json TEXT CHECK(error_json IS NULL OR json_valid(error_json)), created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX operations_request ON file_operations(request_id,kind);
CREATE INDEX operations_state ON file_operations(state,updated_at);
CREATE TABLE resource_leases (resource_key TEXT PRIMARY KEY, operation_id TEXT NOT NULL REFERENCES file_operations(operation_id), token TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE sources (source_id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('file','user_text')), file_hash TEXT, relative_path TEXT, text TEXT, created_at TEXT NOT NULL,
 CHECK((kind='file' AND file_hash IS NOT NULL AND relative_path IS NOT NULL AND text IS NULL) OR (kind='user_text' AND text IS NOT NULL AND file_hash IS NULL AND relative_path IS NULL)));
CREATE UNIQUE INDEX source_file_hash ON sources(file_hash) WHERE kind='file';
CREATE TABLE authorizations (authorization_id TEXT PRIMARY KEY, user_source_id TEXT NOT NULL REFERENCES sources(source_id), mode TEXT NOT NULL CHECK(mode IN ('reviewed','direct')),
 scope_json TEXT NOT NULL CHECK(json_valid(scope_json)), fingerprints_json TEXT NOT NULL CHECK(json_valid(fingerprints_json)), created_at TEXT NOT NULL);
CREATE TABLE mutations (mutation_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE, authorization_id TEXT NOT NULL REFERENCES authorizations(authorization_id),
 target_kind TEXT NOT NULL CHECK(target_kind IN ('experience','profile')), effects_json TEXT NOT NULL CHECK(json_valid(effects_json)), change_sequence INTEGER NOT NULL UNIQUE CHECK(change_sequence>0), created_at TEXT NOT NULL);
CREATE TABLE experiences (experience_id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
CREATE TABLE experience_versions (experience_id TEXT NOT NULL REFERENCES experiences(experience_id), revision INTEGER NOT NULL CHECK(revision>0), mutation_id TEXT NOT NULL REFERENCES mutations(mutation_id),
 status TEXT NOT NULL CHECK(status IN ('active','archived')), type TEXT NOT NULL CHECK(type IN ('internship','project','campus')), title TEXT NOT NULL, organization TEXT, role TEXT, start_date TEXT, end_date TEXT, is_current INTEGER CHECK(is_current IN (0,1)),
 body_json TEXT NOT NULL CHECK(json_valid(body_json) AND json_type(body_json)='object'), content_schema_version INTEGER NOT NULL CHECK(content_schema_version>0), content_hash TEXT NOT NULL, committed_at TEXT NOT NULL,
 PRIMARY KEY(experience_id,revision), CHECK(is_current IS NOT 1 OR end_date IS NULL));
CREATE TABLE experience_heads (experience_id TEXT PRIMARY KEY REFERENCES experiences(experience_id), revision INTEGER NOT NULL, FOREIGN KEY(experience_id,revision) REFERENCES experience_versions(experience_id,revision));
CREATE TABLE profiles (profile_id TEXT PRIMARY KEY CHECK(profile_id='personal'), created_at TEXT NOT NULL);
CREATE TABLE profile_versions (profile_id TEXT NOT NULL REFERENCES profiles(profile_id), revision INTEGER NOT NULL CHECK(revision>0), mutation_id TEXT NOT NULL REFERENCES mutations(mutation_id),
 items_json TEXT NOT NULL CHECK(json_valid(items_json) AND json_type(items_json)='array'), content_schema_version INTEGER NOT NULL CHECK(content_schema_version>0), content_hash TEXT NOT NULL, committed_at TEXT NOT NULL, PRIMARY KEY(profile_id,revision));
CREATE TABLE profile_head (profile_id TEXT PRIMARY KEY REFERENCES profiles(profile_id), revision INTEGER NOT NULL, FOREIGN KEY(profile_id,revision) REFERENCES profile_versions(profile_id,revision));
CREATE INDEX exp_mutation ON experience_versions(mutation_id);
CREATE INDEX profile_mutation ON profile_versions(mutation_id);
CREATE INDEX authorization_source ON authorizations(user_source_id);
CREATE INDEX mutation_authorization ON mutations(authorization_id);
