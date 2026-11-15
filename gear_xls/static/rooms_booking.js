(function () {
  "use strict";

  // Project bookings around the room report.
  // - /rooms (static/rooms_report.js): the look of a slot in the occupancy table (class,
  //   text, tooltip, the project color) and the notes about dated slots.
  // - /schedule (static/rooms_schedule_focus.js): the button «Забронировать» in the notice
  //   of the free place; it turns editing on and opens the create dialog filled with the
  //   place. A place taken meanwhile is refused by the server (ROOM_OCCUPIED, phase 02).
  // Rights and projects come from SchedGenAuthUI (window.SCHEDGEN_ACCESS / _PROJECTS).

  var t = window.SchedGenI18n.t;
  var NEUTRAL_COLOR = "#78909c";
  // Share of white in the fill of a booking, as SchedGenProjectUI.fill on the editor page.
  var TINT = 0.82;

  function auth() {
    return window.SchedGenAuthUI;
  }

  // --- Slots of the room report -----------------------------------------------------------

  function isBooking(slot) {
    return !!slot && slot.lesson_type === "project";
  }

  function projectColor(slot) {
    var color = String((slot && slot.project_color) || "");
    return /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : NEUTRAL_COLOR;
  }

  function tint(color) {
    var value = parseInt(color.slice(1), 16);

    return "#" + [(value >> 16) & 255, (value >> 8) & 255, value & 255]
      .map(function (channel) {
        var mixed = Math.round(channel + (255 - channel) * TINT);
        return (mixed < 16 ? "0" : "") + mixed.toString(16);
      })
      .join("");
  }

  function projectName(slot) {
    return slot.project_name || slot.project || "—";
  }

  function dates(slot) {
    return Array.isArray(slot.rental_dates) ? slot.rental_dates : [];
  }

  // How often a rental or a booking takes place; "" for the other types.
  function scheduleLabel(slot) {
    if (slot.lesson_type === "rental") {
      return dates(slot).length ? t("rooms.slot.rental_dates", { dates: dates(slot).join(", ") }) : t("rooms.slot.rental_weekly");
    }
    if (isBooking(slot)) {
      return dates(slot).length ? t("rooms.slot.booking_dates", { dates: dates(slot).join(", ") }) : t("rooms.slot.booking_weekly");
    }
    return "";
  }

  // The line of the notes about dated limits: a rental or a booking with dates; "" otherwise.
  function datedNote(slot) {
    if (!slot || !dates(slot).length) return "";
    if (slot.lesson_type === "rental") return scheduleLabel(slot);
    if (isBooking(slot)) return t("rooms.slot.booking_note", { project: projectName(slot), dates: dates(slot).join(", ") });
    return "";
  }

  function nonEmpty(parts) {
    return parts
      .map(function (part) {
        return String(part || "").trim();
      })
      .filter(function (part) {
        return !!part;
      });
  }

  // The tooltip: only filled parts, so hidden names of pupils (students "" for a project
  // lead) leave no empty separators.
  function slotTitle(slot) {
    var subject = String(slot.subject || "").trim();

    if (isBooking(slot)) {
      return nonEmpty([
        t("rooms.slot.booking_title", { project: projectName(slot) }),
        subject !== projectName(slot) ? subject : "",
        slot.teacher,
        slot.students,
        scheduleLabel(slot),
      ]).join(" / ");
    }
    return nonEmpty([nonEmpty([subject, slot.students]).join(" "), slot.teacher, scheduleLabel(slot)]).join(" / ");
  }

  // {cls, text, title, style} of a table cell of an occupied slot.
  function slotCell(slot) {
    var color;

    if (isBooking(slot)) {
      color = projectColor(slot);
      return {
        cls: "slot-booking",
        text: (slot.project_label || projectName(slot)) + (dates(slot).length ? " 📅" : ""),
        title: slotTitle(slot),
        style: "background:" + tint(color) + ";box-shadow:inset 4px 0 0 " + color + ";color:" + color,
      };
    }
    if (slot.lesson_type === "rental") {
      return { cls: "slot-busy-ind", text: t("rooms.slot.rental") + (dates(slot).length ? " 📅" : ""), title: slotTitle(slot), style: "" };
    }
    return {
      cls: /^(individual|nachhilfe|trial)$/i.test(slot.lesson_type || "") ? "slot-busy-ind" : "slot-busy",
      text: String(slot.subject || "").slice(0, 10) || "*",
      title: slotTitle(slot),
      style: "",
    };
  }

  // --- «Забронировать» on the schedule page -------------------------------------------------

  function parseClock(value) {
    var match = /^(\d{1,2}):(\d{2})$/.exec(String(value || "").trim());
    return match ? parseInt(match[1], 10) * 60 + parseInt(match[2], 10) : -1;
  }

  function formatClock(minutes) {
    return String(Math.floor(minutes / 60)).padStart(2, "0") + ":" + String(minutes % 60).padStart(2, "0");
  }

  // "HH:MM-HH:MM" of the dialog: the start of the window plus the requested duration when it
  // fits, otherwise the whole window.
  function dialogTime(target) {
    var start = parseClock(target.start);
    var end = parseClock(target.end);
    var duration = parseInt(target.duration, 10) || 0;

    if (duration > 0 && start + duration <= end) end = start + duration;
    return formatClock(start) + "-" + formatClock(end);
  }

  function canBook() {
    return !!(auth() && auth().isEditableRole() && auth().bookingProjects().length);
  }

  function fire(node, name) {
    if (typeof node.dispatchEvent === "function") node.dispatchEvent(new window.Event(name, { bubbles: true }));
  }

  function options(select) {
    return select ? Array.prototype.slice.call(select.querySelectorAll("option")) : [];
  }

  function hasOption(select, value) {
    return options(select).some(function (option) {
      return option.value === value;
    });
  }

  // Sets a select of the form and lets the dialog follow (columns, room, type parts).
  function choose(form, selector, value) {
    var select = form.querySelector(selector);

    if (!select || !hasOption(select, value)) return false;
    if (select.value !== value) {
      select.value = value;
      fire(select, "change");
    }
    return true;
  }

  // Fills the create dialog of block_creation_dialog.js with the place: building and day,
  // the column of the room (a new one when the day has none), the time and, for a user with
  // one project, its booking type.
  function fillCreateForm(form, target, colIndex) {
    var room;
    var time;
    var projects;

    if (!form) return false;
    choose(form, "#new-building", target.building);
    choose(form, "#new-day", target.day);
    if (!choose(form, "#new-column", String(colIndex))) choose(form, "#new-column", "__new__");
    // A new column takes the room of the place; a chosen one gives its own room.
    room = form.querySelector("#new-room");
    if (room && (form.querySelector("#new-column").value === "__new__" || !String(room.value || "").trim())) {
      room.value = target.room;
    }
    time = form.querySelector("#new-time");
    if (time) time.value = dialogTime(target);
    projects = auth().bookingProjects();
    if (projects.length === 1) choose(form, "#new-lesson-type", "project:" + projects[0].key);
    return true;
  }

  function startRow(target) {
    var gridStart = typeof window.gridStart === "number" ? window.gridStart : 9 * 60;
    var interval = typeof window.timeInterval === "number" ? window.timeInterval : 5;

    return Math.max(0, Math.floor((parseClock(target.start) - gridStart) / interval));
  }

  // The click on «Забронировать»: editing on, the create dialog filled with the place.
  function book(target, colIndex) {
    if (!canBook() || typeof window.openCreateBlockDialog !== "function" || window.editDialogOpen) return false;
    if (!auth().isEditMode()) auth().setEditMode(true);
    // The dialog builds its form, with the type parts of individual_ui.js, at once.
    window.openCreateBlockDialog(null, target.day, colIndex, startRow(target), target.building);
    return fillCreateForm(document.getElementById("create-form"), target, colIndex);
  }

  // Adds the button to the notice of the free place for users who may book.
  function addBookButton(notice, target, colIndex) {
    var button;

    if (!notice || !canBook()) return null;
    button = document.createElement("button");
    button.type = "button";
    button.className = "rooms-schedule-book-button";
    button.textContent = t("rooms.book.button");
    button.addEventListener("click", function () {
      book(target, colIndex);
    });
    notice.appendChild(button);
    return button;
  }

  window.SchedGenRoomsBooking = {
    slotCell: slotCell,
    slotTitle: slotTitle,
    datedNote: datedNote,
    dialogTime: dialogTime,
    canBook: canBook,
    fillCreateForm: fillCreateForm,
    book: book,
    addBookButton: addBookButton,
  };
})();
