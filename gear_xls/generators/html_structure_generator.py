#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Генератор HTML структуры документа для расписания.
Отвечает за создание основной структуры HTML документа, head секции,
подключение стилей и JavaScript.
"""

import logging
from gear_xls import i18n
from gear_xls.html_styles import get_css_styles
from gear_xls.html_javascript import get_javascript
from gear_xls.day_constants import WEB_EDITOR_DAYS

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger('html_structure_generator')


class HTMLStructureGenerator:
    """
    Генератор HTML структуры документа.
    
    Отвечает за:
    - Создание DOCTYPE и базовой HTML структуры
    - Генерацию head секции с мета-тегами
    - Подключение CSS стилей и JavaScript
    - Создание панели управления с кнопками
    """
    
    def __init__(self, time_interval=5, border_width=0.5):
        """
        Инициализация генератора структуры.
        
        Args:
            time_interval (int): Интервал времени в минутах
            border_width (float): Толщина границ в пикселях
        """
        self.time_interval = time_interval
        self.border_width = border_width
        logger.debug(f"Инициализирован HTMLStructureGenerator: interval={time_interval}, border={border_width}")
    
    def generate_document_head(self, grid_start=9*60, spiski_data=None, grid_end=20*60, lang=i18n.DEFAULT_LANG):
        """
        Генерирует head секцию HTML документа.

        Args:
            grid_start (int): Начало сетки в минутах (передаётся в JS как глобал gridStart)
            grid_end (int): Конец сетки в минутах (глобал gridEnd)

        Returns:
            list: Список строк HTML для head секции
        """
        cellHeight = 15
        dayCellWidth = 100
        timeColWidth = 80
        headerHeight = 45
        days_order = list(WEB_EDITOR_DAYS)

        head_parts = [
            "<!DOCTYPE html>",
            f"<html lang='{i18n.normalize(lang)}'>",
            "<head>",
            '  <meta charset="UTF-8">',
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0">',
            f"  <title>{i18n.t('schedule.page.title', lang)}</title>"
        ]

        # Встроенные стили
        head_parts.append(get_css_styles(cellHeight, dayCellWidth, timeColWidth, self.border_width))

        # Встроенный JavaScript
        head_parts.append(get_javascript(cellHeight, dayCellWidth, headerHeight, days_order,
                                       self.time_interval, self.border_width, grid_start,
                                       spiski_data=spiski_data, grid_end=grid_end))

        head_parts.append("</head>")
        
        logger.debug("Сгенерирована head секция HTML документа")
        return head_parts
    
    def generate_control_panel(self, lang=i18n.DEFAULT_LANG):
        """
        Генерирует панель управления: меню («Создать новое расписание», «Добавить колонку»,
        фильтр типов занятий), кнопки дней и «Экспорт в Excel». Видимость по ролям и режиму
        правки задаёт static/auth_ui.js.

        Returns:
            list: Список строк HTML для панели управления
        """
        days_order = list(WEB_EDITOR_DAYS)

        panel_parts = [
            '<div class="sticky-buttons">',
            f'<button id="menuButton" onclick="toggleMenu()">&#9776; {i18n.t("schedule.menu.button", lang)}</button>',
            '<div id="menuDropdown">',
            f'  <div class="menu-item" id="menuItemNewSchedule" onclick="handleNewSchedule()">{i18n.t("schedule.menu.new_schedule", lang)}</div>',
            f'  <div class="menu-item" id="menuItemAddColumn" onclick="openAddColumnDialog()">{i18n.t("schedule.column.add", lang)}</div>',
            '</div>',
        ]

        # Кнопки показа/скрытия дней
        for day in days_order:
            panel_parts.append(f'<button class="toggle-day-button" data-day="{day}" onclick="toggleDay(this, \'{day}\')">+/- {day}</button>')

        panel_parts.append(f'<button id="exportToExcel" onclick="exportScheduleToExcel()">{i18n.t("schedule.menu.export_excel", lang)}</button>')
        panel_parts.append('</div>')
        
        logger.debug("Сгенерирована панель управления с кнопками")
        return panel_parts
    
    def generate_page_header(self, lang=i18n.DEFAULT_LANG):
        """
        Генерирует заголовок страницы.
        
        Returns:
            list: Список строк HTML для заголовка
        """
        return [f"<h1>{i18n.t('schedule.page.title', lang)}</h1>"]
    
    def generate_building_header(self, building_name, lang=i18n.DEFAULT_LANG):
        """
        Генерирует заголовок для конкретного здания.
        
        Args:
            building_name (str): Название здания
            
        Returns:
            list: Список строк HTML для заголовка здания
        """
        return [f"<h2>{i18n.t('schedule.grid.building', lang, building=building_name)}</h2>"]
    
    def generate_container_start(self, building_name, container_width):
        """
        Генерирует открывающий тег контейнера расписания.
        
        Args:
            building_name (str): Название здания
            container_width (int): Ширина контейнера в пикселях
            
        Returns:
            str: HTML строка для открытия контейнера
        """
        # Container width is viewport-bound via CSS so horizontal scrolling stays inside it.
        return f'<div class="schedule-container" data-building="{building_name}">'
    
    def generate_container_end(self):
        """
        Генерирует закрывающий тег контейнера расписания.
        
        Returns:
            str: HTML строка для закрытия контейнера
        """
        return "</div>"
    
    def generate_document_end(self):
        """
        Генерирует закрывающие теги документа.
        
        Returns:
            list: Список строк HTML для завершения документа
        """
        return ["</body>", "</html>"]
    
    def calculate_container_width(self, building_data, days_order, day_cell_width=100, time_col_width=80):
        """
        Рассчитывает ширину контейнера для здания.
        
        Args:
            building_data (dict): Данные здания
            days_order (list): Порядок дней недели
            day_cell_width (int): Ширина ячейки дня
            time_col_width (int): Ширина колонки времени
            
        Returns:
            int: Ширина контейнера в пикселях
        """
        total_cols = 0
        for day in days_order:
            total_cols += building_data.get('_max_cols', {}).get(day, 1)
        
        container_width = time_col_width + total_cols * day_cell_width
        logger.debug(f"Рассчитана ширина контейнера: {container_width}px для {total_cols} колонок")
        return container_width
    
    def get_generator_info(self):
        """
        Возвращает информацию о генераторе структуры.
        
        Returns:
            dict: Словарь с метаинформацией
        """
        return {
            'generator': 'HTMLStructureGenerator',
            'version': '1.0.0',
            'time_interval': self.time_interval,
            'border_width': self.border_width,
            'features': [
                'document_structure',
                'control_panel',
                'responsive_headers'
            ]
        }
    
