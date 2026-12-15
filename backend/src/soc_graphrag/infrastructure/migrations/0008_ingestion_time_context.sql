ALTER TABLE raw_records ADD COLUMN time_context TEXT CHECK (
    time_context IS NULL OR (json_valid(time_context) AND json_type(time_context) = 'object')
);

-- Keep historical rows written under 0007 readable. Apply current policy to new rows.
CREATE TRIGGER normalized_events_require_time_on_insert
BEFORE INSERT ON normalized_events
WHEN NEW.event_time IS NULL OR NEW.validation_status = 'INVALID'
    OR json_type(NEW.payload_json, '$.time') IS NOT 'integer'
    OR json_extract(NEW.payload_json, '$.time') IS NOT NEW.event_time
BEGIN
    SELECT RAISE(ABORT, 'normalized event requires validated time');
END;
