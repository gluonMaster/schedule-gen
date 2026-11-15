// Модуль для редактирования блоков занятий с поддержкой разных зданий
// ОБНОВЛЕН: использует BuildingService вместо дублированных функций

// Функция инициализации редактирования блоков занятий
function initBlockEditing() {
    // Добавляем стили для диалогового окна
    var style = document.createElement('style');
    style.textContent = `
        .dialog-overlay {
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            background-color: rgba(0, 0, 0, 0.5);
            display: flex;
            justify-content: center;
            align-items: center;
            z-index: 9999;
            /* Окно не заходит под закреплённую панель навигации */
            padding-top: var(--schedgen-nav-height, 0px);
            box-sizing: border-box;
        }
        .edit-dialog {
            background-color: white;
            padding: 20px 20px 0;
            border-radius: 8px;
            box-shadow: 0 2px 10px rgba(0, 0, 0, 0.2);
            width: 400px;
            max-width: 90%;
            position: relative; /* Для предотвращения всплытия событий */
            /* Длинная форма (аренда по датам) прокручивается внутри окна */
            max-height: calc(100vh - var(--schedgen-nav-height, 0px) - 40px);
            overflow-y: auto;
            box-sizing: border-box;
        }
        .edit-dialog h3 {
            margin-top: 0;
            color: #333;
            border-bottom: 1px solid #eee;
            padding-bottom: 10px;
        }
        .edit-dialog form {
            display: flex;
            flex-direction: column;
        }
        .edit-dialog label {
            margin-bottom: 10px;
            display: flex;
            flex-direction: column;
        }
        .edit-dialog input, .edit-dialog textarea, .edit-dialog select {
            padding: 8px;
            border: 1px solid #ddd;
            border-radius: 4px;
            font-size: 14px;
            margin-top: 5px;
        }
        .edit-dialog textarea {
            min-height: 60px;
            resize: vertical;
        }
        .edit-dialog .button-row {
            display: flex;
            justify-content: flex-end;
            margin-top: 5px;
            padding: 10px 0 20px;
            gap: 10px;
            /* Кнопки остаются видимыми при прокрутке длинной формы */
            position: sticky;
            bottom: 0;
            background-color: white;
        }
        .edit-dialog button {
            padding: 8px 15px;
            border: none;
            border-radius: 4px;
            cursor: pointer;
            font-weight: bold;
        }
        .edit-dialog button[type="submit"] {
            background-color: #4CAF50;
            color: white;
        }
        .edit-dialog button[type="button"] {
            background-color: #f1f1f1;
            color: #333;
        }
        .edit-dialog button:hover {
            opacity: 0.9;
        }
        .edit-dialog .convert-to-regular-btn {
            margin-bottom: 20px;
        }
    `;
    document.head.appendChild(style);
}

// Функция открытия диалога редактирования с поддержкой зданий.
// Сохранение идёт через SchedGenLessonEdit (static/lesson_edit.js): блок перерисовывается
// по ответу сервера, диалог сам DOM расписания не меняет.
function openEditDialog(block, origLeft, origTop, building) {
    var authUi = window.SchedGenAuthUI;
    // A block of another layer opens its card (static/project_ui.js) instead of the dialog.
    if (authUi && block && !authUi.canMutate(block)) {
        if (window.SchedGenProjectUI) {
            window.SchedGenProjectUI.showCard(block);
        } else {
            alert(authUi.deniedMessage(block, 'edit'));
        }
        return;
    }

    console.log("Открытие диалога редактирования");
    
    // Устанавливаем флаг, что диалог открыт
    if (typeof window.closeEditDialog === 'function') {
        window.closeEditDialog();
    }
    document.querySelectorAll('.dialog-overlay').forEach(function(existingOverlay) {
        if (
            existingOverlay.querySelector &&
            existingOverlay.querySelector('#edit-form') &&
            existingOverlay.parentNode
        ) {
            existingOverlay.parentNode.removeChild(existingOverlay);
        }
    });

    window.editDialogOpen = true;
    
    // Восстанавливаем позицию блока, если она была изменена при двойном клике
    if (origLeft && origTop) {
        block.style.left = origLeft;
        block.style.top = origTop;
    }

    var originalLessonType = (block.getAttribute('data-lesson-type') || '').trim();
    var lessonId = block.getAttribute('data-block-id') || '';
    var record = window.SchedGenStore ? window.SchedGenStore.getLesson(lessonId) : null;

    // ИСПОЛЬЗУЕМ НОВЫЙ BuildingService вместо дублированной функции
    var currentBuilding = (record && record.building) || building || block.getAttribute('data-building') ||
                         BuildingService.determineBuildingForBlock(block);

    // Поля берутся из записи хранилища; строки блока — запасной вариант
    var subject = '';
    var teacher = '';
    var students = '';
    var room = '';
    var timeRange = '';

    if (record) {
        subject = record.subject || '';
        teacher = record.teacher || '';
        students = record.students || '';
        room = record.room || '';
        timeRange = record.start_time + '-' + record.end_time;
    } else {
        var parts = window.readBlockContentLines(block);
        subject = (parts[0] || '').trim();
        if (parts.length > 1) teacher = parts[1].trim();
        if (parts.length > 2) students = parts[2].trim();
        if (parts.length > 3) room = parts[3].trim();
        if (parts.length > 4) timeRange = parts[4].trim();
    }
    
    // ИСПОЛЬЗУЕМ BuildingService для получения списка зданий
    var availableBuildings = BuildingService.getAvailableBuildings();
    var buildingOptions = availableBuildings.map(function(b) {
        return `<option value="${b}" ${currentBuilding === b ? 'selected' : ''}>${b}</option>`;
    }).join('');

    // Подписи полей по типу: аренда и бронь проекта называют их по-своему
    var fieldLabels = window.SchedGenProjectUI
        ? window.SchedGenProjectUI.fieldLabels(originalLessonType)
        : [t('dialogs.field.subject'), t('dialogs.field.teacher'), t('dialogs.field.students')];

    // Создаем HTML диалогового окна
    var dialogHTML = `
        <div class="edit-dialog" onclick="event.stopPropagation();">
            <h3>${originalLessonType === 'project' ? tHtml('dialogs.edit.title_booking') : tHtml('dialogs.edit.title')}</h3>
            <form id="edit-form">
                <label>
                    ${tHtml('dialogs.field.building')}
                    <select id="edit-building">
                        ${buildingOptions}
                    </select>
                </label>
                <label>
                    ${fieldLabels[0]}
                    <input type="text" id="edit-subject" value="${escapeEditField(subject)}" required>
                </label>
                <label>
                    ${fieldLabels[1]}
                    <input type="text" id="edit-teacher" value="${escapeEditField(teacher)}">
                </label>
                <label>
                    ${fieldLabels[2]}
                    <input type="text" id="edit-students" value="${escapeEditField(students)}">
                </label>
                <label>
                    ${tHtml('dialogs.field.room')}
                    <input type="text" id="edit-room" value="${escapeEditField(room)}">
                </label>
                <label>
                    ${tHtml('dialogs.edit.time')}
                    <input type="text" id="edit-time" value="${escapeEditField(timeRange)}" pattern="[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}"
                        placeholder="09:00-10:30" title="${tHtml('dialogs.time.format_title')}">
                </label>
                <div class="button-row">
                    <button type="button" id="cancel-edit">${tHtml('common.action.cancel')}</button>
                    <button type="submit">${tHtml('dialogs.edit.submit')}</button>
                </div>
            </form>
        </div>
    `;

    // Создаем и добавляем диалог на страницу
    var dialogElement = document.createElement('div');
    dialogElement.className = 'dialog-overlay';
    dialogElement.innerHTML = dialogHTML;
    document.body.appendChild(dialogElement);

    function findInDialog(selector) {
        return dialogElement.querySelector(selector);
    }

    var formElement = findInDialog('#edit-form');
    var cancelButton = findInDialog('#cancel-edit');

    if (formElement) {
        // Guard immediately so a later initialization error cannot turn Save into page reload.
        formElement.addEventListener('submit', function(e) {
            e.preventDefault();
        }, true);
    }

    // Сессия правки держит запись: изменения ленты ждут закрытия диалога, сохранение
    // идёт с версией, с которой диалог открыт.
    var editSession = window.SchedGenLessonEdit && formElement
        ? window.SchedGenLessonEdit.openEditSession(formElement, lessonId)
        : null;

    // --- Секция дат и кнопка конвертации для trial-блоков ---
    var _editLessonType = block.getAttribute('data-lesson-type');
    if (_editLessonType === 'trial' && window.TrialUI) {
        window.TrialUI.injectTrialStyles();
        var _editForm = dialogElement.querySelector('#edit-form');
        var _editButtonRow = _editForm ? _editForm.querySelector('.button-row') : null;
        if (_editForm && _editButtonRow) {
            // Парсим trial_dates из data-атрибута блока
            var _existingDates = [];
            try {
                var _raw = block.getAttribute('data-trial-dates');
                if (_raw) _existingDates = JSON.parse(_raw);
            } catch (e) { _existingDates = []; }

            // Секция дат перед кнопками
            var _editDatesSection = window.TrialUI.buildTrialDatesSection(_existingDates);
            _editDatesSection.id = 'edit-trial-dates-section';
            _editForm.insertBefore(_editDatesSection, _editButtonRow);
        }

        // Кнопка «Сделать регулярным» после button-row: пробное становится индивидуальным
        var _canConvert = !!(authUi && authUi.canMutate(block) && authUi.canMutate({ lesson_type: 'individual' }));
        if (_editButtonRow && editSession && _canConvert) {
            window.TrialUI.renderConvertButton(block, authUi.currentRole(), _editButtonRow.parentNode, function () {
                return editSession.convert(closeDialog);
            });
        }
    }

    // === Autocomplete dropdowns (spiskiData) ===
    var subjectsList = (typeof spiskiData !== 'undefined' && spiskiData && Array.isArray(spiskiData.subjects)) ? spiskiData.subjects : [];
    var teachersList = (typeof spiskiData !== 'undefined' && spiskiData && Array.isArray(spiskiData.teachers)) ? spiskiData.teachers : [];
    var groupsList = (typeof spiskiData !== 'undefined' && spiskiData && Array.isArray(spiskiData.groups)) ? spiskiData.groups : [];

    var buildingSelect = findInDialog('#edit-building');
    var roomInput = findInDialog('#edit-room');

    // Rooms are building-specific. Use a proxy array updated in-place on building changes
    // to avoid re-attaching event listeners to the same input element.
    var roomProxyItems = [];

    function _refreshRoomProxyItems(buildingName) {
        var src = getRoomListForBuilding(buildingName);
        roomProxyItems.length = 0;
        src.forEach(function(r) { roomProxyItems.push(r); });
    }

    _refreshRoomProxyItems(buildingSelect ? buildingSelect.value : '');

    if (typeof createAutocompleteInput === 'function') {
        createAutocompleteInput(findInDialog('#edit-subject'), subjectsList, { allowCustom: true, spiskiKey: 'subjects' });
        createAutocompleteInput(findInDialog('#edit-teacher'), teachersList, { allowCustom: true, spiskiKey: 'teachers' });
        createAutocompleteInput(findInDialog('#edit-students'), groupsList, { allowCustom: true, spiskiKey: 'groups' });
        createAutocompleteInput(roomInput, roomProxyItems, {
            allowCustom: true,
            onAddItem: function(v) {
                // Persist in-memory (survives building switches within session).
                var building = buildingSelect ? buildingSelect.value : '';
                if (building) addRoomToBuildingList(building, v);
                // Persist to server (survives HTML regeneration).
                if (building && typeof _persistSpiskiToServer === 'function') {
                    _persistSpiskiToServer('rooms_' + building, v);
                }
            }
        });

        if (buildingSelect) {
            buildingSelect.addEventListener('change', function() {
                _refreshRoomProxyItems(buildingSelect.value);
            });
        }
    }

    // Нужно предотвратить скролл страницы
    document.body.style.overflow = 'hidden';

    // Ставим фокус на первое поле
    setTimeout(function() {
        var subjectField = findInDialog('#edit-subject');
        if (subjectField) {
            subjectField.focus();
        }
    }, 100);

    // Предотвращаем скролл страницы при клике на overlay
    dialogElement.addEventListener('click', function(e) {
        if (e.target === dialogElement) {
            closeDialog();
            e.preventDefault();
            e.stopPropagation();
        }
    });

    // Функция закрытия диалога
    function closeDialog() {
        if (dialogElement.parentNode) {
            dialogElement.parentNode.removeChild(dialogElement);
        }
        document.body.style.overflow = '';
        window.editDialogOpen = false;
        document.removeEventListener('keydown', handleEscape);
        if (window.closeEditDialog === closeDialog) {
            window.closeEditDialog = null;
        }
        if (editSession) {
            editSession.close();
        }
    }
    window.closeEditDialog = closeDialog;

    // Обработчик отправки формы: проверка формата и сохранение через сервер
    if (formElement) {
        formElement.addEventListener('submit', function(e) {
            e.preventDefault();
            e.stopPropagation();

            var newTime = findInDialog('#edit-time').value;
            if (!/^([0-9]{2}):([0-9]{2})-([0-9]{2}):([0-9]{2})$/.test(newTime)) {
                alert(t('dialogs.time.format'));
                return;
            }
            if (!editSession) {
                // Записи нет в данных страницы: её удалили, пока открывался диалог.
                alert(t('dialogs.edit.not_found'));
                return;
            }
            editSession.submit(closeDialog);
        });
    }

    // Обработчик кнопки отмены
    if (cancelButton) {
        cancelButton.addEventListener('click', function(e) {
            console.log("Нажата кнопка отмены");
            e.preventDefault();
            e.stopPropagation();
            closeDialog();
        });
    }
    
    // Закрытие по Escape
    function handleEscape(e) {
        if (e.key === 'Escape') {
            closeDialog();
            document.removeEventListener('keydown', handleEscape);
        }
    }
    document.addEventListener('keydown', handleEscape);
}

function escapeEditField(value) {
    return String(value || '').replace(/&/g, '&amp;').replace(/</g, '&lt;')
        .replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// Экспортируем функции
window.openEditDialog = openEditDialog;
window.initBlockEditing = initBlockEditing;
