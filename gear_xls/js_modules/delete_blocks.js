// Модуль режима удаления блоков: кнопка, индикатор и класс body.delete-mode.
// Щелчок по блоку в этом режиме обрабатывает static/lesson_edit.js: удаление
// идёт через сервер, блок исчезает по его ответу.

// Функция инициализации режима удаления блоков
function initDeleteBlocks() {
    // Добавляем кнопку для включения режима удаления
    addDeleteBlockButton();
}

// Функция для добавления кнопки удаления блоков в интерфейс
function addDeleteBlockButton() {
    var deleteButton = document.getElementById('delete-block-button');
    
    // Если кнопка не существует, создаем её
    if (!deleteButton) {
        // Создаем кнопку для включения режима удаления
        deleteButton = document.createElement('button');
        deleteButton.id = 'delete-block-button';
        deleteButton.innerHTML = '🗑️';
        deleteButton.className = 'delete-block-button';
        deleteButton.title = t('schedule.delete_mode.button');
        
        // Находим блок с липкими кнопками
        var stickyButtons = document.querySelector('.sticky-buttons');
        if (stickyButtons) {
            // Добавляем кнопку в блок sticky-buttons
            stickyButtons.appendChild(deleteButton);
        } else {
            console.warn('Не найден блок .sticky-buttons для добавления кнопки удаления');
            return;
        }
        
        // Добавляем стили для кнопки удаления и режима удаления (только при создании кнопки)
        var style = document.createElement('style');
        style.textContent = `
            .delete-block-button {
                padding: 8px 16px;
                background-color: #f44336;
                color: white;
                border: none;
                border-radius: 4px;
                cursor: pointer;
                font-weight: bold;
                margin: 5px;
                transition: background-color 0.3s;
            }
            .delete-block-button:hover {
                background-color: #d32f2f;
            }
            .delete-block-button.active {
                background-color: #d32f2f;
                box-shadow: 0 0 8px rgba(255, 0, 0, 0.5);
            }
            .delete-mode .activity-block {
                cursor: pointer;
                opacity: 0.8;
                transition: all 0.3s ease;
            }
            .delete-mode .activity-block:hover {
                box-shadow: 0 0 10px rgba(255, 0, 0, 0.7);
                opacity: 1;
            }
            .delete-mode-indicator {
                position: fixed;
                top: 50px;
                left: 50%;
                transform: translateX(-50%);
                background-color: rgba(255, 0, 0, 0.8);
                color: white;
                padding: 10px 20px;
                border-radius: 4px;
                font-weight: bold;
                z-index: 9999;
                display: none;
            }
        `;
        document.head.appendChild(style);
    }
    
    // Проверяем, есть ли уже индикатор режима удаления
    var deleteIndicator = document.querySelector('.delete-mode-indicator');
    if (!deleteIndicator) {
        // Создаем индикатор режима удаления
        deleteIndicator = document.createElement('div');
        deleteIndicator.className = 'delete-mode-indicator';
        deleteIndicator.textContent = t('schedule.delete_mode.active');
        document.body.appendChild(deleteIndicator);
    }
    
    // Очищаем старые обработчики событий (если есть)
    var oldDeleteButton = deleteButton.cloneNode(true);
    deleteButton.parentNode.replaceChild(oldDeleteButton, deleteButton);
    deleteButton = oldDeleteButton;
    
    // Переменная для отслеживания состояния режима удаления
    var deleteMode = false;
    
    // Обработчик нажатия на кнопку удаления
    deleteButton.addEventListener('click', function() {
        deleteMode = !deleteMode;
        
        // Обновляем состояние кнопки
        deleteButton.classList.toggle('active', deleteMode);
        
        // Показываем или скрываем индикатор режима удаления
        deleteIndicator.style.display = deleteMode ? 'block' : 'none';
        
        // Добавляем или удаляем класс режима удаления у документа
        document.body.classList.toggle('delete-mode', deleteMode);
        
        // Отключаем режим добавления, если он активен
        if (deleteMode) {
            var addModeButton = document.getElementById('toggle-add-mode');
            if (addModeButton && addModeButton.classList.contains('active')) {
                addModeButton.click();
            }
        }
    });

    // Клавиша Escape для выхода из режима удаления
    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && deleteMode) {
            deleteButton.click(); // Выключаем режим удаления
        }
    });
}

// Экспортируем функцию инициализации
window.initDeleteBlocks = initDeleteBlocks;
