// Create and edit dialog helpers of rentals and roles on a small DOM fixture, with blocks
// drawn by the single lesson renderer.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { installI18n } = require('./i18n_shim');
const started = performance.now();
const root = path.resolve(__dirname, '..');

function decode(html) {
    return html.replace(/<[^>]*>/g, '').replace(/&lt;/g, '<').replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
}
class Element {
    constructor(tag = 'div') {
        this.tagName = tag; this.nodeType = 1; this.attrs = {}; this.children = [];
        this.style = { setProperty(k, v) { this[k] = v; } }; this.events = {};
        this.html = ''; this.text = ''; this.className = '';
        this.classList = {
            contains: c => this.className.split(/\s+/).includes(c),
            add: c => { if (!this.classList.contains(c)) this.className += ' ' + c; },
            remove: c => { this.className = this.className.split(/\s+/).filter(x => x !== c).join(' '); },
            toggle: (c, on) => on ? this.classList.add(c) : this.classList.remove(c),
        };
    }
    get id() { return this.attrs.id; } set id(v) { this.attrs.id = v; }
    get innerHTML() { return this.html; } set innerHTML(v) { this.html = v; }
    get innerText() { return this.textContent; }
    get textContent() { return this.text || decode(this.html); } set textContent(v) { this.text = v; }
    get firstChild() { return this.children[0]; }
    get value() { return this.val !== undefined ? this.val : (this.tagName === 'select' && this.children[0] ? this.children[0].value : ''); }
    set value(v) { this.val = v; if (this.tagName === 'option') this.attrs.value = String(v); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return this.attrs[k] ?? null; }
    removeAttribute(k) { delete this.attrs[k]; }
    appendChild(node) { node.parentNode = node.parentElement = this; this.children.push(node); return node; }
    insertBefore(node, before) { this.appendChild(node); if (before) { this.children.pop(); this.children.splice(this.children.indexOf(before), 0, node); } }
    removeChild(node) { this.children.splice(this.children.indexOf(node), 1); node.parentNode = node.parentElement = null; }
    remove() { this.parentNode?.removeChild(this); }
    matches(selector) {
        return selector.split(',').some(s => {
            s = s.trim();
            const attrs = [...s.matchAll(/\[([^=\]]+)(?:="([^"]*)")?\]/g)];
            if (attrs.some(([, k, v]) => v === undefined ? this.getAttribute(k) === null : this.getAttribute(k) !== v)) return false;
            s = s.replace(/\[[^\]]+\]/g, '');
            if (s.includes(' ')) s = s.split(/\s+/).at(-1);
            const id = s.match(/#([\w-]+)/)?.[1];
            if (id && this.id !== id) return false;
            if ([...s.matchAll(/\.([\w-]+)/g)].some(([, c]) => !this.classList.contains(c))) return false;
            const tag = s.match(/^([\w-]+)/)?.[1];
            return !tag || this.tagName === tag;
        });
    }
    querySelectorAll(selector) {
        return this.children.filter(c => c.nodeType === 1).flatMap(c => [c, ...c.querySelectorAll('*')])
            .filter(c => c.matches(selector));
    }
    querySelector(selector) {
        if (selector === 'strong' && /<strong>/.test(this.html)) {
            return { textContent: decode(this.html.match(/<strong>(.*?)<\/strong>/s)[1]) };
        }
        return this.querySelectorAll(selector)[0] || null;
    }
    closest(selector) { return this.matches(selector) ? this : this.parentNode?.closest(selector) || null; }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    click() { (this.events.click || []).forEach(fn => fn({ preventDefault() {}, stopPropagation() {} })); }
    getBoundingClientRect() { return { height: 45, top: 0, bottom: 100, left: 0 }; }
}
const document = {
    body: new Element('body'), head: new Element('head'), readyState: 'loading',
    createElement: tag => new Element(tag), createTextNode: text => ({ nodeType: 3, textContent: text }),
    addEventListener() {}, removeEventListener() {},
    querySelectorAll: s => document.body.querySelectorAll(s),
    querySelector: s => document.body.querySelector(s),
    getElementById: id => document.body.querySelector('#' + id) || document.head.querySelector('#' + id),
};
const requests = [];
const alerts = [];
const context = vm.createContext({
    document, console, setTimeout, clearTimeout, Date,
    alert: m => alerts.push(m), confirm: () => true,
    gridStart: 540, timeInterval: 5,
    findMatchingColumnInBuilding: () => 0,
    // The dialog helpers prepare payloads; saving goes through the store of the page.
    fetch: async url => { requests.push(url); throw new Error('no requests expected: ' + url); },
});
context.window = context;
installI18n(context); // the Russian texts of the pages (gear_xls/i18n)
// The rights of the page as gear_xls/access.py gives them (window.SCHEDGEN_ACCESS).
const ACCESS = {
    editor: { role: 'editor', types: ['individual', 'nachhilfe', 'project', 'trial'], projects: '*', can_edit: true, hide_students: false },
    organizer: { role: 'organizer', types: ['rental'], projects: [], can_edit: true, hide_students: false },
};
const setRole = role => { context.USER_ROLE = role; context.SCHEDGEN_ACCESS = ACCESS[role]; };
setRole('organizer');
context.getComputedStyle = element => ({ display: element.style.display || 'block', backgroundColor: element.style.backgroundColor || '#abcdef' });
function load(relative, exports = {}) {
    let code = fs.readFileSync(path.join(root, 'gear_xls', relative), 'utf8');
    if (Object.keys(exports).length) {
        const assignments = Object.entries(exports).map(([key, value]) => `window.${key} = { ${value.join(', ')} };`).join('\n');
        const marker = '  if (document.readyState === "loading") {';
        assert(code.includes(marker));
        code = code.replace(marker, assignments + '\n' + marker);
    }
    vm.runInContext(code, context, { filename: relative });
}
load('js_modules/block_content_sync.js');
// Load the actual normalization helper without replacing the existing placement stubs.
vm.runInContext(fs.readFileSync(path.join(root, 'gear_xls/js_modules/column_helpers.js'), 'utf8')
    .split('function getHeaderLocalColumnIndex')[0], context);
load('js_modules/lesson_type_filter.js');
load('js_modules/trial_ui.js');
load('static/auth_ui.js');
load('static/individual_ui.js', { individualTest: [
    'enhanceCreateDialog', 'bindEditFormToBlock', 'buildCreatePayload', 'buildEditPayload',
    'getCreateValidationError', 'getEditValidationError',
] });
context.SchedGenIndividualUI = { enhanceCreateDialog: context.individualTest.enhanceCreateDialog };
load('js_modules/editing_update.js');
load('static/lesson_render.js');

const container = document.body.appendChild(new Element());
container.className = 'schedule-container'; container.setAttribute('data-building', 'Villa');
const table = container.appendChild(new Element('table')); table.className = 'schedule-grid';
const head = table.appendChild(new Element('thead'));
const header = head.appendChild(new Element('th')); header.className = 'day-Mo'; header.textContent = 'Mo 1.01';
header.setAttribute('data-room', '1.01'); header.setAttribute('data-col', '0');
context.BuildingService = {
    findScheduleContainerForBuilding: () => container,
    getAvailableBuildings: () => ['Villa'], determineBuildingForBlock: () => 'Villa',
};
context.getRoomListForBuilding = () => ['1.01'];
context.extractRoomFromDayHeader = () => '1.01';
function form(id, values) {
    const f = document.body.appendChild(new Element('form')); f.id = id;
    for (const [name, value] of Object.entries(values)) {
        const label = f.appendChild(new Element('label'));
        label.appendChild(document.createTextNode(name));
        const field = label.appendChild(new Element('input')); field.id = name; field.value = value;
    }
    const row = f.appendChild(new Element()); row.className = 'button-row';
    return f;
}
const createForm = form('create-form', {
    'new-building': 'Villa', 'new-day': 'Mo', 'new-room': '1.01', 'new-subject': '',
    'new-teacher': '', 'new-students': 'Org & Contact', 'new-time': '10:00-11:00', 'color-value': '#abcdef',
});
const api = context.individualTest;
api.enhanceCreateDialog(createForm);
const type = createForm.querySelector('#new-lesson-type');
assert.equal(type.disabled, false);
// The organizer works with rentals only: no trial/auto choice in the create dialog.
assert.deepEqual(type.querySelectorAll('option').map(option => option.value), ['rental']);
assert.equal(type.value, 'rental');
assert.equal(context.SchedGenAuthUI.canMutate({ getAttribute: () => 'trial' }), false);
// The editor keeps auto/trial without a rental choice; rentals are read-only for her.
setRole('editor');
const editorForm = form('create-form', { 'new-subject': '', 'new-time': '10:00-11:00' });
api.enhanceCreateDialog(editorForm);
assert.deepEqual(editorForm.querySelector('#new-lesson-type').querySelectorAll('option').map(option => option.value), ['', 'trial']);
for (const [kind, allowed] of [['individual', true], ['nachhilfe', true], ['trial', true], ['rental', false], ['group', false]]) {
    assert.equal(context.SchedGenAuthUI.canMutate({ getAttribute: name => name === 'data-lesson-type' ? kind : null }), allowed, kind);
}
editorForm.remove();
setRole('organizer');
type.value = 'rental'; type.events.change.forEach(fn => fn());
assert.equal(createForm.querySelector('#new-subject').value, 'Vermietung');
assert.equal(createForm.querySelector('#create-trial-dates-section').style.display, 'none');
assert.equal(createForm.querySelector('#create-rental-dates-section').style.display, '');
assert.equal(api.getCreateValidationError(createForm), null);
const created = api.buildCreatePayload(createForm);
assert.equal(created.lesson_type, 'rental'); assert.deepEqual([...created.rental_dates], []);
assert(!('start_row' in created) && !('row_span' in created) && !('col_index' in created));
assert.equal(created.teacher, ''); assert.equal(created.students, 'Org & Contact');
createForm.remove();

function rentalRecord(updates) {
    return { id: 'rental-stable', version: 4, lesson_type: 'rental', building: 'Villa', day: 'Mo', room: '1.01',
        subject: 'Vermietung', teacher: '', students: 'Org & Contact', start_time: '10:00', end_time: '11:00',
        color: '#abcdef', rental_dates: [], metadata: {}, ...updates };
}
const editFields = students => ({ 'edit-building': 'Villa', 'edit-room': '1.01', 'edit-subject': 'Vermietung',
    'edit-teacher': '', 'edit-students': students, 'edit-time': '10:00-11:00' });

async function run() {
    // A dated rental opens with its dates; the explicit switch to weekly clears them only.
    // The edit fields never carry the type, the color or grid positions.
    const dated = rentalRecord({ rental_dates: ['2026-10-05'] });
    let block = context.SchedGenLessonRender.render(dated);
    assert.equal(context.SchedGenAuthUI.canMutate(block), true);
    const editForm = form('edit-form', editFields('Org & Contact'));
    api.bindEditFormToBlock(block);
    const section = editForm.querySelector('#edit-rental-dates-section');
    assert.equal(section.querySelector('.rental-frequency').value, 'dates');
    assert.equal(api.getEditValidationError(editForm, dated), null);
    let payload = api.buildEditPayload(editForm, dated);
    assert.deepEqual([...payload.rental_dates], ['2026-10-05']);
    assert.deepEqual(Object.keys(payload).sort(),
        ['building', 'end_time', 'rental_dates', 'room', 'start_time', 'students', 'subject', 'teacher']);
    section.querySelector('.rental-frequency').value = 'weekly';
    payload = api.buildEditPayload(editForm, dated);
    assert.deepEqual([...payload.rental_dates], []);
    assert.equal(payload.teacher, ''); assert.equal(payload.students, 'Org & Contact');
    editForm.remove();
    assert.equal(context.SchedGenAuthUI.canMutate({ getAttribute: () => 'group' }), false);
    setRole('editor');
    assert.equal(context.SchedGenAuthUI.canMutate({ getAttribute: () => 'unknown' }), false);
    setRole('organizer');

    // Empty teacher and students keep their positions from the block to the edit dialog.
    for (const [teacher, students] of [['', 'Org & Contact'], ['Contact', ''], ['', '']]) {
        block = context.SchedGenLessonRender.render(rentalRecord({ teacher, students }));
        assert.deepEqual([...context.readBlockContentLines(block)].slice(1, 5), [teacher, students, '1.01', '10:00-11:00']);
        context.openEditDialog(block, '', '', 'Villa');
        const dialog = document.querySelector('.dialog-overlay');
        assert(dialog.innerHTML.includes(`id="edit-teacher" value="${teacher}"`));
        assert(dialog.innerHTML.includes(`id="edit-students" value="${students.replace(/&/g, '&amp;')}"`));
        context.closeEditDialog();
    }
    context.applyLessonTypeFilter('non-group');
    assert.equal(block.classList.contains('lesson-type-filter-hidden'), false);
    context.applyLessonTypeFilter('all');

    // The shared date UI covers Sunday and does not turn an empty dated selection into weekly.
    const sunday = context.TrialUI.buildRentalDatesSection([]);
    assert(context.TrialUI.validateRentalDates(sunday, 'So'));
    sunday.querySelector('.rental-frequency').value = 'dates';
    assert(context.TrialUI.validateRentalDates(sunday, 'So'));
    const sundayChip = sunday.querySelector('.trial-date-chips').appendChild(new Element('span'));
    sundayChip.className = 'trial-date-chip'; sundayChip.setAttribute('data-date', '2026-10-04');
    assert.equal(context.TrialUI.validateRentalDates(sunday, 'So'), null);
    assert(context.TrialUI.validateRentalDates(sunday, 'Mo'));
    sundayChip.setAttribute('data-date', '2026-02-30');
    assert(context.TrialUI.validateRentalDates(sunday, 'Mo'));
    assert.deepEqual(requests, []);
    assert.equal(alerts.length, 0, alerts.join('\n'));
    console.log(`Rental dialog helpers passed (${((performance.now() - started) / 1000).toFixed(3)}s)`);
}
run().catch(error => { console.error(error); process.exitCode = 1; });
