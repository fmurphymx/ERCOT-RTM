import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch, MagicMock
from update_rtm import decode, expected_hours, hourly_prices, read_history, save_history, update, download_day

DAY = date(2026, 12, 6)

class TestRTM(unittest.TestCase):
    def test_decode_named_fields(self):
        payload = {"fields": [{"name": k} for k in ("lmp", "settlementPoint", "repeatedHourFlag", "SCEDTimestamp")],
                   "data": [[-10, "DC_L", False, "2026-12-06T00:05:00"]]}
        self.assertEqual(list(decode(payload)), [(datetime(2026, 12, 6, 0, 5), False, "DC_L", -10.0)])

    def test_daylight_saving(self):
        self.assertEqual(len(expected_hours(date(2026, 3, 8))), 23)
        self.assertEqual(len(expected_hours(date(2026, 11, 1))), 24)
        self.assertNotIn(3, expected_hours(date(2026, 3, 8)))

    def test_mean_and_missing(self):
        records = {(datetime(2026, 12, 6, h, m), False): float(m) for h in range(24) for m in range(0, 60, 5)}
        self.assertEqual(hourly_prices(records, DAY, "DC_L")[1], 27.5)
        records = {k:v for k,v in records.items() if k[0].hour != 2}
        with self.assertRaises(ValueError):
            hourly_prices(records, DAY, "DC_L")

    def test_pagination(self):
        session = MagicMock()
        fields = [{"name": k} for k in ("lmp", "settlementPoint", "repeatedHourFlag", "SCEDTimestamp")]
        responses = []
        for page in (1, 2):
            response = MagicMock()
            response.json.return_value = {"fields":fields, "data":[[page,"DC_L",False,f"2026-12-06T00:0{page}:00"]], "_meta":{"currentPage":page,"totalPages":2}}
            responses.append(response)
        session.get.side_effect = responses
        self.assertEqual(len(download_day(session, DAY, "DC_L")), 2)

    def test_update_and_failure(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "history.csv"
            save_history(path, {("2026-12-05", 1): (4,5), ("2026-12-06",1):(1,2)})
            with patch("update_rtm.connect"), patch("update_rtm.fetch_day", return_value={("2026-12-06",1):(3,4)}):
                update(DAY, DAY, path)
            self.assertEqual(read_history(path), {("2026-12-05",1):(4,5), ("2026-12-06",1):(3,4)})
            before = path.read_bytes()
            with patch("update_rtm.connect"), patch("update_rtm.fetch_day", side_effect=ValueError("bad data")):
                with self.assertRaises(ValueError):
                    update(DAY, DAY, path)
            self.assertEqual(path.read_bytes(), before)

if __name__ == "__main__":
    unittest.main()
