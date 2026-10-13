"""Проверки локального каталога: ни одного обращения к Registry."""

import json
import unittest
from pathlib import Path

from app.schemas.achievement import AchievementCreateRequest


CATALOG_PATH = Path(__file__).resolve().parents[1] / "fixtures" / "boost_achievements_catalog.json"


class AchievementCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["achievements"]

    def test_six_entries_with_expected_statuses(self):
        self.assertEqual(len(self.entries), 6)
        self.assertEqual(sum(item["ui_status"] == "active" for item in self.entries), 4)
        self.assertEqual(sum(item["ui_status"] == "draft" for item in self.entries), 2)

    def test_codes_are_unique(self):
        codes = [item["object_code"] for item in self.entries]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertTrue(all(code.startswith("boost_") for code in codes))

    def test_names_are_unique_and_descriptions_present(self):
        names = [item["name"] for item in self.entries]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(item["description"].strip() for item in self.entries))

    def test_every_entry_can_form_local_create_request(self):
        for item in self.entries:
            with self.subTest(achievement=item["name"]):
                request = AchievementCreateRequest(
                    name=item["name"],
                    object_code=item["object_code"],
                    data={"description": item["description"]},
                )
                self.assertEqual(request.name, item["name"])
                self.assertEqual(request.object_code, item["object_code"])


if __name__ == "__main__":
    unittest.main()
