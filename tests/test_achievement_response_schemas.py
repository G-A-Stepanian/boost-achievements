"""Проверки стандартных конвертов ответов API ачивок.

Списковые ответы используют PaginationResponseInfo.
Одиночные ответы сохраняют ResponseInfo.

Проверяются только модели: Registry, HTTP и lifespan
приложения не запускаются.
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
    PaginationResponseInfo,
    ResponseDetail,
    ResponseInfo,
    SuccessfulResponse,
)


COLLECTION_SCHEMAS = (
    AchievementsResponse,
    AchievementAwardsResponse,
)


class AchievementResponseSchemaTests(unittest.TestCase):
    """Проверить конверт, типы метаданных и предметные данные."""

    def setUp(self):
        """Подготовить независимые предметные объекты."""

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

    @staticmethod
    def make_info(schema, count):
        """Выбрать корректную схему info для вида операции."""

        if schema in COLLECTION_SCHEMAS:
            return PaginationResponseInfo(
                count=count,
                total=count,
                page=1,
                page_size=50,
            )

        return ResponseInfo(count=count)

    def make_response(self, schema, items):
        """Создать ответ с корректными для него метаданными."""

        return schema(
            detail=ResponseDetail(
                code="OK",
                message="Операция выполнена",
            ),
            data=items,
            info=self.make_info(schema, len(items)),
        )

    def test_responses_reuse_existing_base_envelope(self):
        """Сохранить базовый конверт с уточнением info у списков."""

        for schema, item in self.schema_cases:
            with self.subTest(schema=schema.__name__):
                response = self.make_response(schema, [item])

                self.assertIsInstance(response, SuccessfulResponse)
                self.assertIsInstance(response.detail, ResponseDetail)

                expected_info = (
                    PaginationResponseInfo
                    if schema in COLLECTION_SCHEMAS
                    else ResponseInfo
                )
                self.assertIsInstance(response.info, expected_info)

    def test_single_result_is_serialized_inside_list(self):
        """Сериализовать даже единственный результат внутри массива."""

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
                self.assertTrue(payload["info"]["api_version"])
                self.assertEqual(payload["info"]["count"], 1)

    def test_object_instead_of_data_list_is_rejected(self):
        """Отклонить предметный объект вместо массива именно по data."""

        for schema, item in self.schema_cases:
            with self.subTest(schema=schema.__name__):
                with self.assertRaises(ValidationError) as raised:
                    schema(
                        detail=ResponseDetail(
                            code="OK",
                            message="Операция выполнена",
                        ),
                        data=item.model_dump(mode="json"),
                        info=self.make_info(schema, 1),
                    )

                locations = [
                    error["loc"]
                    for error in raised.exception.errors()
                ]
                self.assertIn(("data",), locations)

    def test_data_is_required_and_cannot_be_null(self):
        """Проверить отсутствие и null при корректном info."""

        for schema, _ in self.schema_cases:
            for case in ("missing", "null"):
                with self.subTest(
                    schema=schema.__name__,
                    case=case,
                ):
                    arguments = {
                        "detail": ResponseDetail(
                            code="OK",
                            message="Операция выполнена",
                        ),
                        "info": self.make_info(schema, 0),
                    }
                    if case == "null":
                        arguments["data"] = None

                    with self.assertRaises(ValidationError) as raised:
                        schema(**arguments)

                    locations = [
                        error["loc"]
                        for error in raised.exception.errors()
                    ]
                    self.assertIn(("data",), locations)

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
        """Списковые схемы допускают пустую и непустую страницу."""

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

                    self.assertEqual(len(response.data), len(items))
                    self.assertEqual(response.info.count, len(items))
                    self.assertEqual(response.info.total, len(items))
                    self.assertEqual(response.info.page, 1)
                    self.assertEqual(response.info.page_size, 50)

    def test_achievement_fields_are_preserved(self):
        """Сохранить вложенные data, meta и дополнительные атрибуты."""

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
        self.assertEqual(item["meta"]["custom_marker"], "keep")
        self.assertEqual(
            item["data"]["image_url"],
            "https://storage.invalid/icon.png",
        )

    def test_award_fields_are_preserved(self):
        """Не изменять идентичность администратора и получателя."""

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
        """Разместить количество и страницу в info, а не внутри data."""

        response = AchievementsResponse(
            detail=ResponseDetail(
                code="OK",
                message="Каталог ачивок получен",
            ),
            data=[self.achievement],
            info=PaginationResponseInfo(
                count=1,
                total=25,
                page=25,
                page_size=1,
            ),
        )
        payload = response.model_dump(
            mode="json",
            exclude_none=True,
        )

        self.assertEqual(payload["info"]["count"], 1)
        self.assertEqual(payload["info"]["total"], 25)
        self.assertEqual(payload["info"]["page"], 25)
        self.assertEqual(payload["info"]["page_size"], 1)
        self.assertEqual(
            payload["data"][0]["id"],
            str(self.achievement.id),
        )
        self.assertNotIn("count", payload)
        self.assertNotIn("results", payload)
        self.assertNotIn("next", payload["info"])
        self.assertNotIn("previous", payload["info"])

    def test_json_schema_describes_typed_data_array(self):
        """Описать типизированный массив и целевую схему info."""

        expected_items = (
            (AchievementResponse, "Achievement"),
            (AchievementsResponse, "AchievementCatalogItem"),
            (AchievementAwardResponse, "AchievementAward"),
            (AchievementAwardsResponse, "AchievementAward"),
        )

        for schema, item_name in expected_items:
            with self.subTest(schema=schema.__name__):
                document = schema.model_json_schema()
                data_schema = document["properties"]["data"]

                self.assertIn("data", document["required"])
                self.assertEqual(data_schema["type"], "array")
                self.assertEqual(
                    data_schema["items"]["$ref"],
                    f"#/$defs/{item_name}",
                )

                if schema in COLLECTION_SCHEMAS:
                    self.assertEqual(
                        document["properties"]["info"]["$ref"],
                        "#/$defs/PaginationResponseInfo",
                    )
                    info = document["$defs"]["PaginationResponseInfo"]
                    self.assertEqual(
                        set(info["properties"]),
                        {
                            "api_version",
                            "count",
                            "total",
                            "page",
                            "page_size",
                        },
                    )
                    self.assertEqual(
                        set(info["required"]),
                        {"count", "total", "page", "page_size"},
                    )


if __name__ == "__main__":
    unittest.main()
