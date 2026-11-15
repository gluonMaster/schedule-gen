// Project bookings around the room report (static/rooms_booking.js):
// - /rooms: the cell of a booking (class, project label and color, 📅 of a dated one), its
//   tooltip without names of pupils and empty separators, the notes about dated slots;
// - the link of a free window carries the requested duration to /schedule;
// - /schedule: «Забронировать» in the notice of the place for users with booking rights; the
//   click turns editing on and fills the create dialog (building, day, column, room, time, type).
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
const PROJECTS = [
    { key: 'frauentreff', name: 'Frauentreff', label: 'Frauentreff', color: '#ad1457' },
    { key: 'faszination-vielfalt', name: 'Faszination Vielfalt', label: 'Fasz. Vielfalt', color: '#b85c00' },
];
// window.SCHEDGEN_ACCESS of gear_xls/access.py.
const ACCESS = {
    project_lead: { role: 'project_lead', types: ['project'], projects: ['frauentreff'], can_edit: true, hide_students: true },
    editor: { role: 'editor', types: ['individual', 'nachhilfe', 'trial', 'project'], projects: '*', can_edit: true, hide_students: false },
    // Not a role of users.json: other types and one project, so that the type is chosen.
    one_project: { role: 'editor', types: ['trial', 'project'], projects: ['frauentreff'], can_edit: true, hide_students: false },
    organizer: { role: 'organizer', types: ['rental'], projects: [], can_edit: true, hide_students: false },
    viewer: { role: 'viewer', types: [], projects: [], can_edit: false, hide_students: false },
};

class Event {
    constructor(type, init = {}) { this.type = type; Object.assign(this, init); }
}

function page(globals) {
    const dom = createDom();
    const timers = [];
    const context = vm.createContext({
        document: dom.document, CustomEvent: dom.CustomEvent, MutationObserver: dom.MutationObserver, Event,
        URLSearchParams, JSON, Date, Math, Promise, Array, Object, String,
        console: { log() {}, warn() {}, error: console.error },
        setTimeout: fn => { timers.push(fn); return timers.length; },
        clearTimeout() {},
        addEventListener() {},
        SCHEDGEN_PROJECTS: PROJECTS, DISPLAY_NAME: 'Lead One', CURRENT_USER: 'lead_one',
        ...globals,
    });
    context.window = context;
    installI18n(context); // the Russian texts of the pages (gear_xls/i18n)
    const load = file => vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls', file), 'utf8'), context, { filename: file });
    return { ...dom, context, load };
}

// --- /rooms: the occupancy table and the notes ------------------------------------------------

const rooms = page({ USER_ROLE: 'editor', SCHEDGEN_ACCESS: ACCESS.editor, location: { href: '/rooms' } });
['static/auth_ui.js', 'static/rooms_booking.js', 'static/rooms_report.js'].forEach(rooms.load);
const R = rooms.context;
for (const id of ['rooms-controls', 'free-windows']) rooms.el('div', { id }, rooms.document.body);
const table = rooms.el('table', {}, rooms.document.body);
const thead = rooms.el('thead', { id: 'rooms-thead' }, table);
const tbody = rooms.el('tbody', { id: 'rooms-tbody' }, table);

const slot = (updates) => ({ start: '09:00', end: '10:00', subject: 'Mathe', students: '', teacher: 'Lehrer',
    lesson_type: 'group', rental_dates: [], trial_dates: [], ...updates });
const weekly = slot({ subject: 'Frauentreff', teacher: 'Lead One', lesson_type: 'project', project: 'frauentreff',
    project_name: 'Frauentreff', project_label: 'Frauentreff', project_color: '#ad1457' });
// A key missing in projects.json: the key instead of the name, the neutral color.
const dated = slot({ start: '10:00', end: '11:00', subject: 'Werkstatt', teacher: '', students: 'Jugendliche',
    lesson_type: 'project', project: 'alt-projekt', project_name: 'alt-projekt', project_label: 'alt-projekt',
    project_color: null, rental_dates: ['2099-01-05', '2099-01-12'] });
// The names of pupils come empty to a project lead (students_hidden).
const hidden = slot({ start: '11:00', end: '11:45', subject: 'Ind. Klavier', lesson_type: 'individual', students_hidden: true });
const noTeacher = slot({ start: '11:00', end: '12:00', subject: 'Ind. Geige', teacher: '', lesson_type: 'individual' });
const rental = slot({ start: '09:00', end: '10:00', subject: 'Vermietung', teacher: 'Verein', lesson_type: 'rental',
    rental_dates: ['2099-01-06'] });
R._availData = {
    buildings: { Villa: { rooms: ['0.06', '1.01', '2.05'], days: { Mo: { '0.06': [weekly, dated, hidden], '1.01': [noTeacher, rental] } } } },
    building_order: ['Villa'], grid_start: '09:00', grid_end: '12:00',
};
R._selectedDays = ['Mo'];
R.renderTable();

const cells = [...tbody.innerHTML.matchAll(/<td class="([^"]+)"(?: style="([^"]*)")? title="([^"]*)">([^<]*)<\/td>/g)]
    .map(([, cls, style, title, text]) => ({ cls, style, title, text }));
const find = text => cells.find(cell => cell.text === text);
assert.deepEqual(find('Frauentreff'), {
    cls: 'slot-booking',
    // The fill: 82 % white over the project color; its stripe on the left; the text in it.
    style: 'background:#f0d5e1;box-shadow:inset 4px 0 0 #ad1457;color:#ad1457',
    title: 'Бронь проекта «Frauentreff» / Lead One / Бронь еженедельно',
    text: 'Frauentreff',
});
assert.deepEqual(find('alt-projekt 📅'), {
    cls: 'slot-booking',
    style: 'background:#e7ebed;box-shadow:inset 4px 0 0 #78909c;color:#78909c',
    title: 'Бронь проекта «alt-projekt» / Werkstatt / Jugendliche / Бронь только по датам: 2099-01-05, 2099-01-12',
    text: 'alt-projekt 📅',
});
assert.equal(find('Ind. Klavi').title, 'Ind. Klavier / Lehrer', 'hidden names leave no separator');
assert.equal(find('Ind. Geige').title, 'Ind. Geige', 'no empty teacher part');
assert.equal(find('Ind. Klavi').cls, 'slot-busy-ind');
assert.equal(find('Ind. Klavi').style, undefined, 'only a booking has a color of its own');
assert.deepEqual(find('Аренда 📅'), { cls: 'slot-busy-ind', style: undefined,
    title: 'Vermietung / Verein / Аренда только по датам: 2099-01-06', text: 'Аренда 📅' });
// Each 15 minutes of a slot is one cell: four of the weekly booking.
assert.equal(cells.filter(cell => cell.text === 'Frauentreff').length, 4);
const notes = rooms.document.getElementById('free-windows').innerHTML;
assert.match(notes, /Villa \/ 0\.06 \/ Mo 10:00–11:00: Бронь «alt-projekt» только по датам: 2099-01-05, 2099-01-12/);
assert.match(notes, /Villa \/ 1\.01 \/ Mo 09:00–10:00: Аренда только по датам: 2099-01-06/);
assert.doesNotMatch(notes, /Frauentreff/, 'a weekly booking has no note');

// The link of a free window: the requested duration goes along when it is given.
const windowTarget = { building: 'Villa', room: '2.05', day: 'Mo', start: '10:00', end: '12:00' };
const link = R.buildScheduleNavigationUrl({ ...windowTarget, duration: 90 });
assert.equal(link, '/schedule?rooms_nav=1&rooms_building=Villa&rooms_room=2.05&rooms_day=Mo&rooms_start=10%3A00' +
    '&rooms_end=12%3A00&rooms_duration=90');
assert.doesNotMatch(R.buildScheduleNavigationUrl({ ...windowTarget, duration: 0 }), /rooms_duration/);
const button = rooms.el('button', { 'data-building': 'Villa', 'data-room': '2.05', 'data-day': 'Mo', 'data-start': '10:00', 'data-end': '12:00' });
R._requestedDurationMinutes = 90;
assert.equal(R.readNavigationTarget(button).duration, 90, 'the duration of the search');

// --- /schedule: «Забронировать» -------------------------------------------------------------

const schedule = page({
    USER_ROLE: 'project_lead', SCHEDGEN_ACCESS: ACCESS.project_lead,
    location: { href: link, search: link.slice(link.indexOf('?')) },
    gridStart: 540, timeInterval: 5, daysOrder: DAYS,
    SchedGenStore: { isReady: () => true, getPresence: () => [], pollNow() {} },
    toggleDay() {}, updateActivityPositions() {},
});
const S = schedule.context;
schedule.skeleton('Villa', { Mo: ['1.01'], Di: ['1.01'] }, ROWS, DAYS);
S.BuildingService = { findScheduleContainerForBuilding: b => schedule.document.querySelector(`.schedule-container[data-building="${b}"]`) };
const dialogs = [];
// The create dialog of block_creation_dialog.js, as far as the filling needs it: its selects
// by the page columns, the room following the column, the type parts of individual_ui.js.
S.openCreateBlockDialog = (event, day, col, row, building) => {
    dialogs.push({ day, col, row, building });
    S.editDialogOpen = true;
    const { el, document } = schedule;
    const form = el('form', { id: 'create-form' }, document.body);
    const field = (tag, id, value) => {
        const label = el('label', {}, form);
        label.appendChild(document.createTextNode(id));
        const node = el(tag, { id }, label);
        node.value = value;
        return node;
    };
    const select = (id, values, value) => {
        const node = field('select', id, value);
        values.forEach(([optionValue, text]) => { const option = el('option', {}, node); option.value = optionValue; option.textContent = text; });
        return node;
    };
    const headers = document.querySelector(`.schedule-container[data-building="${building}"]`).querySelectorAll(`thead th.day-${day}`);
    select('new-building', [['Villa', 'Villa'], ['Kolibri', 'Kolibri']], building);
    select('new-day', DAYS.map(d => [d, d]), day);
    const columns = headers.map((header, index) => [String(index), header.getAttribute('data-room')]).concat([['__new__', '+ Новый кабинет...']]);
    const column = select('new-column', columns, columns.some(([value]) => value === String(col)) ? String(col) : '__new__');
    ['new-subject', 'new-teacher', 'new-students'].forEach(id => field('input', id, ''));
    const room = field('input', 'new-room', '');
    const sync = () => { room.value = column.value === '__new__' ? '' : columns.find(([value]) => value === column.value)[1]; };
    column.addEventListener('change', sync);
    sync();
    field('input', 'new-time', '09:00-11:00');
    field('input', 'color-value', '#FFFBD3');
    el('button', { type: 'submit' }, el('div', { class: 'button-row' }, form));
    S.SchedGenIndividualUI.enhanceCreateDialog(form);
};
['js_modules/column_helpers.js', 'js_modules/trial_ui.js', 'static/auth_ui.js', 'static/individual_ui.js',
    'static/project_ui.js', 'static/rooms_booking.js', 'static/rooms_schedule_focus.js'].forEach(schedule.load);
const auth = S.SchedGenAuthUI;
const booking = S.SchedGenRoomsBooking;
const closeDialog = () => { schedule.document.getElementById('create-form').remove(); S.editDialogOpen = false; };
const value = id => schedule.document.getElementById(id).value;
const flush = async () => { for (let i = 0; i < 10; i++) await new Promise(resolve => setImmediate(resolve)); };

async function run() {
    // The place of the link: a column for 2.05 on Mo (the page had none), the notice and its button.
    schedule.listeners.DOMContentLoaded.forEach(fn => fn());
    await flush();
    const notice = schedule.document.getElementById('rooms-schedule-focus-notice');
    assert.match(notice.textContent, /Свободное место: Villa, 2\.05, Mo 10:00 - 12:00/);
    const headers = schedule.document.querySelectorAll('thead th.day-Mo').map(header => header.getAttribute('data-room'));
    assert.deepEqual(headers, ['1.01', '2.05']);
    const bookButton = notice.querySelector('.rooms-schedule-book-button');
    assert(bookButton, 'a project lead may book');
    assert.equal(bookButton.textContent, 'Забронировать');

    // The click: editing on, the dialog of the place; the duration from the start of the window.
    assert.equal(auth.isEditMode(), false);
    bookButton.click();
    assert.equal(auth.isEditMode(), true, 'editing is turned on');
    assert.deepEqual(dialogs.at(-1), { day: 'Mo', col: 1, row: 12, building: 'Villa' });
    assert.equal(value('new-building'), 'Villa');
    assert.equal(value('new-day'), 'Mo');
    assert.equal(value('new-column'), '1', 'the column of the room');
    assert.equal(value('new-room'), '2.05');
    assert.equal(value('new-time'), '10:00-11:30');
    assert.equal(value('new-lesson-type'), 'project:frauentreff', 'the one project of the lead');
    assert.equal(value('new-subject'), 'Frauentreff', 'the booking parts follow the type');
    assert.equal(booking.book({ ...windowTarget, duration: 90 }, 1), false, 'no second dialog over an open one');
    // The same shade as the blocks of the editor.
    for (const color of ['#ad1457', '#78909c']) assert.match(find(color === '#ad1457' ? 'Frauentreff' : 'alt-projekt 📅').style, new RegExp('^background:' + S.SchedGenProjectUI.fill(color) + ';'));
    closeDialog();

    // Without a column on the page (it went with a reload): a new room of the place.
    assert.equal(booking.book({ ...windowTarget, room: '3.01', duration: 0 }, 5), true);
    assert.equal(value('new-column'), '__new__');
    assert.equal(value('new-room'), '3.01');
    assert.equal(value('new-time'), '10:00-12:00', 'the whole window without a duration');
    closeDialog();
    assert.equal(booking.dialogTime({ start: '10:00', end: '11:00', duration: 90 }), '10:00-11:00', 'a longer duration: the window');
    assert.equal(booking.dialogTime({ start: '9:05', end: '9:50', duration: 30 }), '09:05-09:35');

    // Other types and one project: the booking of that project is chosen; with all projects the
    // dialog keeps its first type.
    S.SCHEDGEN_ACCESS = ACCESS.one_project;
    booking.book({ ...windowTarget, room: '1.01' }, 0);
    assert.equal(value('new-column'), '0');
    assert.equal(value('new-room'), '1.01');
    assert.equal(value('new-lesson-type'), 'project:frauentreff');
    closeDialog();
    S.SCHEDGEN_ACCESS = ACCESS.editor;
    booking.book({ ...windowTarget, room: '1.01' }, 0);
    assert.equal(value('new-lesson-type'), '');
    closeDialog();

    // The button only for users with booking rights.
    for (const [role, shown] of [['editor', true], ['organizer', false], ['viewer', false], ['project_lead', true]]) {
        S.SCHEDGEN_ACCESS = ACCESS[role];
        const box = schedule.el('div', {}, schedule.document.body);
        assert.equal(!!booking.addBookButton(box, windowTarget, 0), shown, role);
        assert.equal(booking.book(windowTarget, 0), shown, role);
        if (shown) closeDialog();
    }
    console.log(`rooms_booking_smoke ok (${Math.round(performance.now() - started)} ms)`);
}

run().catch(error => {
    console.error(error);
    process.exit(1);
});
