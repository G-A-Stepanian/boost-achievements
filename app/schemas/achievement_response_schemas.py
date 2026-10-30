"""Стандартные HTTP-ответы API ачивок и фактов их выдачи.

Модели этого модуля описывают внешний конверт API Boost.

Предметные модели Achievement и AchievementAward сохраняются:
они используются внутри приложения независимо от формы HTTP-ответа.

Все ответы наследуют существующие detail и info от SuccessfulResponse.
Поле data уточняется до списка соответствующих предметных объектов.

Подключение этих моделей к действующим роутам выполняется отдельным
шагом, чтобы добавление схем не изменяло внешний API автоматически.
"""

from pydantic import Field

from app.schemas.achievement import Achievement
from app.schemas.achievement_award import AchievementAward
from app.schemas.base.response_schemas import SuccessfulResponse


class AchievementResponse(SuccessfulResponse):
    """Успешный ответ с одной ачивкой.

    Используется для карточки, создания, изменения и привязки
    изображения к ачивке.

    Ограничение количества элементов относится только к внешнему
    ответу: внутренние сервисные методы по-прежнему возвращают
    один объект Achievement.
    """

    data: list[Achievement] = Field(
        ...,
        min_length=1,
        max_length=1,
        description="Одна ачивка в списке из одного элемента",
    )


class AchievementsResponse(SuccessfulResponse):
    """Успешный ответ с коллекцией ачивок.

    В data размещаются сами ачивки, а не объект Registry
    с полями count, next, previous и results.

    Количество и другие согласованные метаданные передаются в info.

    Схема допускает пустой список. Решение о том, возвращать ли
    успешную пустую коллекцию или доменную ошибку, остаётся
    ответственностью контракта конкретного метода.
    """

    data: list[Achievement] = Field(
        ...,
        description="Ачивки, возвращённые методом",
    )


class AchievementAwardResponse(SuccessfulResponse):
    """Успешный ответ с одним фактом выдачи ачивки.

    Проверки прав, организации и идентичности администратора
    выполняются существующей бизнес-логикой до формирования ответа.
    """

    data: list[AchievementAward] = Field(
        ...,
        min_length=1,
        max_length=1,
        description="Один факт выдачи в списке из одного элемента",
    )


class AchievementAwardsResponse(SuccessfulResponse):
    """Успешный ответ с историей выдач ачивок.

    Предметные записи располагаются непосредственно в data.
    Служебная информация о количестве передаётся в info.

    Схема не определяет способ получения истории из Registry
    и не изменяет существующие правила её фильтрации.
    """

    data: list[AchievementAward] = Field(
        ...,
        description="Факты выдачи ачивок, возвращённые методом",
    )
