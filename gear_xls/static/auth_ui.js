(function () {
  "use strict";

  var t = window.SchedGenI18n.t;

  // Hidden from a user without rights to change anything (window.SCHEDGEN_ACCESS.can_edit).
  var VIEW_ONLY_SELECTORS = [
    "#menuButton",
    "#menuDropdown",
    "#create-block-button",
    "#toggle-add-mode",
    "#delete-block-button",
    ".col-add-btn",
    ".col-delete-btn",
  ];
  // The server operations of the admin.
  var ADMIN_SELECTORS = ["#exportToExcel"];

  var EDIT_SELECTORS = [
    "#create-block-button",
    "#toggle-add-mode",
    "#delete-block-button",
    "#menuItemAddColumn",
    ".col-add-btn",
    ".col-delete-btn",
  ];

  // Shown to the admin in edit mode only; applied after the lists above.
  var ADMIN_EDIT_SELECTORS = ["#menuItemNewSchedule"];

  var TYPE_LABELS = {
    group: t("common.type.group"),
    individual: t("common.type.individual"),
    nachhilfe: "Nachhilfe",
    trial: t("common.type.trial"),
    rental: t("common.type.rental"),
    project: t("common.type.project"),
  };
  var NEUTRAL_PROJECT_COLOR = "#78909c";
  var LANGS = ["ru", "de"];
  // Open forms with input (lesson dialogs, a new column, backups): switching the language reloads the page.
  var INPUT_DIALOGS =
    "#edit-form, #create-form, #addColumnOverlay, .schedgen-backup-create-modal, .schedgen-backup-restore-modal";

  var isEditMode = false;

  function currentRole() {
    return window.USER_ROLE || "viewer";
  }

  function currentUser() {
    return window.CURRENT_USER || "";
  }

  // The rights of this user as the server gives them to the page (gear_xls/access.py):
  // {role, types, projects: "*" | [keys], can_edit, hide_students}. Without them: none.
  function access() {
    var value = window.SCHEDGEN_ACCESS || {};

    return {
      role: value.role || currentRole(),
      types: Array.isArray(value.types) ? value.types : [],
      projects: value.projects === "*" ? "*" : Array.isArray(value.projects) ? value.projects : [],
      canEdit: !!value.can_edit,
      hideStudents: !!value.hide_students,
    };
  }

  // The user may change something; the controls of editing follow it.
  function isEditableRole() {
    return access().canEdit;
  }

  function canEditNow() {
    return isEditableRole() && isEditMode;
  }

  // Catalogs are extended by the roles of other types than bookings (lesson_rules.CATALOG_ROLES).
  function canAddCatalog() {
    return access().types.some(function (type) {
      return type !== "project";
    });
  }

  function getBlockLessonType(block) {
    return block ? block.getAttribute("data-lesson-type") || "group" : "group";
  }

  // {lesson_type, project} of a lesson record or of its block.
  function layerOf(subject) {
    if (subject && typeof subject.getAttribute === "function") {
      return { lesson_type: getBlockLessonType(subject), project: subject.getAttribute("data-project") || "" };
    }
    return { lesson_type: (subject && subject.lesson_type) || "group", project: (subject && subject.project) || "" };
  }

  // The one check of the page: may this user change (create, move, edit, delete) the record
  // or block? The layer is its type, for a booking the type and its project, as the server
  // checks it with Access.permits.
  function canMutate(subject) {
    var rights = access();
    var layer = layerOf(subject);

    if (rights.types.indexOf(layer.lesson_type) === -1) return false;
    if (layer.lesson_type !== "project") return true;
    return rights.projects === "*" || rights.projects.indexOf(layer.project) !== -1;
  }

  // --- Projects --------------------------------------------------------------------------

  function projectList() {
    return Array.isArray(window.SCHEDGEN_PROJECTS) ? window.SCHEDGEN_PROJECTS : [];
  }

  // {key, name, label, color} of a project; a key missing in projects.json is shown as it is,
  // with the neutral color.
  function project(key) {
    var found = projectList().filter(function (item) {
      return item.key === key;
    })[0];

    if (found) {
      return { key: found.key, name: found.name || found.key, label: found.label || found.name || found.key,
        color: found.color || NEUTRAL_PROJECT_COLOR, known: true };
    }
    return { key: key || "", name: key || "—", label: key || "—", color: NEUTRAL_PROJECT_COLOR, known: false };
  }

  // Projects of projects.json whose bookings this user may create.
  function bookingProjects() {
    return projectList()
      .filter(function (item) {
        return canMutate({ lesson_type: "project", project: item.key });
      })
      .map(function (item) {
        return project(item.key);
      });
  }

  function typeLabel(subject) {
    var layer = layerOf(subject);

    if (layer.lesson_type === "project") return t("common.type.project_named", { project: project(layer.project).name });
    return TYPE_LABELS[layer.lesson_type] || layer.lesson_type;
  }

  // Why the user may not change it; action: "create", "edit" or "delete".
  function deniedMessage(subject, action) {
    var key = action === "delete" ? "common.denied.delete" : action === "create" ? "common.denied.create" : "common.denied.edit";

    return t(key, { type: typeLabel(subject) });
  }

  function roleLabel() {
    var rights = access();
    var labels = {
      admin: t("common.role.admin"),
      editor: t("common.role.editor"),
      organizer: t("common.role.organizer"),
      manager: t("common.role.manager"),
      viewer: t("common.role.viewer"),
    };

    if (rights.role === "project_lead") {
      return t("common.role.project_lead", { projects: Array.isArray(rights.projects) && rights.projects.length
        ? rights.projects.map(function (key) {
            return project(key).name;
          }).join(", ")
        : "—" });
    }
    return labels[rights.role] || rights.role || t("common.role.user");
  }

  function stopEvent(event) {
    if (!event) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    if (typeof event.stopImmediatePropagation === "function") {
      event.stopImmediatePropagation();
    }
  }

  function cancelUnauthorizedResize(event) {
    if (typeof handleResizeMouseUp === "function" && window.isResizing) {
      try {
        handleResizeMouseUp(event || {});
      } catch (error) {
        console.warn("Failed to cancel protected resize:", error);
      }
    }
  }

  function init() {
    injectNav();
    ensureBaseStyles();
    syncShellOffsets();
    ensureDomObserver();
    applyRoleRestrictions();
    syncShellOffsets();
    ensureResizeHandler();
  }

  function injectNav() {
    var nav;
    var editorTools;
    var statusPanel;
    var statusText;
    var statusActions;
    var publicationLine;
    var searchSlot;
    var form;
    var logoutButton;

    if (!document.body || document.getElementById("schedgen-nav")) {
      return;
    }

    nav = createElement("nav", "schedgen-nav");
    nav.id = "schedgen-nav";
    // Keep editor controls and search in one stable zone so lock-state updates
    // can rerender buttons without destroying the search mount point.
    editorTools = createElement("div", "nav-editor-tools");
    editorTools.id = "schedgen-nav-editor-tools";
    statusPanel = createElement("div", "nav-lock-controls");
    statusPanel.id = "schedgen-nav-lock-controls";
    statusText = createElement("span", "nav-lock-status");
    statusText.id = "schedgen-nav-lock-status";
    statusActions = createElement("span", "nav-lock-actions");
    statusActions.id = "schedgen-nav-lock-actions";
    // Search UI is mounted by a separate module into this dedicated slot.
    searchSlot = createElement("div", "nav-search-slot");
    searchSlot.id = "schedgen-nav-search-slot";
    searchSlot.setAttribute("data-ui-slot", "schedule-search");
    statusPanel.appendChild(statusText);
    statusPanel.appendChild(statusActions);
    editorTools.appendChild(statusPanel);
    // The admin's line about the last publication (filled by lesson_edit.js).
    publicationLine = createElement("span", "nav-publication");
    publicationLine.id = "schedgen-nav-publication";
    publicationLine.style.display = "none";
    editorTools.appendChild(publicationLine);
    editorTools.appendChild(searchSlot);
    nav.appendChild(createElement("span", "nav-brand", "Kolibri SchedGen"));
    nav.appendChild(createLink("/schedule", t("common.nav.schedule")));
    nav.appendChild(createLink("/rooms", t("common.nav.rooms")));
    nav.appendChild(editorTools);
    nav.appendChild(
      createElement(
        "span",
        "nav-user",
        (window.DISPLAY_NAME || currentUser() || t("common.nav.user")) +
          " (" +
          roleLabel() +
          ")"
      )
    );

    form = document.createElement("form");
    form.method = "post";
    form.action = "/logout";
    form.style.display = "inline";

    nav.appendChild(createLanguageSwitch());

    logoutButton = createElement("button", "nav-logout-btn", t("common.nav.logout"));
    logoutButton.type = "submit";
    form.appendChild(logoutButton);
    nav.appendChild(form);

    document.body.insertBefore(nav, document.body.firstChild);
    document.body.classList.add("schedgen-nav-active");
  }

  // RU / DE: the language of the session until the logout (POST /api/ui-language), then a reload.
  function createLanguageSwitch() {
    var current = window.SchedGenI18n.lang;
    var box = createElement("span", "nav-lang");

    box.id = "schedgen-nav-lang";
    box.setAttribute("role", "group");
    box.setAttribute("aria-label", t("common.lang.switch"));
    box.title = t("common.lang.switch");
    LANGS.forEach(function (lang) {
      var button = createElement("button", "nav-lang-btn" + (lang === current ? " active" : ""), lang.toUpperCase());

      button.type = "button";
      button.setAttribute("data-lang", lang);
      button.setAttribute("aria-pressed", lang === current ? "true" : "false");
      button.addEventListener("click", function () {
        switchLanguage(lang);
      });
      box.appendChild(button);
    });
    return box;
  }

  function hasOpenInput() {
    return !!(window.editDialogOpen || document.querySelector(INPUT_DIALOGS));
  }

  // Input is never lost silently: an open form asks first. The edit mode is off after the
  // reload, as after any reload.
  function switchLanguage(lang) {
    if (lang === window.SchedGenI18n.lang) return Promise.resolve(false);
    if (hasOpenInput() && !window.confirm(t("common.lang.confirm_discard"))) return Promise.resolve(false);
    return fetch("/api/ui-language", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ lang: lang }),
    })
      .then(function (response) {
        if (!response.ok) throw new Error("HTTP " + response.status);
        window.location.reload();
        return true;
      })
      .catch(function (error) {
        console.warn("Language switch failed:", error);
        window.alert(t("common.lang.failed"));
        return false;
      });
  }

  function setNavEditorState(options) {
    var panel = document.getElementById("schedgen-nav-lock-controls");
    var status = document.getElementById("schedgen-nav-lock-status");
    var actions = document.getElementById("schedgen-nav-lock-actions");

    if (!panel || !status || !actions) {
      return;
    }

    panel.className = "nav-lock-controls";
    if (options && options.mode) {
      panel.classList.add("mode-" + options.mode);
    }

    status.textContent = (options && options.message) || "";
    actions.textContent = "";

    ((options && options.buttons) || []).forEach(function (buttonConfig) {
      var button = createElement(
        "button",
        "nav-lock-btn",
        buttonConfig.label || ""
      );

      button.type = "button";
      if (buttonConfig.kind) {
        button.classList.add(buttonConfig.kind);
      }
      button.addEventListener("click", buttonConfig.onClick);
      actions.appendChild(button);
    });

    panel.style.display =
      status.textContent || actions.childElementCount ? "flex" : "none";
    syncShellOffsets();
  }

  // One line about the last publication; empty text hides it. stale: data changed after it.
  function setNavPublication(text, stale) {
    var line = document.getElementById("schedgen-nav-publication");

    if (!line) {
      return;
    }
    line.textContent = text || "";
    line.classList.toggle("stale", !!stale);
    line.style.display = text ? "" : "none";
    syncShellOffsets();
  }

  function syncShellOffsets() {
    var nav = document.getElementById("schedgen-nav");
    var stickyButtons = document.querySelector(".sticky-buttons");
    var navHeight = nav ? nav.offsetHeight : 44;
    var toolbarHeight = stickyButtons ? stickyButtons.offsetHeight : 0;

    if (!document.body) {
      return;
    }

    document.body.classList.add("schedgen-nav-active");
    document.documentElement.style.setProperty(
      "--schedgen-nav-height",
      navHeight + "px"
    );
    document.documentElement.style.setProperty(
      "--schedgen-toolbar-height",
      toolbarHeight + "px"
    );
    document.documentElement.style.setProperty(
      "--schedgen-banner-top",
      navHeight + toolbarHeight + "px"
    );
    document.body.style.paddingTop = navHeight + toolbarHeight + 4 + "px";
  }

  function ensureResizeHandler() {
    if (window.__schedgenShellResizeBound) {
      return;
    }

    window.__schedgenShellResizeBound = true;
    window.addEventListener("resize", syncShellOffsets);
  }

  function getSearchSlot() {
    // Expose a stable lookup so external UI modules do not depend on nav internals.
    return document.getElementById("schedgen-nav-search-slot");
  }

  function createElement(tag, className, text) {
    var element = document.createElement(tag);
    if (className) {
      element.className = className;
    }
    if (typeof text !== "undefined") {
      element.textContent = text;
    }
    return element;
  }

  function createLink(href, text) {
    var link = createElement("a", "nav-link", text);
    link.href = href;
    return link;
  }

  function addStyleOnce(id, cssText) {
    var style;

    if (document.getElementById(id)) {
      return;
    }

    style = document.createElement("style");
    style.id = id;
    style.textContent = cssText;
    document.head.appendChild(style);
  }

  function ensureBaseStyles() {
    addStyleOnce(
      "schedgen-auth-ui-style",
      [
        "body.schedgen-readonly .activity-block { pointer-events: none !important; }",
        "body.schedgen-readonly .drag-handle,",
        "body.schedgen-readonly [data-drag-handle] { pointer-events: none !important; }",
        'body.schedgen-readonly .activity-block[data-lesson-type="group"] { cursor: default !important; }',
      ].join("\n")
    );
  }

  function ensureDomObserver() {
    if (document.body.__authUiObserverAttached) {
      return;
    }

    document.body.__authUiObserverAttached = true;
    new MutationObserver(function () {
      syncShellOffsets();
      syncUiState();
      processForeignBlocks();
    }).observe(document.body, { childList: true, subtree: true });
  }

  function applyRoleRestrictions() {
    attachEditorEventGuards();
    syncUiState();
    processForeignBlocks();
  }

  function syncUiState() {
    var readonly = !canEditNow();

    document.body.setAttribute("data-user-role", currentRole());
    toggleSelectors(VIEW_ONLY_SELECTORS, !isEditableRole());
    toggleSelectors(ADMIN_SELECTORS, currentRole() !== "admin");
    toggleSelectors(EDIT_SELECTORS, readonly);
    toggleSelectors(ADMIN_EDIT_SELECTORS, currentRole() !== "admin" || readonly);
    document.body.classList.toggle("schedgen-readonly", readonly);

    if (readonly) {
      deactivateEditModes();
    }
  }

  function toggleSelectors(selectors, hidden) {
    selectors.forEach(function (selector) {
      document.querySelectorAll(selector).forEach(function (element) {
        element.style.display = hidden ? "none" : "";
      });
    });
  }

  function deactivateEditModes() {
    var addModeButton = document.getElementById("toggle-add-mode");
    var deleteButton = document.getElementById("delete-block-button");

    if (addModeButton && addModeButton.classList.contains("active")) {
      addModeButton.click();
    }
    if (deleteButton && deleteButton.classList.contains("active")) {
      deleteButton.click();
    }
  }

  function foreignBlock(event) {
    var block = event.target && event.target.closest ? event.target.closest(".activity-block") : null;

    return block && canEditNow() && !canMutate(block) ? block : null;
  }

  // Blocks of other layers in the edit mode: no gesture starts, a deletion is refused with
  // the reason, a double click opens the card of the record instead of the edit dialog.
  function attachEditorEventGuards() {
    if (document.body.__editorGuardAttached) {
      return;
    }

    document.body.__editorGuardAttached = true;

    document.addEventListener(
      "mousedown",
      function (event) {
        if (!foreignBlock(event) || event.button === 2) {
          return;
        }
        cancelUnauthorizedResize(event);
        stopEvent(event);
      },
      true
    );

    document.addEventListener(
      "click",
      function (event) {
        var block = foreignBlock(event);

        if (!block || !document.body.classList.contains("delete-mode")) {
          return;
        }
        stopEvent(event);
        alert(deniedMessage(block, "delete"));
      },
      true
    );

    document.addEventListener(
      "dblclick",
      function (event) {
        var block = foreignBlock(event);

        if (!block) {
          return;
        }
        stopEvent(event);
        if (window.SchedGenProjectUI) {
          window.SchedGenProjectUI.showCard(block);
        } else {
          alert(deniedMessage(block, "edit"));
        }
      },
      true
    );
  }

  // In the edit mode a block the user may not change shows no move cursor.
  function processForeignBlocks() {
    if (!canEditNow()) {
      return;
    }
    document.querySelectorAll(".activity-block").forEach(function (block) {
      var cursor = canMutate(block) ? "" : "default";

      if (block.style.cursor !== cursor) {
        block.style.cursor = cursor;
      }
    });
  }

  function refreshCompactRowsAfterEditModeChange() {
    if (
      window.ScheduleCompactRows &&
      typeof window.ScheduleCompactRows.refresh === "function"
    ) {
      window.ScheduleCompactRows.refresh();
    } else if (typeof window.updateActivityPositions === "function") {
      window.updateActivityPositions();
    }
  }

  function setEditMode(enabled) {
    var previousEditMode = isEditMode;

    if (
      enabled &&
      window.ScheduleSearch &&
      typeof window.ScheduleSearch.prepareForEditMode === "function"
    ) {
      window.ScheduleSearch.prepareForEditMode();
    }

    isEditMode = !!enabled;
    syncUiState();
    processForeignBlocks();
    if (
      window.ScheduleSearch &&
      typeof window.ScheduleSearch.handleEditModeChange === "function"
    ) {
      window.ScheduleSearch.handleEditModeChange(isEditMode);
    }
    if (isEditMode !== previousEditMode) {
      refreshCompactRowsAfterEditModeChange();
      document.dispatchEvent(
        new CustomEvent("schedgen:edit-mode-change", {
          detail: { enabled: isEditMode },
        })
      );
    }
  }

  window.SchedGenAuthUI = {
    init: init,
    currentRole: currentRole,
    currentUser: currentUser,
    access: access,
    isEditableRole: isEditableRole,
    canMutate: canMutate,
    canAddCatalog: canAddCatalog,
    deniedMessage: deniedMessage,
    typeLabel: typeLabel,
    project: project,
    bookingProjects: bookingProjects,
    getBlockLessonType: getBlockLessonType,
    isEditMode: function () {
      return isEditMode;
    },
    setEditMode: setEditMode,
    setNavEditorState: setNavEditorState,
    setNavPublication: setNavPublication,
    switchLanguage: switchLanguage,
    getSearchSlot: getSearchSlot,
    syncShellOffsets: syncShellOffsets,
  };

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
