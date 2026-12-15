CREATE CONSTRAINT kg_normalized_record_id IF NOT EXISTS
FOR (n:NormalizedRecord) REQUIRE n.record_id IS UNIQUE;
CREATE CONSTRAINT kg_entity_id IF NOT EXISTS
FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE;
CREATE CONSTRAINT kg_entity_ref_id IF NOT EXISTS
FOR (n:EntityRef) REQUIRE n.ref_id IS UNIQUE;
CREATE CONSTRAINT kg_observation_id IF NOT EXISTS
FOR (n:Observation) REQUIRE n.observation_id IS UNIQUE;
CREATE CONSTRAINT kg_participant_rel_id IF NOT EXISTS
FOR ()-[r:HAS_PARTICIPANT]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_address_rel_id IF NOT EXISTS
FOR ()-[r:HAS_ADDRESS]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_observation_rel_id IF NOT EXISTS
FOR ()-[r:HAS_OBSERVATION]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_refers_rel_id IF NOT EXISTS
FOR ()-[r:REFERS_TO]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg_resolution_rel_id IF NOT EXISTS
FOR ()-[r:RESOLVED_TO]-() REQUIRE r.rel_id IS UNIQUE;
CREATE RANGE INDEX kg_record_scope_time IF NOT EXISTS
FOR (n:NormalizedRecord) ON (n.environment_id, n.record_time);
CREATE RANGE INDEX kg_ref_scope_ip IF NOT EXISTS
FOR (n:EntityRef) ON (n.environment_id, n.ip_value);
