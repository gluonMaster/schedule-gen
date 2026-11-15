(function () {
  "use strict";

  // Editing in the browser for every role within its rights: the edit mode switch with
  // the line "Сейчас в редакторе", the create and edit dialogs, trial conversion,
  // deletion, room columns and catalog items. Each change is saved at once through
  // SchedGenStore; the server has the last word on rights and rules.
  //
  // A refused save never loses input silently: a dialog stays open with what the user
  // typed and shows what changed on the server and who changed it. Writing over the
  // newer version takes an explicit second save. The author of a save that created an
  // overlap gets an unobtrusive warning; the highlight of all users comes with the feed.

  var t = window.SchedGenI18n.t;
  var KIND_LABELS = { room: t("edit.kind.room"), teacher: t("edit.kind.teacher"), group: t("edit.kind.group") };
  var FIELD_LABELS = {
    lesson_type: t("edit.field.lesson_type"), building: t("edit.field.building"), day: t("edit.field.day"),
    room: t("edit.field.room"), time: t("edit.field.time"), subject: t("edit.field.subject"),
    teacher: t("edit.field.teacher"), students: t("edit.field.students"), trial_dates: t("edit.field.trial_dates"),
    rental_dates: t("edit.field.rental_dates"), comment: t("edit.field.comment"),
  };
  var NOT_SAVED = {
    move: t("edit.not_saved.move"),
    resize: t("edit.not_saved.resize"),
    delete: t("edit.not_saved.delete"),
  };
  var RELOAD_WARNING = t("edit.reload_warning");

  var editSession = null;

  function store() {
    return window.SchedGenStore;
  }

  function authUi() {
    return window.SchedGenAuthUI;
  }

  function helpers() {
    return window.SchedGenIndividualUI;
  }

  function projectUi() {
    return window.SchedGenProjectUI;
  }

  function notice(message, kind, duration) {
    if (store()) store().showNotice(message, kind, duration);
  }

  // --- Who and when ----------------------------------------------------------------------

  function authorName(login) {
    var match;

    if (!login) return t("edit.author.other");
    if (authUi() && login === authUi().currentUser()) return t("edit.author.you");
    if (login === "system") return t("edit.author.system");
    if (login === "migration") return t("edit.author.migration");
    match = store().getPresence().filter(function (entry) {
      return entry.login === login;
    })[0];
    return match && match.display_name ? match.display_name : login;
  }

  function pad(value) {
    return (value < 10 ? "0" : "") + value;
  }

  function formatWhen(iso) {
    var moment = new Date(iso);

    if (!iso || isNaN(moment.getTime())) return "";
    return pad(moment.getDate()) + "." + pad(moment.getMonth() + 1) + " " + pad(moment.getHours()) + ":" + pad(moment.getMinutes());
  }

  function byWhom(data) {
    var when = formatWhen(data.changed_at);
    return authorName(data.changed_by) + (when ? ", " + when : "");
  }

  function timeText(lesson) {
    return (lesson.start_time || "") + "–" + (lesson.end_time || "");
  }

  function describeLesson(lesson) {
    var params = { subject: lesson.subject || "", teacher: lesson.teacher, time: timeText(lesson) };

    return t(lesson.teacher ? "edit.lesson.describe_teacher" : "edit.lesson.describe", params);
  }

  function refusalText(result, notSaved) {
    var data = result.data || {};

    if (result.networkError) return t("edit.refusal.network", { not_saved: notSaved });
    if (result.code === "VERSION_CONFLICT") {
      return t("edit.refusal.changed", { who: byWhom(data), not_saved: notSaved });
    }
    if (result.code === "NOT_FOUND") {
      return data.changed_by ? t("edit.refusal.deleted_by", { who: byWhom(data) }) : t("edit.refusal.deleted");
    }
    if (result.code === "ROOM_OCCUPIED" && projectUi()) {
      // The gesture is rolled back to the stored record (the store draws data.current).
      return projectUi().occupiedNotice(data, data.current, notSaved);
    }
    return (data.error || t("edit.refusal.server_error")) + " " + notSaved;
  }

  // Overlaps the save created: what overlaps, where and when.
  function warnConflicts(lesson, conflicts) {
    var lines;

    if (!lesson || !conflicts || !conflicts.length) return false;
    lines = conflicts.map(function (conflict) {
      var otherId = (conflict.ids || []).filter(function (id) {
        return id !== lesson.id;
      })[0];
      var other = store().getLesson(otherId);
      var what = KIND_LABELS[conflict.kind] || conflict.kind;

      if (conflict.kind === "room") what += " " + lesson.building + " " + lesson.room;
      if (conflict.kind === "teacher" && lesson.teacher) what += " " + lesson.teacher;
      if (conflict.kind === "group" && lesson.students) what += " " + lesson.students;
      return "• " + what + ": " + conflict.day + " " + conflict.start + "–" + conflict.end + (other ? " — " + describeLesson(other) : "");
    });
    notice(t("edit.conflict.saved", { lines: lines.join("\n") }), "warning", 12000);
    return true;
  }

  // Result of a gesture or a deletion: an overlap warning or why nothing was saved.
  function reportWrite(result, action) {
    if (!result) return;
    if (result.ok) {
      warnConflicts(result.data.lesson, result.data.conflicts_for_lesson);
      return;
    }
    if (result.code === "EPOCH_CHANGED") return; // the store reloads the schedule with its own notice
    notice(refusalText(result, NOT_SAVED[action] || t("edit.not_saved.change")), "warning", 10000);
  }

  // --- Edit mode and the line "Сейчас в редакторе" -------------------------------------

  function renderEditorLine(presence) {
    var auth = authUi();
    var editing;
    var buttons = [];

    if (!auth || typeof auth.setNavEditorState !== "function") return;
    editing = (presence || [])
      .filter(function (entry) {
        return entry.editing && entry.login !== auth.currentUser();
      })
      .map(function (entry) {
        return entry.display_name || entry.login;
      });
    if (auth.isEditMode()) editing.unshift(t("edit.author.you"));
    if (auth.isEditableRole()) {
      buttons.push({
        label: auth.isEditMode() ? t("edit.mode.stop") : t("edit.mode.start"),
        onClick: toggleEditMode,
      });
    }
    auth.setNavEditorState({
      mode: auth.isEditMode() ? "self" : "view",
      message: t("edit.presence.line", { names: editing.length ? editing.join(", ") : t("edit.presence.nobody") }),
      buttons: buttons,
    });
  }

  // The admin's line about the last publication from the database (GUI button 7).
  function renderPublicationLine(publication) {
    var auth = authUi();
    var text;

    if (!auth || typeof auth.setNavPublication !== "function") return;
    if (!publication) {
      auth.setNavPublication("", false);
      return;
    }
    if (!publication.published_at) {
      auth.setNavPublication(t("edit.publication.none"), true);
      return;
    }
    text = t(publication.changes_after ? "edit.publication.changed" : "edit.publication.unchanged",
      { when: formatWhen(publication.published_at), who: publication.published_by || "—" });
    auth.setNavPublication(text, publication.changes_after);
  }

  // The mode lives in this browser only; the feed tells the others.
  function toggleEditMode() {
    var auth = authUi();

    auth.setEditMode(!auth.isEditMode());
    renderEditorLine(store().getPresence());
    store().pollNow();
  }

  // --- Dialog helpers --------------------------------------------------------------------

  function formMessage(form, text, kind) {
    var box = form.querySelector(".schedgen-form-message");

    if (!text) {
      if (box && box.parentNode) box.parentNode.removeChild(box);
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.className = "schedgen-form-message";
      form.insertBefore(box, form.querySelector(".button-row"));
    }
    box.textContent = text;
    box.style.cssText =
      "white-space:pre-line;padding:8px 10px;margin:0 0 10px;border-radius:4px;font-size:13px;line-height:1.4;" +
      (kind === "error" ? "background:#fdecea;color:#8a1c1c;" : "background:#fff4e5;color:#6b4300;");
    if (typeof box.scrollIntoView === "function") box.scrollIntoView({ block: "nearest" });
  }

  function submitButton(form) {
    return form.querySelector('button[type="submit"]');
  }

  function setBusy(form, busy, label) {
    var button = submitButton(form);

    if (!button) return;
    button.disabled = !!busy;
    if (label) button.textContent = label;
  }

  function sortedDates(value) {
    return JSON.stringify((Array.isArray(value) ? value.slice() : []).sort());
  }

  function sameField(name, a, b) {
    if (name === "trial_dates" || name === "rental_dates") return sortedDates(a) === sortedDates(b);
    return String(a == null ? "" : a) === String(b == null ? "" : b);
  }

  // Only the fields the user changed against the record the dialog opened with.
  function changedFields(values, original) {
    var changes = {};

    Object.keys(values).forEach(function (name) {
      if (!sameField(name, values[name], original[name])) changes[name] = values[name];
    });
    return changes;
  }

  function fieldText(name, lesson) {
    if (name === "time") return timeText(lesson);
    if (name === "trial_dates" || name === "rental_dates") {
      return (lesson[name] || []).length ? lesson[name].join(", ") : t("edit.weekly");
    }
    return lesson[name] || "—";
  }

  // What the server holds now compared with the record the dialog opened with.
  function serverChanges(original, current) {
    return Object.keys(FIELD_LABELS)
      .filter(function (name) {
        if (name === "time") return original.start_time !== current.start_time || original.end_time !== current.end_time;
        return !sameField(name, original[name], current[name]);
      })
      .map(function (name) {
        return FIELD_LABELS[name] + ": " + fieldText(name, original) + " → " + fieldText(name, current);
      });
  }

  function conflictText(session, data) {
    var lines = serverChanges(session.original, data.current);

    return (
      t("edit.dialog.changed", { who: byWhom(data) }) +
      (lines.length ? "\n" + t("edit.dialog.server_now", { lines: lines.join("\n") }) : "") +
      "\n" + t("edit.dialog.overwrite_hint")
    );
  }

  // Answer to a save from a dialog: close on success, otherwise keep the input and explain.
  function settleDialog(session, result, close, savedText) {
    var form = session.form;
    var data = result.data || {};
    var convert = form.querySelector(".convert-to-regular-btn");

    setBusy(form, false);
    if (result.ok) {
      close();
      if (!warnConflicts(data.lesson, data.conflicts_for_lesson)) notice(savedText, "success", 3000);
      return;
    }
    if (result.code === "EPOCH_CHANGED") return; // the reload closes the dialog after a warning
    if (result.networkError) {
      formMessage(form, t("edit.dialog.network"), "error");
      return;
    }
    if (result.code === "VERSION_CONFLICT" && data.current) {
      // The next save is the explicit decision to write over the newer version.
      session.version = data.current.version;
      formMessage(form, conflictText(session, data), "warning");
      setBusy(form, false, t("edit.dialog.overwrite"));
      return;
    }
    if (result.code === "ROOM_OCCUPIED" && projectUi()) {
      formMessage(form, projectUi().occupiedText(data, session.original), "error");
      return;
    }
    if (result.code === "NOT_FOUND") {
      formMessage(
        form,
        (data.changed_by ? t("edit.refusal.deleted_by", { who: byWhom(data) }) : t("edit.refusal.deleted")) +
          "\n" + t("edit.dialog.deleted_tail"),
        "error"
      );
      setBusy(form, true);
      if (convert) convert.disabled = true;
      return;
    }
    formMessage(form, data.error || t("edit.dialog.not_saved"), "error");
  }

  // --- Create dialog -------------------------------------------------------------------

  // Submit of block_creation_dialog.js after its own field checks. A network error is not
  // repeated: the feed shows within seconds whether the lesson was created.
  function submitCreate(form, close) {
    var error = helpers().getCreateValidationError(form);
    var lesson;

    formMessage(form, "");
    if (error) {
      formMessage(form, error, "error");
      return;
    }
    lesson = helpers().buildCreatePayload(form);
    if (!lesson) {
      formMessage(form, t("edit.dialog.check_data"), "error");
      return;
    }
    if (!authUi().canMutate(lesson)) {
      formMessage(form, authUi().deniedMessage(lesson, "create"), "error");
      return;
    }
    setBusy(form, true);
    store()
      .createLesson(lesson)
      .then(function (result) {
        var data = result.data || {};

        setBusy(form, false);
        if (result.ok) {
          close();
          if (!warnConflicts(data.lesson, data.conflicts_for_lesson)) {
            notice(lesson.lesson_type === "project" ? t("edit.created_booking") : t("edit.created"), "success", 3000);
          }
          return;
        }
        if (result.code === "EPOCH_CHANGED") return;
        if (result.code === "ROOM_OCCUPIED" && projectUi()) {
          formMessage(form, projectUi().occupiedText(data, null), "error");
          return;
        }
        formMessage(
          form,
          result.networkError
            ? t("edit.create.network")
            : data.error || t("edit.create.failed"),
          "error"
        );
      });
  }

  // --- Edit dialog ---------------------------------------------------------------------

  // editing_update.js opens a session per dialog: the lesson is held (the feed waits) until
  // the dialog closes, and saves go with the version the dialog was opened with.
  function openEditSession(form, id) {
    var lesson = id ? store().getLesson(id) : null;
    var session;

    if (!lesson) return null;
    session = { form: form, id: id, original: JSON.parse(JSON.stringify(lesson)), version: lesson.version, closed: false };
    store().holdLesson(id);
    editSession = session;
    return {
      lesson: session.original,
      submit: function (close) {
        submitEdit(session, close);
      },
      convert: function (close) {
        return convertTrial(session, close);
      },
      close: function () {
        if (session.closed) return;
        session.closed = true;
        if (editSession === session) editSession = null;
        store().releaseLesson(id);
      },
    };
  }

  function submitEdit(session, close) {
    var form = session.form;
    var error = helpers().getEditValidationError(form, session.original);
    var values;
    var changes;

    if (error) {
      formMessage(form, error, "error");
      return;
    }
    values = helpers().buildEditPayload(form, session.original);
    if (!values) {
      formMessage(form, t("edit.dialog.check_data"), "error");
      return;
    }
    changes = changedFields(values, session.original);
    if (!Object.keys(changes).length) {
      close();
      return;
    }
    setBusy(form, true);
    store()
      .patchLesson(session.id, changes, session.version)
      .then(function (result) {
        settleDialog(session, result, close, t("edit.saved"));
      });
  }

  function convertTrial(session, close) {
    return store()
      .convertLesson(session.id, session.version)
      .then(function (result) {
        settleDialog(session, result, close, t("edit.converted"));
        return result;
      });
  }

  // --- Deletion in the delete mode -------------------------------------------------------

  function stopEvent(event) {
    event.preventDefault();
    event.stopPropagation();
    if (typeof event.stopImmediatePropagation === "function") event.stopImmediatePropagation();
  }

  function onDeleteClick(event) {
    var block = event.target && event.target.closest ? event.target.closest(".activity-block") : null;
    var lesson;

    if (!block || !document.body.classList.contains("delete-mode")) return;
    stopEvent(event);
    lesson = store().getLesson(block.getAttribute("data-block-id"));
    if (!lesson || !authUi().isEditMode() || !authUi().canMutate(lesson)) return;
    if (
      !window.confirm(
        t(lesson.lesson_type === "project" ? "edit.delete.confirm_booking" : "edit.delete.confirm", {
          building: lesson.building, day: lesson.day, subject: lesson.subject, teacher: lesson.teacher || "—",
          time: timeText(lesson),
        })
      )
    ) {
      return;
    }
    store()
      .deleteLesson(lesson.id, lesson.version)
      .then(function (result) {
        if (result.ok) {
          notice(t(lesson.lesson_type === "project" ? "edit.deleted_booking" : "edit.deleted",
            { subject: lesson.subject, time: timeText(lesson) }), "success", 3000);
        } else {
          reportWrite(result, "delete");
        }
      });
  }

  // --- Room columns and catalogs ---------------------------------------------------------

  function addColumn(building, day, room) {
    return store()
      .addColumn(building, day, room)
      .then(function (result) {
        var column = result.data.column;

        if (result.ok) {
          notice(
            t(result.data.added ? "edit.column.added" : "edit.column.exists", { day: day, room: column.room }),
            "success",
            3000
          );
          return true;
        }
        if (result.code !== "EPOCH_CHANGED") {
          window.alert(result.networkError ? t("edit.column.add_network") : result.data.error || t("edit.column.add_failed"));
        }
        return false;
      });
  }

  // The page column goes after the server answer; a day keeps at least one column.
  function removePageColumn(building, day, room) {
    var container = window.SchedGenLessonRender.findContainer(building);
    var headers = container ? container.querySelectorAll(".schedule-grid thead th.day-" + day) : [];
    var index;

    if (headers.length <= 1 || typeof window.findMatchingColumnInBuilding !== "function") return;
    index = window.findMatchingColumnInBuilding(day, room, building);
    if (index >= 0 && typeof window.removeColumn === "function") window.removeColumn(building, day, index);
  }

  // column_delete.js asks for confirmation first. A lesson of another layer (type, for a
  // booking also its project) blocks the deletion here already; the server checks the same
  // with the versions this page shows.
  function deleteColumn(building, day, room) {
    var lessons = store().columnLessons(building, day, room);
    var foreign = lessons.filter(function (lesson) {
      return !authUi().canMutate(lesson);
    });

    if (foreign.length) {
      window.alert(t("edit.column.foreign", { room: room, lessons: foreign.map(describeLesson).join("; ") }));
      return Promise.resolve(false);
    }
    return store()
      .deleteColumn(building, day, room)
      .then(function (result) {
        if (result.ok || (result.code === "NOT_FOUND" && !lessons.length)) {
          removePageColumn(building, day, room);
          notice(t("edit.column.deleted", { day: day, room: room }), "success", 3000);
          return true;
        }
        if (result.code !== "EPOCH_CHANGED") {
          window.alert(result.networkError ? t("edit.column.delete_network") : result.data.error || t("edit.column.delete_failed"));
        }
        return false;
      });
  }

  function addCatalogItem(key, value) {
    return store()
      .addCatalogItem(key, value)
      .then(function (result) {
        if (!result.ok) console.warn("Catalog item not saved:", key, value, result.status, result.data.error || "");
        return result.ok;
      });
  }

  // Columns another user deleted left this page: who deleted them and when.
  function noticeRemovedColumns(event) {
    var columns = event.detail ? event.detail.columns : [];

    if (!columns.length) return;
    notice(
      columns
        .map(function (column) {
          return t("edit.column.removed_by", { building: column.building, day: column.day, room: column.room, who: byWhom(column) });
        })
        .join("\n"),
      "info",
      8000
    );
  }

  // --- A schedule replaced as a whole ------------------------------------------------------

  function closeOpenDialogs() {
    var open = document.querySelector("#edit-form, #create-form, #addColumnOverlay");

    if (!open) return;
    window.alert(RELOAD_WARNING);
    if (typeof window.closeEditDialog === "function") window.closeEditDialog();
    document.querySelectorAll("#cancel-create, #addColCancel").forEach(function (button) {
      button.click();
    });
  }

  function init() {
    if (!store() || !authUi()) return;
    renderEditorLine([]);
    document.addEventListener("schedgen:presence", function (event) {
      renderEditorLine(event.detail ? event.detail.presence : []);
    });
    document.addEventListener("schedgen:edit-mode-change", function () {
      renderEditorLine(store().getPresence());
    });
    renderPublicationLine(store().getPublication());
    document.addEventListener("schedgen:publication", function (event) {
      renderPublicationLine(event.detail ? event.detail.publication : null);
    });
    document.addEventListener("schedgen:before-reload", closeOpenDialogs);
    document.addEventListener("schedgen:columns-removed", noticeRemovedColumns);
    document.addEventListener("click", onDeleteClick, true);
  }

  window.SchedGenLessonEdit = {
    submitCreate: submitCreate,
    openEditSession: openEditSession,
    addColumn: addColumn,
    deleteColumn: deleteColumn,
    addCatalogItem: addCatalogItem,
    reportWrite: reportWrite,
    changedFields: changedFields,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
