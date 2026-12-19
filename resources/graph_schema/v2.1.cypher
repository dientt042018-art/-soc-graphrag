CREATE CONSTRAINT kg21_event_id IF NOT EXISTS
FOR (n:Event) REQUIRE n.record_id IS UNIQUE;
CREATE CONSTRAINT kg21_entity_id IF NOT EXISTS
FOR (n:Entity) REQUIRE n.entity_id IS UNIQUE;
CREATE CONSTRAINT kg21_source_ip_id IF NOT EXISTS
FOR ()-[r:SOURCE_IP]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_destination_ip_id IF NOT EXISTS
FOR ()-[r:DESTINATION_IP]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_has_account_id IF NOT EXISTS
FOR ()-[r:HAS_ACCOUNT]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_actor_account_id IF NOT EXISTS
FOR ()-[r:ACTOR_ACCOUNT]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_source_device_id IF NOT EXISTS
FOR ()-[r:SOURCE_DEVICE]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_target_device_id IF NOT EXISTS
FOR ()-[r:TARGET_DEVICE]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_observed_on_id IF NOT EXISTS
FOR ()-[r:OBSERVED_ON]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_queries_domain_id IF NOT EXISTS
FOR ()-[r:QUERIES_DOMAIN]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_dns_answer_ip_id IF NOT EXISTS
FOR ()-[r:DNS_ANSWER_IP]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_dns_answer_domain_id IF NOT EXISTS
FOR ()-[r:DNS_ANSWER_DOMAIN]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_target_domain_id IF NOT EXISTS
FOR ()-[r:TARGET_DOMAIN]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_requests_url_id IF NOT EXISTS
FOR ()-[r:REQUESTS_URL]-() REQUIRE r.rel_id IS UNIQUE;
CREATE CONSTRAINT kg21_references_id IF NOT EXISTS
FOR ()-[r:REFERENCES]-() REQUIRE r.rel_id IS UNIQUE;
CREATE RANGE INDEX kg21_event_scope_class_time IF NOT EXISTS
FOR (n:Event) ON (n.environment_id, n.class_uid, n.record_time_ms);
CREATE RANGE INDEX kg21_event_sensor_flow IF NOT EXISTS
FOR (n:Event) ON (n.environment_id, n.sensor_scope, n.native_flow_id);
CREATE RANGE INDEX kg21_auth_host_time IF NOT EXISTS
FOR (n:Authentication) ON (n.environment_id, n.host_scope, n.record_time_ms);
CREATE RANGE INDEX kg21_entity_value IF NOT EXISTS
FOR (n:Entity) ON (n.environment_id, n.entity_type, n.identity_value);
