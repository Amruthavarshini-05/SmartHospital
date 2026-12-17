"""T1: 20 parallel bookings for the same slot -> exactly one succeeds, 19 get 409.

    python tests/integration/test_concurrency.py --base http://localhost:8800
"""
import argparse
import asyncio
import datetime as dt

import httpx


async def main(base: str) -> None:
    async with httpx.AsyncClient(base_url=base.rstrip("/") + "/api", timeout=30) as c:
        tok = (await c.post("/v1/auth/login", json={"username": "reception1", "password": "Passw0rd!"})).json()["access_token"]
        h = {"Authorization": f"Bearer {tok}"}
        d = dt.date.today() + dt.timedelta(days=3)
        if d.weekday() == 6:
            d += dt.timedelta(days=1)
        slot = (await c.get("/v1/appointments/search", params={"date": d.isoformat(), "department": "ENT"}, headers=h)).json()["free_slots"][0]
        patients = [f"P-{1001 + i}" for i in range(20)]
        rs = await asyncio.gather(*(c.post("/v1/appointments", json={"slot_id": slot["id"], "patient_id": p, "channel": "reception"}, headers=h)
                                    for p in patients))
        codes = sorted(r.status_code for r in rs)
        ok, conflict = codes.count(201), codes.count(409)
        print(f"slot {slot['id']}: {ok} succeeded, {conflict} got 409, others {[c for c in codes if c not in (201, 409)]}")
        assert ok == 1 and conflict == 19, codes
        print("PASS T1")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8800")
    asyncio.run(main(ap.parse_args().base))
