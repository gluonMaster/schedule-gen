// Колонки аудиторий нового расписания задаёт сервер (gear_xls/group_replacement.DEFAULT_ROOMS).
var MENU_DAYS = Array.isArray(window.daysOrder)
    ? window.daysOrder.slice()
    : ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
var _menuModalEscapeHandler = null;
var _menuInitialized = false;

var _addColumnDialogOpen = false;
var _addColumnAutocompleteCtrl = null; // current autocomplete controller for room input
var _addColumnRoomItems = []; // mutable list used by the room autocomplete (updated on building change)
var _addColumnEscHandler = null; // keydown handler for Escape — stored at module level so _closeAddColumnDialog can remove it

function currentMenuRole() {
    return window.USER_ROLE || 'viewer';
}

function canManageScheduleStructure() {
    return currentMenuRole() === 'admin';
}

// Every user with rights to change something adds columns (static/auth_ui.js).
function canAddColumn() {
    return !!(window.SchedGenAuthUI && window.SchedGenAuthUI.isEditableRole());
}

// «Создать новое расписание» и «Экспорт в Excel» показывает только админу static/auth_ui.js.
function _syncStructureMenuVisibility() {
    var addColItem = document.getElementById('menuItemAddColumn');
    if (addColItem) {
        addColItem.style.display = canAddColumn() ? '' : 'none';
    }
}

// === Menu open/close ===
function toggleMenu() {
    var dropdown = document.getElementById('menuDropdown');
    if (!dropdown) return;
    dropdown.classList.toggle('open');
}

function closeMenu() {
    var dropdown = document.getElementById('menuDropdown');
    if (dropdown) dropdown.classList.remove('open');
}

// === Confirmation modal helpers ===
function showMenuConfirmModal(message, onConfirm) {
    hideMenuConfirmModal();

    var overlay = document.createElement('div');
    overlay.className = 'menu-modal-overlay open';
    overlay.innerHTML = [
        '<div class="menu-modal">',
        '  <p>' + message + '</p>',
        '  <button class="menu-modal-btn-yes">Да, создать</button>',
        '  <button class="menu-modal-btn-cancel">Отмена</button>',
        '</div>'
    ].join('');

    document.body.appendChild(overlay);

    var yesBtn = overlay.querySelector('.menu-modal-btn-yes');
    var cancelBtn = overlay.querySelector('.menu-modal-btn-cancel');

    if (yesBtn) {
        yesBtn.addEventListener('click', function() {
            hideMenuConfirmModal();
            if (typeof onConfirm === 'function') {
                onConfirm();
            }
        });
    }

    if (cancelBtn) {
        cancelBtn.addEventListener('click', function() {
            hideMenuConfirmModal();
        });
    }

    overlay.addEventListener('click', function(e) {
        if (e.target === overlay) {
            hideMenuConfirmModal();
        }
    });

    _menuModalEscapeHandler = function(e) {
        if (e.key === 'Escape') {
            hideMenuConfirmModal();
        }
    };
    document.addEventListener('keydown', _menuModalEscapeHandler);
}

function hideMenuConfirmModal() {
    var overlay = document.querySelector('.menu-modal-overlay');
    if (overlay && overlay.parentNode) {
        overlay.parentNode.removeChild(overlay);
    }
    if (_menuModalEscapeHandler) {
        document.removeEventListener('keydown', _menuModalEscapeHandler);
        _menuModalEscapeHandler = null;
    }
}

// === "Создать новое расписание" entry point ===
function handleNewSchedule() {
    closeMenu();
    if (!canManageScheduleStructure()) {
        alert('Создание нового расписания доступно только администратору.');
        return;
    }
    showMenuConfirmModal(
        'Создать новое расписание? Все групповые занятия будут удалены, колонки аудиторий станут ' +
        'стандартными. Индивидуальные, Nachhilfe, пробные занятия и аренда сохранятся. ' +
        'Прежнее состояние сохранится в страховочной копии.',
        function() {
            _doCreateNewSchedule();
        }
    );
}

// Opens the "Добавить колонку" dialog.
// prefillBuilding and prefillDay are optional; if provided the selects are pre-filled and disabled.
function openAddColumnDialog(prefillBuilding, prefillDay) {
    if (_addColumnDialogOpen) return;
    closeMenu();
    if (!canAddColumn()) {
        alert('Добавление колонок недоступно для вашей роли.');
        return;
    }
    _addColumnDialogOpen = true;

    var overlay = document.createElement('div');
    overlay.className = 'menu-modal-overlay open';
    overlay.id = 'addColumnOverlay';
    overlay.innerHTML = _buildAddColumnDialogHTML(prefillBuilding, prefillDay);
    document.body.appendChild(overlay);

    // Wire up building selector → room autocomplete update.
    var buildingSelect = overlay.querySelector('#addColBuilding');
    var daySelect = overlay.querySelector('#addColDay');
    var roomInput = overlay.querySelector('#addColRoom');

    // Initialize autocomplete for room input (items array is updated in-place on building change).
    _setAddColumnRoomItems(buildingSelect.value);
    _addColumnAutocompleteCtrl = _initRoomAutocomplete(roomInput, _addColumnRoomItems);

    if (buildingSelect) {
        buildingSelect.addEventListener('change', function() {
            _setAddColumnRoomItems(buildingSelect.value);
        });
    }

    // Submit button.
    var submitBtn = overlay.querySelector('#addColSubmit');
    if (submitBtn) {
        submitBtn.addEventListener('click', function() {
            _handleAddColumnSubmit(overlay, buildingSelect, daySelect, roomInput);
        });
    }

    // Cancel button.
    var cancelBtn = overlay.querySelector('#addColCancel');
    if (cancelBtn) {
        cancelBtn.addEventListener('click', function() {
            _closeAddColumnDialog(overlay);
        });
    }

    // Click outside closes.
    overlay.addEventListener('click', function(e) {
        if (e.target === overlay) _closeAddColumnDialog(overlay);
    });

    // Escape closes.
    // Store handler at module level so _closeAddColumnDialog can remove it
    // even when the dialog is closed via Cancel/Submit (not only via Escape).
    _addColumnEscHandler = function(e) {
        if (e.key === 'Escape') {
            _closeAddColumnDialog(overlay);
        }
    };
    document.addEventListener('keydown', _addColumnEscHandler);
}

function _buildAddColumnDialogHTML(prefillBuilding, prefillDay) {
    // Build available buildings from DOM (schedule-container), fall back to Villa and Kolibri.
    var buildingMap = {};
    document.querySelectorAll('.schedule-container').forEach(function(c) {
        var b = c.getAttribute('data-building');
        if (b) buildingMap[b] = true;
    });

    var buildings = Object.keys(buildingMap);
    if (prefillBuilding && buildings.indexOf(prefillBuilding) === -1) {
        buildings.unshift(prefillBuilding);
    }
    if (buildings.length === 0) {
        buildings = ['Villa', 'Kolibri'];
    }

    var days = (typeof MENU_DAYS !== 'undefined' && MENU_DAYS) ? MENU_DAYS : ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
    if (prefillDay && days.indexOf(prefillDay) === -1) {
        days = days.slice();
        days.unshift(prefillDay);
    }

    var selectedBuilding = prefillBuilding || buildings[0];
    var selectedDay = prefillDay || days[0];

    var buildingOptions = buildings.map(function(b) {
        var sel = (b === selectedBuilding) ? ' selected' : '';
        return '<option value="' + b + '"' + sel + '>' + b + '</option>';
    }).join('');

    var dayOptions = days.map(function(d) {
        var sel = (d === selectedDay) ? ' selected' : '';
        return '<option value="' + d + '"' + sel + '>' + d + '</option>';
    }).join('');

    var buildingDisabled = prefillBuilding ? ' disabled' : '';
    var dayDisabled = prefillDay ? ' disabled' : '';

    return [
        '<div class="menu-modal">',
        '  <p style="font-weight:600;margin-top:0;">Добавить колонку</p>',
        '  <div style="text-align:left;margin-bottom:12px;">',
        '    <label style="display:block;font-size:13px;margin-bottom:4px;">Здание</label>',
        '    <select id="addColBuilding"' + buildingDisabled + ' style="width:100%;padding:6px;font-size:13px;border:1px solid #ccc;border-radius:4px;box-sizing:border-box;">',
        buildingOptions,
        '    </select>',
        '  </div>',
        '  <div style="text-align:left;margin-bottom:12px;">',
        '    <label style="display:block;font-size:13px;margin-bottom:4px;">День</label>',
        '    <select id="addColDay"' + dayDisabled + ' style="width:100%;padding:6px;font-size:13px;border:1px solid #ccc;border-radius:4px;box-sizing:border-box;">',
        dayOptions,
        '    </select>',
        '  </div>',
        '  <div style="text-align:left;margin-bottom:16px;">',
        '    <label style="display:block;font-size:13px;margin-bottom:4px;">Кабинет</label>',
        '    <input id="addColRoom" type="text" placeholder="Введите название кабинета"',
        '           style="width:100%;padding:6px;font-size:13px;border:1px solid #ccc;border-radius:4px;box-sizing:border-box;">',
        '  </div>',
        '  <div style="text-align:right;">',
        '    <button id="addColSubmit" class="menu-modal-btn-yes" style="margin-right:8px;">Вставить</button>',
        '    <button id="addColCancel" class="menu-modal-btn-cancel">Отмена</button>',
        '  </div>',
        '</div>'
    ].join('\n');
}

function _setAddColumnRoomItems(building) {
    // Pick the room list for this building from spiskiData (injected by html_javascript.py).
    var roomList = [];
    if (typeof spiskiData !== 'undefined' && spiskiData) {
        if (building === 'Villa') {
            roomList = spiskiData.rooms_Villa || [];
        } else if (building === 'Kolibri') {
            roomList = spiskiData.rooms_Kolibri || [];
        } else {
            // Try generic key or fall back to empty.
            roomList = spiskiData['rooms_' + building] || [];
        }
    }

    // Update the shared items array in-place to avoid re-attaching event listeners.
    _addColumnRoomItems.length = 0;
    roomList.forEach(function(r) { _addColumnRoomItems.push(r); });
}

function _initRoomAutocomplete(roomInput, items) {
    if (typeof createAutocompleteInput === 'function') {
        return createAutocompleteInput(roomInput, items, { allowCustom: false });
    }
    return null;
}

function _handleAddColumnSubmit(overlay, buildingSelect, daySelect, roomInput) {
    var building = buildingSelect.value;
    var day = daySelect.value;
    var room = (roomInput.value || '').trim();

    // Validate: non-empty.
    if (!room) {
        alert('Пожалуйста, введите название кабинета');
        roomInput.focus();
        return;
    }

    // Validate: no dangerous characters.
    if (/[<>"'&]/.test(room)) {
        alert('Название кабинета содержит недопустимые символы: < > & " \'');
        roomInput.focus();
        return;
    }

    // The column is saved on the server (visible to all, kept after reload) and shown by
    // the answer; the dialog stays open when the server refuses.
    if (!window.SchedGenLessonEdit) return;
    var submitBtn = overlay.querySelector('#addColSubmit');
    if (submitBtn) submitBtn.disabled = true;
    window.SchedGenLessonEdit.addColumn(building, day, room).then(function(saved) {
        if (submitBtn) submitBtn.disabled = false;
        if (saved) _closeAddColumnDialog(overlay);
    });
}

function _closeAddColumnDialog(overlay) {
    _addColumnDialogOpen = false;
    _addColumnAutocompleteCtrl = null;
    // Always remove the Escape handler — mirrors the hideMenuConfirmModal pattern.
    if (_addColumnEscHandler) {
        document.removeEventListener('keydown', _addColumnEscHandler);
        _addColumnEscHandler = null;
    }
    if (overlay && overlay.parentNode) {
        overlay.parentNode.removeChild(overlay);
    }
}

// === Server operations of the admin: new schedule and Excel export ===
function _menuNotice(message, kind) {
    var store = window.SchedGenStore;
    if (store && typeof store.showNotice === 'function') {
        store.showNotice(message, kind, 10000);
    } else {
        alert(message);
    }
}

// A refusal of the server as an Error with its Russian text; a network error has none.
function _serverFailure(response, fallback) {
    if (response.status === 401) {
        return Promise.resolve(Object.assign(new Error('Сессия истекла. Нужно войти снова.'), { fromServer: true }));
    }
    return response.json().catch(function() { return {}; }).then(function(data) {
        return Object.assign(new Error(data.error || fallback), { fromServer: true });
    });
}

// The server deletes every group lesson in one transaction with a safety backup and sets
// the default room columns; managed lessons stay. The new epoch makes every open page,
// this one included, reload the data.
function _doCreateNewSchedule() {
    fetch('/api/schedule/new', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ confirm: true })
    }).then(function(response) {
        if (!response.ok) {
            return _serverFailure(response, 'Новое расписание не создано.').then(function(error) { throw error; });
        }
        return response.json();
    }).then(function(answer) {
        var safetyId = (answer.safety_backup && answer.safety_backup.id) || '';
        var message = 'Создано новое расписание: удалено групповых занятий — ' + answer.removed_group_lessons +
            '. Прежнее состояние сохранено в страховочной копии ' + safetyId + '.';
        var store = window.SchedGenStore;
        if (!store) {
            window.location.reload();
            return;
        }
        Promise.resolve(store.reloadData()).then(function() {
            _menuNotice(message, 'success');
        });
    }).catch(function(error) {
        _menuNotice(error.fromServer ? error.message : 'Нет связи с сервером: новое расписание не создано.', 'error');
    });
}

// The server builds the workbook from the database (the format of the former export) and
// keeps it in gear_xls/excel_exports; the page only downloads it.
function exportScheduleToExcel() {
    if (!canManageScheduleStructure()) return;
    var button = document.getElementById('exportToExcel');
    if (button) button.disabled = true;
    fetch('/export_to_excel', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { Accept: 'application/json' }
    }).then(function(response) {
        if (!response.ok) {
            return _serverFailure(response, 'Экспорт в Excel не выполнен.').then(function(error) { throw error; });
        }
        var disposition = response.headers.get('Content-Disposition') || '';
        var match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
        var name = match ? decodeURIComponent(match[1]) : 'schedule_export.xlsx';
        return response.blob().then(function(blob) {
            var link = document.createElement('a');
            link.href = window.URL.createObjectURL(blob);
            link.download = name;
            document.body.appendChild(link);
            link.click();
            document.body.removeChild(link);
            window.URL.revokeObjectURL(link.href);
            _menuNotice('Расписание выгружено из базы в Excel: ' + name, 'success');
        });
    }).catch(function(error) {
        _menuNotice(error.fromServer ? error.message : 'Нет связи с сервером: экспорт в Excel не выполнен.', 'error');
    }).then(function() {
        if (button) button.disabled = false;
    });
}

// === Initialization ===
function initMenu() {
    if (_menuInitialized) {
        return;
    }

    document.addEventListener('click', function(e) {
        var btn = document.getElementById('menuButton');
        var dd = document.getElementById('menuDropdown');
        if (!dd) return;
        if (btn && btn.contains(e.target)) return;
        if (dd.contains(e.target)) return;
        closeMenu();
    });

    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape') closeMenu();
    });

    var lessonFilterMenuStyle = document.getElementById('lessonTypeFilterMenuStyle');
    if (!lessonFilterMenuStyle) {
        lessonFilterMenuStyle = document.createElement('style');
        lessonFilterMenuStyle.id = 'lessonTypeFilterMenuStyle';
        lessonFilterMenuStyle.textContent = [
            '.lesson-filter-item.lesson-filter-active {',
            '    background-color: #e0e8ff;',
            '    font-weight: bold;',
            '}'
        ].join('\n');
        document.head.appendChild(lessonFilterMenuStyle);
    }

    // === Lesson type filter section ===
    var dropdown = document.getElementById('menuDropdown');
    _syncStructureMenuVisibility();
    if (dropdown && !dropdown.querySelector('.lesson-filter-item')) {
        if (dropdown.children.length) {
            var separator = document.createElement('div');
            separator.style.cssText = 'border-top: 1px solid #ccc; margin: 4px 0;';
            dropdown.appendChild(separator);
        }

        var filterHeader = document.createElement('div');
        filterHeader.textContent = 'Тип занятий';
        filterHeader.style.cssText = 'padding: 6px 16px 2px; font-size: 11px; color: #888; font-weight: bold; text-transform: uppercase; letter-spacing: 0.05em;';
        dropdown.appendChild(filterHeader);

        var filterItems = [
            { label: 'Все занятия', value: 'all' },
            { label: 'Только групповые', value: 'group' },
            { label: 'Только индивидуальные', value: 'individual' },
            { label: 'Только наххильфе', value: 'nachhilfe' },
            { label: 'Пробные занятия', value: 'trial' },
            { label: 'Проекты', value: 'project' },
            { label: 'Негрупповые', value: 'non-group' }
        ];
        // A user with bookings of some projects only also gets their own filter.
        var menuAccess = window.SchedGenAuthUI ? window.SchedGenAuthUI.access() : null;
        if (menuAccess && Array.isArray(menuAccess.projects) && menuAccess.projects.length) {
            filterItems.splice(filterItems.length - 1, 0, { label: 'Мои проекты', value: 'my-projects' });
        }

        filterItems.forEach(function(item) {
            var el = document.createElement('div');
            el.className = 'menu-item lesson-filter-item';
            el.setAttribute('data-filter', item.value);
            el.textContent = item.label;
            el.style.cssText = 'padding: 8px 16px; cursor: pointer;';

            el.addEventListener('click', function(e) {
                e.stopPropagation();
                if (typeof applyLessonTypeFilter === 'function') {
                    applyLessonTypeFilter(item.value);
                }
            });
            dropdown.appendChild(el);
        });

        var allItem = dropdown.querySelector('.lesson-filter-item[data-filter="all"]');
        if (allItem) {
            allItem.classList.add('lesson-filter-active');
        }
    }

    _menuInitialized = true;
}

// Exports
window.initMenu = initMenu;
window.toggleMenu = toggleMenu;
window.closeMenu = closeMenu;
window.handleNewSchedule = handleNewSchedule;
window.exportScheduleToExcel = exportScheduleToExcel;
window.openAddColumnDialog = openAddColumnDialog;
