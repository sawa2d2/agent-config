"""Stand in for Codex app-server during wrapper argv tests."""
import json
import os
import sys

for line in sys.stdin:
    request = json.loads(line)
    if request["method"] == "initialize":
        result = {}
    else:
        assert request["method"] == "thread/list"
        assert request["params"] == {
            "cwd": os.getcwd(), "limit": 1, "sortKey": "updated_at", "archived": False,
            "sourceKinds": ["cli", "vscode"], "currentAccountOnly": True,
            "modelProviders": [], "useStateDbOnly": True,
        }
        if os.environ.get("TEST_LOOKUP_ERROR"):
            print(json.dumps({"id": request["id"], "error": {"message": "lookup unavailable"}}),
                  flush=True)
            break
        thread_id = os.environ.get("TEST_THREAD_ID")
        result = {"data": [{"cwd": os.getcwd(), "id": thread_id}] if thread_id else []}
    print(json.dumps({"id": request["id"], "result": result}), flush=True)
