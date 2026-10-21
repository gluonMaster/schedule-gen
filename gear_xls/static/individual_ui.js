(function () {
  "use strict";

  // Create and edit dialog helpers of the lesson types with dates and roles: the type
  // choice by role, the trial and rental date sections, the payloads and their checks.
  // Not loaded by the page while editing is unavailable; editing saves through the
  // database API and reuses these helpers.

  var activeEditedBlock = null;

  function init() {
    if (!window.SchedGenAuthUI) {
      return;
    }
    attachOpenEditDialogHook();
    attachCreateDialogEnhancer();
    window.SchedGenIndividualUI = {
      enhanceCreateDialog: enhanceCreateDialog,
      bindEditFormToBlock: bindEditFormToBlock,
      buildCreatePayload: buildCreatePayload,
      buildEditPayload: buildEditPayload,
      getCreateValidationError: getCreateValidationError,
      getEditValidationError: getEditValidationError,
      canMutateBlock: canCurrentRoleMutateBlock,
      getMutationDeniedMessage: getMutationDeniedMessage,
    };
  }

  function currentRole() {
    return window.SchedGenAuthUI ? window.SchedGenAuthUI.currentRole() : "viewer";
  }

  function canRoleMutateBlock(role, block) {
    var lessonType = getBlockLessonType(block);

    if (role === "admin") {
      return ["group", "individual", "nachhilfe", "trial", "rental"].indexOf(lessonType) !== -1;
    }
    if (role === "editor") {
      return ["individual", "nachhilfe", "trial"].indexOf(lessonType) !== -1;
    }
    if (role === "organizer") {
      return lessonType === "rental";
    }
    return false;
  }

  function canCurrentRoleMutateBlock(block) {
    return canRoleMutateBlock(currentRole(), block);
  }

  function getMutationDeniedMessage(action, block) {
    var role = currentRole();
    var lessonType = getBlockLessonType(block);

    if (role === "organizer") {
      return action === "delete"
        ? "Организатор может удалять только аренду (Vermietung)."
        : "Организатор может редактировать только аренду (Vermietung).";
    }
    if (role === "editor" && lessonType === "group") {
      return action === "delete"
        ? "Недостаточно прав для удаления групповых занятий."
        : "Недостаточно прав для изменения этого типа занятия.";
    }
    if (role === "editor" && lessonType === "rental") {
      return action === "delete"
        ? "Недостаточно прав для удаления аренды (Vermietung)."
        : "Аренда (Vermietung) доступна только для просмотра.";
    }
    return "Недостаточно прав для этого действия.";
  }

  function attachCreateDialogEnhancer() {
    if (document.body.__trialCreateEnhancerAttached) {
      return;
    }
    document.body.__trialCreateEnhancerAttached = true;

    new MutationObserver(function () {
      var form = document.getElementById("create-form");
      if (!form || form.__trialCreateEnhanced || form.__trialCreateEnhancing) {
        return;
      }
      enhanceCreateDialog(form);
    }).observe(document.body, { childList: true, subtree: true });

    enhanceCreateDialog(document.getElementById("create-form"));
  }

  function enhanceCreateDialog(form) {
    var enhancementSucceeded = false;
    var role;
    var buttonRow;
    var columnField;
    var anchor;
    var typeWrapper;
    var typeSelect = form ? form.querySelector("#new-lesson-type") : null;
    var typeHint = form ? form.querySelector("#create-lesson-type-hint") : null;
    var datesSection = form ? form.querySelector("#create-trial-dates-section") : null;
    var trialOption;
    var autoOption;

    if (!form || !window.TrialUI || form.__trialCreateEnhanced || form.__trialCreateEnhancing) {
      return;
    }
    form.__trialCreateEnhancing = true;
    form.setAttribute("autocomplete", "off");

    window.TrialUI.injectTrialStyles();
    role = currentRole();

    if (!typeSelect) {
      buttonRow = form.querySelector(".button-row");
      columnField = form.querySelector("#new-column");
      anchor = columnField && columnField.closest ? columnField.closest("label") : null;

      typeWrapper = document.createElement("label");
      typeWrapper.id = "create-lesson-type-wrapper";
      typeWrapper.textContent = "Тип занятия:";

      typeSelect = document.createElement("select");
      typeSelect.id = "new-lesson-type";
      typeSelect.style.marginTop = "5px";

      // The organizer gets only the rental option added below.
      if (role !== "organizer") {
        autoOption = document.createElement("option");
        autoOption.value = "";
        autoOption.textContent = "Авто (по предмету)";
        trialOption = document.createElement("option");
        trialOption.value = "trial";
        trialOption.textContent = "Пробное / разовое (trial)";
        typeSelect.appendChild(autoOption);
        typeSelect.appendChild(trialOption);
      }

      typeHint = document.createElement("small");
      typeHint.id = "create-lesson-type-hint";
      typeHint.style.marginTop = "6px";
      typeHint.style.color = "#51606b";
      typeHint.style.fontSize = "12px";
      typeHint.style.lineHeight = "1.4";

      typeWrapper.appendChild(typeSelect);
      typeWrapper.appendChild(typeHint);
      form.insertBefore(
        typeWrapper,
        anchor && anchor.parentNode === form ? anchor.nextSibling : buttonRow
      );
    }

    // Also enhance an older generated dialog that already contains trial controls.
    typeSelect.disabled = false;
    // Rentals belong to the admin and the organizer, not to the editor.
    if (role !== "editor" && !typeSelect.querySelector('option[value="rental"]')) {
      var rentalOption = document.createElement("option");
      rentalOption.value = "rental";
      rentalOption.textContent = "Аренда (Vermietung)";
      typeSelect.appendChild(rentalOption);
    }
    if (role === "organizer") {
      // Organizer works with rentals only, also in an older dialog that already offers trial.
      Array.prototype.slice.call(typeSelect.querySelectorAll("option")).forEach(function (option) {
        if (option.value !== "rental") option.remove();
      });
      typeSelect.value = "rental";
    }
    if (!form.querySelector("#create-rental-dates-section")) {
      var rentalSection = window.TrialUI.buildRentalDatesSection([]);
      rentalSection.id = "create-rental-dates-section";
      form.insertBefore(rentalSection, form.querySelector(".button-row"));
    }

    if (!datesSection) {
      datesSection = window.TrialUI.buildTrialDatesSection([]);
      datesSection.id = "create-trial-dates-section";
      form.insertBefore(datesSection, typeSelect.closest("label").nextSibling);
    }

    try {
      if (!typeSelect.__trialCreateBound) {
        typeSelect.__trialCreateBound = true;
        typeSelect.addEventListener("change", function () {
          syncCreateDialogTrialUi(form);
        });
      }

      syncCreateDialogTrialUi(form);
      enhancementSucceeded = true;
    } finally {
      form.__trialCreateEnhancing = false;
      if (enhancementSucceeded) {
        form.__trialCreateEnhanced = true;
      }
    }
  }

  function syncCreateDialogTrialUi(form) {
    var typeSelect = form ? form.querySelector("#new-lesson-type") : null;
    var typeHint = form ? form.querySelector("#create-lesson-type-hint") : null;
    var datesSection = form ? form.querySelector("#create-trial-dates-section") : null;
    var isTrial = !!(typeSelect && typeSelect.value === "trial");
    var isRental = !!(typeSelect && typeSelect.value === "rental");
    var rentalSection = form ? form.querySelector("#create-rental-dates-section") : null;

    if (!form || !typeSelect || !datesSection) {
      return;
    }

    datesSection.style.display = isTrial ? "" : "none";
    if (rentalSection) rentalSection.style.display = isRental ? "" : "none";
    var subjectField = form.querySelector("#new-subject");
    if (isRental && subjectField && !subjectField.value.trim()) subjectField.value = "Vermietung";
    [["#new-subject", isRental ? "Название аренды:" : "Предмет:"],
     ["#new-teacher", isRental ? "Арендатор / контакт:" : "Преподаватель:"],
     ["#new-students", isRental ? "Описание / организация:" : "Группа/Ученики:"]].forEach(function (item) {
      var field = form.querySelector(item[0]);
      var label = field && field.closest("label");
      if (label && label.firstChild && label.firstChild.nodeType === 3) label.firstChild.textContent = item[1];
    });
    if (typeHint) {
      typeHint.textContent =
        isRental
          ? "Одна запись — одно помещение. Время окончания — конец брони."
          : isTrial
            ? "Для trial-занятия ниже нужно указать одну или несколько дат проведения."
            : "Оставьте авто-режим для обычного индивидуального или группового занятия.";
    }

    if (isTrial) {
      maybeApplyCreateTrialColor(form);
    }
  }

  function maybeApplyCreateTrialColor(form) {
    var currentColor = (getFieldValue(form, "#color-value") || "").trim().toUpperCase();
    var regularDefault = defaultColor("group").toUpperCase();
    var trialDefault = defaultColor("trial").toUpperCase();

    if (currentColor && currentColor !== regularDefault) {
      return;
    }

    setCreateDialogColor(form, trialDefault);
  }

  function setCreateDialogColor(form, color) {
    var colorValue = form ? form.querySelector("#color-value") : null;
    var colorPicker = form ? form.querySelector("#custom-color-picker") : null;

    if (colorValue) {
      colorValue.value = color;
    }
    if (colorPicker) {
      colorPicker.value = color;
    }
    if (form) {
      form.querySelectorAll(".color-option").forEach(function (option) {
        option.classList.toggle(
          "selected",
          (option.getAttribute("data-color") || "").toUpperCase() === color
        );
      });
    }
  }

  function attachOpenEditDialogHook() {
    if (
      typeof window.openEditDialog !== "function" ||
      window.openEditDialog.__individualHooked
    ) {
      return;
    }

    var original = window.openEditDialog;
    var wrapped = function (block) {
      var result = original.apply(this, arguments);
      bindEditFormToBlock(block);
      return result;
    };

    wrapped.__individualHooked = true;
    window.openEditDialog = wrapped;
  }

  function bindEditFormToBlock(block) {
    var form = document.getElementById("edit-form");
    var blockId;

    if (!form || !block) {
      return;
    }

    blockId = block.getAttribute("data-block-id") || "";
    form.setAttribute("autocomplete", "off");
    form.__editedBlock = block;
    if (blockId) {
      form.setAttribute("data-block-id", blockId);
    } else {
      form.removeAttribute("data-block-id");
    }
    activeEditedBlock = block;
    if (getBlockLessonType(block) === "rental" && window.TrialUI && !form.querySelector("#edit-rental-dates-section")) {
      var dates = JSON.parse(block.getAttribute("data-rental-dates") || "[]");
      var section = window.TrialUI.buildRentalDatesSection(dates);
      section.id = "edit-rental-dates-section";
      form.insertBefore(section, form.querySelector(".button-row"));
    }
  }

  function resolveEditedBlock(form) {
    var blockId;

    if (form && form.__editedBlock) {
      return form.__editedBlock;
    }
    blockId = form ? form.getAttribute("data-block-id") : "";
    if (blockId) {
      return document.querySelector(
        '.activity-block[data-block-id="' + cssEscape(blockId) + '"]'
      );
    }
    return activeEditedBlock;
  }

  function buildCreatePayload(form) {
    var building = getFieldValue(form, "#new-building");
    var day = getFieldValue(form, "#new-day");
    var room = getFieldValue(form, "#new-room").trim();
    var subject = getFieldValue(form, "#new-subject");
    var teacher = getFieldValue(form, "#new-teacher");
    var students = getFieldValue(form, "#new-students");
    var timeRange = getFieldValue(form, "#new-time").trim();
    var color = getFieldValue(form, "#color-value").trim();
    var timeInfo = parseTimeRange(timeRange);
    var colIndex =
      typeof findMatchingColumnInBuilding === "function"
        ? findMatchingColumnInBuilding(day, room, building)
        : -1;

    if (!building || !day || !room || !subject || !timeInfo) {
      return null;
    }

    var resolvedType = resolveCreateLessonType(form);

    var createPayload = {
      building: building,
      day: day,
      room: room,
      subject: subject,
      teacher: teacher,
      students: students,
      lesson_type: resolvedType,
      start_time: timeInfo.start_time,
      end_time: timeInfo.end_time,
      start_row: timeInfo.start_row,
      row_span: timeInfo.row_span,
      color: color || defaultColor(resolvedType),
      col_index: colIndex >= 0 ? colIndex : undefined,
    };
    if (resolvedType === "trial" && window.TrialUI) {
      createPayload.trial_dates = collectCreateTrialDates(form);
    }
    if (resolvedType === "rental" && window.TrialUI) {
      createPayload.rental_dates = window.TrialUI.collectRentalDates(form.querySelector("#create-rental-dates-section"));
    }
    return createPayload;
  }

  function resolveCreateLessonType(form) {
    var typeSelectEl = form ? form.querySelector("#new-lesson-type") : null;
    var explicitType = typeSelectEl ? typeSelectEl.value : "";

    if (explicitType === "rental" || currentRole() === "organizer") return "rental";
    if (explicitType === "trial") {
      return "trial";
    }
    return inferLessonType(getFieldValue(form, "#new-subject"));
  }

  function collectCreateTrialDates(form) {
    var datesSectionEl = form ? form.querySelector("#create-trial-dates-section") : null;
    return window.TrialUI ? window.TrialUI.collectTrialDates(datesSectionEl || form) : [];
  }

  function collectEditTrialDates(form) {
    var datesSectionEl = form ? form.querySelector("#edit-trial-dates-section") : null;
    return window.TrialUI ? window.TrialUI.collectTrialDates(datesSectionEl || form) : [];
  }

  function buildEditPayload(form, block) {
    var building = getFieldValue(form, "#edit-building");
    var subject = getFieldValue(form, "#edit-subject");
    var teacher = getFieldValue(form, "#edit-teacher");
    var students = getFieldValue(form, "#edit-students");
    var room = getFieldValue(form, "#edit-room").trim();
    var timeRange = getFieldValue(form, "#edit-time").trim();
    var timeInfo = parseTimeRange(timeRange);
    var day = block.getAttribute("data-day") || "";
    var colIndex =
      typeof findMatchingColumnInBuilding === "function"
        ? findMatchingColumnInBuilding(day, room, building)
        : -1;

    if (!building || !day || !room || !subject || !timeInfo) {
      return null;
    }

    var currentType = getBlockLessonType(block);
    var editResolvedType = currentType;

    var editPayload = {
      building: building,
      day: day,
      room: room,
      subject: subject,
      teacher: teacher,
      students: students,
      lesson_type: editResolvedType,
      start_time: timeInfo.start_time,
      end_time: timeInfo.end_time,
      start_row: timeInfo.start_row,
      row_span: timeInfo.row_span,
      color: block.style.backgroundColor || defaultColor(editResolvedType),
      col_index: colIndex >= 0 ? colIndex : undefined,
    };
    if (editResolvedType === "trial" && window.TrialUI) {
      var editDatesSection = form ? form.querySelector("#edit-trial-dates-section") : null;
      editPayload.trial_dates = window.TrialUI.collectTrialDates(editDatesSection || form);
    }
    if (editResolvedType === "rental" && window.TrialUI) {
      editPayload.rental_dates = window.TrialUI.collectRentalDates(form.querySelector("#edit-rental-dates-section"));
    }
    return editPayload;
  }

  function getCreateValidationError(form) {
    var error = validateBlockInputs(
      getFieldValue(form, "#new-building"),
      getFieldValue(form, "#new-day"),
      getFieldValue(form, "#new-room").trim(),
      getFieldValue(form, "#new-subject"),
      getFieldValue(form, "#new-time").trim()
    );

    if (error) {
      return error;
    }
    if (resolveCreateLessonType(form) === "trial" && collectCreateTrialDates(form).length === 0) {
      return "Для trial-занятия нужно указать хотя бы одну дату проведения.";
    }
    if (resolveCreateLessonType(form) === "rental") {
      return window.TrialUI.validateRentalDates(form.querySelector("#create-rental-dates-section"), getFieldValue(form, "#new-day"));
    }
    if (getFieldValue(form, "#new-day") === "So" && resolveCreateLessonType(form) !== "trial") {
      return "Воскресенье доступно только для trial-занятий.";
    }
    return null;
  }

  function getEditValidationError(form) {
    var editedBlock = resolveEditedBlock(form);
    var error = validateBlockInputs(
      getFieldValue(form, "#edit-building"),
      "x",
      getFieldValue(form, "#edit-room").trim(),
      getFieldValue(form, "#edit-subject"),
      getFieldValue(form, "#edit-time").trim()
    );

    if (error) {
      return error;
    }
    if (editedBlock && getBlockLessonType(editedBlock) === "rental") {
      return window.TrialUI.validateRentalDates(form.querySelector("#edit-rental-dates-section"), editedBlock.getAttribute("data-day"));
    }
    if (
      editedBlock &&
      getBlockLessonType(editedBlock) === "trial" &&
      collectEditTrialDates(form).length === 0
    ) {
      return "Для trial-занятия нужно указать хотя бы одну дату проведения.";
    }
    return null;
  }

  function validateBlockInputs(building, day, room, subject, timeRange) {
    var timeInfo = parseTimeRange(timeRange);

    if (!building || !day || !room || !subject) {
      return "Пожалуйста, заполните обязательные поля занятия.";
    }
    if (/[<>&"']/.test(room)) {
      return "Название кабинета содержит недопустимые символы: < > & \" '.";
    }
    if (!timeInfo) {
      return "Пожалуйста, введите время в формате ЧЧ:ММ-ЧЧ:ММ.";
    }
    if (timeInfo.start_row < 0 || timeInfo.row_span < 1) {
      return "Время занятия выходит за пределы сетки расписания.";
    }
    return null;
  }

  function parseTimeRange(value) {
    var match = (value || "").trim().match(/^(\d{2}):(\d{2})-(\d{2}):(\d{2})$/);
    var startMinutes;
    var endMinutes;
    var gridStartValue;
    var interval;

    if (!match) {
      return null;
    }

    startMinutes = parseInt(match[1], 10) * 60 + parseInt(match[2], 10);
    endMinutes = parseInt(match[3], 10) * 60 + parseInt(match[4], 10);
    if (startMinutes >= endMinutes) {
      return null;
    }

    gridStartValue = typeof gridStart !== "undefined" ? gridStart : 9 * 60;
    interval = typeof timeInterval !== "undefined" ? timeInterval : 5;

    return {
      start_time: match[1] + ":" + match[2],
      end_time: match[3] + ":" + match[4],
      start_row: Math.floor((startMinutes - gridStartValue) / interval),
      row_span: Math.floor((endMinutes - startMinutes) / interval),
    };
  }

  function getFieldValue(root, selector) {
    var field = root.querySelector(selector);
    return field ? field.value || "" : "";
  }

  function getBlockLessonType(block) {
    return block.getAttribute("data-lesson-type") || inferLessonType(getBlockSubject(block));
  }

  function getBlockSubject(block) {
    var strong = block.querySelector("strong");
    if (strong) {
      return strong.textContent || "";
    }
    return stripHtml(((block.innerHTML || "").split(/<br\s*\/?>/i)[0] || ""));
  }

  function inferLessonType(subject) {
    if (typeof classifyLessonType === "function") {
      return classifyLessonType(subject || "");
    }
    if ((subject || "").indexOf("Nachhilfe") !== -1) {
      return "nachhilfe";
    }
    if ((subject || "").indexOf("Ind.") !== -1) {
      return "individual";
    }
    return "group";
  }

  function defaultColor(lessonType) {
    if (lessonType === "nachhilfe") return "#D8F0FF";
    if (lessonType === "trial") return "#E8F5E9";
    return "#FFF1BF";
  }

  function stripHtml(value) {
    return String(value || "").replace(/<[^>]+>/g, "").trim();
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(String(value || ""));
    }
    return String(value || "").replace(/["\\]/g, "\\$&");
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
