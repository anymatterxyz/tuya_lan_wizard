class TuyaLanWizardPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._devices = [];
    this._busy = false;
    this._status = "";
    this._form = {
      access_id: "",
      access_secret: "",
      region: "eu",
      try_fetch_keys: true,
    };
    this._settingsLoaded = false;
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._settingsLoaded) {
      this._settingsLoaded = true;
      this._loadSettings();
    }
    this._render();
  }

  connectedCallback() {
    this._render();
  }

  _setStatus(text) {
    this._status = text;
    this._render();
  }

  async _loadCloud() {
    if (!this._hass || this._busy) return;
    this._busy = true;
    this._setStatus("Loading cloud devices...");
    try {
      const result = await this._hass.callWS({
        type: "tuya_lan_wizard/panel/list_cloud",
        access_id: this._form.access_id,
        access_secret: this._form.access_secret,
        region: this._form.region,
        try_fetch_keys: this._form.try_fetch_keys,
      });
      this._devices = (result.devices || []).map((d) => ({ ...d, selected: false }));
      await this._saveSettings();
      this._setStatus(`Loaded ${this._devices.length} devices`);
    } catch (err) {
      this._setStatus(`Cloud error: ${err?.message || err}`);
    } finally {
      this._busy = false;
      this._render();
    }
  }

  async _loadSettings() {
    if (!this._hass) return;
    try {
      const data = await this._hass.callWS({
        type: "tuya_lan_wizard/panel/get_settings",
      });
      this._form = {
        access_id: data.access_id || "",
        access_secret: data.access_secret || "",
        region: data.region || "eu",
        try_fetch_keys: data.try_fetch_keys !== false,
      };
      this._render();
    } catch (_err) {
      // Ignore; panel can work with manual entry.
    }
  }

  async _saveSettings() {
    if (!this._hass) return;
    await this._hass.callWS({
      type: "tuya_lan_wizard/panel/save_settings",
      access_id: this._form.access_id,
      access_secret: this._form.access_secret,
      region: this._form.region,
      try_fetch_keys: this._form.try_fetch_keys,
    });
  }

  async _importSelected() {
    if (!this._hass || this._busy) return;
    const selected = this._devices.filter((d) => d.selected);
    if (!selected.length) {
      this._setStatus("No rows selected");
      return;
    }
    this._busy = true;
    this._setStatus(`Importing ${selected.length} selected devices...`);
    try {
      const result = await this._hass.callWS({
        type: "tuya_lan_wizard/panel/import_selected",
        items: this._devices,
      });
      const details = Array.isArray(result.details) ? result.details : [];
      const head = details.slice(0, 8).join("; ");
      const tail = details.length > 8 ? " ..." : "";
      const detailsText = head ? `\nDetails: ${head}${tail}` : "";
      this._setStatus(
        `Done. added=${result.added}, skipped=${result.skipped}, failed=${result.failed}${detailsText}`
      );
    } catch (err) {
      this._setStatus(`Import failed: ${err?.message || err}`);
    } finally {
      this._busy = false;
      this._render();
    }
  }

  _updateForm(key, value) {
    this._form = { ...this._form, [key]: value };
  }

  _updateRow(index, key, value) {
    this._devices = this._devices.map((row, i) =>
      i === index ? { ...row, [key]: value } : row
    );
  }

  _toggleAll(checked) {
    this._devices = this._devices.map((d) => ({ ...d, selected: checked }));
    this._render();
  }

  _render() {
    const rows = this._devices
      .map(
        (d, i) => `
          <tr>
            <td><input type="checkbox" ${d.selected ? "checked" : ""} data-action="select" data-i="${i}"/></td>
            <td>${d.name || "-"}</td>
            <td>${d.device_id}</td>
            <td><input data-action="edit" data-i="${i}" data-k="local_key" value="${(d.local_key || "").replace(/"/g, "&quot;")}"/></td>
            <td><input data-action="edit" data-i="${i}" data-k="host" value="${(d.host || "").replace(/"/g, "&quot;")}"/></td>
            <td><input data-action="edit" data-i="${i}" data-k="name" value="${(d.name || "").replace(/"/g, "&quot;")}"/></td>
            <td><input data-action="edit" data-i="${i}" data-k="port" value="${d.port || 6668}"/></td>
            <td>
              <select data-action="edit" data-i="${i}" data-k="protocol">
                ${["auto", "3.3", "3.4", "3.5"]
                  .map((p) => `<option value="${p}" ${d.protocol === p ? "selected" : ""}>${p}</option>`)
                  .join("")}
              </select>
            </td>
          </tr>
        `
      )
      .join("");

    this.shadowRoot.innerHTML = `
      <style>
        :host { display:block; padding:16px; color: var(--primary-text-color); }
        .toolbar { display:flex; gap:8px; align-items:center; flex-wrap:wrap; margin-bottom:12px; }
        input, select, button { font: inherit; padding:6px 8px; }
        input[type="checkbox"] { transform: scale(1.1); }
        button { cursor:pointer; }
        table { width:100%; border-collapse:collapse; font-size:14px; }
        th, td { border-bottom:1px solid var(--divider-color); padding:6px; vertical-align:middle; }
        th { text-align:left; background:var(--secondary-background-color); position:sticky; top:0; }
        .table-wrap { max-height:70vh; overflow:auto; border:1px solid var(--divider-color); }
        .status { margin-top:10px; opacity:.85; }
      </style>
      <div class="toolbar">
        <label>Access ID <input data-action="form" data-k="access_id" value="${this._form.access_id.replace(/"/g, "&quot;")}"/></label>
        <label>Access Secret <input data-action="form" data-k="access_secret" value="${this._form.access_secret.replace(/"/g, "&quot;")}"/></label>
        <label>Region
          <select data-action="form" data-k="region">
            ${["eu", "us", "cn", "in"]
              .map((r) => `<option value="${r}" ${this._form.region === r ? "selected" : ""}>${r}</option>`)
              .join("")}
          </select>
        </label>
        <label><input type="checkbox" data-action="form-check" data-k="try_fetch_keys" ${this._form.try_fetch_keys ? "checked" : ""}/> Try fetch local key</label>
        <button data-action="save-auth" ${this._busy ? "disabled" : ""}>Save Auth</button>
        <button data-action="load" ${this._busy ? "disabled" : ""}>Load Cloud Devices</button>
        <button data-action="import" ${this._busy ? "disabled" : ""}>Probe + Save Selected</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th><input type="checkbox" data-action="select-all"/></th>
              <th>Name</th>
              <th>Device ID</th>
              <th>Local Key</th>
              <th>IP</th>
              <th>Alias</th>
              <th>Port</th>
              <th>Protocol</th>
            </tr>
          </thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
      <div class="status">${this._status || ""}</div>
    `;

    this.shadowRoot.querySelectorAll("[data-action='form']").forEach((el) => {
      el.addEventListener("input", (ev) => this._updateForm(ev.target.dataset.k, ev.target.value));
    });
    this.shadowRoot.querySelectorAll("[data-action='form-check']").forEach((el) => {
      el.addEventListener("change", (ev) => this._updateForm(ev.target.dataset.k, !!ev.target.checked));
    });
    this.shadowRoot.querySelector("[data-action='save-auth']")?.addEventListener("click", async () => {
      try {
        await this._saveSettings();
        this._setStatus("Auth saved");
      } catch (err) {
        this._setStatus(`Save auth failed: ${err?.message || err}`);
      }
    });
    this.shadowRoot.querySelector("[data-action='load']")?.addEventListener("click", () => this._loadCloud());
    this.shadowRoot.querySelector("[data-action='import']")?.addEventListener("click", () => this._importSelected());
    this.shadowRoot.querySelector("[data-action='select-all']")?.addEventListener("change", (ev) => this._toggleAll(!!ev.target.checked));

    this.shadowRoot.querySelectorAll("[data-action='select']").forEach((el) => {
      el.addEventListener("change", (ev) => {
        const i = Number(ev.target.dataset.i);
        this._updateRow(i, "selected", !!ev.target.checked);
      });
    });
    this.shadowRoot.querySelectorAll("[data-action='edit']").forEach((el) => {
      const handler = (ev) => {
        const i = Number(ev.target.dataset.i);
        const k = ev.target.dataset.k;
        this._updateRow(i, k, ev.target.value);
      };
      el.addEventListener("input", handler);
      el.addEventListener("change", handler);
    });
  }
}

customElements.define("tuya-lan-wizard-panel", TuyaLanWizardPanel);
