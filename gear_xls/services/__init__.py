"""
Пакет сервисов для генератора расписания.

Содержит бизнес-логику и сервисы для обработки расписания занятий.
"""

__version__ = '1.1.0'
__author__ = 'Schedule Generator Team'

# Подмодули импортируются напрямую (services.schedule_pipeline, services.color_service):
# сервер редактора берёт только ColorService и не должен грузить конвейер Excel с pandas.