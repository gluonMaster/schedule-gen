// A small DOM for the Node smokes of the editor page: elements with selectors, events and
// the skeleton the server generates (th[data-day][data-col][data-room], td[data-row][data-col]).
'use strict';

function parseCompound(text) {
    return {
        tag: (text.match(/^([\w-]+)/) || [])[1],
        id: (text.match(/#([\w-]+)/) || [])[1],
        classes: [...text.replace(/\[[^\]]*\]/g, '').matchAll(/\.([\w-]+)/g)].map(m => m[1]),
        attrs: [...text.matchAll(/\[([\w-]+)(?:="((?:[^"\\]|\\.)*)")?\]/g)].map(m => [m[1], m[2] === undefined ? undefined : m[2].replace(/\\(.)/g, '$1')]),
    };
}
function matchCompound(el, c) {
    if (c.tag && el.tagName !== c.tag) return false;
    if (c.id && el.getAttribute('id') !== c.id) return false;
    if (c.classes.some(name => !el.classList.contains(name))) return false;
    return c.attrs.every(([k, v]) => v === undefined ? el.getAttribute(k) !== null : el.getAttribute(k) === v);
}

class TextNode {
    constructor(text) { this.nodeType = 3; this.textContent = String(text); this.parentNode = null; }
    matches() { return false; }
    descendants() { return []; }
}

class Element {
    constructor(tag) {
        this.tagName = tag; this.nodeType = 1; this.attrs = {}; this.children = []; this.parentNode = null;
        this.html = ''; this.className = ''; this.events = {};
        this.style = { setProperty(k, v) { this[k] = v; } };
        const self = this;
        this.classList = {
            contains: c => self.className.split(/\s+/).includes(c),
            add: c => { if (!self.classList.contains(c)) self.className = (self.className + ' ' + c).trim(); },
            remove: c => { self.className = self.className.split(/\s+/).filter(x => x && x !== c).join(' '); },
            toggle: (c, on) => { (on === undefined ? !self.classList.contains(c) : on) ? self.classList.add(c) : self.classList.remove(c); },
        };
    }
    get id() { return this.attrs.id; } set id(v) { this.attrs.id = v; }
    get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
    get firstChild() { return this.children[0] || null; }
    get nextSibling() {
        const siblings = this.parentNode ? this.parentNode.children : [];
        return siblings[siblings.indexOf(this) + 1] || null;
    }
    get innerHTML() { return this.html; } set innerHTML(v) { this.html = String(v); this.children = []; }
    get textContent() { return this.text !== undefined ? this.text : this.html.replace(/<[^>]*>/g, ''); }
    set textContent(v) { this.text = String(v); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    removeAttribute(k) { delete this.attrs[k]; }
    appendChild(node) { if (node.parentNode) node.parentNode.removeChild(node); node.parentNode = this; this.children.push(node); return node; }
    insertBefore(node, before) {
        if (!before) return this.appendChild(node);
        if (node.parentNode) node.parentNode.removeChild(node);
        node.parentNode = this; this.children.splice(this.children.indexOf(before), 0, node); return node;
    }
    removeChild(node) { this.children.splice(this.children.indexOf(node), 1); node.parentNode = null; return node; }
    remove() { if (this.parentNode) this.parentNode.removeChild(this); }
    matches(selector) {
        return selector.split(',').some(sel => {
            const parts = sel.trim().split(/\s+/).map(parseCompound);
            if (!matchCompound(this, parts.at(-1))) return false;
            let node = this.parentNode, i = parts.length - 2;
            while (i >= 0 && node && node.nodeType === 1) { if (matchCompound(node, parts[i])) i--; node = node.parentNode; }
            return i < 0;
        });
    }
    descendants() { return this.children.flatMap(c => [c, ...c.descendants()]); }
    querySelectorAll(selector) { return this.descendants().filter(c => c.nodeType === 1 && c.matches(selector)); }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
    closest(selector) { return this.matches(selector) ? this : this.parentNode && this.parentNode.closest ? this.parentNode.closest(selector) : null; }
    addEventListener(name, fn) { (this.events[name] ||= []).push(fn); }
    removeEventListener(name, fn) { this.events[name] = (this.events[name] || []).filter(f => f !== fn); }
    dispatch(name, event = {}) {
        const full = { target: this, preventDefault() {}, stopPropagation() {}, stopImmediatePropagation() {}, ...event };
        (this.events[name] || []).slice().forEach(fn => fn(full));
        return full;
    }
    click() { return this.dispatch('click'); }
    dispatchEvent(event) { this.dispatch(event.type, event); return true; }
    getBoundingClientRect() { return { left: 0, top: 0, right: 100, bottom: 100, width: 100, height: 100 }; }
}

function createDom() {
    const listeners = {};
    const html = new Element('html');
    const head = new Element('head');
    const body = new Element('body');
    html.appendChild(head);
    html.appendChild(body);
    const document = {
        documentElement: html, head, body, readyState: 'loading', hidden: false,
        createElement: tag => new Element(tag),
        createTextNode: text => new TextNode(text),
        addEventListener: (name, fn, capture) => (listeners[name] ||= []).push(fn),
        removeEventListener: (name, fn) => { listeners[name] = (listeners[name] || []).filter(f => f !== fn); },
        dispatchEvent: event => { (listeners[event.type] || []).slice().forEach(fn => fn(event)); return true; },
        getElementById: id => html.querySelector('#' + id),
        querySelector: s => html.querySelector(s),
        querySelectorAll: s => html.querySelectorAll(s),
    };
    function el(tag, attrs = {}, parent = null, inner = '') {
        const node = new Element(tag);
        for (const [k, v] of Object.entries(attrs)) k === 'class' ? (node.className = v) : node.setAttribute(k, v);
        if (inner) node.innerHTML = inner;
        if (parent) parent.appendChild(node);
        return node;
    }
    // Rooms by day; a day without rooms keeps one column without a room.
    function skeleton(building, rooms, rows, days) {
        const container = el('div', { class: 'schedule-container', 'data-building': building }, body);
        const table = el('table', { class: 'schedule-grid' }, container);
        const headRow = el('tr', {}, el('thead', {}, table));
        el('th', { class: 'time-cell' }, headRow, 'Время');
        for (const day of days) (rooms[day] || ['']).forEach((room, col) =>
            el('th', { class: 'day-' + day, 'data-day': day, 'data-col': col, 'data-room': room }, headRow, day + '<br>' + room));
        const tbody = el('tbody', {}, table);
        for (let row = 0; row < rows; row++) {
            const tr = el('tr', {}, tbody);
            el('td', { class: 'time-cell', 'data-row': row, 'data-col': 'time' }, tr);
            for (const day of days) (rooms[day] || ['']).forEach((room, col) => el('td', { class: 'day-' + day, 'data-row': row, 'data-col': col }, tr));
        }
        return container;
    }
    class CustomEvent {
        constructor(type, init = {}) { this.type = type; this.detail = init.detail; }
    }
    class MutationObserver {
        observe() {}
        disconnect() {}
    }
    return { Element, el, document, listeners, skeleton, CustomEvent, MutationObserver };
}

module.exports = { createDom };
