"""Deployment and traffic: a delivery that arrives during the v1 -> v2 switch.

The switch is one store write (products[pid].live). `server.deliver` reads the live version once, at arrival,
before any work. So a request that started on v1 finishes on v1 even if the pointer moves while it runs, the
next request goes to v2, and deliveries/<product>.jsonl records the version that served each request.
"""
import asyncio
import json

from harness import server
from harness.store import Store


class SlowApp:
    def __init__(self, name, started=None, release=None):
        self.name, self.started, self.release = name, started, release

    async def handle(self, kind, payload, virtual_now, request_id):
        if self.started:
            self.started.set()
            await self.release.wait()          # hold the request open while the switch happens
        return {"status": "handled", "summary": f"served by {self.name}"}


class FakeFactory:
    def __init__(self, store, apps):
        self.store, self.apps = store, apps

    def live_version(self, pid):
        return (self.store.get("products", pid) or {}).get("live")

    def app_for(self, pid, version):
        return self.apps[version]


def test_delivery_during_switch_finishes_on_its_arrival_version(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Store(tmp_path / "db.sqlite")
    pid = "larkspur-pantry-box-desk"
    store.put("products", pid, {"live": "v1", "versions": ["v1"]})

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()
        apps = {"v1": SlowApp("v1", started, release), "v2": SlowApp("v2")}
        monkeypatch.setattr(server, "store", store)
        monkeypatch.setattr(server, "factory", FakeFactory(store, apps))

        first = asyncio.create_task(server.deliver(pid, "LR-86", "ticket.created", "2026-03-10T13:00:00Z", {}))
        await started.wait()                                   # LR-86 is in flight on v1
        store.put("products", pid, {"live": "v2", "versions": ["v1", "v2"]})   # the switch
        second = await server.deliver(pid, "LR-87", "ticket.created", "2026-03-10T13:01:00Z", {})
        release.set()
        return await first, second

    first, second = asyncio.run(scenario())
    assert first["served_by_version"] == "1.0.0" and first["summary"] == "served by v1"
    assert second["served_by_version"] == "1.1.0" and second["summary"] == "served by v2"

    log = [json.loads(l) for l in (tmp_path / "deliveries" / f"{pid}.jsonl").read_text().splitlines()]
    assert {r["request_id"]: r["version"] for r in log} == {"LR-86": "1.0.0", "LR-87": "1.1.0"}


def test_same_request_id_after_switch_returns_the_first_answer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Store(tmp_path / "db.sqlite")
    pid = "larkspur-pantry-box-desk"
    store.put("products", pid, {"live": "v1"})
    monkeypatch.setattr(server, "store", store)
    monkeypatch.setattr(server, "factory", FakeFactory(store, {"v1": SlowApp("v1"), "v2": SlowApp("v2")}))

    a = asyncio.run(server.deliver(pid, "LK-15", "ticket.created", "", {}))
    store.put("products", pid, {"live": "v2"})
    b = asyncio.run(server.deliver(pid, "LK-15", "ticket.created", "", {}))   # Sim Hours retry, same id
    assert a == b and b["served_by_version"] == "1.0.0"                       # no second action on v2
