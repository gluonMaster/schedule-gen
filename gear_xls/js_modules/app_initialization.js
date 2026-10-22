/**
 * Модуль инициализации приложения
 * Отвечает за инициализацию всех компонентов и сервисов приложения
 */

// Флаг для предотвращения повторной инициализации
window.applicationInitialized = window.applicationInitialized || false;

function initializeApplication() {
    // Проверяем, не была ли уже выполнена инициализация
    if (window.applicationInitialized) {
        console.log('Application already initialized, skipping...');
        return;
    }

    // Перетаскивание, изменение размера и сохранение правок — static/lesson_gestures.js
    // и static/lesson_edit.js; здесь только интерфейс страницы.
    initBlockEditing();
    initAddBlocks();  // Инициализация нового модуля
    initDeleteBlocks(); // Режим удаления блоков
    initAdaptiveTextColor(); // Инициализация адаптивного цвета текста

    if (typeof initMenu === 'function') {
        initMenu(); // Инициализация меню и управления колонками
    }
    if (typeof initLessonTypeFilter === 'function') {
        initLessonTypeFilter();
    }
    if (typeof initCompactRows === 'function') {
        initCompactRows();
    }
    if (typeof initCellHoverHint === 'function') {
        initCellHoverHint();
    }
    if (typeof initColumnDeleteButtons === 'function') {
        initColumnDeleteButtons(); // Инициализация кнопок удаления колонок
    }
    if (typeof initColumnAddButtons === 'function') {
        initColumnAddButtons(); // Инициализация кнопок добавления колонок ("+")
    }
    if (typeof initBlockResize === 'function') {
        initBlockResize(); // Initialize vertical resize for lesson blocks
    }
    
    // Устанавливаем флаг инициализации
    window.applicationInitialized = true;
    
    // Первоначальное позиционирование
    updateActivityPositions();
    
    // Инициализация всех сервисов
    if (typeof BuildingService !== 'undefined') {
        console.log('BuildingService initialized successfully');
        console.log('Available buildings:', BuildingService.getAvailableBuildings());
    } else {
        console.error('BuildingService failed to load');
    }
    
    if (typeof GridSnapService !== 'undefined') {
        console.log('GridSnapService initialized successfully');  
    } else {
        console.warn('GridSnapService not available, using legacy implementation');
    }
    
    if (typeof BlockDropService !== 'undefined') {
        console.log('BlockDropService initialized successfully');
    } else {
        console.warn('BlockDropService not available, using legacy implementation');
    }
}

// Функция для сброса состояния инициализации (для принудительной переинициализации)
function resetApplicationState() {
    window.applicationInitialized = false;
    console.log('Application state reset. Ready for re-initialization.');
}

// Функция для принудительной переинициализации приложения
function forceReinitializeApplication() {
    resetApplicationState();
    initializeApplication();
}
