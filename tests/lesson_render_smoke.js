// The single lesson renderer and the client store on a small DOM of the generated skeleton.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { installI18n } = require('./i18n_shim');
const started = performance.now();
const root = path.resolve(__dirname, '..');

const { createDom } = require('./dom_shim');

const { el, document, listeners, skeleton: buildSkeleton } = createDom();
const body = document.body;
const DAYS = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
const ROWS = 145;  // 09:00-21:00 in steps of 5 minutes
const skeleton = (building, rooms) => buildSkeleton(building, rooms, ROWS, DAYS);
const villa = skeleton('Villa', { Mo: ['1.01', '2.05'], Di: ['1.01'] });
skeleton('Kolibri', { Mo: ['0.3'] });
for (const day of DAYS) el('button', { class: 'toggle-day-button', 'data-day': day }, body);

const timers = [];
const fetches = [];
let feedAnswers = [];
let reloads = 0;
let layoutRefreshes = 0;
const context = vm.createContext({
    document, console: { log() {}, warn() {}, error: console.error }, JSON, Date, Math, Promise,
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; }, clearTimeout() {},
    location: { reload: () => { reloads++; }, href: '/schedule' },
    gridStart: 540, gridEnd: 1260, timeInterval: 5, daysOrder: DAYS,
    spiskiData: { subjects: ['Old'], groups: [], teachers: [], rooms_Villa: [], rooms_Kolibri: [] },
    SCHEDGEN_PROJECTS: [{ key: 'frauentreff', name: 'Frauentreff', label: 'Frauen', color: '#c2185b' }],
    SCHEDGEN_ACCESS: { role: 'viewer', types: [], projects: [], can_edit: false, hide_students: false },
    reapplyLessonTypeFilter: () => { layoutRefreshes++; },
    fetch: async url => {
        fetches.push(url);
        const answer = feedAnswers.shift();
        assert(answer, 'unexpected request ' + url);
        return { status: answer.status || 200, json: async () => answer.data };
    },
});
context.window = context;
installI18n(context); // the Russian texts of the pages (gear_xls/i18n)
context.BuildingService = { findScheduleContainerForBuilding: b => document.querySelector(`.schedule-container[data-building="${b}"]`) };
for (const file of ['js_modules/column_helpers.js', 'js_modules/trial_ui.js', 'static/auth_ui.js', 'static/project_ui.js', 'static/lesson_render.js']) {
    vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls', file), 'utf8'), context, { filename: file });
}
listeners.DOMContentLoaded = []; // the navigation and the right-click card are not part of these checks
const render = context.SchedGenLessonRender;

function record(id, type, updates = {}) {
    return { id, version: 1, lesson_type: type, building: 'Villa', day: 'Mo', room: '1.01', subject: 'Mathe',
        teacher: 'Lehrer', students: 'Max', start_time: '10:00', end_time: '11:30', color: '#123456', metadata: {}, ...updates };
}
function lines(block) { return block.innerHTML.split('<br>'); }
function header(container, day, room) { return container.querySelector(`.schedule-grid thead th.day-${day}[data-room="${room}"]`); }

// --- Renderer: attributes and five lines of every type --------------------------------
const cases = [
    [record('g1', 'group', { version: 3, students: '2A' }), ['<strong>Mathe</strong>', 'Lehrer', '2A', '1.01', '10:00-11:30']],
    [record('i1', 'individual', { teacher: '', room: '2.05', start_time: '12:00', end_time: '12:45' }), ['<strong>Mathe</strong>', '', 'Max', '2.05', '12:00-12:45']],
    [record('n1', 'nachhilfe', { students: '', color: null }), ['<strong>Mathe</strong>', 'Lehrer', '', '1.01', '10:00-11:30']],
    [record('t1', 'trial', { trial_dates: ['2099-01-05'] }), ['<strong>Mathe</strong>', 'Lehrer', 'Max', '1.01', '10:00-11:30', '\u{1F4C5} 05.01.2099']],
    [record('r1', 'rental', { subject: 'Vermietung', teacher: '', students: '', rental_dates: ['2099-01-05', '2099-01-12'], building: 'Kolibri', room: '0.3', start_time: '19:00', end_time: '21:00' }),
        ['<strong>Vermietung</strong>', '', '', '0.3', '19:00-21:00', '\u{1F4C5} 05.01.2099, 12.01.2099']],
    [record('r2', 'rental', { subject: 'Vermietung', teacher: 'Kontakt', students: 'Verein & Co', rental_dates: [] }), ['<strong>Vermietung</strong>', 'Kontakt', 'Verein &amp; Co', '1.01', '10:00-11:30']],
    // A booking keeps the five lines and the dates of a rental; project and comment are attributes.
    [record('p1', 'project', { project: 'frauentreff', subject: 'Frauentreff', students: '', color: null, comment: 'Treffen', rental_dates: ['2099-01-05'] }),
        ['<strong>Frauentreff</strong>', 'Lehrer', '', '1.01', '10:00-11:30', '\u{1F4C5} 05.01.2099']],
    [record('p2', 'project', { project: 'gone-project', subject: 'Alt', color: null, comment: '', rental_dates: [] }), ['<strong>Alt</strong>', 'Lehrer', 'Max', '1.01', '10:00-11:30']],
];
for (const [lesson, expected] of cases) {
    const block = render.render(lesson);
    assert(block, lesson.id);
    assert.deepEqual(lines(block), expected, lesson.id);
    const type = lesson.lesson_type;
    assert.equal(block.getAttribute('data-block-id'), lesson.id);
    assert.equal(block.getAttribute('data-version'), String(lesson.version));
    assert.equal(block.getAttribute('data-lesson-type'), type);
    assert(block.classList.contains('activity-block') && block.classList.contains('activity-day-' + lesson.day) && block.classList.contains('lesson-type-' + type));
    for (const name of ['building', 'day', 'room']) assert.equal(block.getAttribute('data-' + name), lesson[name]);
    assert.equal(block.getAttribute('data-start-time'), lesson.start_time);
    assert.equal(block.getAttribute('data-end-time'), lesson.end_time);
    const start = parseInt(lesson.start_time) * 60 + +lesson.start_time.slice(3);
    const end = parseInt(lesson.end_time) * 60 + +lesson.end_time.slice(3);
    assert.equal(block.getAttribute('data-start-row'), String((start - 540) / 5));
    assert.equal(block.getAttribute('data-row-span'), String((end - start) / 5));
    const container = document.querySelector(`.schedule-container[data-building="${lesson.building}"]`);
    assert.equal(block.parentNode, container);
    assert.equal(block.getAttribute('data-col-index'), header(container, lesson.day, lesson.room).getAttribute('data-col'));
    assert.equal(block.getAttribute('data-trial-dates'), type === 'trial' ? JSON.stringify(lesson.trial_dates) : null);
    assert.equal(block.getAttribute('data-rental-dates'), type === 'rental' || type === 'project' ? JSON.stringify(lesson.rental_dates) : null);
    assert.equal(block.getAttribute('data-project'), type === 'project' ? lesson.project : null);
}
// The project gives the label and the color: a light shade as the fill, the color itself
// for the stripe and the label; a key missing in projects.json shows the key, neutral grey.
const booking = render.find('p1');
assert.equal(booking.getAttribute('data-project-label'), 'Frauen');
assert.equal(booking.getAttribute('data-has-comment'), '1');
assert.equal(booking.style['--project-color'], '#c2185b');
assert.equal(booking.style.backgroundColor, context.SchedGenProjectUI.fill('#c2185b'));
assert.match(booking.style.backgroundColor, /^#[e-f][0-9a-f]/, 'a light fill');
const unknown = render.find('p2');
assert.equal(unknown.getAttribute('data-project-label'), 'gone-project');
assert.equal(unknown.getAttribute('data-has-comment'), null);
assert.equal(unknown.style['--project-color'], '#78909c');
assert(document.getElementById('schedgen-project-styles'), 'the booking styles come with the first booking');
assert.equal(render.find('g1').style.backgroundColor, '#123456');
assert.equal(render.find('n1').style.backgroundColor, '#D8F0FF');
assert.equal(render.find('t1').classList.contains('trial-expired'), false);
assert.equal(render.render(record('t2', 'trial', { trial_dates: ['2020-01-06'] })).classList.contains('trial-expired'), true);
assert.equal(render.render(record('x1', 'group', { subject: '<b>x</b>' })).innerHTML.split('<br>')[0], '<strong>&lt;b&gt;x&lt;/b&gt;</strong>');
// Redrawing keeps one block per id.
render.render(record('g1', 'group', { version: 4, start_time: '10:30' }));
assert.equal(document.querySelectorAll('.activity-block[data-block-id="g1"]').length, 1);
assert.equal(render.find('g1').getAttribute('data-start-row'), '18');
// A room without a column gets one in the room order; the blocks after it move along.
const moved = render.render(record('i2', 'individual', { room: '1.05' }));
assert.equal(header(villa, 'Mo', '1.05').getAttribute('data-col'), '1');
assert.equal(moved.getAttribute('data-col-index'), '1');
assert.equal(render.find('i1').getAttribute('data-col-index'), '2');
assert.equal(header(villa, 'Mo', '2.05').getAttribute('data-col'), '2');
assert.equal(villa.querySelectorAll('td.day-Mo[data-col="1"]').length, ROWS);
// A hidden day hides its new block and its new column.
document.querySelector('.toggle-day-button[data-day="Di"]').classList.add('active');
assert.equal(render.render(record('i3', 'individual', { day: 'Di', room: '0.08' })).style.display, 'none');
assert.equal(header(villa, 'Di', '0.08').style.display, 'none');
document.querySelector('.toggle-day-button[data-day="Di"]').classList.remove('active');
// Outside the grid or the buildings of the page there is no place for a block.
assert.equal(render.render(record('late', 'rental', { start_time: '20:30', end_time: '21:15' })), null);
assert.equal(render.render(record('away', 'group', { building: 'Elsewhere' })), null);
assert.equal(render.fitsGrid(record('ok', 'group', { start_time: '20:00', end_time: '21:00' })), true);
for (const block of document.querySelectorAll('.activity-block')) block.parentNode.removeChild(block);
console.log(`Lesson renderer passed (${((performance.now() - started) / 1000).toFixed(3)}s)`);

// --- Store: embedded snapshot, change feed, reload ------------------------------------
async function storeScenario() {
    const initial = {
        epoch: 1, data_version: 5,
        lessons: [record('a', 'group'), record('b', 'individual', { room: '2.05' })],
        columns: [{ building: 'Villa', day: 'Mo', room: '1.01' }, { building: 'Villa', day: 'Di', room: '2.09' }],
        conflicts: [{ kind: 'teacher', ids: ['a', 'b'], day: 'Mo', start: '10:00', end: '11:30' }],
        catalog: { subjects: ['Mathe'], groups: ['2A'], teachers: [], rooms_Villa: ['1.01'], rooms_Kolibri: [] },
    };
    const data = el('script', { type: 'application/json', id: 'schedgen-initial-data' }, body);
    data.textContent = JSON.stringify(initial);
    const spiski = context.spiskiData.subjects;
    vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls/static/schedule_store.js'), 'utf8'), context, { filename: 'schedule_store.js' });
    const store = context.SchedGenStore;
    listeners.DOMContentLoaded.forEach(fn => fn());
    const flush = async () => { for (let i = 0; i < 20; i++) await new Promise(resolve => setImmediate(resolve)); };

    assert.equal(store.isReady(), true);
    assert.equal(document.querySelectorAll('.activity-block').length, 2);
    assert(render.find('a').classList.contains('conflict-block') && render.find('b').classList.contains('conflict-block'));
    assert(header(villa, 'Di', '2.09'), 'explicit empty column');
    assert.equal(spiski, context.spiskiData.subjects); assert.deepEqual([...spiski], ['Mathe']);
    assert.equal(timers.at(-1).ms, 5000);
    assert(layoutRefreshes > 0);

    // Created, changed and deleted lessons, a new room and the full conflict list.
    feedAnswers.push({ data: { ok: true, epoch: 1, data_version: 9, reload_required: false,
        lessons: [record('a', 'group', { version: 2, start_time: '11:00', end_time: '12:00' }),
            record('c', 'rental', { subject: 'Vermietung', building: 'Kolibri', room: '0.3', start_time: '19:00', end_time: '21:00' }),
            record('d', 'nachhilfe', { room: '3.04' })],
        deleted_ids: ['b'],
        columns: [{ building: 'Villa', day: 'Mo', room: '1.01' }, { building: 'Villa', day: 'Mo', room: '3.04' }, { building: 'Kolibri', day: 'Mo', room: '0.3' }],
        catalog: { subjects: ['Mathe', 'Kunst'] }, conflicts: [], presence: [] } });
    const before = layoutRefreshes;
    await store.pollNow(); await flush();
    assert.equal(fetches.at(-1), '/api/changes?since=5&epoch=1');
    assert.equal(render.find('b'), null);
    assert.equal(render.find('a').getAttribute('data-version'), '2');
    assert.equal(render.find('a').getAttribute('data-start-row'), '24');
    assert.equal(render.find('c').parentNode.getAttribute('data-building'), 'Kolibri');
    assert.equal(render.find('d').getAttribute('data-col-index'), header(villa, 'Mo', '3.04').getAttribute('data-col'));
    assert.equal(document.querySelectorAll('.conflict-block').length, 0);
    assert.deepEqual([...spiski], ['Mathe', 'Kunst']);
    assert.equal(store.getDataVersion(), 9); assert.equal(store.getLesson('b'), null);
    assert(layoutRefreshes > before);

    // An empty answer moves the version on; the next request starts from it.
    feedAnswers.push({ data: { ok: true, epoch: 1, data_version: 9, reload_required: false, lessons: [], deleted_ids: [],
        columns: null, catalog: null, conflicts: null, presence: [] } });
    await store.pollNow(); await flush();
    assert.equal(fetches.at(-1), '/api/changes?since=9&epoch=1');
    // A refused or failed request keeps the version.
    feedAnswers.push({ status: 503, data: { ok: false, error: 'busy' } });
    await store.pollNow(); await flush();
    assert.equal(store.getDataVersion(), 9);

    // Another epoch: the whole schedule is read and drawn again.
    feedAnswers.push({ data: { ok: true, epoch: 2, data_version: 0, reload_required: true, lessons: [], deleted_ids: [],
        columns: null, catalog: null, conflicts: null, presence: [] } });
    feedAnswers.push({ data: { ok: true, epoch: 2, data_version: 1, lessons: [record('e', 'trial', { trial_dates: ['2099-01-05'] })],
        columns: [{ building: 'Villa', day: 'Mo', room: '1.01' }], conflicts: [], catalog: initial.catalog } });
    await store.pollNow(); await flush();
    assert.deepEqual(fetches.slice(-2), ['/api/changes?since=9&epoch=1', '/api/schedule']);
    assert.deepEqual(document.querySelectorAll('.activity-block').map(block => block.getAttribute('data-block-id')), ['e']);
    assert.equal(store.getEpoch(), 2); assert.equal(store.getDataVersion(), 1);
    feedAnswers.push({ data: { ok: true, epoch: 2, data_version: 1, reload_required: false, lessons: [], deleted_ids: [],
        columns: null, catalog: null, conflicts: null, presence: [] } });
    await store.pollNow(); await flush();
    assert.equal(fetches.at(-1), '/api/changes?since=1&epoch=2');

    // A lesson past the end of the grid reloads the page instead of a misplaced block.
    feedAnswers.push({ data: { ok: true, epoch: 2, data_version: 2, reload_required: false,
        lessons: [record('f', 'rental', { start_time: '21:00', end_time: '22:00' })], deleted_ids: [],
        columns: null, catalog: null, conflicts: [], presence: [] } });
    await store.pollNow(); await flush();
    assert.equal(render.find('f'), null);
    assert.match(document.getElementById('schedgen-store-notice').textContent, /перезагружается/);
    timers.splice(0).forEach(timer => timer.fn());
    assert.equal(reloads, 1);
    assert.equal(store.getDataVersion(), 1);
    console.log(`Schedule store passed (${((performance.now() - started) / 1000).toFixed(3)}s)`);
}
storeScenario().catch(error => { console.error(error); process.exitCode = 1; });
