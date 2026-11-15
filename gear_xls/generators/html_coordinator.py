#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Координатор HTML генераторов каркаса страницы редактора: здания, дни, колонки
аудиторий и строки времени. Блоки занятий рисует браузер (static/lesson_render.js)
по данным базы; страницу по запросу собирает gear_xls/editor_page.py.
"""

import logging
from .html_structure_generator import HTMLStructureGenerator
from .html_table_generator import HTMLTableGenerator
from gear_xls import i18n
from gear_xls.day_constants import WEB_EDITOR_DAYS

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger('html_coordinator')


class HTMLCoordinator:
    """
    Координатор HTML генераторов.
    
    Управляет процессом создания полного HTML расписания,
    координируя работу всех специализированных генераторов.
    """
    
    def __init__(self, time_interval=5, border_width=0.5):
        """
        Инициализация координатора с настройками.
        
        Args:
            time_interval (int): Интервал времени в минутах
            border_width (float): Толщина границ в пикселях
        """
        self.time_interval = time_interval
        self.border_width = border_width
        
        # Инициализация специализированных генераторов
        self.structure_generator = HTMLStructureGenerator(time_interval, border_width)
        self.table_generator = HTMLTableGenerator(time_interval)
        
        # Константы для расчетов
        self.days_order = list(WEB_EDITOR_DAYS)
        self.day_cell_width = 100
        self.time_col_width = 80
        
        logger.debug(f"Инициализирован HTMLCoordinator: interval={time_interval}, border={border_width}")
    
    def render_document(self, buildings, spiski_data=None, lang=i18n.DEFAULT_LANG):
        """
        Возвращает HTML документ каркаса расписания строкой (без блоков занятий).
        
        Args:
            buildings (dict): Структура расписания по зданиям
            spiski_data (dict): Справочники для диалогов (spiskiData)
            lang (str): Язык интерфейса страницы (gear_xls.i18n)
            
        Returns:
            str: HTML документ
        """
        # Валидация входных данных
        if not self._validate_buildings_data(buildings):
            raise ValueError("Invalid schedule data")
        
        # Определение времени сетки
        grid_start, grid_end = self._determine_grid_bounds(buildings)
        
        html_parts = []
        
        # 1. Генерация структуры документа
        html_parts.extend(self.structure_generator.generate_document_head(
            grid_start, spiski_data=spiski_data, grid_end=grid_end, lang=lang))
        html_parts.append("<body>")
        
        # 2. Генерация панели управления
        html_parts.extend(self.structure_generator.generate_control_panel(lang))
        
        # 3. Генерация заголовка страницы
        html_parts.extend(self.structure_generator.generate_page_header(lang))
        
        # 4. Генерация контента для каждого здания
        for building, data in buildings.items():
            if building.startswith("_"):
                continue  # Пропускаем служебные ключи
            
            html_parts.extend(self._generate_building_section(building, data, grid_start, grid_end, lang))
        
        # 5. Завершение документа
        html_parts.extend(self.structure_generator.generate_document_end())
        return "\n".join(html_parts)
    
    def _generate_building_section(self, building_name, building_data, grid_start, grid_end, lang=i18n.DEFAULT_LANG):
        """
        Генерирует секцию HTML для одного здания.
        
        Args:
            building_name (str): Название здания
            building_data (dict): Данные здания
            grid_start (int): Начальное время сетки
            grid_end (int): Конечное время сетки
            
        Returns:
            list: Список HTML строк для здания
        """
        section_parts = []
        
        # Заголовок здания
        section_parts.extend(self.structure_generator.generate_building_header(building_name, lang))
        
        # Расчет размеров контейнера
        container_width = self.structure_generator.calculate_container_width(
            building_data, self.days_order, self.day_cell_width, self.time_col_width
        )
        
        # Открытие контейнера
        section_parts.append(
            self.structure_generator.generate_container_start(building_name, container_width)
        )
        
        # Генерация таблицы-сетки
        table_html = self.table_generator.generate_schedule_table(
            building_data, self.days_order, grid_start, grid_end, lang
        )
        section_parts.append(table_html)
        
        # Закрытие контейнера
        section_parts.append(self.structure_generator.generate_container_end())
        
        logger.debug(f"Сгенерирована секция для здания: {building_name}")
        return section_parts
    
    def _validate_buildings_data(self, buildings):
        """
        Проверяет валидность данных зданий.
        
        Args:
            buildings (dict): Структура расписания
            
        Returns:
            bool: True если данные валидны
        """
        if not buildings or not isinstance(buildings, dict):
            logger.error("Некорректная структура buildings")
            return False
        
        # Проверяем наличие хотя бы одного здания
        building_count = len([b for b in buildings.keys() if not b.startswith('_')])
        if building_count == 0:
            logger.error("Не найдено ни одного здания")
            return False
        
        logger.debug(f"Валидация прошла успешно: {building_count} зданий")
        return True
    
    def _determine_grid_bounds(self, buildings):
        """
        Определяет границы временной сетки из данных зданий.
        
        Args:
            buildings (dict): Структура расписания
            
        Returns:
            tuple: (grid_start, grid_end) в минутах
        """
        # Ищем информацию о сетке в любом здании
        for building, data in buildings.items():
            if building.startswith("_") or not isinstance(data, dict):
                continue
            
            grid_start = data.get('_grid_start', 9 * 60)  # 09:00 по умолчанию
            grid_end = data.get('_grid_end', 20 * 60)  # 20:00 по умолчанию
            
            logger.debug(f"Определены границы сетки: {grid_start//60:02d}:{grid_start%60:02d} - {grid_end//60:02d}:{grid_end%60:02d}")
            return grid_start, grid_end
        
        # Значения по умолчанию
        default_start, default_end = 9 * 60, 20 * 60
        logger.warning(f"Используются границы сетки по умолчанию: {default_start//60:02d}:{default_start%60:02d} - {default_end//60:02d}:{default_end%60:02d}")
        return default_start, default_end
    
    def get_coordinator_info(self):
        """
        Возвращает информацию о координаторе и всех генераторах.
        
        Returns:
            dict: Словарь с полной информацией
        """
        return {
            'coordinator': 'HTMLCoordinator',
            'version': '1.0.0',
            'time_interval': self.time_interval,
            'border_width': self.border_width,
            'generators': {
                'structure': self.structure_generator.get_generator_info(),
                'table': self.table_generator.get_generator_info(),
            },
            'constants': {
                'days_order': self.days_order,
                'day_cell_width': self.day_cell_width,
                'time_col_width': self.time_col_width
            }
        }
    
