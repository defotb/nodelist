"use strict";

/*
 * OTB Administrator Settings — development interface.
 *
 * Browser-local demonstration only.
 * No API requests, collector operations, or server persistence.
 */

(() => {
  const $ = id => document.getElementById(id);

  const collectorsTab = $("admin-collectors-tab");
  const settingsTab = $("admin-settings-tab");
  const collectorsPanel = $("admin-collectors-panel");
  const settingsPanel = $("admin-settings-panel");
  const inspectionPanel = $("operation-inspection");
  const chainSelect = $("settings-chain");
  const rpcFields = $("settings-rpc-fields");
  const explorerFields = $("settings-explorer-fields");
  const saveButton = $("settings-save");
  const status = $("settings-status");

  // Recovery control exists only in authenticated server mode.
  const reloadButton = document.createElement("button");
  reloadButton.type = "button";
  reloadButton.className = "secondary";
  reloadButton.textContent = "Verify / Reload";

  const storageKey = "otb-settings-DEVELOPMENT-ONLY-v1";
  const serverMode =
    document.body.dataset.settingsMode === "server";
  let serverRevision = null;
  let serverLoaded = false;
  let serverSaveBusy = false;
  let serverRecoveryRequired = false;
  const chains = ["etho", "etica"];

  if ([
    collectorsTab, settingsTab, collectorsPanel,
    settingsPanel, chainSelect, rpcFields,
    explorerFields, saveButton, status
  ].some(value => !value)) {
    console.error("OTB Settings: required elements missing.");
    return;
  }

  if (serverMode) {
    saveButton.insertAdjacentElement("afterend", reloadButton);
  }

  const empty = () => ({ rpc: [], explorer: [] });

  function normalize(values) {
    if (!Array.isArray(values)) return [];

    return values
      .filter(value => typeof value === "string")
      .map(value => value.trim())
      .filter(value => value !== "")
      .slice(0, 20);
  }

  function clean(config) {
    return {
      rpc: normalize(config.rpc),
      explorer: normalize(config.explorer)
    };
  }

  let saved = {
    etho: empty(),
    etica: empty()
  };

  try {
    const parsed = serverMode
      ? null
      : JSON.parse(localStorage.getItem(storageKey));

    if (parsed && typeof parsed === "object") {
      for (const chain of chains) {
        if (parsed[chain] && typeof parsed[chain] === "object") {
          saved[chain] = clean(parsed[chain]);
        }
      }
    }
  } catch (error) {
    console.warn("Development settings storage unavailable:", error);
  }

  const clone = config => ({
    rpc: [...config.rpc],
    explorer: [...config.explorer]
  });

  const drafts = {
    etho: clone(saved.etho),
    etica: clone(saved.etica)
  };

  let currentChain = chainSelect.value;
  let currentView = "collectors";

  function isDirty(chain) {
    return JSON.stringify(clean(drafts[chain])) !==
           JSON.stringify(clean(saved[chain]));
  }

  function updateStatus() {
    const dirty = isDirty(currentChain);

    saveButton.disabled = serverMode
      ? (!serverLoaded || serverSaveBusy || !dirty)
      : !dirty;

    if (serverMode) {
      status.textContent = serverRecoveryRequired
        ? "Server verification required. Your edits are preserved."
        : serverLoaded
          ? (dirty
              ? "Unsaved changes — authenticated server settings."
              : "Server configuration loaded.")
          : "Server configuration not loaded.";
      return;
    }

    status.textContent = dirty
      ? "Unsaved changes — development browser storage only."
      : "No unsaved changes — development browser storage only.";
  }

  function renderFields(type, container) {
    container.replaceChildren();

    const values = drafts[currentChain][type];
    const name = type === "rpc" ? "RPC" : "Explorer";

    // Always show a blank entry after the existing definitions.
    const displayValues = [...values, ""];

    displayValues.forEach((value, index) => {
      const wrapper = document.createElement("div");
      wrapper.className = "settings-endpoint";

      const label = document.createElement("label");
      label.textContent = index === 0 ? name : name + index;

      const input = document.createElement("input");
      input.type = "url";
      input.value = value;
      input.placeholder = "https://...";
      input.autocomplete = "off";
      input.id = "settings-" + type + "-" + index;
      label.htmlFor = input.id;

      input.addEventListener("input", () => {
        if (index >= values.length) {
          values.push(input.value);
        } else {
          values[index] = input.value;
        }
        updateStatus();
      });

      wrapper.append(label, input);

      if (index < values.length && value !== "") {
        const remove = document.createElement("button");
        remove.type = "button";
        remove.className = "secondary";
        remove.textContent = "Remove";
        remove.setAttribute("aria-label", "Remove " +
          label.textContent);

        remove.addEventListener("click", () => {
          values.splice(index, 1);
          renderSettings();
        });

        wrapper.appendChild(remove);
      }

      container.appendChild(wrapper);
    });
  }

  function renderSettings() {
    renderFields("rpc", rpcFields);
    renderFields("explorer", explorerFields);
    updateStatus();
  }

  function setSavingControls(busy) {
    collectorsTab.disabled = busy;
    settingsTab.disabled = busy;
    chainSelect.disabled = busy;

    const logout = document.getElementById("logout");
    if (logout) logout.disabled = busy;

    for (const container of [rpcFields, explorerFields]) {
      container.querySelectorAll("input, button").forEach(control => {
        control.disabled = busy;
      });
    }

    saveButton.disabled = busy;
    if (serverMode) reloadButton.disabled = busy;
  }

  async function saveServerSettings() {
    if (serverSaveBusy) return false;

    if (!serverLoaded || !serverRevision) {
      status.textContent = "Server settings have not been loaded.";
      return false;
    }

    const updated = {
      version: 1,
      chains: Object.fromEntries(
        chains.map(chain => [chain, clone(saved[chain])])
      )
    };

    updated.chains[currentChain] = clean(drafts[currentChain]);

    serverSaveBusy = true;
    setSavingControls(true);
    status.textContent = "Saving settings to server...";

    try {
      const sessionResponse = await fetch("/admin/api/session", {
        credentials: "same-origin",
        cache: "no-store"
      });

      if (!sessionResponse.ok) {
        throw new Error("Administrator session unavailable.");
      }

      const session = await sessionResponse.json();

      if (typeof session.csrf_token !== "string") {
        throw new Error("Administrator CSRF token unavailable.");
      }

      const response = await fetch("/admin/api/settings", {
        method: "PUT",
        credentials: "same-origin",
        cache: "no-store",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": session.csrf_token
        },
        body: JSON.stringify({
          settings: updated,
          revision: serverRevision
        })
      });

      if (response.status === 409) {
        serverLoaded = false;
        serverRecoveryRequired = true;
        status.textContent =
          "Settings conflict. Your edits are preserved. " +
          "Reload and reconcile before saving again.";
        return false;
      }

      if (response.status === 503) {
        serverLoaded = false;
        serverRecoveryRequired = true;
        status.textContent =
          "Save outcome uncertain. Your edits are preserved. " +
          "Verify the server configuration before retrying.";
        return false;
      }

      if (!response.ok) {
        status.textContent =
          "Settings save rejected (HTTP " +
          response.status + "). Your edits are preserved.";
        return false;
      }

      const result = await response.json();

      if (
        !result.settings ||
        !result.settings.chains ||
        !/^[0-9a-f]{64}$/.test(result.revision || "")
      ) {
        throw new Error("Invalid server save confirmation.");
      }

      for (const chain of chains) {
        saved[chain] = clean(result.settings.chains[chain]);
        drafts[chain] = clone(saved[chain]);
      }

      serverRevision = result.revision;
      serverRecoveryRequired = false;
      renderSettings();
      status.textContent = "Settings saved on OTB development server.";
      return true;

    } catch (error) {
      serverLoaded = false;
      serverRecoveryRequired = true;
      status.textContent =
        "Unable to confirm save. Your edits are preserved. " +
        "Verify server configuration before retrying.";
      return false;

    } finally {
      serverSaveBusy = false;
      setSavingControls(false);

      // Preserve the actual server result or error message.
      // A failed or uncertain save must not become retryable
      // simply because controls have been re-enabled.
      saveButton.disabled =
        !serverLoaded ||
        !serverRevision ||
        !isDirty(currentChain);
    }
  }

  function saveSettings() {
    // Never write browser-local settings in authenticated mode.
    if (serverMode) {
      status.textContent =
        "Server saving is not yet enabled.";
      return false;
    }

    const next = {
      ...saved,
      [currentChain]: clean(drafts[currentChain])
    };

    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
    } catch (error) {
      status.textContent =
        "Save failed: development browser storage unavailable.";
      return false;
    }

    saved = next;
    drafts[currentChain] = clone(saved[currentChain]);
    renderSettings();
    status.textContent =
      "Saved in this browser only — NOT on the OTB server.";
    return true;
  }

  let dialogOpen = false;

  function askUnsavedChanges() {
    if (dialogOpen) return Promise.resolve("cancel");

    dialogOpen = true;

    return new Promise(resolve => {
      const dialog = document.createElement("dialog");
      dialog.className = "settings-confirm-dialog";

      const heading = document.createElement("h2");
      heading.textContent = "Unsaved Settings";

      const message = document.createElement("p");
      message.textContent =
        "You have unsaved changes for " +
        currentChain.toUpperCase() +
        ". Would you like to save them before leaving?";

      const actions = document.createElement("div");
      actions.className = "settings-dialog-actions";

      let settled = false;

      function finish(choice) {
        if (settled) return;
        settled = true;
        dialogOpen = false;
        dialog.close();
        dialog.remove();
        resolve(choice);
      }

      for (const [label, choice] of [
        ["Save", "save"],
        ["Discard", "discard"],
        ["Cancel", "cancel"]
      ]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;

        if (choice !== "save") {
          button.className = "secondary";
        }

        button.addEventListener("click", () => finish(choice));
        actions.appendChild(button);
      }

      dialog.addEventListener("cancel", event => {
        event.preventDefault();
        finish("cancel");
      });

      dialog.append(heading, message, actions);
      document.body.appendChild(dialog);
      dialog.showModal();
    });
  }

  async function confirmLeaving() {
    if (!isDirty(currentChain)) return true;

    const choice = await askUnsavedChanges();

    if (choice === "cancel") return false;

    if (choice === "save") {
      return serverMode
        ? await saveServerSettings()
        : saveSettings();
    }

    if (choice === "discard") {
      drafts[currentChain] = clone(saved[currentChain]);
      renderSettings();
      return true;
    }

    return false;
  }

  function showView(view) {
    const settings = view === "settings";
    currentView = view;

    collectorsPanel.hidden = settings;
    settingsPanel.hidden = !settings;

    if (settings && inspectionPanel) {
      inspectionPanel.hidden = true;
    }

    collectorsTab.classList.toggle("active", !settings);
    settingsTab.classList.toggle("active", settings);

    collectorsTab.setAttribute("aria-pressed", String(!settings));
    settingsTab.setAttribute("aria-pressed", String(settings));

    const heading = collectorsTab.closest(".toolbar")?.querySelector("h2");
    if (heading) {
      heading.textContent = settings
        ? "Administrator Settings"
        : "Registered collectors";
    }
  }

  collectorsTab.addEventListener("click", async () => {
    if (dialogOpen) return;
    if (currentView === "settings" &&
        !(await confirmLeaving())) return;
    showView("collectors");
  });

  async function loadServerSettings() {
    serverLoaded = false;
    serverRevision = null;
    updateStatus();

    try {
      const response = await fetch("/admin/api/settings", {
        credentials: "same-origin",
        cache: "no-store"
      });

      if (!response.ok) {
        throw new Error(
          "Unable to load Settings (HTTP " + response.status + ")."
        );
      }

      const result = await response.json();

      if (
        !result.settings ||
        result.settings.version !== 1 ||
        !result.settings.chains ||
        typeof result.revision !== "string" ||
        !/^[0-9a-f]{64}$/.test(result.revision)
      ) {
        throw new Error("Invalid Settings response.");
      }

      const registered = Object.keys(result.settings.chains);

      if (!registered.length) {
        throw new Error("No registered blockchains.");
      }

      for (const chain of registered) {
        const config = result.settings.chains[chain];

        if (!config ||
            !Array.isArray(config.rpc) ||
            !Array.isArray(config.explorer)) {
          throw new Error("Incomplete blockchain settings.");
        }
      }

      chains.splice(0, chains.length, ...registered);

      const names = {
        etho: "ETHO Protocol",
        etica: "Etica",
        alt: "Altcoinchain"
      };

      chains.sort((a, b) =>
        (names[a] || a).localeCompare(
          names[b] || b, undefined, {sensitivity: "base"}
        )
      );

      chainSelect.querySelectorAll('option:not([value="new"])')
        .forEach(option => option.remove());

      for (const chain of chains) {
        saved[chain] = clean(result.settings.chains[chain]);
        drafts[chain] = clone(saved[chain]);

        const option = new Option(
          names[chain] || chain.toUpperCase(), chain
        );

        chainSelect.insertBefore(
          option,
          chainSelect.querySelector('option[value="new"]')
        );
      }

      if (!chains.includes(currentChain)) {
        currentChain = chains[0];
      }

      chainSelect.value = currentChain;

      serverRevision = result.revision;
      serverLoaded = true;
      serverRecoveryRequired = false;
      renderSettings();

      status.textContent =
        "Server settings loaded from authenticated API.";

    } catch (error) {
      serverLoaded = false;
      serverRevision = null;
      status.textContent = error.message;
      saveButton.disabled = true;
    }
  }

  if (serverMode) {
    reloadButton.addEventListener("click", async () => {
      if (serverSaveBusy || dialogOpen) return;

      if (chains.some(isDirty)) {
        const confirmed = window.confirm(
          "Verify / Reload will replace your unsaved edits " +
          "with the current server configuration. Continue?"
        );

        if (!confirmed) return;
      }

      reloadButton.disabled = true;

      try {
        await loadServerSettings();

        if (!serverLoaded) {
          serverRecoveryRequired = true;
          status.textContent =
            "Verification failed. Your existing edits are preserved.";
        }
      } finally {
        reloadButton.disabled = false;
      }
    });
  }

  settingsTab.addEventListener("click", async () => {
    // Do not reload and erase unsaved edits when Settings
    // is already open.
    if (currentView === "settings") return;

    showView("settings");

    if (serverMode) {
      if (serverRecoveryRequired) {
        renderSettings();
        status.textContent =
          "Server configuration requires verification. " +
          "Your previous edits have been preserved.";
      } else if (!serverLoaded) {
        await loadServerSettings();
      } else {
        renderSettings();
      }
    } else {
      renderSettings();
    }
  });


  async function addNewChain() {
    if (!serverMode || !serverLoaded || dialogOpen) {
      status.textContent = "Load authenticated Settings first.";
      return;
    }

    dialogOpen = true;

    const dialog = document.createElement("dialog");
    dialog.className = "settings-confirm-dialog";

    const heading = document.createElement("h2");
    heading.textContent = "Add New Blockchain";

    const form = document.createElement("form");
    form.style.display = "grid";
    form.style.gap = "12px";

    const fields = [
      ["Blockchain name", "name", ""],
      ["Chain identifier", "chain", ""],
      ["Network ID", "network_id", ""],
      ["Network label", "network", ""]
    ];

    const inputs = {};

    for (const [labelText, key, initial] of fields) {
      const label = document.createElement("label");
      label.textContent = labelText;

      const input = document.createElement("input");
      input.type = "text";
      input.required = true;
      input.value = initial;
      input.name = key;

      label.appendChild(input);
      form.appendChild(label);
      inputs[key] = input;
    }

    const message = document.createElement("p");
    message.setAttribute("role", "status");

    const actions = document.createElement("div");
    actions.className = "settings-dialog-actions";

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "secondary";
    cancel.textContent = "Cancel";

    const submit = document.createElement("button");
    submit.type = "submit";
    submit.textContent = "Add Blockchain";

    actions.append(cancel, submit);
    form.append(message, actions);
    dialog.append(heading, form);
    document.body.appendChild(dialog);

    function close() {
      dialogOpen = false;
      dialog.close();
      dialog.remove();
      chainSelect.value = currentChain;
    }

    cancel.addEventListener("click", close);

    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      if (!submit.disabled) close();
    });

    form.addEventListener("submit", async event => {
      event.preventDefault();

      const data = Object.fromEntries(
        Object.entries(inputs).map(
          ([key, input]) => [key, input.value.trim()]
        )
      );

      submit.disabled = true;
      cancel.disabled = true;
      message.textContent = "Registering blockchain...";

      try {
        const sessionResponse = await fetch(
          "/admin/api/session",
          {credentials: "same-origin", cache: "no-store"}
        );

        if (!sessionResponse.ok) {
          throw new Error("Administrator session unavailable.");
        }

        const session = await sessionResponse.json();

        if (typeof session.csrf_token !== "string") {
          throw new Error("Administrator CSRF token unavailable.");
        }

        const response = await fetch("/admin/api/chains", {
          method: "POST",
          credentials: "same-origin",
          cache: "no-store",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": session.csrf_token
          },
          body: JSON.stringify(data)
        });

        if (!response.ok) {
          throw new Error(
            "Chain registration returned HTTP " +
            response.status +
            ". Verify the registry before retrying."
          );
        }

        const result = await response.json();

        if (
          result.status !== "created" ||
          result.blockchain?.chain !== data.chain
        ) {
          throw new Error(
            "Registration response uncertain. Verify before retrying."
          );
        }

        close();
        await loadServerSettings();
        if (serverLoaded && chains.includes(data.chain)) {
          currentChain = data.chain;
          chainSelect.value = data.chain;
          renderSettings();
        }

        if (serverLoaded && chains.includes(data.chain)) {
          status.textContent =
            "Blockchain " + data.chain +
            " registered successfully.";
        }

      } catch (error) {
        message.textContent = error.message;
        submit.disabled = false;
        cancel.disabled = false;
      }
    });

    dialog.showModal();
  }

  chainSelect.addEventListener("change", async () => {
    const nextChain = chainSelect.value;

    // Keep the original chain selected until the decision completes.
    chainSelect.value = currentChain;

    if (dialogOpen) return;
    if (!(await confirmLeaving())) return;

    if (nextChain === "new") {
      await addNewChain();
      return;
    }

    currentChain = nextChain;
    chainSelect.value = nextChain;
    renderSettings();
  });

  saveButton.addEventListener("click", () => {
    if (serverMode) {
      void saveServerSettings();
    } else {
      saveSettings();
    }
  });

  window.addEventListener("beforeunload", event => {
    if (chains.some(isDirty)) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  renderSettings();
  showView("collectors");
})();
