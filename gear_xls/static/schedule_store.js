(function () {
  "use strict";

  // Client store of the editor page: the lessons by id, the room columns, the data version
  // and the epoch of the database. The page embeds the snapshot of /api/schedule; changes
  // of all users then arrive from /api/changes and are applied one by one.
  //
  // Writes go through the actions below; each one saves at once and the block is drawn
  // from the record the server answers with. A refused write draws the record the store
  // holds again, so a gesture shown before the answer is rolled back.

  var POLL_MS = 5000;
  var HIDDEN_POLL_MS = 30000;
  var RELOAD_DELAY_MS = 1500;

  var state = {
    epoch: null,
    dataVersion: null,
    lessons: {},
    columns: [],
    conflicts: [],
    presence: [],
    // The admin's mark of the last publication (null for other roles).
    publication: null,
    ready: false,
  };
  var pollTimer = 0;
  var polling = null;
  var stopped = false;
  var noticeTimer = 0;
  // Lessons a user is dragging, resizing or editing in a dialog: their feed changes wait.
  var holds = {};
  var deferred = {};
  // Lessons this page saw deleted; an older feed answer must not draw them again.
  var removed = {};
  // Columns deleted by other users that still hold a lesson in work on this page.
  var pendingColumns = [];

  function renderer() {
    return window.SchedGenLessonRender;
  }

  function isEditing() {
    var auth = window.SchedGenAuthUI;
    return !!(auth && typeof auth.isEditMode === "function" && auth.isEditMode());
  }

  var NOTICE_COLORS = { warning: "#c57f00", success: "#2e7d32", error: "#c62828" };

  function showNotice(message, kind, duration) {
    var note = document.getElementById("schedgen-store-notice");

    if (!note) {
      note = document.createElement("div");
      note.id = "schedgen-store-notice";
      note.style.cssText = [
        "position:fixed", "right:20px", "bottom:20px", "z-index:10020", "max-width:420px",
        "padding:12px 16px", "border-radius:8px", "color:#fff", "font:13px/1.4 sans-serif",
        "box-shadow:0 8px 20px rgba(0,0,0,.2)", "white-space:pre-line",
      ].join(";");
      document.body.appendChild(note);
    }
    note.textContent = message;
    note.style.backgroundColor = NOTICE_COLORS[kind] || "#546e7a";
    note.style.display = "block";
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(function () {
      note.style.display = "none";
    }, duration || 6000);
  }

  function emit(name, detail) {
    if (typeof CustomEvent !== "function" || typeof document.dispatchEvent !== "function") return;
    document.dispatchEvent(new CustomEvent(name, { detail: detail }));
  }

  function readAnswer(response) {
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
  }

  function requestJson(url) {
    return fetch(url, { headers: { Accept: "application/json" }, credentials: "same-origin", cache: "no-store" })
      .then(readAnswer);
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

  function columnKey(column) {
    return column.building + "|" + column.day + "|" + column.room;
  }

  function listedColumns() {
    var listed = {};

    state.columns.forEach(function (column) {
      listed[columnKey(column)] = true;
    });
    return listed;
  }

  // Columns deleted on the server leave the page unless the server lists them again (a
  // lesson or a user added the room since). Only deleted columns go: a column emptied by a
  // move stays until the page is reloaded, so the lesson can be moved back.
  function removeDeletedColumns(deletedColumns) {
    var listed = listedColumns();
    var gone = [];

    pendingColumns = pendingColumns.concat(deletedColumns || []).filter(function (column) {
      var outcome;

      if (listed[columnKey(column)]) return false;
      outcome = renderer().dropColumn(column.building, column.day, column.room);
      if (outcome === "removed") gone.push(column);
      return outcome === "busy";
    });
    if (gone.length) emit("schedgen:columns-removed", { columns: gone });
    return gone.length > 0;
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

  // A record of the server replaces the stored one unless the store already has a newer
  // version (an older feed answer may arrive after the answer to an own write).
  function putLesson(lesson) {
    var current = state.lessons[lesson.id];

    if (removed[lesson.id] || (current && lesson.version < current.version)) {
      return false;
    }
    state.lessons[lesson.id] = lesson;
    renderer().render(lesson);
    return true;
  }

  function dropLesson(id) {
    removed[id] = true;
    delete state.lessons[id];
    renderer().remove(id);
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
    holds = {};
    deferred = {};
    removed = {};
    pendingColumns = [];
    ensureColumns(state.columns);
    lessons.forEach(function (lesson) {
      state.lessons[lesson.id] = lesson;
      if (!render.render(lesson)) {
        console.error("Lesson has no place on the page:", lesson);
      }
    });
    // A schedule read anew keeps only its own columns (on a first load they are the same).
    var listed = listedColumns();
    render.pageColumns().forEach(function (column) {
      if (!listed[columnKey(column)]) render.dropColumn(column.building, column.day, column.room);
    });
    applyCatalog(snapshot.catalog);
    applyPublication(snapshot.last_publication);
    refreshLayout();
  }

  function applyPublication(publication) {
    state.publication = publication || null;
    emit("schedgen:publication", { publication: state.publication });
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

  // A schedule replaced as a whole (another epoch): open dialogs and gestures end first.
  function reloadData() {
    emit("schedgen:before-reload", {});
    return loadSnapshot().then(function (snapshot) {
      if (!snapshot) return;
      if (lessonsOutsidePage(snapshot.lessons || []).length) {
        reloadPage("Расписание изменилось целиком. Страница перезагружается.");
        return;
      }
      applySnapshot(snapshot);
      showNotice("Расписание изменилось целиком и загружено заново.", "warning");
    });
  }

  function applyFeed(feed) {
    var changed = false;

    state.presence = feed.presence || [];
    emit("schedgen:presence", { presence: state.presence.slice() });
    // A publication changes no data: its mark comes with every answer of the feed.
    if ("last_publication" in feed) applyPublication(feed.last_publication);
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
      if (holds[id]) {
        deferred[id] = { deleted: true };
        return;
      }
      dropLesson(id);
      changed = true;
    });
    (feed.lessons || []).forEach(function (lesson) {
      if (holds[lesson.id]) {
        deferred[lesson.id] = { lesson: lesson };
        return;
      }
      changed = putLesson(lesson) || changed;
    });
    changed = removeDeletedColumns(feed.deleted_columns) || changed;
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

  var pollRequested = false;

  function pollNow() {
    if (polling) return polling;
    if (stopped || !state.ready) return Promise.resolve();
    clearTimeout(pollTimer);
    pollRequested = false;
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
        scheduleNext(pollRequested ? 0 : undefined);
      });
    return polling;
  }

  // After an own write the conflicts and the changes of others come with the next feed
  // answer; a request already under way may have read the database before the write.
  function pollSoon() {
    if (stopped || !state.ready) return;
    if (polling) {
      pollRequested = true;
    } else {
      scheduleNext(0);
    }
  }

  // --- Holding a lesson while the user works on it -----------------------------------

  function holdLesson(id) {
    holds[id] = (holds[id] || 0) + 1;
  }

  // The last change of the feed that waited for the lesson is applied now.
  function releaseLesson(id) {
    var entry;

    if (!holds[id]) return;
    holds[id] -= 1;
    if (holds[id] > 0) return;
    delete holds[id];
    entry = deferred[id];
    delete deferred[id];
    if (!entry) return;
    if (entry.deleted) {
      dropLesson(id);
    } else {
      putLesson(entry.lesson);
    }
    removeDeletedColumns([]);
    refreshLayout();
  }

  // --- Writes --------------------------------------------------------------------------

  // {ok, status, code, data, networkError}; a request is never repeated by the store.
  function writeJson(method, url, body) {
    return fetch(url, {
      method: method,
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      credentials: "same-origin",
      cache: "no-store",
      body: JSON.stringify(body),
    })
      .then(readAnswer)
      .then(
        function (answer) {
          var data = answer ? answer.data : {};

          return {
            ok: !!answer && answer.status === 200 && data.ok !== false,
            status: answer ? answer.status : 401,
            code: data.code || (answer ? null : "UNAUTHORIZED"),
            data: data,
            networkError: false,
          };
        },
        function (error) {
          console.warn("Write request failed:", method, url, error);
          return { ok: false, status: 0, code: "NETWORK_ERROR", data: {}, networkError: true };
        }
      );
  }

  // The block of a saved lesson is drawn from the answer; a lesson the page cannot show
  // (past the grid) needs a fresh page.
  function settleSaved(result) {
    var lesson = result.data.lesson;

    putLesson(lesson);
    if (!renderer().find(lesson.id)) {
      reloadPage("Занятие выходит за пределы сетки страницы. Страница перезагружается.");
      return result;
    }
    refreshLayout();
    pollSoon();
    return result;
  }

  // A refused write: the newer record of the server, the deletion, a full reload of
  // another epoch or, for anything else, the stored record drawn again.
  function settleRefused(id, result) {
    var data = result.data || {};

    if (result.code === "EPOCH_CHANGED") {
      reloadData();
      return result;
    }
    if (data.current && !Array.isArray(data.current) && data.current.id) {
      putLesson(data.current);
    } else if (result.code === "NOT_FOUND" && id) {
      dropLesson(id);
    } else if (id && state.lessons[id]) {
      renderer().render(state.lessons[id]);
    }
    refreshLayout();
    return result;
  }

  function lessonWrite(id, method, url, body) {
    return writeJson(method, url, body).then(function (result) {
      return result.ok ? settleSaved(result) : settleRefused(id, result);
    });
  }

  function expectedVersion(id, version) {
    if (typeof version === "number") return version;
    return state.lessons[id] ? state.lessons[id].version : null;
  }

  function lessonUrl(id) {
    return "/api/lessons/" + encodeURIComponent(id);
  }

  function createLesson(lesson) {
    return lessonWrite(null, "POST", "/api/lessons", { epoch: state.epoch, lesson: lesson });
  }

  // changes: only the fields the user changed.
  function patchLesson(id, changes, version) {
    return lessonWrite(id, "PATCH", lessonUrl(id), {
      epoch: state.epoch, expected_version: expectedVersion(id, version), changes: changes,
    });
  }

  function convertLesson(id, version) {
    return lessonWrite(id, "POST", lessonUrl(id) + "/convert", {
      epoch: state.epoch, expected_version: expectedVersion(id, version),
    });
  }

  function deleteLesson(id, version) {
    return writeJson("DELETE", lessonUrl(id), { epoch: state.epoch, expected_version: expectedVersion(id, version) })
      .then(function (result) {
        if (!result.ok) return settleRefused(id, result);
        dropLesson(id);
        refreshLayout();
        pollSoon();
        return result;
      });
  }

  function addColumn(building, day, room) {
    return writeJson("POST", "/api/columns", { epoch: state.epoch, building: building, day: day, room: room })
      .then(function (result) {
        var column = result.data.column;

        if (!result.ok) return settleRefused(null, result);
        if (renderer().ensureColumn(column.building, column.day, column.room) < 0) {
          reloadPage("Колонку нельзя показать на этой странице. Страница перезагружается.");
          return result;
        }
        refreshLayout();
        pollSoon();
        return result;
      });
  }

  function columnLessons(building, day, room) {
    return Object.keys(state.lessons).map(function (id) {
      return state.lessons[id];
    }).filter(function (lesson) {
      return lesson.building === building && lesson.day === day && lesson.room === room;
    });
  }

  // Deletes the column with exactly the lessons this page shows in it. The page column
  // itself is removed by the caller, which knows its place.
  function deleteColumn(building, day, room) {
    var expected = columnLessons(building, day, room).map(function (lesson) {
      return { id: lesson.id, version: lesson.version };
    });

    return writeJson("DELETE", "/api/columns", {
      epoch: state.epoch, building: building, day: day, room: room, expected_lessons: expected,
    }).then(function (result) {
      if (result.ok) {
        (result.data.deleted_ids || []).forEach(dropLesson);
        refreshLayout();
        pollSoon();
        return result;
      }
      if (Array.isArray(result.data.current)) {
        result.data.current.forEach(putLesson);
      }
      return settleRefused(null, result);
    });
  }

  function addCatalogItem(key, value) {
    return writeJson("POST", "/api/spiski/add", { key: key, value: value }).then(function (result) {
      var list = window.spiskiData && window.spiskiData[key];
      var known;

      if (!result.ok) return result;
      known = Array.isArray(list) && list.some(function (item) {
        return String(item).toLowerCase() === String(value).toLowerCase();
      });
      if (Array.isArray(list) && !known) list.push(value);
      pollSoon();
      return result;
    });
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
    getPresence: function () {
      return state.presence.slice();
    },
    getPublication: function () {
      return state.publication;
    },
    pollNow: pollNow,
    reloadData: reloadData,
    showNotice: showNotice,
    holdLesson: holdLesson,
    releaseLesson: releaseLesson,
    isHeld: function (id) {
      return !!holds[id];
    },
    redraw: function (id) {
      if (state.lessons[id]) renderer().render(state.lessons[id]);
      refreshLayout();
    },
    createLesson: createLesson,
    patchLesson: patchLesson,
    convertLesson: convertLesson,
    deleteLesson: deleteLesson,
    addColumn: addColumn,
    deleteColumn: deleteColumn,
    columnLessons: columnLessons,
    addCatalogItem: addCatalogItem,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
