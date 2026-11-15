// The dictionary of the editor pages for the Node smokes: window.SCHEDGEN_I18N of one language
// (as gear_xls/i18n.py puts it on a page, server answers excepted) and static/i18n.js, with the
// aliases t / tHtml the embedded modules get from gear_xls/html_javascript.py.
'use strict';
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const root = path.resolve(__dirname, '..');
const dictionaryDir = path.join(root, 'gear_xls', 'i18n');

function pageTexts(lang = 'ru') {
    const texts = {};
    for (const file of fs.readdirSync(dictionaryDir).filter(name => name.endsWith('.json')).sort()) {
        const entries = JSON.parse(fs.readFileSync(path.join(dictionaryDir, file), 'utf8'));
        for (const [key, entry] of Object.entries(entries)) {
            if (!key.startsWith('api.')) texts[key] = entry[lang];
        }
    }
    return texts;
}

// Call after context.window = context and before loading the page modules.
function installI18n(context, lang = 'ru') {
    context.SCHEDGEN_I18N = { lang, texts: pageTexts(lang) };
    const file = path.join(root, 'gear_xls', 'static', 'i18n.js');
    vm.runInContext(fs.readFileSync(file, 'utf8'), context, { filename: 'static/i18n.js' });
    context.t = context.SchedGenI18n.t;
    context.tHtml = context.SchedGenI18n.html;
    return context.SchedGenI18n;
}

module.exports = { installI18n, pageTexts };
