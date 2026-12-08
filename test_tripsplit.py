import os
import tempfile
import threading
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


class TripSplitTestSuite(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp_dir.name) / "test_tripsplit.db")
        os.environ["TRIPSPLIT_DB_PATH"] = self.db_path

        from app.main import app
        from app.database import init_db
        from app.seed import ensure_demo_trip_seeded

        init_db()
        ensure_demo_trip_seeded()
        self.client = TestClient(app)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_01_demo_trip_rajasthan_math(self):
        res = self.client.get("/api/trips/RAJ2026")
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data["trip"]["name"], "Rajasthan Trip")
        self.assertEqual(len(data["stops"]), 5)
        self.assertEqual([s["name"] for s in data["stops"]], ["Delhi", "Jaipur", "Ajmer", "Pushkar", "Udaipur"])

        # Total spend: 9000 + 2400 + 1200 = 12600
        self.assertEqual(data["analytics"]["total_spend"], 12600.0)
        balances = {b["name"]: b["net"] for b in data["analytics"]["member_balances"]}
        # Aman: paid 9000, consumed 3000+800+300=4100 => +4900
        self.assertEqual(balances["Aman"], 4900.0)
        self.assertEqual(balances["Riya"], -1700.0)
        self.assertEqual(balances["Karan"], -2900.0)
        self.assertEqual(balances["Neha"], -300.0)
        self.assertEqual(len(data["analytics"]["settlements"]), 3)

    def test_02_late_joiner_and_admin_override(self):
        # Create trip
        c = self.client.post("/api/trips", json={
            "name": "Goa Trip",
            "origin": "Mumbai",
            "destination": "Goa",
            "start_date": "2026-12-01",
            "end_date": "2026-12-05",
            "currency": "INR",
            "admin_name": "Aman",
        }).json()
        code = c["trip"]["code"]
        aman_id = c["created_member_id"]

        # Riya joins on Day 3
        j = self.client.post(f"/api/trips/{code}/join", json={
            "name": "Riya",
            "joined_at": "2026-12-03T10:00:00",
        }).json()
        riya_id = j["joined_member_id"]

        # Non-admin (Riya) cannot force-include herself on Day 1 expense
        bad = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": riya_id,
            "title": "Day 1 Cab",
            "amount": 1000,
            "category": "transport",
            "expense_date": "2026-12-01",
            "paid_by_member_id": aman_id,
            "split_type": "equal",
            "participant_ids": [aman_id, riya_id],
            "allow_ineligible_override": True,
        })
        self.assertEqual(bad.status_code, 400)

        # Admin CAN explicitly include Riya on Day 1 expense if needed
        ok = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": aman_id,
            "title": "Pre-booked Villa",
            "amount": 2000,
            "category": "stay",
            "expense_date": "2026-12-01",
            "paid_by_member_id": aman_id,
            "split_type": "equal",
            "participant_ids": [aman_id, riya_id],
            "allow_ineligible_override": True,
        })
        self.assertEqual(ok.status_code, 201)

    def test_03_early_leaver_rule(self):
        c = self.client.post("/api/trips", json={
            "name": "Spiti",
            "origin": "Shimla",
            "destination": "Kaza",
            "start_date": "2026-12-01",
            "end_date": "2026-12-06",
            "currency": "INR",
            "admin_name": "Aman",
        }).json()
        code = c["trip"]["code"]
        aman_id = c["created_member_id"]

        j = self.client.post(f"/api/trips/{code}/join", json={
            "name": "Karan",
            "joined_at": "2026-12-01T09:00:00",
        }).json()
        karan_id = j["joined_member_id"]

        # Karan leaves on Day 2
        self.client.patch(f"/api/trips/{code}/members/{karan_id}", json={
            "actor_member_id": aman_id,
            "status": "left",
            "left_at": "2026-12-02T18:00:00",
        })

        # Expense on Day 4 with default participants -> Karan should NOT be charged
        exp = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": aman_id,
            "title": "Day 4 Dinner",
            "amount": 1000,
            "category": "food",
            "expense_date": "2026-12-04",
            "paid_by_member_id": aman_id,
            "split_type": "equal",
            "participant_ids": [],
        })
        self.assertEqual(exp.status_code, 201)
        balances = {b["name"]: b["consumed"] for b in exp.json()["analytics"]["member_balances"]}
        self.assertEqual(balances["Karan"], 0.0)
        self.assertEqual(balances["Aman"], 1000.0)

    def test_04_uneven_rounding_and_self_share(self):
        c = self.client.post("/api/trips", json={
            "name": "Rounding Test",
            "origin": "A",
            "destination": "B",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "currency": "INR",
            "admin_name": "A",
        }).json()
        code = c["trip"]["code"]
        a_id = c["created_member_id"]
        b_id = self.client.post(f"/api/trips/{code}/join", json={"name": "B", "joined_at": "2026-12-01"}).json()["joined_member_id"]
        c_id = self.client.post(f"/api/trips/{code}/join", json={"name": "C", "joined_at": "2026-12-01"}).json()["joined_member_id"]

        # 100.00 split among 3 -> 33.34 + 33.33 + 33.33 = 100.00
        exp = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": a_id,
            "title": "Snacks",
            "amount": 100.0,
            "category": "food",
            "expense_date": "2026-12-01",
            "paid_by_member_id": a_id,
            "split_type": "equal",
            "participant_ids": [a_id, b_id, c_id],
        }).json()
        splits = exp["expenses"][0]["splits"]
        total_cents = sum(s["amount_cents"] for s in splits)
        self.assertEqual(total_cents, 10000)

        # Payer A's own share (33.34) is NOT owed to themselves; A is owed 66.66
        balances = {b["name"]: b["net"] for b in exp["analytics"]["member_balances"]}
        self.assertEqual(balances["A"], 66.66)
        self.assertEqual(balances["B"], -33.33)
        self.assertEqual(balances["C"], -33.33)

    def test_05_circular_debt_simplification(self):
        c = self.client.post("/api/trips", json={
            "name": "Circle Trip",
            "origin": "X",
            "destination": "Y",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "currency": "INR",
            "admin_name": "A",
        }).json()
        code = c["trip"]["code"]
        a_id = c["created_member_id"]
        b_id = self.client.post(f"/api/trips/{code}/join", json={"name": "B", "joined_at": "2026-12-01"}).json()["joined_member_id"]
        c_id = self.client.post(f"/api/trips/{code}/join", json={"name": "C", "joined_at": "2026-12-01"}).json()["joined_member_id"]

        # A pays 500 for B; B pays 500 for C; C pays 500 for A -> Circular debt A->B->C->A!
        for payer, target in [(a_id, b_id), (b_id, c_id), (c_id, a_id)]:
            self.client.post(f"/api/trips/{code}/expenses", json={
                "actor_member_id": payer,
                "title": "Transfer",
                "amount": 500,
                "category": "other",
                "expense_date": "2026-12-01",
                "paid_by_member_id": payer,
                "split_type": "equal",
                "participant_ids": [target],
            })

        res = self.client.get(f"/api/trips/{code}").json()
        self.assertEqual(res["analytics"]["settlements"], [])

    def test_06_insert_stop_middle_and_change_mode(self):
        c = self.client.post("/api/trips", json={
            "name": "Route Test",
            "origin": "Delhi",
            "destination": "Manali",
            "start_date": "2026-12-01",
            "end_date": "2026-12-04",
            "currency": "INR",
            "admin_name": "Aman",
        }).json()
        code = c["trip"]["code"]

        # Insert Chandigarh between Delhi (0) and Manali (1)
        added = self.client.post(f"/api/trips/{code}/stops", json={
            "name": "Chandigarh",
            "insert_index": 1,
            "travel_mode_to_next": "bus",
        }).json()
        self.assertEqual([s["name"] for s in added["stops"]], ["Delhi", "Chandigarh", "Manali"])

        # Change travel mode from Delhi to Chandigarh to train
        delhi_id = added["stops"][0]["id"]
        patched = self.client.patch(f"/api/trips/{code}/stops/{delhi_id}", json={
            "travel_mode_to_next": "train",
        }).json()
        self.assertEqual(patched["stops"][0]["travel_mode_to_next"], "train")
        self.assertEqual(patched["stops"][1]["travel_mode_to_next"], "bus")

    def test_07_concurrent_edits_no_data_loss(self):
        c = self.client.post("/api/trips", json={
            "name": "Concurrency",
            "origin": "A",
            "destination": "B",
            "start_date": "2026-12-01",
            "end_date": "2026-12-03",
            "currency": "INR",
            "admin_name": "Aman",
        }).json()
        code = c["trip"]["code"]
        aman_id = c["created_member_id"]

        errors = []

        def worker(i):
            try:
                r = self.client.post(f"/api/trips/{code}/expenses", json={
                    "actor_member_id": aman_id,
                    "title": f"Concurrent Item {i}",
                    "amount": 100,
                    "category": "food",
                    "expense_date": "2026-12-01",
                    "paid_by_member_id": aman_id,
                    "split_type": "equal",
                    "participant_ids": [aman_id],
                })
                if r.status_code != 201:
                    errors.append(r.text)
            except Exception as exc:
                errors.append(str(exc))

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])
        final = self.client.get(f"/api/trips/{code}").json()
        self.assertEqual(len(final["expenses"]), 8)
        self.assertEqual(final["analytics"]["total_spend"], 800.0)

    def test_08_exact_split_validation_and_export(self):
        c = self.client.post("/api/trips", json={
            "name": "Exact Test",
            "origin": "A",
            "destination": "B",
            "start_date": "2026-12-01",
            "end_date": "2026-12-02",
            "currency": "INR",
            "admin_name": "Aman",
        }).json()
        code = c["trip"]["code"]
        aman_id = c["created_member_id"]
        riya_id = self.client.post(f"/api/trips/{code}/join", json={"name": "Riya", "joined_at": "2026-12-01"}).json()["joined_member_id"]

        # Mismatched exact split rejected
        bad = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": aman_id,
            "title": "Dinner",
            "amount": 500,
            "category": "food",
            "expense_date": "2026-12-01",
            "paid_by_member_id": aman_id,
            "split_type": "exact",
            "exact_amounts": {aman_id: 200, riya_id: 200},
        })
        self.assertEqual(bad.status_code, 400)

        # Exact match accepted
        ok = self.client.post(f"/api/trips/{code}/expenses", json={
            "actor_member_id": aman_id,
            "title": "Dinner",
            "amount": 500,
            "category": "food",
            "expense_date": "2026-12-01",
            "paid_by_member_id": aman_id,
            "split_type": "exact",
            "exact_amounts": {aman_id: 350, riya_id: 150},
        })
        self.assertEqual(ok.status_code, 201)

        # CSV export & SPA home route
        csv_res = self.client.get(f"/api/trips/{code}/export")
        self.assertEqual(csv_res.status_code, 200)
        self.assertIn("Dinner", csv_res.text)

        home_res = self.client.get("/")
        self.assertEqual(home_res.status_code, 200)
        self.assertIn("TripSplit", home_res.text)


if __name__ == "__main__":
    unittest.main()
