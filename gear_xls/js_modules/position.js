// Модуль для позиционирования элементов расписания

// Убеждаемся, что daysOrder определена
if (typeof window.daysOrder === 'undefined') {
    window.daysOrder = ['Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa', 'So'];
}

// Returns start row derived from time text in block content, or null on failure.
// Uses the LAST match to avoid false positives from subject/teacher text that looks like a time.
function deriveStartRowFromBlock(block, table) {
    var text = block.textContent || '';
    var all = text.match(/\d{1,2}:\d{2}\s*[-\u2013]\s*\d{1,2}:\d{2}/g);
    if (!all) { console.warn('deriveStartRowFromBlock: no time found in block text'); return null; }
    var last = all[all.length - 1].match(/^(\d{1,2}):(\d{2})/);
    if (!last) { return null; }
    var startMinutes = parseInt(last[1], 10) * 60 + parseInt(last[2], 10);
    var gStart = (typeof gridStart !== 'undefined') ? gridStart : 9 * 60;
    var tInterval = (typeof timeInterval !== 'undefined') ? timeInterval : 5;
    var row = Math.floor((startMinutes - gStart) / tInterval);
    if (isNaN(row) || row < 0) { console.warn('deriveStartRowFromBlock: invalid row', row); return null; }
    return String(row);
}

// Returns row span derived from time text in block content, or null on failure.
// Uses the LAST match to avoid false positives from subject/teacher text that looks like a time.
function deriveRowSpanFromBlock(block) {
    var text = block.textContent || '';
    var all = text.match(/(\d{1,2}):(\d{2})\s*[-\u2013]\s*(\d{1,2}):(\d{2})/g);
    if (!all) { console.warn('deriveRowSpanFromBlock: no time range found in block text'); return null; }
    var m = all[all.length - 1].match(/^(\d{1,2}):(\d{2})\s*[-\u2013]\s*(\d{1,2}):(\d{2})$/);
    if (!m) { return null; }
    var startMin = parseInt(m[1], 10) * 60 + parseInt(m[2], 10);
    var endMin   = parseInt(m[3], 10) * 60 + parseInt(m[4], 10);
    var tInterval = (typeof timeInterval !== 'undefined') ? timeInterval : 5;
    var span = Math.floor((endMin - startMin) / tInterval);
    if (isNaN(span) || span <= 0) { console.warn('deriveRowSpanFromBlock: invalid span', span); return null; }
    return String(span);
}

// Модифицированная функция обновления позиций activity-block
function updateActivityPositions() {
    document.querySelectorAll('.schedule-container').forEach(function(container) {
        var table = container.querySelector('.schedule-grid');
        if (!table) return;

        var containerRect = container.getBoundingClientRect();
        var containerStyle = window.getComputedStyle(container);
        var borderLeft = parseFloat(containerStyle.borderLeftWidth) || 0;
        var borderTop = parseFloat(containerStyle.borderTopWidth) || 0;

        // Find the maximum data-row value present in this table (for boundary clamping)
        var allDataCells = table.querySelectorAll('td[data-row]');
        var maxRow = 0;
        allDataCells.forEach(function(cell) {
            var r = parseInt(cell.getAttribute('data-row'), 10);
            if (!isNaN(r) && r > maxRow) maxRow = r;
        });

        container.querySelectorAll('.activity-block').forEach(function(block) {
            var day = block.getAttribute('data-day');
            var col = block.getAttribute('data-col-index');
            var startRow = block.getAttribute('data-start-row');
            var rowSpan = block.getAttribute('data-row-span');

            // Backward-compat fallback: if data-start-row is missing, derive from time text
            if (startRow === null || startRow === '') {
                startRow = deriveStartRowFromBlock(block, table);
                if (startRow === null) return; // cannot position
                block.setAttribute('data-start-row', startRow);
            }
            if (rowSpan === null || rowSpan === '') {
                rowSpan = deriveRowSpanFromBlock(block);
                if (rowSpan === null) return;
                block.setAttribute('data-row-span', rowSpan);
            }

            startRow = parseInt(startRow, 10);
            rowSpan = parseInt(rowSpan, 10);
            col = parseInt(col, 10);

            // Find anchor cell
            var startCell = table.querySelector(
                'td.day-' + day + '[data-col="' + col + '"][data-row="' + startRow + '"]'
            );
            if (!startCell) {
                console.warn('updateActivityPositions: anchor cell not found for block', day, col, startRow);
                return;
            }

            var startCellRect = startCell.getBoundingClientRect();

            // Find end boundary cell (the cell AT startRow + rowSpan)
            var endRow = startRow + rowSpan;
            var endCell = table.querySelector(
                'td.day-' + day + '[data-col="' + col + '"][data-row="' + endRow + '"]'
            );
            var endCellTop;
            if (endCell) {
                endCellTop = endCell.getBoundingClientRect().top;
            } else {
                // Block extends to or past the last row - use bottom of last available cell
                var lastCell = table.querySelector(
                    'td.day-' + day + '[data-col="' + col + '"][data-row="' + maxRow + '"]'
                );
                endCellTop = lastCell
                    ? lastCell.getBoundingClientRect().bottom
                    : startCellRect.bottom;
            }

            // Convert viewport-relative coordinates to container-relative (position:absolute origin)
            var left = startCellRect.left - containerRect.left - borderLeft + container.scrollLeft;
            var top = startCellRect.top - containerRect.top - borderTop + container.scrollTop;
            var width = startCellRect.width;
            var height = endCellTop - startCellRect.top;

            block.style.left = left + 'px';
            block.style.top = top + 'px';
            block.style.width = width + 'px';
            block.style.height = height + 'px';
        });
    });
}

// Делаем функцию глобально доступной
window.updateActivityPositions = updateActivityPositions;
