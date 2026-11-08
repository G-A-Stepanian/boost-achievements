"""Проверки локального каталога без обращений к Registry."""

import json
import unittest
from pathlib import Path

from app.schemas.achievement import AchievementCreateRequest


CATALOG_PATH = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "boost_achievements_catalog.json"
)


class AchievementCatalogTests(unittest.TestCase):
    """Проверить состав каталога и формирование запросов."""

    @classmethod
    def setUpClass(cls):
        """Прочитать существующий каталог без изменения fixtures."""

        cls.entries = json.loads(
            CATALOG_PATH.read_text(encoding="utf-8"),
        )["achievements"]

    def test_six_entries_with_expected_statuses(self):
        """Сохранить проверку исходного количества и статусов."""

        self.assertEqual(len(self.entries), 6)
        self.assertEqual(
            sum(item["ui_status"] == "active" for item in self.entries),
            4,
        )
        self.assertEqual(
            sum(item["ui_status"] == "draft" for item in self.entries),
            2,
        )

    def test_codes_are_unique(self):
        """Коды должны оставаться уникальными и иметь префикс."""

        codes = [item["object_code"] for item in self.entries]

        self.assertEqual(len(codes), len(set(codes)))
        self.assertTrue(
            all(code.startswith("boost_") for code in codes),
        )

    def test_names_are_unique_and_descriptions_present(self):
        """Проверить уникальность названий и наличие описаний."""

        names = [item["name"] for item in self.entries]

        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(
            all(item["description"].strip() for item in self.entries),
        )

    def test_every_entry_can_form_local_create_request(self):
        """Перенести статус fixture в обязательный data.status."""

        for item in self.entries:
            with self.subTest(achievement=item["name"]):
                request = AchievementCreateRequest(
                    name=item["name"],
                    object_code=item["object_code"],
                    data={
                        "description": item["description"],
                        "status": item["ui_status"],
                    },
                )

                self.assertEqual(request.name, item["name"])
                self.assertEqual(
                    request.object_code,
                    item["object_code"],
                )
                self.assertEqual(
                    request.data["status"],
                    item["ui_status"],
                )


if __name__ == "__main__":
    unittest.main()
