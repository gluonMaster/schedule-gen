// Backups and restore of the schedule database in the admin's menu.
// Nobody has to stop working: a backup is a snapshot of the database; a restore is one
// server transaction with a new epoch. Other pages learn about it from the change feed
// and reload the data (schedule_store.js); this page reloads right after the answer.
(function () {
  "use strict";

  var t = window.SchedGenI18n.t;
  var KIND_LABELS = {
    manual: t("admin.backup.kind.manual"),
    safety: t("admin.backup.kind.safety"),
    uploaded: t("admin.backup.kind.uploaded"),
    auto: t("admin.backup.kind.auto"),
  };

  function authUi() {
    return window.SchedGenAuthUI || null;
  }

  function store() {
    return window.SchedGenStore || null;
  }

  function currentRole() {
    return window.USER_ROLE || "viewer";
  }

  function isAdmin() {
    return currentRole() === "admin";
  }

  function init() {
    if (!authUi()) {
      return;
    }

    ensureStyles();

    if (isAdmin()) {
      insertAdminMenuItems();
    }
  }

  function insertAdminMenuItems() {
    var dropdown = document.getElementById("menuDropdown");
    var separator;
    var createItem;
    var restoreItem;

    if (!dropdown || document.getElementById("schedgen-menu-backup-create")) {
      return;
    }

    separator = document.createElement("div");
    separator.id = "schedgen-menu-backup-separator";
    separator.className = "schedgen-menu-separator";

    createItem = createMenuItem(
      "schedgen-menu-backup-create",
      t("admin.backup.create"),
      openCreateBackupModal
    );
    restoreItem = createMenuItem(
      "schedgen-menu-backup-restore",
      t("admin.backup.restore"),
      openRestoreModal
    );

    dropdown.appendChild(separator);
    dropdown.appendChild(createItem);
    dropdown.appendChild(restoreItem);
  }

  function createMenuItem(id, label, handler) {
    var item = document.createElement("div");

    item.id = id;
    item.className = "menu-item";
    item.textContent = label;
    item.addEventListener("click", function (event) {
      event.stopPropagation();
      if (typeof window.closeMenu === "function") {
        window.closeMenu();
      }
      handler();
    });
    return item;
  }

  function openCreateBackupModal() {
    var modal = createModal(t("admin.backup.create"), "schedgen-backup-create-modal");
    var label = createElement("label", "schedgen-backup-field");
    var labelText = createElement("span", null, t("admin.backup.comment"));
    var comment = document.createElement("textarea");
    var downloadLabel = createElement("label", "schedgen-backup-checkbox");
    var download = document.createElement("input");
    var createBackupButton = createButton(t("admin.backup.create_button"), "primary", null);
    var cancelButton = createButton(t("common.action.cancel"), "secondary", modal.close);

    comment.maxLength = 500;
    comment.rows = 3;
    comment.placeholder = t("admin.backup.optional");
    label.appendChild(labelText);
    label.appendChild(comment);

    download.type = "checkbox";
    downloadLabel.appendChild(download);
    downloadLabel.appendChild(
      document.createTextNode(t("admin.backup.download_after"))
    );

    createBackupButton.addEventListener("click", function () {
      createBackup(modal, comment.value, download.checked, createBackupButton);
    });

    modal.body.appendChild(label);
    modal.body.appendChild(downloadLabel);
    modal.footer.appendChild(cancelButton);
    modal.footer.appendChild(createBackupButton);
    document.body.appendChild(modal.overlay);
    comment.focus();
  }

  function createBackup(modal, comment, download, createButton) {
    setButtonBusy(createButton, true);
    modal.setStatus(t("admin.backup.creating"));

    requestJson("/api/backups", {
      method: "POST",
      body: { comment: comment || "" },
    }).then(function (result) {
      var backup;

      setButtonBusy(createButton, false);
      if (!result) {
        modal.setStatus(t("admin.backup.create_failed"), true);
        return;
      }
      if (!result.response.ok || !result.data.ok) {
        modal.setStatus(errorMessage(result.data, t("admin.backup.create_failed")), true);
        return;
      }

      backup = result.data.backup || {};
      modal.setStatus(t("admin.backup.created", { name: backup.filename || backup.id || "" }));
      if (download && backup.download_url) {
        openDownload(backup.download_url);
      }
    });
  }

  function openRestoreModal() {
    var modal = createModal(
      t("admin.backup.restore"),
      "schedgen-backup-restore-modal"
    );
    var state = {
      backups: [],
      selectedId: null,
      uploading: false,
      restoring: false,
    };
    var uploadRow = createElement("div", "schedgen-upload-row");
    var fileInput = document.createElement("input");
    var uploadButton = createButton(t("admin.backup.upload_button"), "secondary", null);
    var list = createElement("div", "schedgen-backup-list");
    var warning = createElement(
      "div",
      "schedgen-restore-warning",
      t("admin.backup.restore_warning")
    );
    var acknowledgeLabel = createElement("label", "schedgen-backup-checkbox");
    var acknowledge = document.createElement("input");
    var restoreButton = createButton(t("admin.backup.restore_button"), "danger", null);
    var closeButton = createButton(t("common.action.close"), "secondary", modal.close);

    fileInput.type = "file";
    fileInput.accept = ".zip,application/zip,application/x-zip-compressed";
    uploadButton.disabled = true;

    fileInput.addEventListener("change", function () {
      uploadButton.disabled = !fileInput.files || !fileInput.files.length || state.uploading;
    });

    uploadButton.addEventListener("click", function () {
      uploadBackupFile(modal, state, fileInput, uploadButton, list, updateRestoreButton);
    });

    acknowledge.type = "checkbox";
    acknowledge.addEventListener("change", updateRestoreButton);
    acknowledgeLabel.appendChild(acknowledge);
    acknowledgeLabel.appendChild(
      document.createTextNode(t("admin.backup.acknowledge"))
    );

    restoreButton.disabled = true;
    restoreButton.addEventListener("click", function () {
      startRestore(modal, state, restoreButton, updateRestoreButton);
    });

    function updateRestoreButton() {
      var selected = getSelectedBackup(state);
      restoreButton.disabled = !(
        selected &&
        selected.valid &&
        acknowledge.checked &&
        !state.restoring
      );
    }

    uploadRow.appendChild(fileInput);
    uploadRow.appendChild(uploadButton);
    modal.body.appendChild(uploadRow);
    modal.body.appendChild(list);
    modal.body.appendChild(warning);
    modal.body.appendChild(acknowledgeLabel);
    modal.footer.appendChild(closeButton);
    modal.footer.appendChild(restoreButton);
    document.body.appendChild(modal.overlay);

    loadBackups(modal, state, list, null, updateRestoreButton);
  }

  function loadBackups(modal, state, list, selectedId, afterRender) {
    modal.setStatus(t("admin.backup.list_loading"));
    list.textContent = "";
    list.appendChild(createElement("div", "schedgen-backup-empty", t("admin.backup.loading")));

    requestJson("/api/backups", { method: "GET" }).then(function (result) {
      if (!result) {
        modal.setStatus(t("admin.backup.list_failed"), true);
        renderBackupList(state, list, afterRender);
        return;
      }
      if (!result.response.ok || !result.data.ok) {
        modal.setStatus(errorMessage(result.data, t("admin.backup.list_failed")), true);
        renderBackupList(state, list, afterRender);
        return;
      }

      state.backups = Array.isArray(result.data.backups) ? result.data.backups : [];
      if (selectedId && findBackup(state.backups, selectedId)) {
        state.selectedId = selectedId;
      } else if (!findBackup(state.backups, state.selectedId)) {
        state.selectedId = null;
      }
      modal.setStatus("");
      renderBackupList(state, list, afterRender);
    });
  }

  function renderBackupList(state, list, afterRender) {
    list.textContent = "";

    if (!state.backups.length) {
      list.appendChild(
        createElement("div", "schedgen-backup-empty", t("admin.backup.empty"))
      );
      if (typeof afterRender === "function") {
        afterRender();
      }
      return;
    }

    state.backups.forEach(function (backup) {
      var card = createElement(
        "div",
        "schedgen-backup-card" + (backup.valid ? "" : " invalid")
      );
      var header = createElement("label", "schedgen-backup-card-header");
      var radio = document.createElement("input");
      var title = createElement("span", "schedgen-backup-card-title");
      var meta = createElement("div", "schedgen-backup-card-meta");
      var comment;

      if (backup.id === state.selectedId) {
        card.classList.add("selected");
      }

      radio.type = "radio";
      radio.name = "schedgen-backup-selection";
      radio.disabled = !backup.valid;
      radio.checked = backup.id === state.selectedId;
      radio.addEventListener("change", function () {
        if (!backup.valid) {
          return;
        }
        state.selectedId = backup.id;
        renderBackupList(state, list, afterRender);
      });

      title.textContent = backup.filename || backup.id || "backup.zip";
      header.appendChild(radio);
      header.appendChild(title);
      card.appendChild(header);

      appendMeta(meta, t("admin.backup.meta.date"), formatDate(backup.created_at || backup.uploaded_at));
      appendMeta(meta, t("admin.backup.meta.author"), backupAuthor(backup));
      appendMeta(meta, t("admin.backup.meta.kind"), backupKindLabel(backup.backup_kind));
      appendMeta(meta, t("admin.backup.meta.size"), formatSize(backup.size));
      appendMeta(meta, t("admin.backup.meta.contents"), backupContents(backup));
      appendMeta(
        meta,
        t("admin.backup.meta.status"),
        backup.valid
          ? backup.project_root_matches === false
            ? t("admin.backup.status.foreign")
            : t("admin.backup.status.ok")
          : t("admin.backup.status.invalid", {
              reason: backup.invalid_reason || t("admin.backup.status.check_error"),
            })
      );
      if (backup.uploaded_original_filename) {
        appendMeta(meta, t("admin.backup.meta.original_file"), backup.uploaded_original_filename);
      }
      card.appendChild(meta);

      if (backup.comment) {
        comment = createElement("div", "schedgen-backup-comment");
        comment.textContent = backup.comment;
        card.appendChild(comment);
      }

      if (backup.valid) {
        card.addEventListener("click", function (event) {
          if (event.target !== radio) {
            state.selectedId = backup.id;
            renderBackupList(state, list, afterRender);
          }
        });
      }

      list.appendChild(card);
    });

    if (typeof afterRender === "function") {
      afterRender();
    }
  }

  function appendMeta(container, label, value) {
    var row = createElement("div", "schedgen-backup-meta-row");
    var labelNode = createElement("span", "schedgen-backup-meta-label", label + ":");
    var valueNode = createElement("span", "schedgen-backup-meta-value", value || "—");

    row.appendChild(labelNode);
    row.appendChild(valueNode);
    container.appendChild(row);
  }

  function uploadBackupFile(modal, state, fileInput, uploadButton, list, afterRender) {
    var file = fileInput.files && fileInput.files[0];
    var formData;

    if (!file) {
      modal.setStatus(t("admin.backup.choose_zip"), true);
      return;
    }

    formData = new FormData();
    formData.append("file", file);
    state.uploading = true;
    uploadButton.disabled = true;
    modal.setStatus(t("admin.backup.uploading"));

    requestJson("/api/backups/upload", {
      method: "POST",
      formData: formData,
    }).then(function (result) {
      var backupId = null;

      state.uploading = false;
      uploadButton.disabled = !fileInput.files || !fileInput.files.length;

      if (!result) {
        modal.setStatus(t("admin.backup.upload_failed"), true);
        return;
      }
      if (!result.response.ok || !result.data.ok) {
        modal.setStatus(errorMessage(result.data, t("admin.backup.upload_failed")), true);
        return;
      }

      backupId = result.data.backup && result.data.backup.id;
      modal.setStatus(t("admin.backup.uploaded"));
      fileInput.value = "";
      uploadButton.disabled = true;
      loadBackups(modal, state, list, backupId, afterRender);
    });
  }

  function startRestore(modal, state, restoreButton, updateRestoreButton) {
    var selected = getSelectedBackup(state);

    modal.setStatus("");
    if (!selected || !selected.valid) {
      modal.setStatus(t("admin.backup.choose_valid"), true);
      return;
    }

    runRestoreRequest(modal, state, restoreButton, updateRestoreButton, false);
  }

  function runRestoreRequest(modal, state, restoreButton, updateRestoreButton, allowForeign) {
    var selected = getSelectedBackup(state);
    var url;

    if (!selected) {
      return;
    }

    state.restoring = true;
    setButtonBusy(restoreButton, true);
    modal.setStatus(t("admin.backup.restoring"));
    url = "/api/backups/" + encodeURIComponent(selected.id) + "/restore";

    requestJson(url, {
      method: "POST",
      body: {
        confirm: true,
        allow_foreign_project: allowForeign === true,
      },
    }).then(function (result) {
      state.restoring = false;
      setButtonBusy(restoreButton, false);
      updateRestoreButton();

      if (!result) {
        modal.setStatus(t("admin.backup.restore_failed"), true);
        return;
      }

      if (result.response.ok && result.data.ok) {
        modal.close();
        reloadAfterRestore(selected, result.data);
        return;
      }

      if (result.data && result.data.code === "PROJECT_ROOT_MISMATCH") {
        askProjectMismatchConfirmation().then(function (confirmed) {
          if (confirmed) {
            runRestoreRequest(modal, state, restoreButton, updateRestoreButton, true);
          } else {
            modal.setStatus(t("admin.backup.restore_cancelled"));
          }
        });
        return;
      }

      modal.setStatus(errorMessage(result.data, t("admin.backup.restore_failed")), true);
    });
  }

  // The same path as for every page with the old epoch: the store reloads the data.
  function reloadAfterRestore(backup, answer) {
    var message = t("admin.backup.restored", {
      date: formatDate(backup.created_at || backup.uploaded_at),
      backup: (answer.safety_backup && answer.safety_backup.id) || "",
    });

    if (!store()) {
      window.location.reload();
      return;
    }
    Promise.resolve(store().reloadData()).then(function () {
      store().showNotice(message, "success", 10000);
    });
  }

  function askProjectMismatchConfirmation() {
    return showChoiceModal({
      title: t("admin.backup.foreign_title"),
      message: t("admin.backup.foreign_message"),
      buttons: [
        { label: t("admin.backup.foreign_confirm"), value: true, kind: "danger" },
        { label: t("common.action.cancel"), value: false, kind: "secondary" },
      ],
    });
  }

  function getSelectedBackup(state) {
    return findBackup(state.backups, state.selectedId);
  }

  function findBackup(backups, id) {
    if (!id) {
      return null;
    }
    for (var i = 0; i < backups.length; i += 1) {
      if (backups[i].id === id) {
        return backups[i];
      }
    }
    return null;
  }

  function createModal(title, extraClass) {
    var overlay = createElement("div", "schedgen-backup-modal-overlay");
    var dialog = createElement(
      "div",
      "schedgen-backup-modal" + (extraClass ? " " + extraClass : "")
    );
    var header = createElement("div", "schedgen-backup-modal-header");
    var titleNode = createElement("h2", null, title);
    var closeButton = createButton("×", "icon", close);
    var body = createElement("div", "schedgen-backup-modal-body");
    var status = createElement("div", "schedgen-backup-status");
    var footer = createElement("div", "schedgen-backup-modal-footer");

    closeButton.setAttribute("aria-label", t("common.action.close"));
    header.appendChild(titleNode);
    header.appendChild(closeButton);
    body.appendChild(status);
    dialog.appendChild(header);
    dialog.appendChild(body);
    dialog.appendChild(footer);
    overlay.appendChild(dialog);

    overlay.addEventListener("click", function (event) {
      if (event.target === overlay) {
        close();
      }
    });

    function close() {
      if (overlay.parentNode) {
        overlay.parentNode.removeChild(overlay);
      }
    }

    function setStatus(message, isError) {
      status.textContent = message || "";
      status.classList.toggle("error", !!isError);
      status.style.display = message ? "block" : "none";
    }

    setStatus("");
    return {
      overlay: overlay,
      dialog: dialog,
      body: body,
      footer: footer,
      close: close,
      setStatus: setStatus,
    };
  }

  function showChoiceModal(options) {
    return new Promise(function (resolve) {
      var overlay = createElement("div", "schedgen-backup-modal-overlay");
      var dialog = createElement("div", "schedgen-backup-modal schedgen-choice-modal");
      var header = createElement("div", "schedgen-backup-modal-header");
      var body = createElement("div", "schedgen-backup-modal-body");
      var footer = createElement("div", "schedgen-backup-modal-footer");
      var settled = false;

      header.appendChild(createElement("h2", null, options.title || ""));
      body.appendChild(createElement("p", "schedgen-choice-message", options.message || ""));
      (options.buttons || []).forEach(function (buttonConfig) {
        var button = createButton(
          buttonConfig.label || "",
          buttonConfig.kind || "secondary",
          function () {
            settle(buttonConfig.value);
          }
        );
        footer.appendChild(button);
      });

      dialog.appendChild(header);
      dialog.appendChild(body);
      dialog.appendChild(footer);
      overlay.appendChild(dialog);
      document.body.appendChild(overlay);

      overlay.addEventListener("click", function (event) {
        if (event.target === overlay) {
          settle(null);
        }
      });

      function settle(value) {
        if (settled) {
          return;
        }
        settled = true;
        if (overlay.parentNode) {
          overlay.parentNode.removeChild(overlay);
        }
        resolve(value);
      }
    });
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

  function createButton(label, kind, onClick) {
    var button = document.createElement("button");

    button.type = "button";
    button.className = "schedgen-backup-btn" + (kind ? " " + kind : "");
    button.textContent = label;
    if (typeof onClick === "function") {
      button.addEventListener("click", onClick);
    }
    return button;
  }

  function setButtonBusy(button, busy) {
    if (!button) {
      return;
    }
    button.disabled = !!busy;
    button.classList.toggle("busy", !!busy);
  }

  function requestJson(url, options) {
    var fetchOptions = {
      method: (options && options.method) || "GET",
      headers: { Accept: "application/json" },
    };

    if (options && options.formData) {
      fetchOptions.body = options.formData;
    } else if (options && Object.prototype.hasOwnProperty.call(options, "body")) {
      fetchOptions.headers["Content-Type"] = "application/json";
      fetchOptions.body = JSON.stringify(options.body);
    }

    return fetch(url, fetchOptions)
      .then(function (response) {
        if (response.status === 401) {
          if (typeof window.handleSessionExpired === "function") {
            window.handleSessionExpired();
          }
          return null;
        }
        return response.text().then(function (text) {
          var data = {};

          if (text) {
            try {
              data = JSON.parse(text);
            } catch (error) {
              data = {};
            }
          }

          return { response: response, data: data };
        });
      })
      .catch(function (error) {
        console.error("Backup UI request failed:", error);
        return null;
      });
  }

  function errorMessage(data, fallback) {
    if (!data) {
      return fallback;
    }
    return data.error || data.message || fallback;
  }

  function openDownload(url) {
    var link;

    if (!url) {
      return;
    }

    link = document.createElement("a");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function backupAuthor(backup) {
    if (backup.backup_kind === "uploaded") {
      return (
        backup.uploaded_by_display_name ||
        backup.uploaded_by ||
        backup.created_by_display_name ||
        backup.created_by ||
        "—"
      );
    }
    return backup.created_by_display_name || backup.created_by || "—";
  }

  function backupKindLabel(kind) {
    return KIND_LABELS[kind] || kind || "—";
  }

  function backupContents(backup) {
    var counts = backup.counts;

    if (!counts || typeof counts.lessons !== "number") {
      return "—";
    }
    return t("admin.backup.contents", {
      lessons: counts.lessons,
      columns: counts.columns,
      catalog: counts.catalog_items,
    });
  }

  function formatDate(value) {
    var date;

    if (!value) {
      return "—";
    }
    date = new Date(value);
    if (isNaN(date.getTime())) {
      return String(value);
    }
    return date.toLocaleString(window.SchedGenI18n.locale);
  }

  function formatSize(bytes) {
    var value = Number(bytes);

    if (!isFinite(value) || value < 0) {
      return "—";
    }
    if (value < 1024) {
      return value + " B";
    }
    if (value < 1024 * 1024) {
      return (value / 1024).toFixed(1) + " KB";
    }
    return (value / (1024 * 1024)).toFixed(1) + " MB";
  }

  function ensureStyles() {
    var style;

    if (document.getElementById("schedgen-backup-ui-style")) {
      return;
    }

    style = document.createElement("style");
    style.id = "schedgen-backup-ui-style";
    style.textContent = [
      ".schedgen-menu-separator { border-top: 1px solid #ddd; margin: 6px 0; }",
      ".schedgen-backup-modal-overlay {",
      "  position: fixed;",
      "  inset: 0;",
      "  z-index: 12000;",
      "  display: flex;",
      "  align-items: center;",
      "  justify-content: center;",
      "  padding: 16px;",
      "  background: rgba(32, 33, 36, .48);",
      "  font-family: Arial, sans-serif;",
      "}",
      ".schedgen-backup-modal {",
      "  width: min(680px, calc(100vw - 32px));",
      "  max-height: min(760px, calc(100vh - 32px));",
      "  overflow: auto;",
      "  background: #fff;",
      "  color: #202124;",
      "  border-radius: 8px;",
      "  box-shadow: 0 12px 32px rgba(0,0,0,.24);",
      "}",
      ".schedgen-choice-modal { width: min(560px, calc(100vw - 32px)); }",
      ".schedgen-backup-modal-header {",
      "  display: flex;",
      "  align-items: center;",
      "  justify-content: space-between;",
      "  gap: 12px;",
      "  padding: 14px 16px;",
      "  border-bottom: 1px solid #e5e7eb;",
      "}",
      ".schedgen-backup-modal-header h2 {",
      "  margin: 0;",
      "  font-size: 18px;",
      "  line-height: 1.25;",
      "  color: #202124;",
      "  text-align: left;",
      "}",
      ".schedgen-backup-modal-body { padding: 16px; }",
      ".schedgen-backup-modal-footer {",
      "  display: flex;",
      "  justify-content: flex-end;",
      "  gap: 8px;",
      "  padding: 12px 16px 16px;",
      "  border-top: 1px solid #e5e7eb;",
      "}",
      ".schedgen-backup-field { display: block; margin-bottom: 12px; font-size: 13px; }",
      ".schedgen-backup-field span { display: block; margin-bottom: 6px; font-weight: 600; }",
      ".schedgen-backup-field textarea {",
      "  width: 100%;",
      "  min-height: 76px;",
      "  padding: 8px;",
      "  border: 1px solid #cbd5e1;",
      "  border-radius: 6px;",
      "  resize: vertical;",
      "  font: 13px/1.4 Arial, sans-serif;",
      "}",
      ".schedgen-backup-checkbox {",
      "  display: flex;",
      "  align-items: center;",
      "  gap: 8px;",
      "  margin: 10px 0;",
      "  font-size: 13px;",
      "}",
      ".schedgen-backup-status {",
      "  display: none;",
      "  margin: 0 0 12px;",
      "  padding: 8px 10px;",
      "  border-radius: 6px;",
      "  background: #eef4ff;",
      "  color: #174ea6;",
      "  font-size: 13px;",
      "}",
      ".schedgen-backup-status.error { background: #fce8e6; color: #b3261e; }",
      ".schedgen-backup-btn {",
      "  border: 1px solid #cbd5e1;",
      "  border-radius: 6px;",
      "  padding: 8px 12px;",
      "  background: #fff;",
      "  color: #202124;",
      "  cursor: pointer;",
      "  font-size: 13px;",
      "  line-height: 1.2;",
      "}",
      ".schedgen-backup-btn.primary { border-color: #1a73e8; background: #1a73e8; color: #fff; }",
      ".schedgen-backup-btn.danger { border-color: #b3261e; background: #b3261e; color: #fff; }",
      ".schedgen-backup-btn.icon {",
      "  width: 30px;",
      "  height: 30px;",
      "  padding: 0;",
      "  font-size: 20px;",
      "  line-height: 1;",
      "}",
      ".schedgen-backup-btn:disabled { opacity: .55; cursor: default; }",
      ".schedgen-upload-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 12px; }",
      ".schedgen-upload-row input[type='file'] { max-width: 100%; font-size: 13px; }",
      ".schedgen-backup-list {",
      "  display: grid;",
      "  gap: 8px;",
      "  max-height: 360px;",
      "  overflow: auto;",
      "  border: 1px solid #e5e7eb;",
      "  border-radius: 8px;",
      "  padding: 8px;",
      "  background: #f8fafc;",
      "}",
      ".schedgen-backup-empty { padding: 10px; color: #5f6368; font-size: 13px; }",
      ".schedgen-backup-card {",
      "  border: 1px solid #d6dbe1;",
      "  border-radius: 6px;",
      "  padding: 10px;",
      "  background: #fff;",
      "  cursor: pointer;",
      "}",
      ".schedgen-backup-card.selected { border-color: #1a73e8; box-shadow: 0 0 0 1px #1a73e8 inset; }",
      ".schedgen-backup-card.invalid { opacity: .72; cursor: default; }",
      ".schedgen-backup-card-header { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }",
      ".schedgen-backup-card-title { font-weight: 600; overflow-wrap: anywhere; }",
      ".schedgen-backup-card-meta { display: grid; gap: 3px; font-size: 12px; color: #3c4043; }",
      ".schedgen-backup-meta-row { display: grid; grid-template-columns: 120px 1fr; gap: 6px; }",
      ".schedgen-backup-meta-label { color: #5f6368; }",
      ".schedgen-backup-meta-value { overflow-wrap: anywhere; }",
      ".schedgen-backup-comment {",
      "  margin-top: 8px;",
      "  padding: 8px;",
      "  border-radius: 6px;",
      "  background: #f1f3f4;",
      "  font-size: 12px;",
      "  overflow-wrap: anywhere;",
      "}",
      ".schedgen-restore-warning {",
      "  margin-top: 12px;",
      "  padding: 9px 10px;",
      "  border: 1px solid #f6c26b;",
      "  border-radius: 6px;",
      "  background: #fff7e6;",
      "  color: #704214;",
      "  font-size: 13px;",
      "}",
      ".schedgen-choice-message { margin: 0; font-size: 14px; line-height: 1.45; }",
      "@media (max-width: 640px) {",
      "  .schedgen-backup-modal-footer { flex-direction: column-reverse; }",
      "  .schedgen-backup-btn { width: 100%; }",
      "  .schedgen-backup-meta-row { grid-template-columns: 1fr; gap: 1px; }",
      "}",
    ].join("\n");
    document.head.appendChild(style);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
