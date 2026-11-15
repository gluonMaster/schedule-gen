// Editing through the client store: gestures and dialogs save at once, refusals roll back
// or keep the input, the feed waits for a lesson in work, a create is never repeated.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { installI18n } = require('./i18n_shim');
const { createDom } = require('./dom_shim');

const started = performance.now();
const root = path.resolve(__dirname, '..');
const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
const ROWS = 145; // 09:00-21:00 in steps of 5 minutes

const { el, document, listeners, skeleton, CustomEvent, MutationObserver } = createDom();
const villa = skeleton('Villa', { Mo: ['1.01', '2.05'], Di: ['1.01'], Mi: ['2.05'] }, ROWS, DAYS);
skeleton('Kolibri', { Mo: ['0.3'] }, ROWS, DAYS);
for (const day of DAYS) el('button', { class: 'toggle-day-button', 'data-day': day }, document.body);
const publicationLine = el('span', { id: 'schedgen-nav-publication' }, document.body); // a slot of the navigation

// The rights of the page as gear_xls/access.py gives them (window.SCHEDGEN_ACCESS).
const ACCESS = {
    admin: { role: 'admin', types: ['group', 'individual', 'nachhilfe', 'project', 'rental', 'trial'], projects: '*', can_edit: true, hide_students: false },
    editor: { role: 'editor', types: ['individual', 'nachhilfe', 'project', 'trial'], projects: '*', can_edit: true, hide_students: false },
    organizer: { role: 'organizer', types: ['rental'], projects: [], can_edit: true, hide_students: false },
};
const timers = [];
const requests = [];
const answers = [];
const alerts = [];
const context = vm.createContext({
    document, CustomEvent, MutationObserver, JSON, Date, Math, Promise,
    console: { log() {}, warn() {}, error: console.error },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: id => { if (timers[id - 1]) timers[id - 1].cleared = true; },
    location: { reload() {}, href: '/schedule' },
    gridStart: 540, gridEnd: 1260, timeInterval: 5, daysOrder: DAYS,
    USER_ROLE: 'admin', CURRENT_USER: 'admin_one', DISPLAY_NAME: 'Admin', SCHEDGEN_ACCESS: ACCESS.admin, SCHEDGEN_PROJECTS: [],
    spiskiData: { subjects: [], groups: [], teachers: [], rooms_Villa: ['1.01', '2.05'], rooms_Kolibri: [] },
    reapplyLessonTypeFilter() {},
    alert: message => alerts.push(message),
    confirm: () => true,
    fetch: async (url, options = {}) => {
        const request = { url, method: options.method || 'GET', body: options.body ? JSON.parse(options.body) : null };
        requests.push(request);
        const answer = answers.shift();
        assert(answer, `unexpected request ${request.method} ${url}`);
        if (answer === 'network') throw new TypeError('Failed to fetch');
        return { status: answer.status || 200, json: async () => answer.data };
    },
});
context.window = context;
installI18n(context); // the Russian texts of the pages (gear_xls/i18n)
context.BuildingService = { findScheduleContainerForBuilding: b => document.querySelector(`.schedule-container[data-building="${b}"]`) };
const load = file => vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls', file), 'utf8'), context, { filename: file });
['js_modules/column_helpers.js', 'js_modules/column_delete.js', 'js_modules/trial_ui.js', 'static/auth_ui.js'].forEach(load);
listeners.DOMContentLoaded = []; // the navigation of auth_ui is not part of these checks
['static/individual_ui.js', 'static/lesson_render.js', 'static/schedule_store.js', 'static/lesson_gestures.js', 'static/lesson_edit.js'].forEach(load);

function record(id, type, updates = {}) {
    return { id, version: 1, lesson_type: type, building: 'Villa', day: 'Mo', room: '1.01', subject: 'Mathe',
        teacher: 'Lehrer', students: '2A', start_time: '10:00', end_time: '11:30', color: '#123456', metadata: {}, ...updates };
}
const lessons = [
    record('g1', 'group'),
    record('i1', 'individual', { room: '2.05', start_time: '12:00', end_time: '12:45' }),
    record('n1', 'nachhilfe', { start_time: '14:00', end_time: '15:00' }),
    record('r1', 'rental', { version: 4, subject: 'Vermietung', teacher: '', students: 'Org & Contact', start_time: '16:00', end_time: '17:00', rental_dates: ['2026-10-05'] }),
    record('x1', 'individual', { version: 2, day: 'Di', start_time: '10:00', end_time: '11:00' }),
    record('m1', 'individual', { room: '2.05', start_time: '10:02', end_time: '10:47' }),
    record('d1', 'trial', { day: 'Mi', room: '2.05', trial_dates: ['2099-01-07'] }),
];
const snapshot = { epoch: 1, data_version: 5, lessons, conflicts: [], columns: [],
    catalog: { subjects: [], groups: [], teachers: [], rooms_Villa: ['1.01', '2.05'], rooms_Kolibri: [] } };
el('script', { type: 'application/json', id: 'schedgen-initial-data' }, document.body).textContent = JSON.stringify(snapshot);
listeners.DOMContentLoaded.forEach(fn => fn());

const store = context.SchedGenStore;
const render = context.SchedGenLessonRender;
const edit = context.SchedGenLessonEdit;
const gestures = context.SchedGenGestures;
const auth = context.SchedGenAuthUI;
const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve)); };
const fire = (name, event) => (listeners[name] || []).slice().forEach(fn => fn({ button: 0, clientX: 0, clientY: 0,
    preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {}, ...event }));
const notice = () => document.getElementById('schedgen-store-notice').textContent;
const saved = (lesson, conflicts = []) => ({ data: { ok: true, lesson, data_version: 9, conflicts_for_lesson: conflicts } });
const feed = (updates = {}) => ({ data: { ok: true, epoch: 1, data_version: 6, reload_required: false, lessons: [], deleted_ids: [],
    columns: null, catalog: null, conflicts: null, presence: [], ...updates } });
const lastRequest = () => requests.at(-1);
const setRole = role => { context.USER_ROLE = role; context.SCHEDGEN_ACCESS = ACCESS[role]; };
function form(id, values) {
    const node = el('form', { id }, document.body);
    for (const [name, value] of Object.entries(values)) {
        const label = el('label', {}, node);
        label.appendChild(document.createTextNode(name));
        el('input', { id: name }, label).value = value;
    }
    const row = el('div', { class: 'button-row' }, node);
    el('button', { type: 'submit' }, row).textContent = 'Сохранить';
    return node;
}
// A drag with the mouse: GridSnapService puts the block into a cell, the drop settles it.
async function drag(id, cell, answer) {
    const block = render.find(id);
    fire('mousedown', { target: block, clientX: 5, clientY: 5 });
    const timer = timers.at(-1);
    assert.equal(timer.ms, 200);
    timer.fn();
    assert.equal(store.isHeld(id), true);
    context.GridSnapService = { snapToGrid(left, top, target) {
        target.setAttribute('data-day', cell.day); target.setAttribute('data-col-index', cell.col); target.setAttribute('data-start-row', cell.row);
        return { left: 300, top: 200 };
    } };
    fire('mousemove', { target: block, clientX: 300, clientY: 200 });
    if (answer) answers.push(answer);
    fire('mouseup', { target: block });
    await flush();
    assert.equal(store.isHeld(id), false);
}

async function run() {
    context.BlockDropService = { processBlockDrop() {} };
    auth.setEditMode(true);
    assert.equal(store.getLessons().length, lessons.length);

    // Display names come with the feed.
    const presence = [{ login: 'editor_one', display_name: 'Erika Muster', role: 'editor', editing: true }];
    answers.push(feed({ presence }));
    await store.pollNow(); await flush();
    assert.equal(lastRequest().url, '/api/changes?since=5&epoch=1&editing=1');

    // --- The admin's line about the last publication comes with every feed answer ----------
    assert.equal(publicationLine.style.display, 'none', 'no mark in the snapshot: no line');
    answers.push(feed({ presence, last_publication: { published_at: null, published_by: null, data_version: null, changes_after: false } }));
    await store.pollNow(); await flush();
    assert.equal(publicationLine.textContent, 'Публикаций из базы ещё не было');
    const published = { published_at: '2026-10-22T12:55:00Z', published_by: 'admin_one', data_version: 6, changes_after: false };
    answers.push(feed({ presence, last_publication: published }));
    await store.pollNow(); await flush();
    assert.match(publicationLine.textContent, /^Опубликовано: 22\.10 \d\d:55, admin_one · изменений после неё нет$/);
    assert.equal(publicationLine.classList.contains('stale'), false);
    answers.push(feed({ presence, last_publication: { ...published, changes_after: true } }));
    await store.pollNow(); await flush();
    assert.match(publicationLine.textContent, /· после неё есть изменения$/);
    assert.equal(publicationLine.classList.contains('stale'), true);
    assert.notEqual(publicationLine.style.display, 'none');

    // --- Gestures: success, 409, 404 -----------------------------------------------------
    // A move sends only the changed fields and keeps the duration.
    await drag('g1', { day: 'Di', col: '0', row: '18' }, saved(record('g1', 'group', { version: 2, day: 'Di', start_time: '10:30', end_time: '12:00' }),
        [{ kind: 'room', ids: ['g1', 'x1'], day: 'Di', start: '10:30', end: '11:00' }]));
    assert.deepEqual(lastRequest(), { url: '/api/lessons/g1', method: 'PATCH',
        body: { epoch: 1, expected_version: 1, changes: { day: 'Di', start_time: '10:30', end_time: '12:00' } } });
    assert.equal(render.find('g1').getAttribute('data-day'), 'Di');
    assert.equal(render.find('g1').getAttribute('data-version'), '2');
    assert.match(notice(), /пересечение[\s\S]*аудитория Villa 1\.01: Di 10:30–11:00/);
    // A start between the grid lines survives a move to another room.
    await drag('m1', { day: 'Mo', col: '0', row: '12' }, saved(record('m1', 'individual', { version: 2, start_time: '10:02', end_time: '10:47' })));
    assert.deepEqual(lastRequest().body.changes, { room: '1.01' });
    // A drop in the same place sends nothing.
    const before = requests.length;
    await drag('m1', { day: 'Mo', col: '0', row: '12' });
    assert.equal(requests.length, before);

    // 409: the block returns to the record of the server and the user learns who changed it.
    let block = render.find('i1');
    gestures.resizeStarted(block);
    block.setAttribute('data-row-span', '12');
    answers.push({ status: 409, data: { ok: false, code: 'VERSION_CONFLICT', error: 'x',
        current: record('i1', 'individual', { version: 3, room: '2.05', start_time: '12:30', end_time: '13:15' }),
        changed_by: 'editor_one', changed_at: '2026-10-22T08:05:00+00:00' } });
    gestures.resizeEnded(block);
    await flush();
    assert.deepEqual(lastRequest().body, { epoch: 1, expected_version: 1, changes: { end_time: '13:00' } });
    assert.equal(render.find('i1').getAttribute('data-start-time'), '12:30');
    assert.equal(store.getLesson('i1').version, 3);
    assert.match(notice(), /Erika Muster.*Новая длительность не сохранена/s);

    // 404: the block goes away; an older feed answer does not bring it back.
    await drag('x1', { day: 'Di', col: '0', row: '24' }, { status: 404, data: { ok: false, code: 'NOT_FOUND', error: 'x',
        changed_by: 'admin_two', changed_at: '2026-10-22T08:10:00+00:00' } });
    assert.equal(render.find('x1'), null);
    assert.equal(store.getLesson('x1'), null);
    assert.match(notice(), /Занятие удалено: admin_two/);
    answers.push(feed({ lessons: [record('x1', 'individual', { version: 2, day: 'Di' })] }));
    await store.pollNow(); await flush();
    assert.equal(render.find('x1'), null);
    // A network error rolls the gesture back.
    await drag('n1', { day: 'Mo', col: '1', row: '60' }, 'network');
    assert.equal(render.find('n1').getAttribute('data-start-time'), '14:00');
    assert.match(notice(), /Нет связи с сервером/);

    // --- The feed waits for a lesson in work ---------------------------------------------
    block = render.find('n1');
    gestures.resizeStarted(block);
    answers.push(feed({ lessons: [record('n1', 'nachhilfe', { version: 2, start_time: '14:30', end_time: '15:30' }),
        record('g1', 'group', { version: 3, day: 'Di', start_time: '11:00', end_time: '12:30' })] }));
    await store.pollNow(); await flush();
    assert.equal(render.find('n1').getAttribute('data-start-time'), '14:00', 'held lesson waits');
    assert.equal(store.getLesson('n1').version, 1);
    assert.equal(render.find('g1').getAttribute('data-start-time'), '11:00', 'other lessons update');
    gestures.resizeEnded(render.find('n1')); // unchanged span: nothing to save
    await flush();
    assert.equal(render.find('n1').getAttribute('data-start-time'), '14:30', 'applied after the gesture');
    assert.equal(store.getLesson('n1').version, 2);
    // A deletion that came while a dialog was open applies when the dialog closes.
    const dialogForm = form('edit-form', {});
    const waiting = edit.openEditSession(dialogForm, 'd1');
    answers.push(feed({ deleted_ids: ['d1'] }));
    await store.pollNow(); await flush();
    assert(render.find('d1'), 'kept while the dialog is open');
    waiting.close();
    assert.equal(render.find('d1'), null);
    dialogForm.remove();

    // --- Dialog: 409 keeps the input, a second save is the explicit decision -------------
    const rental = render.find('r1');
    const editForm = form('edit-form', { 'edit-building': 'Villa', 'edit-room': '1.01', 'edit-subject': 'Vermietung',
        'edit-teacher': '', 'edit-students': 'Org & Contact', 'edit-time': '16:00-17:00' });
    context.SchedGenIndividualUI.bindEditFormToBlock(rental);
    let session = edit.openEditSession(editForm, 'r1');
    let closed = 0;
    const close = () => { closed++; session.close(); };
    editForm.querySelector('#edit-teacher').value = 'Kontakt';
    answers.push({ status: 409, data: { ok: false, code: 'VERSION_CONFLICT', error: 'x',
        current: record('r1', 'rental', { version: 5, subject: 'Vermietung', teacher: '', students: 'Org & Contact',
            start_time: '16:30', end_time: '17:30', rental_dates: ['2026-10-05'] }),
        changed_by: 'organizer_two', changed_at: '2026-10-22T09:00:00+00:00' } });
    session.submit(close);
    await flush();
    assert.deepEqual(lastRequest().body, { epoch: 1, expected_version: 4, changes: { teacher: 'Kontakt' } });
    const sent = requests.length;
    await flush();
    assert.equal(requests.length, sent, 'no automatic resend');
    assert.equal(closed, 0);
    assert.equal(editForm.querySelector('#edit-teacher').value, 'Kontakt');
    const message = editForm.querySelector('.schedgen-form-message').textContent;
    assert.match(message, /organizer_two/);
    assert.match(message, /Время: 16:00–17:00 → 16:30–17:30/);
    const submit = editForm.querySelector('button[type="submit"]');
    assert.equal(submit.textContent, 'Сохранить поверх'); assert.equal(submit.disabled, false);
    answers.push(saved(record('r1', 'rental', { version: 6, subject: 'Vermietung', teacher: 'Kontakt', students: 'Org & Contact',
        start_time: '16:30', end_time: '17:30', rental_dates: ['2026-10-05'] })));
    session.submit(close);
    await flush();
    // Only the field the user changed goes over the newer version; the new time stays.
    assert.deepEqual(lastRequest().body, { epoch: 1, expected_version: 5, changes: { teacher: 'Kontakt' } });
    assert.equal(closed, 1); assert.equal(store.isHeld('r1'), false);
    // ID and type stay; weekly instead of dates sends only the dates.
    assert.equal(render.find('r1').getAttribute('data-lesson-type'), 'rental');
    assert.equal(store.getLesson('r1').lesson_type, 'rental');
    editForm.remove();
    const weeklyForm = form('edit-form', { 'edit-building': 'Villa', 'edit-room': '1.01', 'edit-subject': 'Vermietung',
        'edit-teacher': 'Kontakt', 'edit-students': 'Org & Contact', 'edit-time': '16:30-17:30' });
    context.SchedGenIndividualUI.bindEditFormToBlock(render.find('r1'));
    session = edit.openEditSession(weeklyForm, 'r1');
    weeklyForm.querySelector('.rental-frequency').value = 'weekly';
    answers.push(saved(record('r1', 'rental', { version: 7, subject: 'Vermietung', teacher: 'Kontakt', students: 'Org & Contact',
        start_time: '16:30', end_time: '17:30', rental_dates: [] })));
    session.submit(close);
    await flush();
    assert.deepEqual(lastRequest().body, { epoch: 1, expected_version: 6, changes: { rental_dates: [] } });
    assert.equal(render.find('r1').getAttribute('data-block-id'), 'r1');
    assert.equal(render.find('r1').getAttribute('data-rental-dates'), '[]');
    weeklyForm.remove();

    // --- Create: a network error is not repeated -----------------------------------------
    const createForm = form('create-form', { 'new-building': 'Villa', 'new-day': 'Mo', 'new-room': '2.05', 'new-subject': 'Ind. Klavier',
        'new-teacher': 'T', 'new-students': 'S', 'new-time': '09:00-09:45', 'color-value': '#FFD3D3' });
    context.SchedGenIndividualUI.enhanceCreateDialog(createForm);
    let created = 0;
    answers.push('network');
    edit.submitCreate(createForm, () => created++);
    await flush();
    assert.deepEqual(lastRequest(), { url: '/api/lessons', method: 'POST', body: { epoch: 1, lesson: {
        building: 'Villa', day: 'Mo', room: '2.05', subject: 'Ind. Klavier', teacher: 'T', students: 'S',
        lesson_type: 'individual', start_time: '09:00', end_time: '09:45', color: '#FFD3D3' } } });
    const afterCreate = requests.length;
    await flush();
    assert.equal(requests.length, afterCreate, 'the create is not repeated');
    assert.equal(created, 0);
    assert.match(createForm.querySelector('.schedgen-form-message').textContent, /Повторно запрос не отправлен/);
    assert.equal(createForm.querySelector('button[type="submit"]').disabled, false);
    // The feed tells whether it was created.
    answers.push(feed({ lessons: [record('c1', 'individual', { room: '2.05', subject: 'Ind. Klavier', start_time: '09:00', end_time: '09:45' })] }));
    await store.pollNow(); await flush();
    assert(render.find('c1'));
    createForm.remove();

    // --- Roles: the organizer moves and creates rentals only -----------------------------
    setRole('organizer');
    const pending = timers.length;
    fire('mousedown', { target: render.find('g1') });
    assert.equal(timers.length, pending, 'no drag of a group lesson');
    assert.equal(auth.canMutate({ lesson_type: 'rental' }), true);
    for (const type of ['group', 'individual', 'nachhilfe', 'trial', 'project']) assert.equal(auth.canMutate({ lesson_type: type }), false, type);
    const orgForm = form('create-form', { 'new-building': 'Villa', 'new-day': 'So', 'new-room': '1.01', 'new-subject': '',
        'new-teacher': '', 'new-students': '', 'new-time': '10:00-11:00', 'color-value': '#FFD3D3' });
    context.SchedGenIndividualUI.enhanceCreateDialog(orgForm);
    assert.deepEqual(orgForm.querySelector('#new-lesson-type').querySelectorAll('option').map(option => option.value), ['rental']);
    edit.submitCreate(orgForm, () => {});
    await flush();
    assert.equal(requests.length, afterCreate + 1, 'a weekly Sunday rental is refused before the request');
    assert.match(orgForm.querySelector('.schedgen-form-message').textContent, /воскресенье/);
    orgForm.remove();
    // Delete mode: the confirmed click deletes through the server.
    document.body.classList.add('delete-mode');
    answers.push({ data: { ok: true, deleted_id: 'r1', data_version: 12 } });
    fire('click', { target: render.find('r1') });
    await flush();
    assert.deepEqual(lastRequest(), { url: '/api/lessons/r1', method: 'DELETE', body: { epoch: 1, expected_version: 7 } });
    assert.equal(render.find('r1'), null);
    document.body.classList.remove('delete-mode');

    // --- Columns -------------------------------------------------------------------------
    setRole('editor');
    const columnRequests = requests.length;
    assert.equal(await edit.deleteColumn('Villa', 'Di', '1.01'), false, 'a group lesson blocks the editor');
    assert.equal(requests.length, columnRequests);
    assert.match(alerts.pop(), /Нельзя удалить кабинет 1\.01/);
    answers.push({ data: { ok: true, column: { building: 'Villa', day: 'Mi', room: '2.09' }, added: true, data_version: 13 } });
    assert.equal(await edit.addColumn('Villa', 'Mi', 'V2.09'), true);
    assert.deepEqual(lastRequest().body, { epoch: 1, building: 'Villa', day: 'Mi', room: 'V2.09' });
    assert(villa.querySelector('.schedule-grid thead th.day-Mi[data-room="2.09"]'));

    // --- Columns deleted by another user leave the page -----------------------------------
    const header = (building, day, room) => document.querySelector(
        `.schedule-container[data-building="${building}"] .schedule-grid thead th.day-${day}[data-room="${room}"]`);
    const rooms = (building, day) => document.querySelectorAll(
        `.schedule-container[data-building="${building}"] .schedule-grid thead th.day-${day}`).map(th => th.getAttribute('data-room'));
    const listed = [{ building: 'Villa', day: 'Mo', room: '1.01' }, { building: 'Villa', day: 'Mo', room: '2.05' },
        { building: 'Villa', day: 'Di', room: '1.01' }, { building: 'Villa', day: 'Mi', room: '2.05' }, { building: 'Kolibri', day: 'Mo', room: '0.3' }];
    const deleted = (building, day, room) => ({ building, day, room, changed_by: 'admin_two', changed_at: '2026-10-22T10:00:00+00:00' });
    // Lessons in new rooms bring their columns; one of them is open in a dialog.
    answers.push(feed({ lessons: [record('k1', 'individual', { day: 'Di', room: '0.08' }), record('k2', 'individual', { day: 'Di', room: '1.03' })],
        columns: listed.concat([{ building: 'Villa', day: 'Di', room: '0.08' }, { building: 'Villa', day: 'Di', room: '1.03' }]) }));
    await store.pollNow(); await flush();
    assert.deepEqual(rooms('Villa', 'Di'), ['0.08', '1.01', '1.03']);
    const held = form('edit-form', {});
    const holding = edit.openEditSession(held, 'k1');
    // The other user deletes Mi 2.09 (empty) and Di 0.08 with k1; Mo 2.05 was deleted and
    // added again; k2 moved away from Di 1.03; Kolibri Mo 0.3 is the last column of its day.
    answers.push(feed({ deleted_ids: ['k1'], lessons: [record('k2', 'individual', { version: 2, day: 'Di', room: '1.01', start_time: '14:00', end_time: '15:00' })],
        deleted_columns: [deleted('Villa', 'Mi', '2.09'), deleted('Villa', 'Di', '0.08'), deleted('Villa', 'Mo', '2.05'), deleted('Kolibri', 'Mo', '0.3')],
        columns: listed }));
    await store.pollNow(); await flush();
    assert.equal(header('Villa', 'Mi', '2.09'), null, 'deleted empty column goes');
    assert.match(notice(), /Колонка Villa Mi 2\.09 удалена: admin_two, 22\.10 \d\d:00/);
    assert(header('Villa', 'Mo', '2.05'), 'a column listed again stays');
    assert(header('Kolibri', 'Mo', '0.3'), 'a day keeps its last column');
    assert(header('Villa', 'Di', '1.03'), 'a column emptied by a move stays');
    assert(header('Villa', 'Di', '0.08') && render.find('k1'), 'waits for the open dialog');
    holding.close();
    held.remove();
    assert.equal(render.find('k1'), null);
    assert.equal(header('Villa', 'Di', '0.08'), null, 'goes when the dialog closes');
    assert.deepEqual(rooms('Villa', 'Di'), ['1.01', '1.03']);
    assert.equal(render.find('k2').getAttribute('data-col-index'), header('Villa', 'Di', '1.01').getAttribute('data-col'));

    // --- Another epoch: the open dialog closes after a warning, the data are read again --
    setRole('admin');
    const openForm = form('create-form', {});
    el('button', { id: 'cancel-create' }, openForm).addEventListener('click', () => openForm.remove());
    answers.push({ status: 409, data: { ok: false, code: 'EPOCH_CHANGED', error: 'x' } });
    answers.push({ data: { ok: true, ...snapshot, epoch: 2, data_version: 1, lessons: [record('e1', 'group')],
        columns: [{ building: 'Villa', day: 'Mo', room: '1.01' }, { building: 'Villa', day: 'Di', room: '1.03' }] } });
    gestures.resizeStarted(render.find('g1'));
    render.find('g1').setAttribute('data-row-span', '30');
    gestures.resizeEnded(render.find('g1'));
    await flush();
    assert.match(alerts.pop(), /заменено целиком/);
    assert.equal(document.getElementById('create-form'), null);
    assert.equal(lastRequest().url, '/api/schedule');
    assert.equal(store.getEpoch(), 2);
    assert.deepEqual(document.querySelectorAll('.activity-block').map(node => node.getAttribute('data-block-id')), ['e1']);
    // The schedule read anew keeps only its own columns.
    assert.deepEqual(rooms('Villa', 'Mo'), ['1.01']);
    assert.deepEqual(rooms('Villa', 'Di'), ['1.03']);
    assert.deepEqual(rooms('Villa', 'Mi'), ['2.05'], 'a day keeps its last column');

    assert.deepEqual(alerts, []);
    assert.equal(answers.length, 0);
    console.log(`Lesson editing passed (${((performance.now() - started) / 1000).toFixed(3)}s)`);
}
run().catch(error => { console.error(error); process.exitCode = 1; });
