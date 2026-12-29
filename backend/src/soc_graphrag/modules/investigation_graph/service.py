"""Persist references and verify them using the local Explorer's existing reader."""

from collections import Counter
from logging import getLogger
from time import monotonic
from uuid import uuid4

from soc_graphrag.modules.auth.models import AuthError
from soc_graphrag.modules.graphrag.evidence_exchange import DEADLINE, LIFETIME_MS, manifest, verify

from soc_graphrag.modules.graphrag.graph_retrieval.evidence import CorrelateEvent, EvidenceRetrievalService
from soc_graphrag.modules.graphrag.graph_retrieval.graph import GraphQueryLimit, StaleProjection
from soc_graphrag.modules.graphrag.graph_retrieval.reader import DeadlineDriver
from soc_graphrag.modules.knowledge_graph.schema_v21 import SchemaV21Error

from .repository import Conflict, Invalid, encode, now

OVERLAY_READS = 12
RESPONSE_BYTES = 8 * 1024 * 1024
logger = getLogger(__name__)


def split_nodes(nodes):
    return ({key: node["pin"] for key, node in nodes.items() if node["kind"] == "event"},
            [key for key, node in nodes.items() if node["kind"] == "entity"])


def unique(items):
    result = {str(item.id): item.model_dump(mode="json") for item in items}
    if len(result) != len(items):
        raise Invalid()
    return result


def overlay_batches(reader, links, pins):
    bundles = {}
    verified = {}
    for key, link in links.items():
        source, target, rule = (link[field] for field in ("source", "target", "rule"))
        query = (source, rule)
        if query not in bundles:
            if len(bundles) >= OVERLAY_READS:
                continue
            bundles[query] = EvidenceRetrievalService(reader).retrieve(CorrelateEvent(source, rule))
        bundle = bundles[query]
        if not bundle.metadata["complete"]:
            continue
        current = {row["props"]["record_id"]: row["props"]["projection_fingerprint"]
                   for row in bundle.data["events"]}
        if any(current.get(node) != pins[node] for node in (source, target)):
            continue
        pair = next((row for row in bundle.data["correlations"] if row["matched_record_id"] == target), None)
        if pair and pair["rule_version"] == link["version"]:
            verified[key] = dict(pair, fields=bundle.metadata["rule_fields"],
                                 coverage=bundle.metadata["coverage"], complete=True)
    return verified



def origin_nodes(claim):
    return {key for item in claim["items"].values() for key in [*item["events"], *item["entities"]]}


def overlay_key(pair):
    return f"correlation:{pair['rule']}:{pair['seed_record_id']}:{pair['matched_record_id']}"


def index_batch(batch):
    nodes = {e["props"]["record_id"]: ("event", e["props"]["projection_fingerprint"]) for e in batch["events"]}
    nodes.update({e["props"]["entity_id"]: ("entity", None) for e in batch["entities"]})
    links = {edge["props"]["rel_id"]: dict(id=edge["props"]["rel_id"], source=edge["record_id"],
             target=edge["entity_id"], rule=None, version=None) for edge in batch["relationships"]}
    links.update({overlay_key(pair): dict(id=overlay_key(pair), source=pair["seed_record_id"],
                 target=pair["matched_record_id"], rule=pair["rule"], version=pair["rule_version"])
                 for pair in batch["overlays"]})
    return nodes, links


class InvestigationService:
    def __init__(self, repository, make_reader):
        self.repo = repository
        self.make_reader = make_reader

    def import_evidence(self, graph_id, request):
        self.repo.get(graph_id)
        try:
            claim = manifest(self.repo.database, str(request.response_id), [ref.model_dump() for ref in request.evidence])
            batch = verify(self.make_reader(), claim, monotonic() + DEADLINE)
        except AuthError:
            raise
        except Exception as error:
            raise Invalid() from error
        token = str(uuid4())
        token = self.repo.stage_import(graph_id, token, claim, now() + LIFETIME_MS)
        return dict(batch, import_id=token)

    def resolve(self, graph_id):
        deadline = monotonic() + DEADLINE
        row = self.repo.get(graph_id)
        doc = row.pop("document")
        origins = doc.get("workspace_origins", {})
        restricted = set().union(*(origin_nodes(claim) for claim in origins.values())) & doc["nodes"].keys()
        events, entities = split_nodes({key: node for key, node in doc["nodes"].items() if key not in restricted})
        data = dict(events=[], entities=[], relationships=[], statuses=dict.fromkeys(doc["nodes"], "unchecked"))
        overlays = {}
        if events or entities:
            try:
                reader = self.make_reader()
                if hasattr(reader, "driver"):
                    reader.driver = DeadlineDriver(reader.driver, deadline, retry=False)
                data = reader.hydrate_investigation(events, entities)
            except Exception as error:
                logger.warning("Investigation evidence unavailable (%s)", type(error).__name__)
            else:
                candidates = {key: link for key, link in doc["links"].items() if link["rule"]
                              and all(data["statuses"].get(link[end]) == "resolved" for end in ("source", "target"))}
                try:
                    overlays = overlay_batches(reader, candidates, events)
                except Exception as error:
                    logger.warning("Investigation overlays unavailable (%s)", type(error).__name__)
        if restricted:
            statuses = data["statuses"]
            statuses.update(dict.fromkeys(restricted, "unchecked"))
            failed = set()
            origin_events, origin_entities, origin_edges = {}, {}, {}
            for claim in origins.values():
                try:
                    batch = verify(self.make_reader(), claim, deadline)
                except Exception as error:
                    logger.warning("Investigation origin unavailable (%s)", type(error).__name__)
                    members = origin_nodes(claim)
                    failed.update(members)
                    status = "stale" if isinstance(error, StaleProjection) else (
                        "unavailable" if isinstance(error, (ValueError, StopIteration)) and not isinstance(error, GraphQueryLimit)
                        else "unchecked")
                    statuses.update(dict.fromkeys(members & restricted, status))
                    continue
                origin_events.update({e["props"]["record_id"]: e for e in batch["events"]})
                origin_entities.update({e["props"]["entity_id"]: e for e in batch["entities"]})
                origin_edges.update({edge["props"]["rel_id"]: edge for edge in batch["relationships"]})
                overlays.update({overlay_key(pair): pair for pair in batch["overlays"]})
            valid = restricted - failed
            valid = {key for key in valid if (key in origin_entities or
                     origin_events.get(key, {}).get("props", {}).get("projection_fingerprint") == doc["nodes"][key]["pin"])}
            statuses.update(dict.fromkeys(valid, "resolved"))
            data["events"].extend(origin_events[key] for key in valid & origin_events.keys())
            data["entities"].extend(origin_entities[key] for key in valid & origin_entities.keys())
            data["relationships"].extend(edge for edge in origin_edges.values()
                                         if edge["record_id"] in valid and edge["entity_id"] in valid)
            overlays = {key: pair for key, pair in overlays.items() if key in doc["links"]
                        and doc["links"][key]["version"] == pair["rule_version"]
                        and all(statuses.get(pair[k]) == "resolved" for k in ("seed_record_id", "matched_record_id"))}
        physical = {key: link for key, link in doc["links"].items() if not link["rule"]}
        data["relationships"] = [edge for edge in data["relationships"]
                                 if physical.get(edge["props"]["rel_id"], {}).get("source") == edge["record_id"]
                                 and physical[edge["props"]["rel_id"]]["target"] == edge["entity_id"]]
        statuses = data.pop("statuses", {})
        result = dict(row, **data, overlays=list(overlays.values()), coverage=Counter(statuses.values()),
                    pending=[{"id": key, "status": status} for key, status in statuses.items() if status != "resolved"],
                    missing_links=len(doc["links"]) - len(data["relationships"]) - len(overlays),
                    notes=[note for note in doc["notes"].values()
                           if note["subject"] is None or statuses.get(note["subject"]) == "resolved"],
                    positions={key: node["position"] for key, node in doc["nodes"].items()
                               if statuses.get(key) == "resolved" and node["position"] is not None},
                    workspace_nodes=sorted(restricted), view=doc["view"], target_id=self.repo.context[1], environment_id=self.repo.context[2])
        if len(encode(result).encode()) > RESPONSE_BYTES:
            result.update(events=[], entities=[], relationships=[], overlays=[], positions={},
                          notes=[note for note in result["notes"] if note["subject"] is None],
                          coverage={"unchecked": len(doc["nodes"])},
                          pending=[{"id": key, "status": "unchecked"} for key in doc["nodes"]],
                          missing_links=len(doc["links"]))
        return result

    def save(self, graph_id, save):
        operation = self.repo.operation(save)
        previous = self.repo.receipt(graph_id, operation)
        if previous is not None:
            return previous
        row = self.repo.get(graph_id)
        if row["revision"] != save.expected_revision:
            raise Conflict()
        doc = row["document"]
        nodes, links, notes = (doc[name] for name in ("nodes", "links", "notes"))
        for key in save.remove_nodes:
            if key not in nodes:
                raise Invalid()
            del nodes[key]
        links = {key: link for key, link in links.items() if link["source"] in nodes and link["target"] in nodes}
        notes = {key: n for key, n in notes.items() if n["subject"] is None or n["subject"] in nodes}
        origins = doc.get("workspace_origins", {})
        previous_origin_ids = set().union(*(origin_nodes(claim) for claim in origins.values()))
        local_lineage = set(doc.get("local_lineage", []))
        staged = self.repo.staged(graph_id) if save.imports or save.nodes or save.links else {}
        imported, imported_links = {}, {}
        if len(set(save.imports)) != len(save.imports):
            raise Invalid()
        deadline = monotonic() + DEADLINE
        for token in map(str, save.imports):
            if token in origins:
                continue
            entry = staged.get(token)
            if not entry or entry[1] <= now() or not entry[2]:
                raise Invalid()
            claim = entry[0]
            try:
                batch = verify(self.make_reader(), claim, deadline)
            except Exception as error:
                raise Invalid() from error
            checked_nodes, checked_links = index_batch(batch)
            for key, reference in checked_nodes.items():
                if key in imported and imported[key] != reference:
                    raise Conflict()
                imported[key] = reference
            for key, link in checked_links.items():
                if key in imported_links and imported_links[key] != link:
                    raise Conflict()
                imported_links[key] = link
            origins[token] = claim
        if len(origins) > 12:
            raise Invalid()
        origin_ids = set().union(*(origin_nodes(claim) for claim in origins.values()))
        local_lineage.update(set(imported) & nodes.keys() - previous_origin_ids)
        staged_ids = set().union(*(origin_nodes(claim) for claim, _, _ in staged.values()))
        additions = {}
        for key, node in unique(save.nodes).items():
            old = nodes.get(key)
            if old and (old["kind"], old["pin"]) != (node["kind"], node["pin"]):
                raise Invalid()
            if key in imported and imported[key] != (node["kind"], node["pin"]):
                raise Conflict()
            if not old and key not in imported:
                if key in staged_ids or key in origin_ids:
                    raise Invalid()
                additions[key] = node
            nodes[key] = node

        new_links = {}
        for key, link in unique(save.links).items():
            source, target, rule, version = (link[f] for f in ("source", "target", "rule", "version"))
            if source not in nodes or target not in nodes or source == target or nodes[source]["kind"] != "event":
                raise Invalid()
            if rule:
                if not version or nodes[target]["kind"] != "event" or key != f"correlation:{rule}:{source}:{target}":
                    raise Invalid()
            elif version or nodes[target]["kind"] != "entity" or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                raise Invalid()
            if key in links and links[key] != link:
                raise Conflict()
            if key not in links:
                if key in imported_links:
                    if imported_links[key] != link:
                        raise Invalid()
                elif source in origin_ids or target in origin_ids:
                    raise Invalid()
                else:
                    new_links[key] = link
            links[key] = link

        if any(key not in nodes or (nodes[key]["kind"], nodes[key]["pin"]) != pin for key, pin in imported.items()):
            raise Invalid()
        if any(links.get(key) != link for key, link in imported_links.items()):
            raise Invalid()
        notes_checked = set(imported)
        notes_new = unique(save.notes)
        notes_removed = {str(key) for key in save.remove_notes}
        checked = {**additions}
        for link in new_links.values():
            for end in ("source", "target"):
                key = link[end]
                checked[key] = nodes[key]
        for key in set(notes_new) | notes_removed:
            for note in (notes.get(key), notes_new.get(key)):
                if note and note["subject"] is not None:
                    subject = note["subject"]
                    if subject not in nodes:
                        raise Invalid()
                    if subject in origin_ids:
                        if subject not in notes_checked:
                            claims = [claim for claim in origins.values() if subject in origin_nodes(claim)]
                            for claim in claims:
                                try:
                                    confirmed, _ = index_batch(verify(self.make_reader(), claim, deadline))
                                except Exception as error:
                                    raise Invalid() from error
                                if confirmed.get(subject) != (nodes[subject]["kind"], nodes[subject]["pin"]):
                                    raise Invalid()
                            notes_checked.add(subject)
                    else:
                        checked[subject] = nodes[subject]
        if len(nodes) > 1000 or len(links) > 3000:
            raise Invalid()
        if checked:
            try:
                reader = self.make_reader()
                pins, entity_ids = split_nodes(checked)
                data = reader.resolve_evidence(pins, entity_ids)
                actual = {edge["props"]["rel_id"]: (edge["record_id"], edge["entity_id"])
                          for edge in data["relationships"]}
                if any(actual.get(key) != (link["source"], link["target"])
                       for key, link in new_links.items() if not link["rule"]):
                    raise Invalid()
                overlays = {key: link for key, link in new_links.items() if link["rule"]}
                if set(overlay_batches(reader, overlays, pins)) != set(overlays):
                    raise Invalid()
            except (SchemaV21Error, GraphQueryLimit, ValueError) as exc:
                raise Invalid() from exc
        for key in notes_removed:
            notes.pop(key, None)
        for key, note in notes_new.items():
            note["created_ms"] = notes.get(key, {}).get("created_ms", now())
            note["updated_ms"] = now()
            notes[key] = note
        if len(notes) > 100:
            raise Invalid()
        doc.update(links=links, notes=notes, local_lineage=sorted(local_lineage & nodes.keys()), workspace_origins={key: claim for key, claim in origins.items()
                   if origin_nodes(claim) & nodes.keys()})
        if save.view:
            doc["view"] = save.view.model_dump(mode="json")
        return self.repo.update(graph_id, save, operation, save.title or row["title"], doc)
