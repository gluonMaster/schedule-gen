"""Russian texts of the schedule API refusals.

Validation details come from gear_xls.lesson_rules and the storage layer in English;
validation_message() gives the user a Russian sentence and the API keeps the
original text as "detail".
"""
import re

REFUSALS = {
    "FORBIDDEN": "Недостаточно прав: ваша роль не может менять занятия этого типа.",
    "NOT_FOUND": "Запись уже удалена.",
    "VERSION_CONFLICT": "Запись уже изменил другой пользователь. Изменение не применено; "
                        "проверьте актуальное состояние и повторите, если нужно.",
    "EPOCH_CHANGED": "Расписание было полностью обновлено (восстановление или загрузка). "
                     "Данные нужно перечитать; изменение не применено.",
    "COLUMN_CHANGED": "Состав колонки изменился. Колонка не удалена; проверьте актуальное состояние.",
}
COLUMN_REFUSALS = {
    "FORBIDDEN": "В колонке есть занятия, которые ваша роль не может удалять. Колонка не удалена.",
    "NOT_FOUND": "Колонка уже удалена.",
}

_FIELDS = {
    "day": "день", "start_time": "начало", "end_time": "конец", "lesson_type": "тип занятия",
    "subject": "предмет", "room": "аудитория", "building": "здание", "teacher": "преподаватель",
    "students": "ученики", "rental_dates": "даты аренды", "trial_dates": "даты пробного занятия",
}
_TEXTS = (
    (r"(?:changes and )?expected_version required", "Клиент не передал версию записи. Обновите страницу."),
    (r"(\w+) required", "Не заполнено поле «{0}»."),
    (r"Invalid lesson_type", "Неизвестный тип занятия."),
    (r"Invalid day", "Недопустимый день недели."),
    (r"Sunday is allowed only for trial lessons", "В воскресенье возможны только пробные занятия и аренда."),
    (r"(\w+) must be a string", "Поле «{0}» должно быть текстом."),
    (r"(start_time|end_time) invalid", "Поле «{0}»: время должно быть в формате ЧЧ:ММ."),
    (r"end_time must be after start_time", "Конец занятия должен быть позже начала."),
    (r"(\w+) must be a list", "Поле «{0}» должно быть списком дат."),
    (r"(\w+) entries must be YYYY-MM-DD strings", "Поле «{0}»: даты должны быть в формате ГГГГ-ММ-ДД."),
    (r"(\w+) contains invalid date: (.+)", "Поле «{0}»: несуществующая дата {1}."),
    (r"(\w+) contains date (\S+) not matching block day (\S+)", "Поле «{0}»: дата {1} не приходится на день {2}."),
    (r"Sunday rental must contain at least one date", "Аренда в воскресенье возможна только с датами."),
    (r"trial_dates must contain at least one date", "У пробного занятия должна быть хотя бы одна дата."),
    (r"trial_dates must include today or a future date", "Все даты пробного занятия уже прошли."),
    (r"Rental lesson_type cannot be changed", "Тип аренды менять нельзя."),
    (r"Group lesson_type cannot be changed",
     "Групповое занятие нельзя превратить в другой тип и обратно: удалите его и создайте заново."),
    (r"color invalid", "Недопустимый цвет."),
    (r"metadata must be an object", "Поле metadata должно быть объектом."),
    (r"unknown field: (.+)", "Неизвестное поле {0}."),
    (r"building, day, room required", "Нужно указать здание, день и аудиторию."),
)


def validation_message(detail):
    text = str(detail or "")
    for pattern, template in _TEXTS:
        match = re.fullmatch(pattern, text)
        if match:
            return template.format(*(_FIELDS.get(value, value) for value in match.groups()))
    return f"Данные не прошли проверку: {text}"
