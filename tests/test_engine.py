import sys, unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engine"))
import run


def tables():
    return {
        "clients": [{"id": "S1", "name": "A", "zone": "Z1", "status": "OK"}, {"id": "S2", "name": "B", "zone": "Z1", "status": "Open violation"},
                    {"id": "S3", "name": "C", "zone": "Z2", "status": "OK"}],
        "technicians": [{"id": "T1", "name": "Ann", "zones": "Z1", "shift": "Day", "status": "On job"}],
        "credentials": [{"technician_id": "T1", "name": "HazCom", "expires_on": "2026-01-10"}],
        "events": [{"id": "E1", "timestamp": "2026-01-01 08:00", "client_id": "S1", "first_response_min": "30", "resolved": "yes"}],
        "work_orders": [{"id": "W1", "client_id": "S1", "type": "x", "priority": "Urgent", "due_date": "2026-01-01", "technician_id": "", "status": "Unassigned", "tasks": ""}],
        "posts": [{"id": "P1", "zone": "Z1", "name": "Z1 day", "shift": "Day", "min_staff": "1", "required_credential": "HazCom", "priority": "High"}],
        "roster_overrides": [],
    }


CFG = run.load_json(Path(run.ROOT / "data" / "config.json"), {})


class EngineTests(unittest.TestCase):
    def model(self, ref):
        return run.Model(tables(), CFG, ref)

    def test_index_formula(self):
        z = {x["zone"]: x for x in (self.model(date(2026, 1, 5)).zone_factors(z) for z in ["Z1", "Z2"])}
        # Z1: coverage 60, credentials 100, response 100, condition 50, backlog 80
        self.assertAlmostEqual(z["Z1"]["index"], 0.3 * 60 + 0.2 * 100 + 0.15 * 100 + 0.2 * 50 + 0.15 * 80, places=1)
        # Z2: no supervisor -> coverage 0 and credentials 0
        self.assertEqual(z["Z2"]["factors"]["coverage"]["score"], 0)
        self.assertEqual(z["Z2"]["factors"]["credentials"]["score"], 0)

    def test_expired_credential_breaks_post_and_alerts(self):
        m = self.model(date(2026, 1, 20))
        rot = run.build_rotation(m)
        self.assertEqual(rot["rows"][0]["cells"][0]["status"], "gap")
        zones = [m.zone_factors(z) for z in m.zones]
        keys = {a["key"] for a in run.build_alerts(m, zones, rot, run.suggest_assignments(m))}
        self.assertIn("POST-P1", keys)
        self.assertIn("CRED-T1-HazCom", keys)
        self.assertIn("COV-Z2", keys)

    def test_unassigned_order_gets_zone_supervisor(self):
        m = self.model(date(2026, 1, 5))
        s = run.suggest_assignments(m)
        self.assertEqual(s[0]["suggested"], "T1")
        self.assertFalse(s[0]["outside_zone"])

    def test_credential_expiring_before_week_end_is_future_gap(self):
        m = self.model(date(2026, 1, 5))  # week of Jan 5-11, credential ends Jan 10
        cells = run.build_rotation(m)["rows"][0]["cells"]
        self.assertEqual(cells[0]["status"], "gap")


if __name__ == "__main__":
    unittest.main()
