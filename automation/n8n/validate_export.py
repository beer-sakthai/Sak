import json
from pathlib import Path

path = Path(__file__).with_name("issue-triage.json")
data = json.loads(path.read_text())
nodes = data["nodes"]
assert data["active"] is False
assert data["settings"]["executionOrder"] == "v1"
assert len(nodes) == 19
names = {node["name"] for node in nodes}
assert len(names) == len(nodes)
assert {
    "GitHub Issue Webhook",
    "Validate GitHub Event",
    "Opened Issue?",
    "Claim Payload",
    "Lock Acquired?",
    "Completed Replay?",
    "Classify Issue with AI",
    "Normalize Triage Result",
    "Apply GitHub Labels",
    "Load Recent Triage Comments",
    "Find Existing Triage Comment",
    "Triage Comment Exists?",
    "Post Triage Comment",
    "Mark Payload Complete",
    "Refresh Payload Complete",
    "Release Failed Claim",
    "Request Webhook Retry",
    "Acknowledge Triage",
    "Acknowledge Ignored Event",
} == names

for source, branches in data["connections"].items():
    assert source in names, source
    for branch in branches["main"]:
        for connection in branch:
            assert connection["node"] in names, connection["node"]

webhook = next(node for node in nodes if node["name"] == "GitHub Issue Webhook")
assert webhook["parameters"]["responseMode"] == "responseNode"
assert webhook["parameters"]["httpMethod"] == "POST"

if_node = next(node for node in nodes if node["name"] == "Opened Issue?")
assert len(if_node["parameters"]["conditions"]["conditions"]) == 1

for node_name in ("Classify Issue with AI", "Apply GitHub Labels", "Post Triage Comment"):
    node = next(node for node in nodes if node["name"] == node_name)
    assert node["parameters"]["method"] == "POST"
    assert node["parameters"]["sendHeaders"] is True
    assert node["parameters"]["sendBody"] is True

comments = next(node for node in nodes if node["name"] == "Load Recent Triage Comments")
assert comments["parameters"]["method"] == "GET"
assert comments["parameters"]["sendHeaders"] is True

for node_name in ("Claim Payload",):
    node = next(node for node in nodes if node["name"] == node_name)
    assert node["type"] == "n8n-nodes-base.redis"
    assert node["parameters"]["operation"] == "incr"
    assert node["parameters"]["expire"] is True
    assert node["parameters"]["ttl"] == 600

for node_name in ("Mark Payload Complete", "Refresh Payload Complete"):
    node = next(node for node in nodes if node["name"] == node_name)
    assert node["type"] == "n8n-nodes-base.redis"
    assert node["parameters"]["operation"] == "set"
    assert node["parameters"]["value"] == "1000000"
    assert node["parameters"]["expire"] is True
    assert node["parameters"]["ttl"] == 604800

release = next(node for node in nodes if node["name"] == "Release Failed Claim")
assert release["parameters"]["operation"] == "delete"
retry = next(node for node in nodes if node["name"] == "Request Webhook Retry")
assert retry["parameters"]["options"]["responseCode"] == 503

comment = next(node for node in nodes if node["name"] == "Post Triage Comment")
assert "Normalize Triage Result" in comment["parameters"]["url"]
assert "Normalize Triage Result" in comment["parameters"]["jsonBody"]
assert (
    data["connections"]["Apply GitHub Labels"]["main"][0][0]["node"]
    == "Load Recent Triage Comments"
)
assert (
    data["connections"]["Triage Comment Exists?"]["main"][0][0]["node"]
    == "Mark Payload Complete"
)
assert data["connections"]["Triage Comment Exists?"]["main"][1][0]["node"] == "Post Triage Comment"
assert data["connections"]["Post Triage Comment"]["main"][0][0]["node"] == "Mark Payload Complete"
assert data["connections"]["Mark Payload Complete"]["main"][0][0]["node"] == "Acknowledge Triage"
assert (
    data["connections"]["Completed Replay?"]["main"][1][0]["node"] == "Request Webhook Retry"
)

print(f"valid n8n export: {path} ({len(nodes)} nodes)")
