"""Locust alternative to k6:  locust -f tests/load/locustfile.py --host http://localhost:8800 -u 200 -r 20 -t 10m"""
import datetime as dt
import random

from locust import HttpUser, between, task


class Reception(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self):
        tok = self.client.post("/api/v1/auth/login", json={"username": "reception1", "password": "Passw0rd!"}).json()["access_token"]
        self.h = {"Authorization": f"Bearer {tok}"}

    @task
    def search_and_book(self):
        d = dt.date.today() + dt.timedelta(days=random.randint(1, 10))
        r = self.client.get("/api/v1/appointments/search", params={"date": d.isoformat(), "department": "General Medicine", "limit": 5},
                            headers=self.h, name="search")
        slots = r.json().get("free_slots", []) if r.ok else []
        if slots:
            with self.client.post("/api/v1/appointments", json={"slot_id": random.choice(slots)["id"], "patient_id": f"P-{random.randint(1001, 1040)}",
                                                                "channel": "reception"}, headers=self.h, name="book", catch_response=True) as b:
                if b.status_code in (201, 409):
                    b.success()
