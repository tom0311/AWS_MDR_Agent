"""Spike S5: Memory event isolation by actorId + sessionId. Deletes the events it creates."""
import datetime
import json
import uuid

import boto3

out = json.load(open("build/logs/spike-outputs.json"))["MDR-AgentCore-Spike"]
M = out["MemoryId"]
c = boto3.client("bedrock-agentcore", region_name="us-east-1")
run = uuid.uuid4().hex[:8]
A, B = f"spike-actor-a-{run}", f"spike-actor-b-{run}"
S1, S2 = f"spike-session-1-{run}-{uuid.uuid4().hex}", f"spike-session-2-{run}-{uuid.uuid4().hex}"
created = []


def put(actor, session, text):
    r = c.create_event(memoryId=M, actorId=actor, sessionId=session,
                       eventTimestamp=datetime.datetime.now(datetime.timezone.utc),
                       payload=[{"conversational": {"content": {"text": text}, "role": "USER"}}])
    created.append((actor, session, r["event"]["eventId"]))


def texts(actor, session):
    evs = c.list_events(memoryId=M, actorId=actor, sessionId=session, includePayloads=True).get("events", [])
    return sorted(p["conversational"]["content"]["text"] for e in evs for p in e.get("payload", []))


put(A, S1, "a-s1")
put(A, S2, "a-s2")
put(B, S1, "b-s1")
res = {
    "A_S1": texts(A, S1), "A_S2": texts(A, S2), "B_S1": texts(B, S1), "B_S2": texts(B, S2),
}
try:
    res["list_sessions_A"] = sorted(s["sessionId"] == S1 or s["sessionId"] == S2
                                    for s in c.list_sessions(memoryId=M, actorId=A).get("sessionSummaries", []))
except Exception as e:  # noqa: BLE001
    res["list_sessions_A"] = f"ERROR {e}"[:300]
for actor, session, eid in created:
    c.delete_event(memoryId=M, actorId=actor, sessionId=session, eventId=eid)
res["after_delete_A_S1"] = texts(A, S1)
res["expected"] = res["A_S1"] == ["a-s1"] and res["A_S2"] == ["a-s2"] and res["B_S1"] == ["b-s1"] and res["B_S2"] == []
json.dump(res, open("build/logs/s5-memory.json", "w"), indent=2)
print(json.dumps(res, indent=2))
