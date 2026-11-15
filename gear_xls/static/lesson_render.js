(function () {
  "use strict";

  // One renderer for the lessons of every type, from the records of /api/schedule and the
  // change feed. It sets the attributes read by position.js, schedule_search_ui.js,
  // compact_rows.js, rooms_schedule_focus.js, cell_hover_hint.js, lesson_type_filter.js
  // and trial_ui.js; the block shows five lines plus the dates of trial, rental and project
  // bookings. A booking also gets its project, the label and the comment mark as attributes;
  // static/project_ui.js shows them with CSS, so the five lines stay as they are.

  var LESSON_TYPES = ["group", "individual", "nachhilfe", "trial", "rental", "project"];
  var NEUTRAL_PROJECT_COLOR = "#78909c";
  var DEFAULT_COLORS = { nachhilfe: "#D8F0FF", trial: "#E8F5E9" };
  var DEFAULT_COLOR = "#FFF1BF";

  function clockMinutes(value) {
    var match = /^(\d{1,2}):(\d{2})$/.exec(String(value || "").trim());
    return match ? parseInt(match[1], 10) * 60 + parseInt(match[2], 10) : NaN;
  }

  function numberSetting(name, fallback) {
    return typeof window[name] === "number" ? window[name] : fallback;
  }

  function gridBounds() {
    return {
      start: numberSetting("gridStart", 9 * 60),
      end: numberSetting("gridEnd", 20 * 60),
      step: numberSetting("timeInterval", 5),
    };
  }

  function lessonType(lesson) {
    return LESSON_TYPES.indexOf(lesson.lesson_type) !== -1 ? lesson.lesson_type : "group";
  }

  // Grid rows as the generated page had them: the start row and whole steps of the duration.
  function lessonRows(lesson) {
    var grid = gridBounds();
    var start = clockMinutes(lesson.start_time);
    var end = clockMinutes(lesson.end_time);

    return {
      startRow: Math.floor((start - grid.start) / grid.step),
      rowSpan: Math.max(1, Math.floor((end - start) / grid.step)),
    };
  }

  function fitsGrid(lesson) {
    var grid = gridBounds();
    var start = clockMinutes(lesson.start_time);
    var end = clockMinutes(lesson.end_time);

    return start >= grid.start && end <= grid.end && end > start;
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(String(value || ""));
    }
    return String(value || "").replace(/["\\]/g, "\\$&");
  }

  function escapeHtml(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function findContainer(building) {
    if (window.BuildingService && typeof window.BuildingService.findScheduleContainerForBuilding === "function") {
      return window.BuildingService.findScheduleContainerForBuilding(building);
    }
    return document.querySelector('.schedule-container[data-building="' + cssEscape(building) + '"]');
  }

  function findColumn(container, day, room) {
    var headers = container.querySelectorAll(".schedule-grid thead th.day-" + day);
    var index;

    for (var i = 0; i < headers.length; i += 1) {
      if ((headers[i].getAttribute("data-room") || "").trim() === room) {
        index = parseInt(headers[i].getAttribute("data-col"), 10);
        return isNaN(index) ? i : index;
      }
    }
    return -1;
  }

  function isDayHidden(day) {
    return !!document.querySelector('.toggle-day-button.active[data-day="' + cssEscape(day) + '"]');
  }

  // Column of the room on that day; a room without a column gets one. -1 without a place.
  function ensureColumn(building, day, room) {
    var container = findContainer(building);
    var index;

    if (!container) {
      return -1;
    }
    index = findColumn(container, day, room);
    if (index >= 0 || typeof window.addColumnIfMissing !== "function") {
      return index;
    }
    index = window.addColumnIfMissing(day, room, building);
    if (index >= 0 && isDayHidden(day)) {
      // A column added to a hidden day stays hidden with the rest of the day.
      container.querySelectorAll("th.day-" + day + ", td.day-" + day).forEach(function (cell) {
        cell.style.display = "none";
      });
    }
    return index;
  }

  // Removes the page column of a room: "removed", "busy" while a block still stands in it
  // (a lesson in work waits for its gesture or dialog) or "absent". A day keeps its last
  // column, as the server gives an empty day one.
  function dropColumn(building, day, room) {
    var container = findContainer(building);
    var col = container ? findColumn(container, day, room) : -1;

    if (col < 0 || typeof window.removeColumn !== "function") return "absent";
    if (container.querySelectorAll(".schedule-grid thead th.day-" + day).length <= 1) return "absent";
    if (container.querySelector('.activity-block[data-day="' + cssEscape(day) + '"][data-col-index="' + col + '"]')) {
      return "busy";
    }
    window.removeColumn(building, day, col);
    return "removed";
  }

  // Room columns the page shows now: [{building, day, room}].
  function pageColumns() {
    var columns = [];

    document.querySelectorAll(".schedule-container[data-building]").forEach(function (container) {
      container.querySelectorAll(".schedule-grid thead th[data-day]").forEach(function (header) {
        columns.push({
          building: container.getAttribute("data-building"),
          day: header.getAttribute("data-day"),
          room: (header.getAttribute("data-room") || "").trim(),
        });
      });
    });
    return columns;
  }

  function formatDate(value) {
    var parts = String(value || "").split("-");
    return parts.length === 3 ? parts[2] + "." + parts[1] + "." + parts[0] : String(value || "");
  }

  function lessonDates(lesson, type) {
    if (type === "trial") return Array.isArray(lesson.trial_dates) ? lesson.trial_dates : [];
    if (type === "rental" || type === "project") return Array.isArray(lesson.rental_dates) ? lesson.rental_dates : [];
    return [];
  }

  // {label, color} of the project of a booking (gear_xls/config/projects.json).
  function projectInfo(key) {
    if (window.SchedGenAuthUI) return window.SchedGenAuthUI.project(key);
    return { label: key || "", color: NEUTRAL_PROJECT_COLOR };
  }

  // The booking's own attributes; its color is the project's (a booking has none).
  function decorateBooking(block, lesson) {
    var info = projectInfo(lesson.project);

    block.setAttribute("data-project", lesson.project || "");
    block.setAttribute("data-project-label", info.label);
    if (lesson.comment) block.setAttribute("data-has-comment", "1");
    block.style.setProperty("--project-color", info.color);
    return window.SchedGenProjectUI ? window.SchedGenProjectUI.fill(info.color) : info.color;
  }

  // Empty teacher and students keep their lines, so the room and the time stay in place.
  function contentLines(lesson, type) {
    var lines = [
      "<strong>" + escapeHtml(lesson.subject) + "</strong>",
      escapeHtml(lesson.teacher),
      escapeHtml(lesson.students),
      escapeHtml(lesson.room),
      escapeHtml((lesson.start_time || "") + "-" + (lesson.end_time || "")),
    ];
    var dates = lessonDates(lesson, type);

    if (dates.length) {
      lines.push("\uD83D\uDCC5 " + escapeHtml(dates.map(formatDate).join(", ")));
    }
    return lines;
  }

  function findLesson(id) {
    return document.querySelector('.activity-block[data-block-id="' + cssEscape(id) + '"]');
  }

  function removeLesson(id) {
    document.querySelectorAll('.activity-block[data-block-id="' + cssEscape(id) + '"]').forEach(function (block) {
      if (block.parentNode) block.parentNode.removeChild(block);
    });
  }

  // Draws (or redraws) the block of a lesson. Null when the lesson has no place on this
  // page: an unknown building or a time outside the grid.
  function renderLesson(lesson) {
    var type = lessonType(lesson);
    var container = findContainer(lesson.building);
    var rows;
    var col;
    var block;
    var dates;

    removeLesson(lesson.id);
    if (!container || !fitsGrid(lesson)) {
      return null;
    }
    col = ensureColumn(lesson.building, lesson.day, lesson.room);
    if (col < 0) {
      return null;
    }
    rows = lessonRows(lesson);

    block = document.createElement("div");
    block.className = "activity-block activity-day-" + lesson.day + " lesson-type-" + type;
    block.setAttribute("data-block-id", lesson.id);
    block.setAttribute("data-version", String(lesson.version));
    block.setAttribute("data-lesson-type", type);
    block.setAttribute("data-building", lesson.building);
    block.setAttribute("data-day", lesson.day);
    block.setAttribute("data-room", lesson.room);
    block.setAttribute("data-col-index", String(col));
    block.setAttribute("data-start-row", String(rows.startRow));
    block.setAttribute("data-row-span", String(rows.rowSpan));
    block.setAttribute("data-start-time", lesson.start_time);
    block.setAttribute("data-end-time", lesson.end_time);
    dates = lessonDates(lesson, type);
    if (type === "trial") block.setAttribute("data-trial-dates", JSON.stringify(dates));
    if (type === "rental" || type === "project") block.setAttribute("data-rental-dates", JSON.stringify(dates));
    block.style.backgroundColor =
      type === "project" ? decorateBooking(block, lesson) : lesson.color || DEFAULT_COLORS[type] || DEFAULT_COLOR;
    block.style.width = "100px";
    if (isDayHidden(lesson.day)) {
      block.style.display = "none";
    }
    block.innerHTML = contentLines(lesson, type).join("<br>");

    container.appendChild(block);
    if (typeof window.applyContrastTextColorToBlock === "function") {
      window.applyContrastTextColorToBlock(block);
    }
    if (type === "trial" && window.TrialUI) {
      window.TrialUI.injectTrialStyles();
      window.TrialUI.refreshTrialBlockAppearance(block);
    }
    if (type === "project" && window.SchedGenProjectUI) {
      window.SchedGenProjectUI.injectStyles();
    }
    return block;
  }

  window.SchedGenLessonRender = {
    render: renderLesson,
    remove: removeLesson,
    find: findLesson,
    fitsGrid: fitsGrid,
    ensureColumn: ensureColumn,
    dropColumn: dropColumn,
    pageColumns: pageColumns,
    findContainer: findContainer,
    rows: lessonRows,
  };
})();
