#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Пакет генераторов HTML каркаса страницы редактора (gear_xls/editor_page.py).

Модули:
- html_structure_generator - структура документа, панель управления
- html_table_generator - таблицы-сетки зданий
- html_coordinator - сборка документа из генераторов
"""

__version__ = '1.0.0'
__author__ = 'Schedule Generator Team'

from .html_coordinator import HTMLCoordinator
from .html_structure_generator import HTMLStructureGenerator
from .html_table_generator import HTMLTableGenerator

__all__ = [
    'HTMLCoordinator',
    'HTMLStructureGenerator',
    'HTMLTableGenerator',
]
