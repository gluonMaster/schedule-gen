(function () {
  "use strict";

  // Project bookings on the editor page: their look (CSS by the attributes lesson_render.js
  // sets: data-project, data-project-label, data-has-comment), the card of any block on a
  // right click, the booking parts of the create and edit dialogs and the text of a
  // ROOM_OCCUPIED refusal. Rights and projects come from SchedGenAuthUI.

  var COMMENT_MAX = 1000;
  // Share of white in the fill of a booking: a light shade of the project color.
  var TINT = 0.82;
  var STYLE_ID = "schedgen-project-styles";
  var CARD_ID = "schedgen-lesson-card";
  var BOOKING_DATES = { frequency: "Регулярность брони:", dates: "Даты брони:" };
  var FIELD_LABELS = {
    project: ["Название:", "Ответственный / контакт:", "Участники:"],
    rental: ["Название аренды:", "Арендатор / контакт:", "Описание / организация:"],
  };
  var DEFAULT_FIELD_LABELS = ["Предмет:", "Преподаватель:", "Группа/Ученики:"];
  var CARD_LABELS = {
    project: { teacher: "Ответственный / контакт", students: "Участники" },
    rental: { teacher: "Арендатор / контакт", students: "Описание / организация" },
  };
  var DEFAULT_CARD_LABELS = { teacher: "Преподаватель", students: "Группа / ученики" };
  // A speech bubble, painted in the project color through the mask.
  var COMMENT_ICON =
    "url(\"data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 14'%3E" +
    "%3Cpath d='M2 0h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H7l-4 3v-3H2a2 2 0 0 1-2-2V2a2 2 0 0 1 2-2z'/%3E%3C/svg%3E\")";

  var cardKeyHandler = null;

  function auth() {
    return window.SchedGenAuthUI;
  }

  function store() {
    return window.SchedGenStore;
  }

  // --- Look --------------------------------------------------------------------------

  function fill(color) {
    var match = /^#([0-9a-f]{6})$/i.exec(color || "");
    var value;

    if (!match) return "#eceff1";
    value = parseInt(match[1], 16);
    return "#" + [(value >> 16) & 255, (value >> 8) & 255, value & 255]
      .map(function (channel) {
        var mixed = Math.round(channel + (255 - channel) * TINT);
        return (mixed < 16 ? "0" : "") + mixed.toString(16);
      })
      .join("");
  }

  // A booking: a light shade of the project color, a solid stripe of it on the left and the
  // label of the project at the top.
  var BLOCK = '.activity-block[data-lesson-type="project"]';

  function css() {
    return [
      BLOCK + " { --project-color: #78909c; padding-top: 16px !important;" +
        " border-left: 5px solid var(--project-color) !important; }",
      BLOCK + "::before { content: attr(data-project-label); position: absolute; top: 2px; left: 3px;" +
        " max-width: calc(100% - 8px); box-sizing: border-box; height: 13px; padding: 0 6px; border-radius: 999px;" +
        " background: var(--project-color); color: #fff; font-size: 9px; font-weight: 700; line-height: 13px;" +
        " letter-spacing: 0.02em; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;" +
        " text-shadow: none; pointer-events: none; z-index: 2; }",
      BLOCK + '[data-has-comment="1"]::after { content: ""; position: absolute; right: 3px; bottom: 3px;' +
        " width: 11px; height: 10px; background: var(--project-color); -webkit-mask: " + COMMENT_ICON +
        " center / contain no-repeat; mask: " + COMMENT_ICON + " center / contain no-repeat;" +
        " pointer-events: none; z-index: 2; }",
      // The card of a block.
      "#" + CARD_ID + " { position: fixed; inset: 0; z-index: 10001; display: flex; align-items: center;" +
        " justify-content: center; background: rgba(0,0,0,.45); padding-top: var(--schedgen-nav-height, 0px);" +
        " box-sizing: border-box; font-family: sans-serif; }",
      "#" + CARD_ID + " .lesson-card { background: #fff; border-radius: 8px; padding: 18px 20px 14px;" +
        " width: 440px; max-width: 92%; max-height: calc(100vh - var(--schedgen-nav-height, 0px) - 40px);" +
        " overflow-y: auto; box-sizing: border-box; box-shadow: 0 8px 24px rgba(0,0,0,.25); color: #263238; }",
      "#" + CARD_ID + " h3 { margin: 0 0 6px; font-size: 17px; overflow-wrap: anywhere; }",
      "#" + CARD_ID + " .lesson-card-kind { display: inline-block; margin-bottom: 12px; padding: 2px 10px;" +
        " border-radius: 999px; background: #eceff1; color: #37474f; font-size: 12px; font-weight: 700; }",
      "#" + CARD_ID + " dl { display: grid; grid-template-columns: max-content 1fr; gap: 6px 12px;" +
        " margin: 0 0 12px; font-size: 13px; }",
      "#" + CARD_ID + " dt { color: #607d8b; }",
      "#" + CARD_ID + " dd { margin: 0; overflow-wrap: anywhere; }",
      "#" + CARD_ID + " .lesson-card-comment { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 240px;" +
        " overflow-y: auto; padding: 8px 10px; border-radius: 4px; background: #f5f7f8; font-size: 13px; line-height: 1.4; }",
      "#" + CARD_ID + " .lesson-card-empty { color: #90a4ae; }",
      "#" + CARD_ID + " .lesson-card-buttons { display: flex; justify-content: flex-end; gap: 8px; margin-top: 14px; }",
      "#" + CARD_ID + " button { padding: 7px 14px; border: none; border-radius: 4px; cursor: pointer; font-weight: bold; }",
      "#" + CARD_ID + " .lesson-card-edit { background: #4caf50; color: #fff; }",
      "#" + CARD_ID + " .lesson-card-close { background: #eceff1; color: #333; }",
      // Dialog parts of a booking.
      ".edit-dialog .project-edit-info { margin: 0 0 10px; padding: 6px 10px; border-radius: 4px;" +
        " background: #f5f7f8; font-size: 13px; }",
      ".edit-dialog .project-comment-field small { color: #78909c; font-size: 11px; margin-top: 3px; }",
    ].join("\n");
  }

  function injectStyles() {
    var style;

    if (document.getElementById(STYLE_ID)) return;
    style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = css();
    document.head.appendChild(style);
  }

  // --- Card of a block (right click; a double click on a block of another layer) -----

  function formatDate(value) {
    var parts = String(value || "").split("-");
    return parts.length === 3 ? parts[2] + "." + parts[1] + "." + parts[0] : String(value || "");
  }

  function regularity(lesson) {
    var dates = lesson.lesson_type === "trial" ? lesson.trial_dates : lesson.rental_dates;
    var shown = (Array.isArray(dates) ? dates : []).map(formatDate).join(", ");

    if (lesson.lesson_type === "trial") return "пробное: " + (shown || "даты не указаны");
    if ((lesson.lesson_type === "rental" || lesson.lesson_type === "project") && shown) return "по датам: " + shown;
    return "еженедельно";
  }

  function element(tag, className, text) {
    var node = document.createElement(tag);

    if (className) node.className = className;
    if (typeof text !== "undefined") node.textContent = text;
    return node;
  }

  function addRow(list, label, value, empty) {
    var shown = String(value == null ? "" : value).trim();

    list.appendChild(element("dt", null, label));
    list.appendChild(element("dd", shown ? null : "lesson-card-empty", shown || empty || "—"));
  }

  function closeCard() {
    var card = document.getElementById(CARD_ID);

    if (card && card.parentNode) card.parentNode.removeChild(card);
    if (cardKeyHandler) {
      document.removeEventListener("keydown", cardKeyHandler);
      cardKeyHandler = null;
    }
  }

  function lessonOf(subject) {
    var id = subject && typeof subject.getAttribute === "function" ? subject.getAttribute("data-block-id") : subject;
    return id && store() ? store().getLesson(id) : null;
  }

  function canEditFromCard(lesson) {
    var rights = auth();

    return !!(rights && rights.isEditMode() && rights.canMutate(lesson) && typeof window.openEditDialog === "function" &&
      !window.editDialogOpen);
  }

  function openEditor(lesson) {
    var block = window.SchedGenLessonRender ? window.SchedGenLessonRender.find(lesson.id) : null;

    closeCard();
    if (block) window.openEditDialog(block, block.style.left, block.style.top, block.getAttribute("data-building"));
  }

  // Built from the record of the store, never from the text of the block; every text goes
  // in as text, so a comment cannot carry HTML.
  function showCard(subject) {
    var lesson = lessonOf(subject);
    var type;
    var labels;
    var overlay;
    var card;
    var kind;
    var list;
    var buttons;
    var edit;
    var close;
    var info;

    if (!lesson) return null;
    injectStyles();
    closeCard();
    type = lesson.lesson_type;
    labels = CARD_LABELS[type] || DEFAULT_CARD_LABELS;
    overlay = element("div");
    overlay.id = CARD_ID;
    card = element("div", "lesson-card");
    card.appendChild(element("h3", null, lesson.subject || "—"));
    if (type === "project") {
      info = auth().project(lesson.project);
      kind = element("span", "lesson-card-kind", "Бронь проекта · " + info.name);
      kind.style.background = info.color;
      kind.style.color = "#fff";
    } else {
      kind = element("span", "lesson-card-kind", auth() ? auth().typeLabel(lesson) : type);
    }
    card.appendChild(kind);
    list = element("dl");
    addRow(list, labels.teacher, lesson.teacher);
    addRow(list, labels.students, lesson.students_hidden ? "скрыто" : lesson.students);
    addRow(list, "Аудитория", (lesson.building || "") + " " + (lesson.room || ""));
    addRow(list, "Время", (lesson.day || "") + " " + (lesson.start_time || "") + "–" + (lesson.end_time || ""));
    addRow(list, "Регулярность", regularity(lesson));
    card.appendChild(list);
    if (type === "project") {
      card.appendChild(element("div", null, "Комментарий:")).style.cssText = "font-size:13px;color:#607d8b;margin-bottom:4px;";
      card.appendChild(element("div", "lesson-card-comment" + (lesson.comment ? "" : " lesson-card-empty"), lesson.comment || "нет"));
    }
    buttons = element("div", "lesson-card-buttons");
    if (canEditFromCard(lesson)) {
      edit = element("button", "lesson-card-edit", "Изменить");
      edit.type = "button";
      edit.addEventListener("click", function () {
        openEditor(lesson);
      });
      buttons.appendChild(edit);
    }
    close = element("button", "lesson-card-close", "Закрыть");
    close.type = "button";
    close.addEventListener("click", closeCard);
    buttons.appendChild(close);
    card.appendChild(buttons);
    overlay.appendChild(card);
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) closeCard();
    });
    cardKeyHandler = function (event) {
      if (event.key === "Escape") closeCard();
    };
    document.addEventListener("keydown", cardKeyHandler);
    document.body.appendChild(overlay);
    return overlay;
  }

  function shown(block) {
    var style = typeof window.getComputedStyle === "function" ? window.getComputedStyle(block) : block.style;

    return style.display !== "none" && style.visibility !== "hidden" && !block.classList.contains("lesson-type-filter-hidden");
  }

  // The block under the pointer. In the view mode blocks take no pointer events (auth_ui.js),
  // so a click in the grid finds its block by position; the top one wins.
  function blockAt(event) {
    var target = event.target;
    var found = null;

    if (!target || typeof target.closest !== "function") return null;
    if (target.closest(".activity-block")) return target.closest(".activity-block");
    if (!target.closest(".schedule-container")) return null;
    document.querySelectorAll(".schedule-container .activity-block").forEach(function (block) {
      var rect = block.getBoundingClientRect();

      if (event.clientX >= rect.left && event.clientX <= rect.right && event.clientY >= rect.top &&
          event.clientY <= rect.bottom && shown(block)) {
        found = block;
      }
    });
    return found;
  }

  function onContextMenu(event) {
    var block = blockAt(event);

    if (!block || !lessonOf(block)) return;
    event.preventDefault();
    event.stopPropagation();
    showCard(block);
  }

  // --- Create and edit dialogs ---------------------------------------------------------

  function fieldLabels(type) {
    return FIELD_LABELS[type] || DEFAULT_FIELD_LABELS;
  }

  // Options of the type choice: one per project the user may book.
  function typeOptions() {
    return auth() ? auth().bookingProjects().map(function (project) {
      return { value: "project:" + project.key, label: "Проект: " + project.name };
    }) : [];
  }

  function selectedProject(form) {
    var select = form ? form.querySelector("#new-lesson-type") : null;
    var value = select ? String(select.value || "") : "";

    return value.indexOf("project:") === 0 ? value.slice(8) : null;
  }

  function commentField(id, value) {
    var label = element("label", "project-comment-field");
    var area = element("textarea");

    label.id = id + "-wrapper";
    label.appendChild(document.createTextNode("Комментарий:"));
    area.id = id;
    area.rows = 3;
    area.maxLength = COMMENT_MAX;
    area.setAttribute("maxlength", String(COMMENT_MAX));
    area.placeholder = "О чём мероприятие; виден всем в карточке брони (правый клик)";
    area.value = value || "";
    label.appendChild(area);
    label.appendChild(element("small", null, "До " + COMMENT_MAX + " символов."));
    return label;
  }

  function insertBeforeButtons(form, node) {
    form.insertBefore(node, form.querySelector(".button-row"));
  }

  function commentValue(form, selector) {
    var field = form.querySelector(selector);
    return field ? String(field.value || "").trim() : "";
  }

  function commentError(form, selector) {
    return commentValue(form, selector).length > COMMENT_MAX
      ? "Комментарий длиннее " + COMMENT_MAX + " символов."
      : null;
  }

  // Fields of a booking take no new catalog items: no «Добавить в список?» there
  // (dropdown_widget.js), as for users who may not extend the catalogs at all.
  function syncCatalogPrompt(form, booking) {
    if (booking || (auth() && !auth().canAddCatalog())) {
      form.setAttribute("data-no-catalog-add", "1");
    } else {
      form.removeAttribute("data-no-catalog-add");
    }
  }

  // The subject defaults to the project name; the contact of a project lead to the user.
  // A value filled in this way follows the project choice until the user changes it.
  function applyDefaults(form, key) {
    var subject = form.querySelector("#new-subject");
    var teacher = form.querySelector("#new-teacher");
    var name = key ? auth().project(key).name : "";
    var own = key ? window.DISPLAY_NAME || "" : "";

    if (subject) {
      if (!String(subject.value || "").trim() || subject.value === form.__bookingSubject) subject.value = name;
      form.__bookingSubject = name;
    }
    if (teacher && auth().access().role === "project_lead") {
      if (!String(teacher.value || "").trim() || teacher.value === form.__bookingTeacher) teacher.value = own;
      form.__bookingTeacher = own;
    }
  }

  // The booking parts of the create dialog follow the type choice: the dates of the booking
  // and the comment instead of the color.
  function syncCreateForm(form) {
    var key = selectedProject(form);
    var dates = form.querySelector("#create-booking-dates-section");
    var comment = form.querySelector("#new-comment-wrapper");
    var color = form.querySelector("#color-value");
    var colorLabel = color && color.closest ? color.closest("label") : null;

    injectStyles();
    if (key && !dates && window.TrialUI) {
      dates = window.TrialUI.buildRentalDatesSection([], BOOKING_DATES);
      dates.id = "create-booking-dates-section";
      insertBeforeButtons(form, dates);
    }
    if (key && !comment) {
      comment = commentField("new-comment", "");
      insertBeforeButtons(form, comment);
    }
    if (dates) dates.style.display = key ? "" : "none";
    if (comment) comment.style.display = key ? "" : "none";
    if (colorLabel) colorLabel.style.display = key ? "none" : "";
    applyDefaults(form, key);
    syncCatalogPrompt(form, !!key);
    return key;
  }

  // project, rental_dates and comment of a new booking; the color comes from the project.
  function createFields(form) {
    return {
      project: selectedProject(form),
      rental_dates: window.TrialUI.collectRentalDates(form.querySelector("#create-booking-dates-section")),
      comment: commentValue(form, "#new-comment"),
    };
  }

  function validateCreate(form, day) {
    return window.TrialUI.validateRentalDates(form.querySelector("#create-booking-dates-section"), day, "брони") ||
      commentError(form, "#new-comment");
  }

  // The edit dialog of a booking: its project (not changed here), its dates and comment.
  function bindEditForm(form, lesson) {
    var info;
    var dates;

    if (!form || !lesson || form.querySelector("#edit-booking-dates-section")) return;
    injectStyles();
    info = element("div", "project-edit-info", "Проект: " + auth().project(lesson.project).name + " (тип и проект не меняются)");
    form.insertBefore(info, form.firstChild);
    dates = window.TrialUI.buildRentalDatesSection(lesson.rental_dates || [], BOOKING_DATES);
    dates.id = "edit-booking-dates-section";
    insertBeforeButtons(form, dates);
    insertBeforeButtons(form, commentField("edit-comment", lesson.comment || ""));
    syncCatalogPrompt(form, true);
  }

  function editFields(form) {
    return {
      rental_dates: window.TrialUI.collectRentalDates(form.querySelector("#edit-booking-dates-section")),
      comment: commentValue(form, "#edit-comment"),
    };
  }

  function validateEdit(form, lesson) {
    return window.TrialUI.validateRentalDates(form.querySelector("#edit-booking-dates-section"), lesson.day, "брони") ||
      commentError(form, "#edit-comment");
  }

  // --- ROOM_OCCUPIED ---------------------------------------------------------------------

  // What occupies the room, from the records of the page: name, type, time and room. The
  // names of pupils are not part of it (a project lead has none on the page anyway).
  function occupiedLines(data, lesson) {
    var seen = {};

    return ((data && data.conflicts) || []).map(function (conflict) {
      var ids = conflict.ids || [];
      var otherId = lesson && lesson.id ? ids.filter(function (id) { return id !== lesson.id; })[0] : ids[1];
      var other = otherId && store() ? store().getLesson(otherId) : null;
      var when;

      if (seen[otherId]) return null;
      seen[otherId] = true;
      if (!other) return "• " + conflict.day + " " + conflict.start + "–" + conflict.end + ": другая запись";
      when = other.day + " " + other.start_time + "–" + other.end_time;
      if ((other.lesson_type === "rental" || other.lesson_type === "project") && (other.rental_dates || []).length) {
        when += " (" + other.rental_dates.map(formatDate).join(", ") + ")";
      }
      if (other.lesson_type === "trial" && (other.trial_dates || []).length) {
        when += " (" + other.trial_dates.map(formatDate).join(", ") + ")";
      }
      return "• «" + (other.subject || "—") + "» (" + auth().typeLabel(other) + "), " + when + ", " +
        other.building + " " + other.room;
    }).filter(Boolean);
  }

  // The message of a dialog: the server's text and what occupies the room.
  function occupiedText(data, lesson) {
    var lines = occupiedLines(data, lesson);

    return (data && data.error ? data.error : "Аудитория в это время уже занята.") +
      (lines.length ? "\nЗанято:\n" + lines.join("\n") : "") +
      "\nВаш ввод остаётся в форме.";
  }

  // The notice of a gesture rolled back: «… не сохранено: аудитория занята …».
  function occupiedNotice(data, lesson, notSaved) {
    var lines = occupiedLines(data, lesson);

    return String(notSaved || "Изменение не сохранено.").replace(/\.$/, "") + ": аудитория занята" +
      (lines.length ? ":\n" + lines.join("\n") : ".");
  }

  function init() {
    injectStyles();
    document.addEventListener("contextmenu", onContextMenu, true);
    document.addEventListener("schedgen:before-reload", closeCard);
  }

  window.SchedGenProjectUI = {
    injectStyles: injectStyles,
    fill: fill,
    showCard: showCard,
    closeCard: closeCard,
    fieldLabels: fieldLabels,
    typeOptions: typeOptions,
    selectedProject: selectedProject,
    syncCreateForm: syncCreateForm,
    createFields: createFields,
    validateCreate: validateCreate,
    bindEditForm: bindEditForm,
    editFields: editFields,
    validateEdit: validateEdit,
    occupiedText: occupiedText,
    occupiedNotice: occupiedNotice,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
