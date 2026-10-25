"""Проверки стандартных конвертов ответов API ачивок.

Тесты проверяют только схемы ответов.

Они не обращаются к Registry, не запускают lifespan приложения
и не изменяют действующие HTTP-маршруты.
"""

import unittest
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError

from app.schemas.achievement import Achievement
from app.schemas.achievement_award import AchievementAward
from app.schemas.achievement_response_schemas import (
    AchievementAwardResponse,
    AchievementAwardsResponse,
    AchievementResponse,
    AchievementsResponse,
)
from app.schemas.base.response_schemas import (
    ResponseDetail,
    ResponseInfo,
    SuccessfulResponse,
)


class AchievementResponseSchemaTests(unittest.TestCase):
    """Проверяет форму data и сохранение предметных данных."""

    def setUp(self):
        self.achievement = Achievement(
            id=uuid4(),
            project_id=uuid4(),
            object_code="boost_first_step",
            name="Первый шаг",
            meta={
                "status": "active",
                "flags": 7,
                "custom_marker": "keep",
            },
            data={
                "status": "active",
                "description": "Выполнить первое задание",
                "image_url": "https://storage.invalid/icon.png",
            },
        )

        self.award = AchievementAward(
            id=uuid4(),
            achievement_id=self.achievement.id,
            employee_id=uuid4(),
            granted_by=uuid4(),
            granted_at=datetime.now(timezone.utc),
            reason="За выполнение первого задания",
            status="active",
        )

        self.schema_cases = (
            (AchievementResponse, self.achievement),
            (AchievementsResponse, self.achievement),
            (AchievementAwardResponse, self.award),
            (AchievementAwardsResponse, self.award),
        )

    def make_response(self, schema, items):
        """Создаёт ответ через существующие базовые схемы."""

        return schema(
            detail=ResponseDetail(
                code="OK",
                message="Операция выполнена",
            ),
            data=items,
            info=ResponseInfo(count=len(items)),
        )

    def test_responses_reuse_existing_base_envelope(self):
        """Новые схемы не создают альтернативный базовый конверт."""

        for schema, item in self.schema_cases:
            with self.subTest(schema=schema.__name__):
                response = self.make_response(schema, [item])

                self.assertIsInstance(
                    response,
                    SuccessfulResponse,
                )
                self.assertIsInstance(
                    response.detail,
                    ResponseDetail,
                )
                self.assertIsInstance(
                    response.info,
                    ResponseInfo,
                )

    def test_single_result_is_serialized_inside_list(self):
        """JSON содержит список даже при одном результате."""

        for schema, item in self.schema_cases:
            with self.subTest(schema=schema.__name__):
                response = self.make_response(schema, [item])
                payload = response.model_dump(
                    mode="json",
                    exclude_none=True,
                )

                self.assertEqual(
                    set(payload),
                    {"detail", "data", "info"},
                )
                self.assertIsInstance(payload["data"], list)
                self.assertEqual(len(payload["data"]), 1)
                self.assertEqual(
                    payload["data"][0]["id"],
                    str(item.id),
                )
                self.assertEqual(
                    payload["detail"],
                    {
                        "code": "OK",
                        "message": "Операция выполнена",
                    },
                )
                self.assertTrue(
                    payload["info"]["api_version"],
                )
                self.assertEqual(
                    payload["info"]["count"],
                    1,
                )

    def test_object_instead_of_data_list_is_rejected(self):
        """Предметный объект нельзя передать вместо списка."""

        for schema, item in self.schema_cases:
            with self.subTest(schema=schema.__name__):
                with self.assertRaises(ValidationError):
                    schema(
                        detail=ResponseDetail(
                            code="OK",
                            message="Операция выполнена",
                        ),
                        data=item.model_dump(mode="json"),
                        info=ResponseInfo(),
                    )

    def test_data_is_required_and_cannot_be_null(self):
        """Успешный предметный ответ обязан содержать список data."""

        for schema, _ in self.schema_cases:
            with self.subTest(
                schema=schema.__name__,
                case="missing",
            ):
                with self.assertRaises(ValidationError):
                    schema(
                        detail=ResponseDetail(
                            code="OK",
                            message="Операция выполнена",
                        ),
                        info=ResponseInfo(),
                    )

            with self.subTest(
                schema=schema.__name__,
                case="null",
            ):
                with self.assertRaises(ValidationError):
                    schema(
                        detail=ResponseDetail(
                            code="OK",
                            message="Операция выполнена",
                        ),
                        data=None,
                        info=ResponseInfo(),
                    )

    def test_single_item_responses_require_exactly_one_item(self):
        """Одиночные ответы не принимают ноль или несколько объектов."""

        cases = (
            (AchievementResponse, self.achievement),
            (AchievementAwardResponse, self.award),
        )

        for schema, item in cases:
            for items in ([], [item, item]):
                with self.subTest(
                    schema=schema.__name__,
                    count=len(items),
                ):
                    with self.assertRaises(ValidationError):
                        self.make_response(schema, items)

    def test_collection_responses_allow_empty_and_multiple_items(self):
        """Схема коллекции допускает разное количество результатов."""

        cases = (
            (AchievementsResponse, self.achievement),
            (AchievementAwardsResponse, self.award),
        )

        for schema, item in cases:
            for items in ([], [item], [item, item]):
                with self.subTest(
                    schema=schema.__name__,
                    count=len(items),
                ):
                    response = self.make_response(schema, items)

                    self.assertEqual(
                        len(response.data),
                        len(items),
                    )
                    self.assertEqual(
                        response.info.count,
                        len(items),
                    )

    def test_achievement_fields_are_preserved(self):
        """Упаковка не теряет data, meta и дополнительные атрибуты."""

        response = self.make_response(
            AchievementResponse,
            [self.achievement],
        )

        payload = response.model_dump(
            mode="json",
            exclude_none=True,
        )
        item = payload["data"][0]

        self.assertEqual(
            item,
            self.achievement.model_dump(
                mode="json",
                exclude_none=True,
            ),
        )
        self.assertEqual(
            item["meta"]["custom_marker"],
            "keep",
        )
        self.assertEqual(
            item["data"]["image_url"],
            "https://storage.invalid/icon.png",
        )

    def test_award_fields_are_preserved(self):
        """Идентичность администратора и получателя не меняется."""

        response = self.make_response(
            AchievementAwardResponse,
            [self.award],
        )

        payload = response.model_dump(
            mode="json",
            exclude_none=True,
        )
        item = payload["data"][0]

        self.assertEqual(
            item,
            self.award.model_dump(
                mode="json",
                exclude_none=True,
            ),
        )
        self.assertEqual(
            item["granted_by"],
            str(self.award.granted_by),
        )
        self.assertEqual(
            item["employee_id"],
            str(self.award.employee_id),
        )

    def test_collection_metadata_is_outside_data(self):
        """В data нет вложенного конверта count/results."""

        response = AchievementsResponse(
            detail=ResponseDetail(
                code="OK",
                message="Каталог ачивок получен",
            ),
            data=[self.achievement],
            info=ResponseInfo(
                count=1,
                total=25,
            ),
        )

        payload = response.model_dump(
            mode="json",
            exclude_none=True,
        )

        self.assertEqual(payload["info"]["count"], 1)
        self.assertEqual(payload["info"]["total"], 25)
        self.assertEqual(
            payload["data"][0]["id"],
            str(self.achievement.id),
        )
        self.assertNotIn("count", payload)
        self.assertNotIn("results", payload)

    def test_json_schema_describes_typed_data_array(self):
        """Будущая OpenAPI-схема содержит массив предметных объектов."""

        expected_items = (
            (AchievementResponse, "Achievement"),
            (AchievementsResponse, "Achievement"),
            (AchievementAwardResponse, "AchievementAward"),
            (AchievementAwardsResponse, "AchievementAward"),
        )

        for schema, item_name in expected_items:
            with self.subTest(schema=schema.__name__):
                document = schema.model_json_schema()
                data_schema = document["properties"]["data"]

                self.assertIn("data", document["required"])
                self.assertEqual(
                    data_schema["type"],
                    "array",
                )
                self.assertEqual(
                    data_schema["items"]["$ref"],
                    f"#/$defs/{item_name}",
                )


if __name__ == "__main__":
    unittest.main()
