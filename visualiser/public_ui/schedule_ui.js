/* public_ui/schedule_ui.js: the interactive layer of the published schedule, inlined into the
   HTML by visualiser/public_schedule_ui.py. German and Russian; search by several words (every
   word must start a word of the card); child's age; new (planned) groups; a link to a chosen set
   of cards and a builder for such links. The static cards stay German, the script translates and
   hides them only. URL: lang=de|ru, q=<words>, age=<years>, new=1,
   lessons=<id prefixes, comma separated>, builder=1. */
(function () {
    'use strict';

    var TODDLER_MAX = 3;   // up to this age only lessons with a matching age; without an age: any older child
    var MAX_AGE = 18;      // the last chip, "18+"
    var MIN_PICK = 8;      // shortest id prefix a link may use
    var LINK_PICK = 10;    // prefix length the builder writes (longer when not unique)
    var STORE = 'kolibri-stundenplan-lang';

    var DAYS = {
        Mo: ['Montag', 'Понедельник', 'пн'], Di: ['Dienstag', 'Вторник', 'вт'], Mi: ['Mittwoch', 'Среда', 'ср'],
        Do: ['Donnerstag', 'Четверг', 'чт'], Fr: ['Freitag', 'Пятница', 'пт'], Sa: ['Samstag', 'Суббота', 'сб'],
        So: ['Sonntag', 'Воскресенье', 'вс']
    };

    function plural(n, one, few, many) {
        var tens = n % 100, units = n % 10;
        if (tens > 10 && tens < 20) return many;
        return units === 1 ? one : (units > 1 && units < 5 ? few : many);
    }

    var T = {
        de: {
            title: 'Stundenplan',
            language: 'Sprache',
            search: 'Suche',
            searchPh: 'Fach, Gruppe, Lehrer(in), Tag …',
            clear: 'Suche löschen',
            age: 'Alter des Kindes',
            all: 'Alle',
            ageTitle: function (n) { return n === MAX_AGE ? '18 Jahre und älter' : n + (n === 1 ? ' Jahr' : ' Jahre'); },
            newGroups: 'Neue Gruppen',
            newTitle: 'Nur neue Gruppen zeigen, für die wir gerade Anmeldungen sammeln',
            newBadge: 'Neue Gruppe',
            planned: 'Der Kurs befindet sich in der Planung',
            inRussian: 'auf Russisch',
            ageFrom: function (n) { return 'ab ' + n + 'J'; },
            count: function (n) { return n === 1 ? '1 Kurs' : n + ' Kurse'; },
            none: 'Keine passenden Kurse gefunden.',
            reset: 'Alle Filter zurücksetzen',
            pickedLabel: 'Auswahl aus dem Link:',
            showAll: 'Ganzen Stundenplan anzeigen',
            pickMissing: 'Einige Kurse aus dem Link stehen nicht mehr im Stundenplan.',
            pickGone: 'Die Kurse aus dem Link stehen nicht mehr im Stundenplan. Hier ist der ganze Stundenplan.',
            stamp: 'Stand: ',
            builder: 'Link zu ausgewählten Kursen: Karten antippen, dann den Link kopieren.',
            builderCount: function (n) { return n + ' ausgewählt'; },
            copy: 'Link kopieren',
            copied: 'Kopiert ✓',
            open: 'Öffnen',
            empty: 'Auswahl leeren'
        },
        ru: {
            title: 'Расписание',
            language: 'Язык',
            search: 'Поиск',
            searchPh: 'Предмет, группа, педагог, день…',
            clear: 'Очистить поиск',
            age: 'Возраст ребёнка',
            all: 'Все',
            ageTitle: function (n) { return n === MAX_AGE ? '18 лет и старше' : n + ' ' + plural(n, 'год', 'года', 'лет'); },
            newGroups: 'Новые группы',
            newTitle: 'Показать только новые группы, в которые сейчас идёт набор',
            newBadge: 'Новая группа',
            planned: 'Курс в планировании',
            inRussian: 'на русском',
            ageFrom: function (n) { return 'от ' + n + ' ' + (n % 10 === 1 && n % 100 !== 11 ? 'года' : 'лет'); },
            count: function (n) { return n + ' ' + plural(n, 'занятие', 'занятия', 'занятий'); },
            none: 'Подходящих занятий не найдено.',
            reset: 'Сбросить все фильтры',
            pickedLabel: 'Подборка по ссылке:',
            showAll: 'Показать всё расписание',
            pickMissing: 'Некоторых занятий из ссылки больше нет в расписании.',
            pickGone: 'Занятий из ссылки больше нет в расписании. Показано всё расписание.',
            stamp: 'Обновлено: ',
            builder: 'Ссылка на выбранные занятия: отметьте карточки и скопируйте ссылку.',
            builderCount: function (n) { return 'выбрано: ' + n; },
            copy: 'Скопировать ссылку',
            copied: 'Скопировано ✓',
            open: 'Открыть',
            empty: 'Очистить выбор'
        }
    };

    // Words a family may type for a subject: Russian names, other spellings.
    var SYNONYMS = [
        [/ (kunst|malen|studio)/, 'изо рисование живопись искусство художественная'],
        [/ tanz/, 'танцы танец хореография'],
        [/ schach/, 'шахматы'],
        [/ gitarre/, 'гитара'],
        [/ theater/, 'театр театральная'],
        [/ (mathe|soroban|abacus)/, 'mathematik математика ментальная арифметика соробан абакус'],
        [/ (englisch|english)/, 'englisch english английский'],
        [/ deutsch/, 'немецкий'],
        [/ (russisch|russish)/, 'русский'],
        [/ (ukrainisch|ukr)/, 'украинский'],
        [/ (musik|mus)\b/, 'музыка'],
        [/ orchester/, 'оркестр музыка'],
        [/ (log|logori|logorhy)/, 'logorhythmik logopädie логоритмика логопед'],
        [/ baby/, 'малыши мама и малыш kleinkinder'],
        [/vorschul/, 'дошкольники']
    ];

    function qsa(selector, root) { return Array.prototype.slice.call((root || document).querySelectorAll(selector)); }
    function toInt(value) { var n = parseInt(value, 10); return isNaN(n) ? null : n; }
    function norm(text) {
        return String(text || '').toLowerCase().replace(/ß/g, 'ss').normalize('NFD')
            .replace(/[̀-ͯ]/g, '').replace(/\s+/g, ' ').trim();
    }
    // The words of a text, led by a space: as written and split at punctuation ("7-8j" and "8j").
    function words(text) {
        var raw = norm(text);
        return ' ' + raw + ' ' + raw.replace(/[.,;!?()\[\]\/+·_–—\-"'„“«»]+/g, ' ').replace(/\s+/g, ' ').trim() + ' ';
    }
    function tokens(query) {
        return norm(query).split(/[\s,;]+/).map(function (token) {
            return token.replace(/^["'„“«»(]+|["'„“«»)]+$/g, '');
        }).filter(Boolean);
    }
    function storage(value) {
        try {
            if (value === undefined) return window.localStorage.getItem(STORE);
            window.localStorage.setItem(STORE, value);
        } catch (error) { /* private mode: the choice lasts for this page */ }
        return null;
    }
    function make(tag, attributes, children) {
        var node = document.createElement(tag);
        Object.keys(attributes || {}).forEach(function (name) {
            if (name === 'text') node.textContent = attributes[name];
            else if (name === 'html') node.innerHTML = attributes[name];
            else node.setAttribute(name, attributes[name]);
        });
        (children || []).forEach(function (child) { if (child) node.appendChild(child); });
        return node;
    }

    var params = new URLSearchParams(window.location.search);
    var root = document.documentElement;
    var mount = document.getElementById('sp-controls');
    var title = document.querySelector('h1[data-i18n="title"]');

    function readSubjects() {
        var subjects = {}, node = document.getElementById('trial-intake-catalog');
        try {
            JSON.parse(node.textContent).lessons.forEach(function (lesson) { subjects[lesson.id] = lesson.subject; });
        } catch (error) { /* no catalog: the card text is enough */ }
        return subjects;
    }

    // The text of a card for the search, without the language line of the theatre groups:
    // "russisch" finds the Russian lessons only.
    function cardText(node) {
        var copy = node.cloneNode(true);
        qsa('.lesson-language', copy).forEach(function (line) { line.parentNode.removeChild(line); });
        return copy.textContent;
    }

    var subjects = readSubjects();
    var cards = qsa('.lesson-block').map(function (node) {
        var column = node.closest('.day-column');
        var header = column && column.querySelector('.day-header');
        var day = node.getAttribute('data-day') || (header && header.getAttribute('data-day')) || '';
        var id = node.getAttribute('data-lesson-id') || '';
        var planned = node.hasAttribute('data-planned'), closed = node.hasAttribute('data-closed');
        var extra = [node.getAttribute('data-group'), subjects[id], day, (DAYS[day] || []).join(' ')];
        if (planned) extra.push('neu neue gruppe planung новая группа набор');
        if (closed) extra.push('belegt укомплектована');
        var hay = words(cardText(node) + ' ' + extra.join(' '));
        var more = SYNONYMS.filter(function (rule) { return rule[0].test(hay); }).map(function (rule) { return rule[1]; });
        if (more.length) hay += words(more.join(' ')).slice(1);
        return {
            node: node, column: column, id: id, day: day, planned: planned, hay: hay,
            min: toInt(node.getAttribute('data-age-min')), max: toInt(node.getAttribute('data-age-max'))
        };
    });
    var plannedCount = cards.filter(function (card) { return card.planned; }).length;

    function parseAge(value) {
        var age = toInt(value);
        return age === null || age < 1 ? null : Math.min(age, MAX_AGE);
    }
    function parsePicks(value) {
        var seen = {}, list = String(value || '').toLowerCase().split(',').map(function (item) { return item.trim(); })
            .filter(function (item) {
                var fresh = /^[0-9a-f]+$/.test(item) && item.length >= MIN_PICK && item.length <= 64 && !seen[item];
                seen[item] = true;
                return fresh;
            });
        return list.length ? list : null;
    }
    function initialLanguage() {
        var asked = (params.get('lang') || '').toLowerCase();
        if (asked === 'de' || asked === 'ru') return [asked, true];
        var stored = storage();
        if (stored === 'de' || stored === 'ru') return [stored, false];
        var first = ((navigator.languages && navigator.languages[0]) || navigator.language || '').toLowerCase();
        return [/^(ru|be)\b/.test(first) ? 'ru' : 'de', false];
    }

    var language = initialLanguage();
    var state = {
        lang: language[0], langInUrl: language[1],
        q: params.get('q') || '', age: parseAge(params.get('age')), onlyNew: params.get('new') === '1',
        picks: parsePicks(params.get('lessons')), missing: false, notice: '',
        builder: params.has('builder'), chosen: {}
    };

    function cardInPicks(card, picks) {
        return !!card.id && picks.some(function (pick) { return card.id.indexOf(pick) === 0; });
    }
    if (state.picks) {
        var found = state.picks.filter(function (pick) {
            return cards.some(function (card) { return cardInPicks(card, [pick]); });
        });
        if (state.builder) {
            cards.forEach(function (card) { if (cardInPicks(card, found)) state.chosen[card.id] = true; });
            state.picks = null;
        } else if (!found.length) {
            state.picks = null;
            state.notice = 'pickGone';
        } else {
            state.missing = found.length < state.picks.length;
            state.picks = found;
            state.q = '';
            state.age = null;
            state.onlyNew = false;
        }
    }

    function t(key) { return T[state.lang][key]; }
    function active() { return !!(state.picks || state.q.trim() || state.age !== null || state.onlyNew); }
    function ageFits(card) {
        if (state.age === null) return true;
        if (card.min === null) return state.age > TODDLER_MAX;
        return card.min <= state.age && (card.max === null || state.age <= card.max);
    }
    function shown(card, list) {
        if (state.picks) return cardInPicks(card, state.picks);
        if (state.onlyNew && !card.planned) return false;
        if (!ageFits(card)) return false;
        return list.every(function (token) { return card.hay.indexOf(' ' + token) !== -1; });
    }

    // --- Controls --------------------------------------------------------------------------
    var ui = {};
    function build() {
        ui.langButtons = ['de', 'ru'].map(function (code) {
            var button = make('button', { type: 'button', 'data-lang': code, text: code.toUpperCase() });
            button.addEventListener('click', function () { setLanguage(code, true); });
            return button;
        });
        ui.lang = make('div', { 'class': 'sp-lang', role: 'group' }, ui.langButtons);

        ui.input = make('input', { type: 'search', id: 'sp-q', autocomplete: 'off', spellcheck: 'false', enterkeyhint: 'search' });
        ui.input.value = state.q;
        ui.input.addEventListener('input', function () {
            state.q = ui.input.value;
            leavePicks();
            render();
        });
        ui.clear = make('button', { type: 'button', 'class': 'sp-clear', text: '×' });
        ui.clear.addEventListener('click', function () {
            ui.input.value = state.q = '';
            render();
            ui.input.focus();
        });
        var icon = make('span', { html: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" ' +
            'stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/><path d="M20 20l-4.8-4.8"/></svg>' });
        var row = make('div', { 'class': 'sp-row' }, [make('div', { 'class': 'sp-search' }, [icon.firstChild, ui.input, ui.clear])]);
        if (plannedCount) {
            ui.newLabel = make('span');
            ui.newButton = make('button', { type: 'button', 'class': 'sp-new' },
                [make('span', { 'class': 'sp-spark', 'aria-hidden': 'true' }), ui.newLabel,
                    make('span', { 'class': 'sp-num', text: String(plannedCount) })]);
            ui.newButton.addEventListener('click', function () {
                state.onlyNew = !state.onlyNew;
                leavePicks();
                render();
            });
            row.appendChild(ui.newButton);
        }

        ui.chips = [null];
        for (var age = 1; age <= MAX_AGE; age++) ui.chips.push(age);
        ui.chips = ui.chips.map(function (value) {
            var chip = make('button', { type: 'button', 'class': 'sp-chip', text: value === null ? '' : (value === MAX_AGE ? '18+' : String(value)) });
            chip.addEventListener('click', function () {
                state.age = value === null || state.age === value ? null : value;
                leavePicks();
                render();
            });
            return { node: chip, value: value };
        });
        ui.ageLabel = make('span', { 'class': 'sp-label', id: 'sp-age-label' });
        var chipBox = make('div', { 'class': 'sp-chips', role: 'group', 'aria-labelledby': 'sp-age-label' },
            ui.chips.map(function (chip) { return chip.node; }));
        ui.banner = make('div', { 'class': 'sp-banner sp-hidden' });
        ui.status = make('div', { 'class': 'sp-status sp-hidden', role: 'status', 'aria-live': 'polite' });

        [ui.lang, row, make('div', { 'class': 'sp-age' }, [ui.ageLabel, chipBox]), ui.banner, ui.status]
            .forEach(function (node) { mount.appendChild(node); });
        if (state.builder) buildBuilder();
    }

    function leavePicks() {
        state.picks = null;
        state.missing = false;
        state.notice = '';
    }
    function showAll() {
        leavePicks();
        state.q = ui.input.value = '';
        state.age = null;
        state.onlyNew = false;
        render();
    }

    function renderBanner() {
        var banner = ui.banner;
        banner.textContent = '';
        banner.className = 'sp-banner';
        if (state.picks) {
            var count = cards.filter(function (card) { return cardInPicks(card, state.picks); }).length;
            var text = make('div', {}, [make('strong', { text: t('pickedLabel') }), document.createTextNode(' ' + T[state.lang].count(count))]);
            if (state.missing) text.appendChild(make('small', { text: t('pickMissing') }));
            var all = make('button', { type: 'button', 'class': 'sp-all', text: t('showAll') });
            all.addEventListener('click', showAll);
            banner.appendChild(text);
            banner.appendChild(all);
        } else if (state.notice) {
            banner.className = 'sp-banner sp-notice';
            banner.appendChild(make('div', { text: t(state.notice) }));
        } else {
            banner.className = 'sp-banner sp-hidden';
        }
    }

    function renderStatus(count) {
        var status = ui.status;
        status.textContent = '';
        if (state.picks || !active()) {
            status.className = 'sp-status sp-hidden';
            return;
        }
        status.className = count ? 'sp-status' : 'sp-status sp-empty';
        status.appendChild(document.createTextNode((count ? T[state.lang].count(count) : t('none')) + ' · '));
        var reset = make('button', { type: 'button', 'class': 'sp-reset', text: t('reset') });
        reset.addEventListener('click', showAll);
        status.appendChild(reset);
    }

    function renderControls() {
        ui.lang.setAttribute('aria-label', T.de.language + ' / ' + T.ru.language);
        ui.langButtons.forEach(function (button) {
            button.setAttribute('aria-pressed', String(button.getAttribute('data-lang') === state.lang));
        });
        ui.input.placeholder = t('searchPh');
        ui.input.setAttribute('aria-label', t('search'));
        ui.clear.setAttribute('aria-label', t('clear'));
        ui.clear.classList.toggle('sp-hidden', !state.q);
        if (ui.newButton) {
            ui.newLabel.textContent = t('newGroups');
            ui.newButton.title = t('newTitle');
            ui.newButton.setAttribute('aria-pressed', String(state.onlyNew));
        }
        ui.ageLabel.textContent = t('age');
        ui.chips.forEach(function (chip) {
            if (chip.value === null) chip.node.textContent = t('all');
            else chip.node.title = T[state.lang].ageTitle(chip.value);
            chip.node.setAttribute('aria-pressed', String(state.age === chip.value));
        });
    }

    // Day headers in the language; "(1/2)" of a split day only while both parts are on screen.
    function renderHeaders(filtered) {
        var parts = {};
        qsa('.day-column').forEach(function (column) {
            var header = column.querySelector('.day-header[data-day]');
            if (header && !column.classList.contains('sp-hidden')) parts[header.getAttribute('data-day')] = (parts[header.getAttribute('data-day')] || 0) + 1;
        });
        qsa('.day-header[data-day]').forEach(function (header) {
            var day = header.getAttribute('data-day'), part = header.getAttribute('data-day-part');
            var name = (DAYS[day] || [day, day])[state.lang === 'ru' ? 1 : 0];
            header.textContent = part && (!filtered || parts[day] > 1) ? name + ' (' + part + ')' : name;
        });
    }

    function syncUrl() {
        var parts = [];
        if (state.langInUrl) parts.push('lang=' + state.lang);
        if (state.picks) parts.push('lessons=' + state.picks.join(','));
        else {
            if (state.q.trim()) parts.push('q=' + encodeURIComponent(state.q.trim()).replace(/%20/g, '+'));
            if (state.age !== null) parts.push('age=' + state.age);
            if (state.onlyNew) parts.push('new=1');
        }
        if (state.builder) parts.push('builder=1');
        try {
            window.history.replaceState(null, '', window.location.pathname + (parts.length ? '?' + parts.join('&') : '') + window.location.hash);
        } catch (error) { /* a page without history: the filters still work */ }
    }

    function render() {
        var list = tokens(state.q), count = 0, filtered = active();
        cards.forEach(function (card) {
            var visible = shown(card, list);
            card.node.classList.toggle('sp-hidden', !visible);
            if (visible) count++;
        });
        qsa('.day-column').forEach(function (column) {
            column.classList.toggle('sp-hidden', filtered && !column.querySelector('.lesson-block:not(.sp-hidden)'));
        });
        document.body.classList.toggle('sp-filtered', filtered);
        renderHeaders(filtered);
        renderControls();
        renderBanner();
        renderStatus(count);
        if (state.builder) renderBuilder();
        syncUrl();
    }

    function setLanguage(code, chosen) {
        state.lang = code;
        if (chosen) {
            state.langInUrl = true;
            storage(code);
        }
        root.lang = code;
        root.setAttribute('data-lang', code);
        qsa('[data-i18n]').forEach(function (node) {
            var text = T[code][node.getAttribute('data-i18n')];
            if (typeof text === 'string') node.textContent = text;
        });
        qsa('.lesson-age[data-age-from]').forEach(function (node) {
            node.textContent = '· ' + T[code].ageFrom(toInt(node.getAttribute('data-age-from')));
        });
        qsa('.footer[data-stamp]').forEach(function (node) { node.textContent = t('stamp') + node.getAttribute('data-stamp'); });
        if (title) document.title = t('title');
        render();
    }

    // --- Builder of a link to chosen cards (?builder=1) ------------------------------------
    function linkIds() {
        return Object.keys(state.chosen).map(function (id) {
            var length = LINK_PICK;
            while (length < id.length && cards.some(function (card) {
                return card.id && card.id !== id && card.id.indexOf(id.slice(0, length)) === 0;
            })) length += 2;
            return id.slice(0, length);
        });
    }
    function builtLink() {
        var ids = linkIds();
        if (!ids.length) return '';
        var base = window.location.href.split('#')[0].split('?')[0];
        return base + '?lessons=' + ids.join(',') + '&lang=' + state.lang;
    }
    function buildBuilder() {
        document.body.classList.add('sp-builder');
        ui.barText = make('div', { 'class': 'sp-bar-text' });
        ui.barUrl = make('input', { type: 'text', readonly: 'readonly' });
        ui.copy = make('button', { type: 'button', 'class': 'sp-primary' });
        ui.open = make('button', { type: 'button' });
        ui.empty = make('button', { type: 'button' });
        ui.copy.addEventListener('click', function () {
            var url = builtLink();
            var done = function () {
                ui.copy.textContent = t('copied');
                window.setTimeout(renderBuilder, 1600);
            };
            if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(done, fallback);
            else fallback();
            function fallback() {
                ui.barUrl.select();
                try { if (document.execCommand('copy')) done(); } catch (error) { /* the address stays selected */ }
            }
        });
        ui.open.addEventListener('click', function () { window.open(builtLink(), '_blank', 'noopener'); });
        ui.empty.addEventListener('click', function () {
            state.chosen = {};
            renderBuilder();
        });
        document.body.appendChild(make('div', { 'class': 'sp-bar' }, [ui.barText, ui.barUrl, ui.copy, ui.open, ui.empty]));
        document.addEventListener('click', function (event) {
            var node = event.target.closest && event.target.closest('.lesson-block[data-lesson-id]');
            if (!node) return;
            event.preventDefault();
            var id = node.getAttribute('data-lesson-id');
            if (state.chosen[id]) delete state.chosen[id];
            else state.chosen[id] = true;
            renderBuilder();
        }, true);
    }
    function renderBuilder() {
        var count = Object.keys(state.chosen).length, url = builtLink();
        cards.forEach(function (card) { card.node.classList.toggle('sp-picked', !!state.chosen[card.id]); });
        ui.barText.textContent = t('builder') + ' ' + T[state.lang].builderCount(count);
        ui.barUrl.value = url;
        ui.copy.textContent = t('copy');
        ui.open.textContent = t('open');
        ui.empty.textContent = t('empty');
        [ui.copy, ui.open, ui.empty].forEach(function (button) { button.disabled = !count; });
    }

    if (!mount) return;
    build();
    setLanguage(state.lang, false);
    var pressed = ui.chips.filter(function (chip) { return chip.value !== null && chip.value === state.age; })[0];
    if (pressed && pressed.node.parentNode.scrollWidth > pressed.node.parentNode.clientWidth) {
        pressed.node.parentNode.scrollLeft = pressed.node.offsetLeft - pressed.node.parentNode.clientWidth / 2;
    }
}());
