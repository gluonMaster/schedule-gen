(function () {
  "use strict";

  // Client store of the editor page: the lessons by id, the room columns, the data version
  // and the epoch of the database. The page embeds the snapshot of /api/schedule; changes
  // of all users then arrive from /api/changes and are applied one by one.

  var POLL_MS = 5000;
  var HIDDEN_POLL_MS = 30000;
  var RELOAD_DELAY_MS = 1500;

  var state = {
    epoch: null,
    dataVersion: null,
    lessons: {},
    columns: [],
    conflicts: [],
    ready: false,
  };
  var pollTimer = 0;
  var polling = null;
  var stopped = false;
  var noticeTimer = 0;

  function renderer() {
    return window.SchedGenLessonRender;
  }

  function isEditing() {
    var auth = window.SchedGenAuthUI;
    return !!(auth && typeof auth.isEditMode === "function" && auth.isEditMode());
  }

  function showNotice(message, kind) {
    var note = document.getElementById("schedgen-store-notice");

    if (!note) {
      note = document.createElement("div");
      note.id = "schedgen-store-notice";
      note.style.cssText = [
        "position:fixed", "right:20px", "bottom:20px", "z-index:10020", "max-width:420px",
        "padding:12px 16px", "border-radius:8px", "color:#fff", "font:13px/1.4 sans-serif",
        "box-shadow:0 8px 20px rgba(0,0,0,.2)",
      ].join(";");
      document.body.appendChild(note);
    }
    note.textContent = message;
    note.style.backgroundColor = kind === "warning" ? "#c57f00" : "#546e7a";
    note.style.display = "block";
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(function () {
      note.style.display = "none";
    }, 6000);
  }

  function requestJson(url) {
    return fetch(url, { headers: { Accept: "application/json" }, credentials: "same-origin", cache: "no-store" })
      .then(function (response) {
        if (response.status === 401) {
          sessionExpired();
          return null;
        }
        return response.json().then(
          function (data) {
            return { status: response.status, data: data || {} };
          },
          function () {
            return { status: response.status, data: {} };
          }
        );
      });
  }

  function sessionExpired() {
    stop();
    showNotice("Сессия истекла. Нужно войти снова.", "warning");
    setTimeout(function () {
      window.location.href = "/login";
    }, RELOAD_DELAY_MS);
  }

  // The skeleton of the page (grid hours, buildings) is built by the server; a lesson
  // that has no place in it needs a fresh page instead of a misplaced block.
  function reloadPage(message) {
    stop();
    showNotice(message, "warning");
    setTimeout(function () {
      window.location.reload();
    }, RELOAD_DELAY_MS);
  }

  function lessonsOutsidePage(lessons) {
    var render = renderer();
    return lessons.filter(function (lesson) {
      return !render.fitsGrid(lesson) || !render.findContainer(lesson.building);
    });
  }

  // A room of a lesson or an explicit column that the page does not show yet gets a column.
  function ensureColumns(columns) {
    var render = renderer();
    var before = document.querySelectorAll(".schedule-grid thead th").length;

    (columns || []).forEach(function (column) {
      render.ensureColumn(column.building, column.day, column.room);
    });
    return document.querySelectorAll(".schedule-grid thead th").length !== before;
  }

  function applyCatalog(catalog) {
    var target = window.spiskiData;

    if (!catalog || !target) return;
    // In place: the dialogs keep references to these lists.
    Object.keys(catalog).forEach(function (key) {
      if (!Array.isArray(target[key])) target[key] = [];
      target[key].length = 0;
      Array.prototype.push.apply(target[key], catalog[key] || []);
    });
  }

  function highlightConflicts() {
    var ids = {};

    state.conflicts.forEach(function (conflict) {
      (conflict.ids || []).forEach(function (id) {
        ids[id] = true;
      });
    });
    document.querySelectorAll(".activity-block").forEach(function (block) {
      block.classList.toggle("conflict-block", !!ids[block.getAttribute("data-block-id")]);
    });
  }

  // Positions, the type filter, compact rows, conflicts and search after a change of blocks.
  function refreshLayout() {
    if (typeof window.reapplyLessonTypeFilter === "function") {
      window.reapplyLessonTypeFilter();
    } else if (window.ScheduleCompactRows && typeof window.ScheduleCompactRows.refresh === "function") {
      window.ScheduleCompactRows.refresh();
    } else if (typeof window.updateActivityPositions === "function") {
      window.updateActivityPositions();
    }
    highlightConflicts();
    if (window.ScheduleSearch && typeof window.ScheduleSearch.handleScheduleMutation === "function") {
      window.ScheduleSearch.handleScheduleMutation();
    }
  }

  function applySnapshot(snapshot) {
    var render = renderer();
    var lessons = snapshot.lessons || [];

    document.querySelectorAll(".schedule-container .activity-block").forEach(function (block) {
      if (block.parentNode) block.parentNode.removeChild(block);
    });
    state.epoch = snapshot.epoch;
    state.dataVersion = snapshot.data_version;
    state.lessons = {};
    state.columns = snapshot.columns || [];
    state.conflicts = snapshot.conflicts || [];
    ensureColumns(state.columns);
    lessons.forEach(function (lesson) {
      state.lessons[lesson.id] = lesson;
      if (!render.render(lesson)) {
        console.error("Lesson has no place on the page:", lesson);
      }
    });
    applyCatalog(snapshot.catalog);
    refreshLayout();
  }

  function loadSnapshot() {
    return requestJson("/api/schedule").then(function (result) {
      if (!result) return null;
      if (result.status !== 200 || !result.data.ok) {
        throw new Error(result.data.error || "Не удалось загрузить расписание.");
      }
      return result.data;
    });
  }

  function reloadData() {
    return loadSnapshot().then(function (snapshot) {
      if (!snapshot) return;
      if (lessonsOutsidePage(snapshot.lessons || []).length) {
        reloadPage("Расписание изменилось целиком. Страница перезагружается.");
        return;
      }
      applySnapshot(snapshot);
      showNotice("Расписание изменилось целиком и загружено заново.");
    });
  }

  function applyFeed(feed) {
    var render = renderer();
    var changed = false;

    if (feed.reload_required) {
      return reloadData();
    }
    if (lessonsOutsidePage(feed.lessons || []).length) {
      reloadPage("Новое занятие выходит за пределы сетки страницы. Страница перезагружается.");
      return null;
    }
    if (feed.columns) {
      state.columns = feed.columns;
      changed = ensureColumns(feed.columns) || changed;
    }
    (feed.deleted_ids || []).forEach(function (id) {
      delete state.lessons[id];
      render.remove(id);
      changed = true;
    });
    (feed.lessons || []).forEach(function (lesson) {
      state.lessons[lesson.id] = lesson;
      render.render(lesson);
      changed = true;
    });
    if (feed.catalog) {
      applyCatalog(feed.catalog);
    }
    if (feed.conflicts) {
      state.conflicts = feed.conflicts;
      changed = true;
    }
    // Only the feed moves the version on: it never skips a change of another user.
    state.dataVersion = feed.data_version;
    state.epoch = feed.epoch;
    if (changed) {
      refreshLayout();
    }
    return null;
  }

  function pollNow() {
    if (polling) return polling;
    if (stopped || !state.ready) return Promise.resolve();
    clearTimeout(pollTimer);
    polling = requestJson(
      "/api/changes?since=" + encodeURIComponent(state.dataVersion) +
        "&epoch=" + encodeURIComponent(state.epoch) + (isEditing() ? "&editing=1" : "")
    )
      .then(function (result) {
        if (!result) return null;
        if (result.status === 200 && result.data.ok) {
          return applyFeed(result.data);
        }
        console.warn("Change feed refused:", result.status, result.data.error || "");
        return null;
      })
      .catch(function (error) {
        console.warn("Change feed unavailable:", error);
      })
      .then(function () {
        polling = null;
        scheduleNext();
      });
    return polling;
  }

  function scheduleNext(delay) {
    clearTimeout(pollTimer);
    if (stopped) return;
    pollTimer = setTimeout(pollNow, typeof delay === "number" ? delay : document.hidden ? HIDDEN_POLL_MS : POLL_MS);
  }

  function stop() {
    stopped = true;
    clearTimeout(pollTimer);
  }

  function readEmbeddedSnapshot() {
    var node = document.getElementById("schedgen-initial-data");

    if (!node) return null;
    try {
      return JSON.parse(node.textContent);
    } catch (error) {
      console.error("Embedded schedule data is broken:", error);
      return null;
    }
  }

  function start(snapshot) {
    if (!snapshot) return;
    applySnapshot(snapshot);
    state.ready = true;
    scheduleNext();
  }

  function init() {
    var embedded = readEmbeddedSnapshot();

    if (!renderer()) {
      console.error("lesson_render.js is not loaded");
      return;
    }
    // The embedded snapshot is drawn at once, before the search and the focus modules start.
    if (embedded) {
      start(embedded);
    } else {
      loadSnapshot().then(start).catch(function (error) {
        showNotice(error.message || "Не удалось загрузить расписание.", "warning");
      });
    }
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden && state.ready && !polling) scheduleNext(0);
    });
  }

  window.SchedGenStore = {
    isReady: function () {
      return state.ready;
    },
    getLesson: function (id) {
      return state.lessons[id] || null;
    },
    getLessons: function () {
      return Object.keys(state.lessons).map(function (id) {
        return state.lessons[id];
      });
    },
    getColumns: function () {
      return state.columns.slice();
    },
    getConflicts: function () {
      return state.conflicts.slice();
    },
    getEpoch: function () {
      return state.epoch;
    },
    getDataVersion: function () {
      return state.dataVersion;
    },
    pollNow: pollNow,
    reloadData: reloadData,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
