CREATE VIEW jobfit_current_experiences AS
SELECT v.experience_id, v.revision, v.type, v.title, v.organization,
       v.role, v.start_date, v.end_date, v.is_current, v.body_json
FROM experience_heads AS h
JOIN experience_versions AS v
  ON v.experience_id = h.experience_id AND v.revision = h.revision
WHERE v.status = 'active';

CREATE VIEW jobfit_current_facts AS
SELECT e.experience_id, e.revision, e.type, e.title, e.organization, e.role,
       json_extract(e.body_json, '$.background') AS background,
       json_extract(e.body_json, '$.limitations') AS experience_limitations_json,
       json_extract(e.body_json, '$.details') AS details_json,
       json_extract(f.value, '$.fact_id') AS fact_id,
       json_extract(f.value, '$.text') AS text,
       json_extract(f.value, '$.kind') AS kind,
       json_extract(f.value, '$.contribution') AS contribution,
       json_extract(f.value, '$.completion_status') AS completion_status,
       json_extract(f.value, '$.limitations') AS limitations_json,
       json_extract(f.value, '$.evidence') AS evidence_json
FROM jobfit_current_experiences AS e, json_each(e.body_json, '$.facts') AS f
WHERE json_extract(f.value, '$.status') = 'active';

CREATE VIEW jobfit_current_profile AS
SELECT v.revision, json_extract(i.value, '$.item_id') AS item_id,
       json_extract(i.value, '$.section') AS section,
       json_extract(i.value, '$.fields') AS fields_json,
       json_extract(i.value, '$.field_evidence') AS field_evidence_json
FROM profile_head AS h
JOIN profile_versions AS v ON v.profile_id = h.profile_id AND v.revision = h.revision,
     json_each(v.items_json) AS i
WHERE h.profile_id = 'personal' AND json_extract(i.value, '$.status') = 'active';
