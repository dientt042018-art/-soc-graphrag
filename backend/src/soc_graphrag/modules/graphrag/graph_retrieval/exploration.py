"""Fixed, directed co-observation templates for local exploration."""

from dataclasses import dataclass

from soc_graphrag.modules.knowledge_graph.schema_v21 import SOURCE_TYPES


@dataclass(frozen=True)
class Exploration:
    id: str
    label: str
    class_uid: int
    seed_type: str
    seed_role: str
    related_type: str
    related_role: str
    meaning: str

    @property
    def event_types(self):
        return sorted({name for uid, name in SOURCE_TYPES.values() if uid == self.class_uid})


_AUTH = "Cùng Event xác thực, không khẳng định chủ sở hữu hay cùng phiên."
_DNS = "Cùng Event DNS, không chứng minh ánh xạ phân giải hoặc CNAME."
_FLOW = "Hai đầu IP của cùng Flow theo chiều ghi nhận."
TEMPLATES = {t.id: t for t in (
    Exploration("account_ip", "IP nguồn", 3002, "Account", "HAS_ACCOUNT", "IPAddress", "SOURCE_IP", _AUTH),
    Exploration("account_device", "Thiết bị ghi nhận", 3002, "Account", "HAS_ACCOUNT", "Device", "OBSERVED_ON", _AUTH),
    Exploration("device_account", "Tài khoản", 3002, "Device", "OBSERVED_ON", "Account", "HAS_ACCOUNT", _AUTH),
    Exploration("device_ip", "IP nguồn", 3002, "Device", "OBSERVED_ON", "IPAddress", "SOURCE_IP", _AUTH),
    Exploration("ip_account", "Tài khoản", 3002, "IPAddress", "SOURCE_IP", "Account", "HAS_ACCOUNT", _AUTH),
    Exploration("ip_device", "Thiết bị ghi nhận", 3002, "IPAddress", "SOURCE_IP", "Device", "OBSERVED_ON", _AUTH),
    Exploration("flow_dest", "Flow đi · IP đích", 4001, "IPAddress", "SOURCE_IP", "IPAddress", "DESTINATION_IP", _FLOW),
    Exploration("flow_src", "Flow đến · IP nguồn", 4001, "IPAddress", "DESTINATION_IP", "IPAddress", "SOURCE_IP", _FLOW),
    Exploration("ip_dns", "Tên miền được hỏi", 4003, "IPAddress", "SOURCE_IP", "Domain", "QUERIES_DOMAIN", _DNS),
    Exploration("dns_ip", "IP gửi truy vấn", 4003, "Domain", "QUERIES_DOMAIN", "IPAddress", "SOURCE_IP", _DNS),
    Exploration("dns_answer", "IP trong phần trả lời", 4003, "Domain", "QUERIES_DOMAIN", "IPAddress", "DNS_ANSWER_IP", _DNS),
)}


def related_groups(template, seed_id, events, entities, edges):
    times = {event["props"]["record_id"]: event["props"].get("record_time_ms") for event in events}
    groups = {}
    for edge in edges:
        key = edge["entity_id"]
        if key != seed_id and edge["type"] == template.related_role:
            groups.setdefault(key, set()).add(edge["record_id"])
    rows = []
    for key, ids in groups.items():
        stamps = [times[rid] for rid in ids]
        known = None not in stamps
        rows.append({"entity": entities[key], "count": len(ids),
                     "first_ms": min(stamps) if known else None, "last_ms": max(stamps) if known else None})
    return sorted(rows, key=lambda row: (-row["count"], row["entity"]["props"]["entity_id"]))
