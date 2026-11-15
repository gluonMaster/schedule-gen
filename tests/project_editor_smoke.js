// Project bookings in the editor: rights by project from the page data, the create and
// edit payloads, a ROOM_OCCUPIED refusal (the form keeps the input, a gesture rolls back),
// the card of a block (hidden names, the comment as text) and the filters.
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
skeleton('Villa', { Mo: ['1.01', '2.05'], Di: ['1.01'] }, ROWS, DAYS);
for (const day of DAYS) el('button', { class: 'toggle-day-button', 'data-day': day }, document.body);
const dropdown = el('div', { id: 'menuDropdown' }, document.body);

const PROJECTS = [
    { key: 'frauentreff', name: 'Frauentreff', label: 'Frauentreff', color: '#c2185b' },
    { key: 'mit-respekt', name: 'mit Respekt', label: 'mit Respekt', color: '#6d4c41' },
];
// window.SCHEDGEN_ACCESS of gear_xls/access.py.
const ACCESS = {
    project_lead: { role: 'project_lead', types: ['project'], projects: ['frauentreff'], can_edit: true, hide_students: true },
    manager: { role: 'manager', types: ['project'], projects: '*', can_edit: true, hide_students: false },
    viewer: { role: 'viewer', types: [], projects: [], can_edit: false, hide_students: false },
};
const timers = [];
const requests = [];
const answers = [];
const alerts = [];
const opened = [];
const context = vm.createContext({
    document, CustomEvent, MutationObserver, JSON, Date, Math, Promise,
    console: { log() {}, warn() {}, error: console.error },
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: id => { if (timers[id - 1]) timers[id - 1].cleared = true; },
    addEventListener() {},
    location: { reload() {}, href: '/schedule' },
    gridStart: 540, gridEnd: 1260, timeInterval: 5, daysOrder: DAYS,
    USER_ROLE: 'project_lead', CURRENT_USER: 'lead_one', DISPLAY_NAME: 'Lead One',
    SCHEDGEN_PROJECTS: PROJECTS, SCHEDGEN_ACCESS: ACCESS.project_lead,
    spiskiData: { subjects: [], groups: [], teachers: [], rooms_Villa: ['1.01', '2.05'], rooms_Kolibri: [] },
    alert: message => alerts.push(message),
    confirm: () => true,
    // The edit dialog of editing_update.js is not part of these checks: the card opens it.
    openEditDialog: block => opened.push(block.getAttribute('data-block-id')),
    fetch: async (url, options = {}) => {
        const request = { url, method: options.method || 'GET', body: options.body ? JSON.parse(options.body) : null };
        requests.push(request);
        const answer = answers.shift();
        assert(answer, `unexpected request ${request.method} ${url}`);
        return { status: answer.status || 200, json: async () => answer.data };
    },
});
context.window = context;
installI18n(context); // the Russian texts of the pages (gear_xls/i18n)
context.BuildingService = { findScheduleContainerForBuilding: b => document.querySelector(`.schedule-container[data-building="${b}"]`) };
const load = file => vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls', file), 'utf8'), context, { filename: file });
['js_modules/column_helpers.js', 'js_modules/trial_ui.js', 'js_modules/lesson_type_filter.js', 'js_modules/menu.js',
    'static/auth_ui.js', 'static/individual_ui.js', 'static/project_ui.js', 'static/lesson_render.js',
    'static/schedule_store.js', 'static/lesson_gestures.js', 'static/lesson_edit.js'].forEach(load);

function record(id, type, updates = {}) {
    return { id, version: 1, lesson_type: type, building: 'Villa', day: 'Mo', room: '1.01', subject: 'Mathe',
        teacher: 'Lehrer', students: '2A', start_time: '10:00', end_time: '11:30', color: '#123456', metadata: {}, ...updates };
}
const COMMENT = 'Treffen <b>alle</b> & "Gäste"\nZweite Zeile';
const booking = (id, project, updates = {}) => record(id, 'project', { project, subject: project === 'frauentreff' ? 'Frauentreff' : 'Respekt',
    teacher: 'Lead One', students: '', color: null, comment: '', rental_dates: [], ...updates });
const lessons = [
    record('g1', 'group'),
    // A project lead gets no names of pupils (gear_xls/access.py).
    record('i1', 'individual', { room: '2.05', subject: 'Ind. Klavier', students: '', students_hidden: true, start_time: '12:00', end_time: '12:45' }),
    booking('p1', 'frauentreff', { room: '2.05', start_time: '14:00', end_time: '15:00', comment: COMMENT }),
    booking('p2', 'mit-respekt', { start_time: '16:00', end_time: '17:00', rental_dates: ['2099-01-05', '2099-01-12'] }),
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
const helpers = context.SchedGenIndividualUI;
const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve)); };
const fire = (name, event) => (listeners[name] || []).slice().forEach(fn => fn({ button: 0, clientX: 0, clientY: 0,
    preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {}, ...event }));
const notice = () => document.getElementById('schedgen-store-notice').textContent;
const lastRequest = () => requests.at(-1);
const card = () => document.getElementById('schedgen-lesson-card');
const cardText = () => card().descendants().map(node => node.textContent).join('|');
const setRole = role => { context.USER_ROLE = role; context.SCHEDGEN_ACCESS = ACCESS[role]; };
const saved = lesson => ({ data: { ok: true, lesson, data_version: 9, conflicts_for_lesson: [] } });
const occupied = (ids, current) => ({ status: 409, data: { ok: false, code: 'ROOM_OCCUPIED',
    error: 'Аудитория в это время уже занята. Бронь не сохранена: выберите другое время или помещение.',
    conflicts: [{ kind: 'room', ids, day: 'Mo', start: '12:00', end: '12:45' }], ...(current ? { current } : {}) } });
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
function addDate(section, value) {
    section.querySelector('.rental-frequency').value = 'dates';
    section.querySelector('.trial-date-add-row input').value = value;
    section.querySelector('.trial-date-add-row button').click();
}

async function run() {
    // --- Rights: the one check by type and project ---------------------------------------
    assert.equal(auth.isEditableRole(), true);
    assert.equal(auth.canMutate(store.getLesson('p1')), true, 'own project');
    assert.equal(auth.canMutate(store.getLesson('p2')), false, 'another project');
    for (const id of ['g1', 'i1']) assert.equal(auth.canMutate(store.getLesson(id)), false, id);
    assert.equal(auth.canMutate(render.find('p1')), true, 'the block carries its project');
    assert.equal(auth.canMutate(render.find('p2')), false);
    assert.deepEqual(auth.bookingProjects().map(item => item.key), ['frauentreff']);
    assert.equal(auth.canAddCatalog(), false);
    assert.match(auth.deniedMessage(store.getLesson('p2'), 'edit'), /изменять.*бронь проекта «mit Respekt»/);
    // The navigation names the projects of the lead.
    auth.init();
    assert.equal(document.querySelector('.nav-user').textContent, 'Lead One (проект: Frauentreff)');
    // Filters of the menu: projects, the own projects of a lead.
    context.initMenu();
    const filters = dropdown.querySelectorAll('.lesson-filter-item').map(item => item.getAttribute('data-filter'));
    assert.deepEqual(filters, ['all', 'group', 'individual', 'nachhilfe', 'trial', 'project', 'my-projects', 'non-group']);

    // --- The blocks ------------------------------------------------------------------------
    assert.deepEqual(render.find('p1').innerHTML.split('<br>'), ['<strong>Frauentreff</strong>', 'Lead One', '', '2.05', '14:00-15:00']);
    assert.equal(render.find('p1').getAttribute('data-has-comment'), '1');
    assert.equal(render.find('p2').getAttribute('data-has-comment'), null);
    assert.equal(render.find('i1').innerHTML.split('<br>')[2], '', 'hidden names: an empty line');

    // --- Create: the type of the lead is fixed, the payload has no color --------------------
    auth.setEditMode(true);
    const createForm = form('create-form', { 'new-building': 'Villa', 'new-day': 'Mo', 'new-room': '2.05', 'new-subject': '',
        'new-teacher': '', 'new-students': 'Frauen aus dem Viertel', 'new-time': '12:00-13:00', 'color-value': '#FFD3D3' });
    helpers.enhanceCreateDialog(createForm);
    const typeSelect = createForm.querySelector('#new-lesson-type');
    assert.deepEqual(typeSelect.querySelectorAll('option').map(option => option.value), ['project:frauentreff']);
    assert.equal(typeSelect.querySelector('option').textContent, 'Проект: Frauentreff');
    assert.equal(createForm.querySelector('#new-subject').value, 'Frauentreff', 'the name of the project by default');
    assert.equal(createForm.querySelector('#new-teacher').value, 'Lead One', 'the lead is the contact by default');
    assert.equal(createForm.getAttribute('data-no-catalog-add'), '1', 'no «Добавить в список?» in a booking');
    assert.equal(createForm.querySelector('#color-value').closest('label').style.display, 'none', 'no color of its own');
    const subjectLabel = createForm.querySelector('#new-subject').closest('label').firstChild.textContent;
    assert.equal(subjectLabel, 'Название:');
    const dates = createForm.querySelector('#create-booking-dates-section');
    assert.equal(dates.querySelector('label').textContent, 'Регулярность брони:');
    addDate(dates, '2099-01-06');
    assert.match(helpers.getCreateValidationError(createForm), /Дата брони 2099-01-06 не соответствует дню Mo/);
    dates.querySelector('.trial-date-chip .remove-date').click();
    addDate(dates, '2099-01-05');
    createForm.querySelector('#new-comment').value = 'Probe <i>x</i>\nzwei';
    assert.equal(helpers.getCreateValidationError(createForm), null);
    createForm.querySelector('#new-comment').value = 'x'.repeat(1001);
    assert.match(helpers.getCreateValidationError(createForm), /1000/);
    createForm.querySelector('#new-comment').value = 'Probe <i>x</i>\nzwei';

    // ROOM_OCCUPIED: the form stays open with the input and names what occupies the room.
    let created = 0;
    answers.push(occupied(['new-id', 'i1']));
    edit.submitCreate(createForm, () => created++);
    await flush();
    const sent = lastRequest().body.lesson;
    assert.deepEqual(sent, { building: 'Villa', day: 'Mo', room: '2.05', subject: 'Frauentreff', teacher: 'Lead One',
        students: 'Frauen aus dem Viertel', lesson_type: 'project', start_time: '12:00', end_time: '13:00',
        project: 'frauentreff', rental_dates: ['2099-01-05'], comment: 'Probe <i>x</i>\nzwei' });
    assert(!('color' in sent));
    assert.equal(created, 0);
    const refusal = createForm.querySelector('.schedgen-form-message').textContent;
    assert.match(refusal, /Аудитория в это время уже занята/);
    assert.match(refusal, /«Ind\. Klavier» \(индивидуальное занятие\), Mo 12:00–12:45, Villa 2\.05/);
    assert.equal(createForm.querySelector('#new-comment').value, 'Probe <i>x</i>\nzwei');
    assert.equal(createForm.querySelector('button[type="submit"]').disabled, false);
    // Weekly: no dates.
    dates.querySelector('.rental-frequency').value = 'weekly';
    assert.deepEqual([...helpers.buildCreatePayload(createForm).rental_dates], []);
    answers.push(saved(booking('p3', 'frauentreff', { start_time: '18:00', end_time: '19:00' })));
    edit.submitCreate(createForm, () => created++);
    await flush();
    assert.equal(created, 1);
    assert.match(notice(), /Бронь создана/);
    createForm.remove();

    // --- Edit: type and project stay, only the changed fields go ----------------------------
    const editValues = { 'edit-building': 'Villa', 'edit-room': '2.05', 'edit-subject': 'Frauentreff', 'edit-teacher': 'Lead One',
        'edit-students': '', 'edit-time': '14:00-15:00' };
    let editForm = form('edit-form', editValues);
    helpers.bindEditFormToBlock(render.find('p1'));
    assert.match(editForm.querySelector('.project-edit-info').textContent, /Проект: Frauentreff/);
    assert.equal(editForm.querySelector('#edit-comment').value, COMMENT);
    assert.equal(editForm.querySelector('#edit-booking-dates-section .rental-frequency').value, 'weekly');
    assert.equal(editForm.getAttribute('data-no-catalog-add'), '1');
    let session = edit.openEditSession(editForm, 'p1');
    let closed = 0;
    const close = () => { closed++; session.close(); };
    editForm.querySelector('#edit-comment').value = 'Neu';
    assert.deepEqual(Object.keys(helpers.buildEditPayload(editForm, session.lesson)).sort(),
        ['building', 'comment', 'end_time', 'rental_dates', 'room', 'start_time', 'students', 'subject', 'teacher']);
    answers.push(saved(booking('p1', 'frauentreff', { version: 2, room: '2.05', start_time: '14:00', end_time: '15:00', comment: 'Neu' })));
    session.submit(close);
    await flush();
    assert.deepEqual(lastRequest(), { url: '/api/lessons/p1', method: 'PATCH', body: { epoch: 1, expected_version: 1, changes: { comment: 'Neu' } } });
    assert.equal(closed, 1);
    assert.equal(render.find('p1').getAttribute('data-has-comment'), '1');
    editForm.remove();
    // A time over an occupied room: refused, the dialog keeps the input.
    editForm = form('edit-form', { ...editValues, 'edit-time': '12:00-13:00' });
    helpers.bindEditFormToBlock(render.find('p1'));
    session = edit.openEditSession(editForm, 'p1');
    answers.push(occupied(['p1', 'i1'], store.getLesson('p1')));
    session.submit(close);
    await flush();
    assert.deepEqual(lastRequest().body.changes, { start_time: '12:00', end_time: '13:00' });
    assert.equal(closed, 1, 'the dialog stays open');
    assert.match(editForm.querySelector('.schedgen-form-message').textContent, /занята[\s\S]*«Ind\. Klavier»/);
    assert.equal(editForm.querySelector('#edit-time').value, '12:00-13:00');
    session.close();
    editForm.remove();

    // --- A gesture into an occupied room rolls back --------------------------------------
    const block = render.find('p1');
    gestures.resizeStarted(block);
    block.setAttribute('data-row-span', '24');
    answers.push(occupied(['p1', 'i1'], store.getLesson('p1')));
    gestures.resizeEnded(block);
    await flush();
    assert.deepEqual(lastRequest().body.changes, { end_time: '16:00' });
    assert.equal(render.find('p1').getAttribute('data-end-time'), '15:00');
    assert.equal(render.find('p1').getAttribute('data-row-span'), '12');
    assert.match(notice(), /^Новая длительность не сохранена: аудитория занята:\n• «Ind\. Klavier»/);
    // The automatic cleanup names itself.
    gestures.resizeStarted(render.find('p3'));
    render.find('p3').setAttribute('data-row-span', '24');
    answers.push({ status: 404, data: { ok: false, code: 'NOT_FOUND', error: 'x', changed_by: 'system', changed_at: '2026-11-15T03:00:00+00:00' } });
    gestures.resizeEnded(render.find('p3'));
    await flush();
    assert.match(notice(), /удалено: автоочистка прошедших пробных занятий и разовых броней/);
    assert.equal(render.find('p3'), null);
    // So does the conversion script (gear_xls/scripts/convert_to_project.py).
    gestures.resizeStarted(render.find('p1'));
    render.find('p1').setAttribute('data-row-span', '24');
    answers.push({ status: 409, data: { ok: false, code: 'VERSION_CONFLICT', error: 'x', changed_by: 'migration',
                                        changed_at: '2026-11-15T03:00:00+00:00', current: store.getLesson('p1') } });
    gestures.resizeEnded(render.find('p1'));
    await flush();
    assert.match(notice(), /изменено: перенос записей в брони проектов/);

    // --- Card: right click, any role, any type -----------------------------------------------
    auth.setEditMode(false);
    fire('contextmenu', { target: render.find('i1') });
    assert(card(), 'the card of a lesson');
    assert.match(cardText(), /Ind\. Klavier\|индивидуальное занятие/);
    assert.match(cardText(), /Группа \/ ученики\|скрыто/);
    assert.match(cardText(), /Аудитория\|Villa 2\.05\|Время\|Mo 12:00–12:45\|Регулярность\|еженедельно/);
    assert.equal(card().querySelector('.lesson-card-edit'), null, 'nothing to change in the view mode');
    card().querySelector('.lesson-card-close').click();
    assert.equal(card(), null);
    // In the view mode the blocks take no pointer events: the card finds its block by position.
    const cell = document.querySelector('.schedule-container td.day-Mo[data-row="60"]');
    render.find('p1').getBoundingClientRect = () => ({ left: 200, right: 300, top: 200, bottom: 300 });
    fire('contextmenu', { target: cell, clientX: 250, clientY: 250 });
    assert.match(cardText(), /Frauentreff\|Бронь проекта · Frauentreff/);
    const comment = card().querySelector('.lesson-card-comment');
    assert.equal(comment.textContent, 'Neu');
    card().querySelector('.lesson-card-close').click();
    // The comment goes in as text: no HTML of it reaches the card.
    store.getLesson('p1').comment = COMMENT;
    context.SchedGenProjectUI.showCard('p1');
    assert.equal(card().querySelector('.lesson-card-comment').textContent, COMMENT);
    assert(card().descendants().every(node => !node.innerHTML || !node.innerHTML.includes('<b>')));
    // The edit mode: «Изменить» for the own booking, a foreign block opens its card on a double click.
    auth.setEditMode(true);
    context.SchedGenProjectUI.showCard('p1');
    card().querySelector('.lesson-card-edit').click();
    assert.deepEqual(opened, ['p1']);
    assert.equal(card(), null);
    fire('dblclick', { target: render.find('g1') });
    assert.match(cardText(), /Mathe\|групповое занятие/);
    assert.equal(card().querySelector('.lesson-card-edit'), null);
    card().querySelector('.lesson-card-close').click();
    assert.deepEqual(alerts, [], 'no «нет прав» message');

    // --- Filters ---------------------------------------------------------------------------
    const visible = () => document.querySelectorAll('.activity-block').filter(node => !node.classList.contains('lesson-type-filter-hidden'))
        .map(node => node.getAttribute('data-block-id')).sort();
    context.applyLessonTypeFilter('my-projects');
    assert.deepEqual(visible(), ['p1']);
    context.applyLessonTypeFilter('project');
    assert.deepEqual(visible(), ['p1', 'p2']);
    context.applyLessonTypeFilter('non-group');
    assert.deepEqual(visible(), ['i1', 'p1', 'p2']);
    context.applyLessonTypeFilter('all');

    // --- A column with a foreign lesson stays -------------------------------------------------
    assert.equal(await edit.deleteColumn('Villa', 'Mo', '2.05'), false);
    assert.match(alerts.pop(), /Нельзя удалить кабинет 2\.05/);

    // --- Manager: bookings of every project, nothing else ---------------------------------
    setRole('manager');
    assert.equal(auth.canMutate(store.getLesson('p2')), true);
    assert.equal(auth.canMutate(store.getLesson('g1')), false);
    const managerForm = form('create-form', { 'new-building': 'Villa', 'new-day': 'Mo', 'new-room': '1.01', 'new-subject': '',
        'new-teacher': '', 'new-students': '', 'new-time': '18:00-19:00', 'color-value': '#FFD3D3' });
    helpers.enhanceCreateDialog(managerForm);
    assert.deepEqual(managerForm.querySelector('#new-lesson-type').querySelectorAll('option').map(option => option.value),
        ['project:frauentreff', 'project:mit-respekt']);
    assert.equal(managerForm.querySelector('#new-teacher').value, '', 'a contact only for a lead');
    managerForm.querySelector('#new-lesson-type').value = 'project:mit-respekt';
    managerForm.querySelector('#new-lesson-type').dispatch('change');
    assert.equal(managerForm.querySelector('#new-subject').value, 'mit Respekt', 'the default name follows the project');
    managerForm.remove();

    // --- Viewer: nothing to change ----------------------------------------------------------
    setRole('viewer');
    assert.equal(auth.isEditableRole(), false);
    assert.equal(['g1', 'i1', 'p1', 'p2'].some(id => auth.canMutate(store.getLesson(id))), false);

    assert.deepEqual(alerts, []);
    assert.equal(answers.length, 0);
    console.log(`Project bookings in the editor passed (${((performance.now() - started) / 1000).toFixed(3)}s)`);
}
run().catch(error => { console.error(error); process.exitCode = 1; });
