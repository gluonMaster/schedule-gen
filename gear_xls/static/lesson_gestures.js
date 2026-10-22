(function () {
  "use strict";

  // One path of drag and resize for every lesson the role may change, group lessons of the
  // admin included. GridSnapService places the block while it is dragged, BlockDropService
  // settles it in its cell and block_resize.js changes its rows; at the end of the gesture
  // only the changed fields (day, building, room, start_time, end_time) are saved with
  // PATCH. The block shows the gesture at once and is drawn again from the answer.

  var DRAG_DELAY_MS = 200; // a double click opens the dialog instead of starting a drag

  var pending = null;
  var drag = null;
  var resize = null;
  var compactPaused = {};

  function store() {
    return window.SchedGenStore;
  }

  function authUi() {
    return window.SchedGenAuthUI;
  }

  function lessonEdit() {
    return window.SchedGenLessonEdit;
  }

  function closestBlock(event) {
    return event.target && event.target.closest ? event.target.closest(".activity-block") : null;
  }

  function canChange(block) {
    var auth = authUi();

    return !!(
      block &&
      block.getAttribute("data-block-id") &&
      auth &&
      auth.isEditMode() &&
      auth.canMutateBlock(auth.currentRole(), block)
    );
  }

  function busy() {
    return !!(window.editDialogOpen || window.isResizing || document.body.classList.contains("delete-mode"));
  }

  function pauseCompactRows(reason) {
    var rows = window.ScheduleCompactRows;

    if (!compactPaused[reason] && rows && typeof rows.pauseForInteraction === "function") {
      rows.pauseForInteraction(reason);
      compactPaused[reason] = true;
    }
  }

  function resumeCompactRows(reason) {
    var rows = window.ScheduleCompactRows;

    if (compactPaused[reason] && rows && typeof rows.resumeAfterInteraction === "function") {
      rows.resumeAfterInteraction(reason, { refresh: true });
    }
    compactPaused[reason] = false;
  }

  // --- Time of the grid rows -----------------------------------------------------------

  function grid() {
    return {
      start: typeof window.gridStart === "number" ? window.gridStart : 9 * 60,
      step: typeof window.timeInterval === "number" ? window.timeInterval : 5,
    };
  }

  function minutes(clock) {
    var match = /^(\d{1,2}):(\d{2})$/.exec(String(clock || ""));
    return match ? parseInt(match[1], 10) * 60 + parseInt(match[2], 10) : NaN;
  }

  function clock(total) {
    var hours = Math.floor(total / 60);
    var rest = total % 60;
    return (hours < 10 ? "0" : "") + hours + ":" + (rest < 10 ? "0" : "") + rest;
  }

  function lessonRows(lesson) {
    return window.SchedGenLessonRender.rows(lesson);
  }

  // Room of the column the block stands in after the drop.
  function columnRoom(block, day) {
    var container = block.closest(".schedule-container");
    var col = block.getAttribute("data-col-index");
    var headers = container ? container.querySelectorAll(".schedule-grid thead th.day-" + day) : [];

    for (var i = 0; i < headers.length; i += 1) {
      if (headers[i].getAttribute("data-col") === col) {
        return (headers[i].getAttribute("data-room") || "").trim();
      }
    }
    return "";
  }

  // A move keeps the exact duration; the start changes only when the row changed, so a
  // start between the grid lines survives a move to another room or day.
  function moveChanges(lesson, block) {
    var container = block.closest(".schedule-container");
    var building = container ? container.getAttribute("data-building") : lesson.building;
    var day = block.getAttribute("data-day") || lesson.day;
    var room = columnRoom(block, day);
    var startRow = parseInt(block.getAttribute("data-start-row"), 10);
    var start = minutes(lesson.start_time);
    var end = minutes(lesson.end_time);
    var newStart = startRow === lessonRows(lesson).startRow || isNaN(startRow) ? start : grid().start + startRow * grid().step;
    var changes = {};

    if (building && building !== lesson.building) changes.building = building;
    if (day !== lesson.day) changes.day = day;
    if (room && room !== lesson.room) changes.room = room;
    if (newStart !== start) {
      changes.start_time = clock(newStart);
      changes.end_time = clock(newStart + end - start);
    }
    return changes;
  }

  // A resize moves the end to the grid line under the bottom edge of the block.
  function resizeChanges(lesson, block) {
    var rows = lessonRows(lesson);
    var span = parseInt(block.getAttribute("data-row-span"), 10);
    var end;

    if (isNaN(span) || span === rows.rowSpan) return {};
    end = clock(grid().start + (rows.startRow + span) * grid().step);
    return end === lesson.end_time ? {} : { end_time: end };
  }

  // Saves the gesture, or draws the stored record again when nothing changed. The lesson
  // stays held until the answer, so the feed cannot move it in between.
  function finishGesture(id, version, changes, action) {
    var release = function () {
      store().releaseLesson(id);
    };

    if (!Object.keys(changes).length) {
      store().redraw(id);
      release();
      return Promise.resolve(null);
    }
    return store()
      .patchLesson(id, changes, version)
      .then(function (result) {
        var edit = lessonEdit();
        if (edit) edit.reportWrite(result, action);
        return result;
      })
      .then(
        function (result) {
          release();
          return result;
        },
        function (error) {
          release();
          console.error("Gesture save failed:", error);
          return null;
        }
      );
  }

  // --- Drag ----------------------------------------------------------------------------

  function clearPending() {
    if (pending) clearTimeout(pending.timer);
    pending = null;
  }

  function onMouseDown(event) {
    var block = closestBlock(event);
    var x = event.clientX;
    var y = event.clientY;

    if (!block || event.button !== 0 || busy() || !canChange(block)) return;
    clearPending();
    pending = {
      block: block,
      timer: setTimeout(function () {
        beginDrag(block, x, y);
      }, DRAG_DELAY_MS),
    };
    event.preventDefault(); // no text selection while dragging
  }

  // Half the size of the cell the block starts in: GridSnapService takes the cell whose
  // centre is closest to the point it gets, so it gets the centre of the block's first
  // cell. The top left corner itself is as far from the cell to the left (and the row
  // above) as from its own, and a straight move down could land in the next column.
  function cellHalf(block) {
    var cell = block.parentElement.querySelector(
      "td.day-" + block.getAttribute("data-day") +
        '[data-col="' + block.getAttribute("data-col-index") + '"][data-row="' + block.getAttribute("data-start-row") + '"]'
    );
    var rect = cell ? cell.getBoundingClientRect() : { width: 0, height: 0 };
    return { x: rect.width / 2, y: rect.height / 2 };
  }

  function beginDrag(block, x, y) {
    var id = block.getAttribute("data-block-id");
    var lesson = store().getLesson(id);
    var rect;

    pending = null;
    if (!lesson || !block.parentElement || busy() || !canChange(block)) return;
    rect = block.getBoundingClientRect();
    drag = {
      block: block,
      id: id,
      version: lesson.version,
      offsetX: x - rect.left,
      offsetY: y - rect.top,
      left: parseFloat(block.style.left) || 0,
      top: parseFloat(block.style.top) || 0,
      half: cellHalf(block),
      moved: false,
    };
    store().holdLesson(id);
    pauseCompactRows("drag");
    block.style.opacity = "0.7";
  }

  function onMouseMove(event) {
    var container;
    var rect;
    var left;
    var top;
    var snapped;

    if (!drag) return;
    container = drag.block.parentElement;
    rect = container.getBoundingClientRect();
    left = event.clientX - rect.left - drag.offsetX + container.scrollLeft;
    top = event.clientY - rect.top - drag.offsetY + container.scrollTop;
    if (window.GridSnapService) {
      snapped = window.GridSnapService.snapToGrid(left + drag.half.x, top + drag.half.y, drag.block);
      left = snapped.left;
      top = snapped.top;
    }
    drag.moved = drag.moved || Math.abs(left - drag.left) > 1 || Math.abs(top - drag.top) > 1;
    drag.block.style.left = left + "px";
    drag.block.style.top = top + "px";
    event.preventDefault();
  }

  function onMouseUp() {
    var done = drag;
    var lesson;

    clearPending();
    if (!done) return;
    drag = null;
    done.block.style.opacity = "1";
    try {
      lesson = store().getLesson(done.id);
      if (!done.moved || !lesson) {
        finishGesture(done.id, done.version, {}, "move");
        return;
      }
      if (window.BlockDropService) {
        window.BlockDropService.processBlockDrop(done.block);
      }
      finishGesture(done.id, done.version, moveChanges(lesson, done.block), "move");
    } finally {
      resumeCompactRows("drag");
    }
  }

  // The gesture ends without saving: the block returns to its stored record.
  function cancelDrag() {
    var done = drag;

    clearPending();
    if (!done) return;
    drag = null;
    done.block.style.opacity = "1";
    store().redraw(done.id);
    store().releaseLesson(done.id);
    resumeCompactRows("drag");
  }

  function onDoubleClick(event) {
    var block = closestBlock(event);
    var auth = authUi();

    if (!block) return;
    cancelDrag();
    if (!auth || !auth.isEditMode() || document.body.classList.contains("delete-mode") || window.editDialogOpen) return;
    if (!canChange(block) || typeof window.openEditDialog !== "function") return;
    event.preventDefault();
    event.stopPropagation();
    window.openEditDialog(block, block.style.left, block.style.top, block.getAttribute("data-building"));
  }

  // --- Resize (block_resize.js reports its start and end) --------------------------------

  function resizeStarted(block) {
    var id = block.getAttribute("data-block-id");
    var lesson = store().getLesson(id);

    clearPending();
    if (!lesson) return;
    resize = { id: id, version: lesson.version };
    store().holdLesson(id);
  }

  function resizeEnded(block) {
    var done = resize;
    var lesson;

    resize = null;
    if (!done) return;
    lesson = store().getLesson(done.id);
    finishGesture(done.id, done.version, lesson ? resizeChanges(lesson, block) : {}, "resize");
  }

  function init() {
    document.addEventListener("mousedown", onMouseDown);
    document.addEventListener("mousemove", onMouseMove);
    document.addEventListener("mouseup", onMouseUp);
    document.addEventListener("dblclick", onDoubleClick);
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape") cancelDrag();
    });
    // A schedule replaced as a whole ends the gesture; the new data are drawn anew.
    document.addEventListener("schedgen:before-reload", cancelDrag);
  }

  window.SchedGenGestures = {
    isDragging: function () {
      return drag !== null;
    },
    resizeStarted: resizeStarted,
    resizeEnded: resizeEnded,
    moveChanges: moveChanges,
    resizeChanges: resizeChanges,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
