from soc_graphrag.modules.graphrag.evidence_exchange import key, members

RID = "00000000-0000-5000-8000-000000000001"
SECOND = "00000000-0000-5000-8000-000000000002"
ENTITY = "b" * 64
PIN = "a" * 64


def response(entity, *, complete=True):
    event = lambda identifier: dict(props=dict(record_id=identifier, projection_fingerprint=PIN))
    edge = dict(record_id=RID, entity_id=ENTITY, type="SOURCE_IP", props=dict(rel_id="c"*64))
    references = [
        dict(reference=dict(stage=1, kind="relationships", key="path"),
             data=dict(event_id=RID, entity_id=ENTITY, edges=[edge])),
        dict(reference=dict(stage=1, kind="correlations", key="E1"),
             data=dict(seed_id=RID, match_id=SECOND, rule="EC.03-O", version="1", outcome="OBSERVATION_CANDIDATE")),
        dict(reference=dict(stage=1, kind="aggregations", key="E2"), data=dict(count=2)),
    ]
    return dict(graph=dict(events=[event(RID), event(SECOND)], entities=[dict(props=entity)]), evidence=references,
                experiment=dict(sections=[dict(outputs=[dict(complete=complete,matches=[dict(citation="E1")])])]))


def test_only_complete_typed_evidence_has_membership():
    entity = dict(entity_id=ENTITY, identity_scope="scope-a")
    result = response(entity)
    manifest = members(result, scopes=["scope-a"])
    path, pair, count = [key(row["reference"]) for row in result["evidence"]]
    assert set(manifest) == {path, pair}
    assert manifest[pair]["events"] == {RID:PIN,SECOND:PIN}
    assert manifest[pair]["pair"]["outcome"] == "OBSERVATION_CANDIDATE"
    assert count not in manifest
    assert path not in members(response(dict(entity, scope_eligible=False)), scopes=["scope-a"])
    assert path not in members(result, scopes=["scope-b"])
    assert pair not in members(response(entity, complete=False), scopes=["scope-a"])
    result["evidence"][0]["data"]["other_id"] = SECOND
    assert path not in members(result, scopes=["scope-a"])


def test_selection_limit_from_workspace_contract():
    import pytest
    from pydantic import ValidationError
    from soc_graphrag.api.graphrag import WorkspaceQuery

    data = dict(question="List events", mode="QUERY")
    for size in (0,1,8):
        request = WorkspaceQuery(**data, selected_objects=[dict(kind="event", id=RID, projection_fingerprint=PIN)] * size)
        assert len(request.selected_objects) == size
    with pytest.raises(ValidationError):
        WorkspaceQuery(**data, selected_objects=[dict(kind="entity", id=ENTITY)] * 9)
    with pytest.raises(ValidationError):
        WorkspaceQuery(**data, selected_objects=[dict(kind="event", id=RID)])
