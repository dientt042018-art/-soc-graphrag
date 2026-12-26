"""Run the opt-in Workspace benchmark after the live data transfer is approved."""
import argparse
import json
from pathlib import Path
from time import sleep
from types import SimpleNamespace

from fastapi.testclient import TestClient
from soc_graphrag.core.config import Settings
from soc_graphrag.main import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-cloud-transfer", action="store_true")
    args = parser.parse_args()
    if not args.confirm_cloud_transfer:
        parser.error("The live benchmark sends SOC questions and supplementary seed references to Gemini.")
    root = Path("data")
    cases = {row["case_id"]: row for row in json.loads(
        (root / "simp01b/adjudication.json").read_text(encoding="utf-8-sig"))}
    app = create_app(Settings(graphrag_allow_cloud=True))
    app.state.infrastructure = SimpleNamespace(sqlite=None)
    with TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 31000)) as api, (
        root / "redesign05-live.jsonl"
    ).open("x", encoding="utf-8") as log:
        for number in range(1, 51):
            cid = f"U{number:02}"
            arms = ("initial", "supplementary")
            for arm in arms if number % 2 else reversed(arms):
                request = {**cases[cid]["workspace_request"], "experimental": arm}
                try:
                    response = api.post("/api/v1/graphrag/query", json=request)
                    document = response.json()
                    document.get("experiment", {}).pop("archive_grants", None)
                    result = {"status_code": response.status_code, "result": document}
                except (ValueError, RuntimeError) as exc:
                    result = {"status_code": 0, "error": type(exc).__name__}
                print(json.dumps({"case": cid, "arm": arm, **result}, ensure_ascii=False), file=log, flush=True)
                sleep(2)


if __name__ == "__main__":
    main()
