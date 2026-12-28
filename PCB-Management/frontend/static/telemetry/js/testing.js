(() => {
  "use strict";

  const POLL_INTERVAL_MS = 2000;
  const app = document.getElementById("app");
  if (!app) return;

  const OVERVIEW_URL = app.dataset.overviewUrl || "/api/v1/testing/overview/";
  const CONTROL_URL = app.dataset.controlUrl || "/api/v1/testing/control/";
  const CUSTOMERS_URL = app.dataset.customersUrl || "/api/v1/testing/customers/";
  const USERS_URL = app.dataset.usersUrl || "/api/v1/testing/users/";
  const WORKORDERS_URL = app.dataset.workordersUrl || "/api/v1/testing/workorders/";

  const errorBanner = document.getElementById("testing-error");
  const updatedLabel = document.getElementById("testing-updated");
  const controlDevice = document.getElementById("control-device");
  const controlWorkorder = document.getElementById("control-workorder");
  const controlFeedback = document.getElementById("control-feedback");
  const controlButtons = Array.from(
    document.querySelectorAll("[data-control-action]")
  );

  let inFlight = false;
  let controlBusy = false;
  let feedbackTimer = null;

  function formatTime(value) {
    if (!value) return "—";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const pad = (num) => String(num).padStart(2, "0");
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function shortTime(date) {
    const pad = (num) => String(num).padStart(2, "0");
    return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function cell(text, className, title) {
    const td = document.createElement("td");
    if (className) td.className = className;
    if (title !== undefined && title !== null) td.title = String(title);
    td.textContent = text === null || text === undefined || text === "" ? "—" : String(text);
    return td;
  }

  function nodeCell(nodes, className) {
    const td = document.createElement("td");
    if (className) td.className = className;
    for (const node of nodes) {
      if (node) td.appendChild(node);
    }
    return td;
  }

  function tag(text, variant, title) {
    const span = document.createElement("span");
    span.className = `tag ${variant || ""}`.trim();
    span.textContent = text || "—";
    if (title) span.title = title;
    return span;
  }

  function linkCell(url, text, title) {
    const td = document.createElement("td");
    if (url) {
      const a = document.createElement("a");
      a.href = url;
      a.target = "_blank";
      a.rel = "noopener";
      a.className = "table-link";
      a.textContent = text || "查看文件";
      if (title) a.title = title;
      td.appendChild(a);
    } else {
      td.textContent = "—";
    }
    return td;
  }

  function renderTable(bodyEl, emptyEl, rows, renderRow) {
    if (!bodyEl) return;
    const signature = JSON.stringify(rows);
    if (bodyEl.dataset.signature === signature) return;
    const scrollBox = bodyEl.closest(".table-scroll");
    const scrollTop = scrollBox ? scrollBox.scrollTop : 0;
    const scrollLeft = scrollBox ? scrollBox.scrollLeft : 0;

    const fragment = document.createDocumentFragment();
    for (const row of rows) {
      const tr = document.createElement("tr");
      for (const td of renderRow(row)) tr.appendChild(td);
      fragment.appendChild(tr);
    }
    bodyEl.replaceChildren(fragment);
    bodyEl.dataset.signature = signature;
    if (emptyEl) emptyEl.hidden = rows.length > 0;
    if (scrollBox) {
      scrollBox.scrollTop = scrollTop;
      scrollBox.scrollLeft = scrollLeft;
    }
  }

  function syncSelect(selectEl, options, placeholder) {
    if (!selectEl) return;
    const signature = JSON.stringify(options);
    if (selectEl.dataset.optionsSignature === signature) return;
    const previous = selectEl.value;
    selectEl.replaceChildren();
    if (placeholder) {
      const option = document.createElement("option");
      option.value = "";
      option.textContent = placeholder;
      selectEl.appendChild(option);
    }
    for (const item of options) {
      const option = document.createElement("option");
      option.value = item.value;
      option.textContent = item.label;
      selectEl.appendChild(option);
    }
    selectEl.dataset.optionsSignature = signature;
    if (options.some((item) => item.value === previous)) {
      selectEl.value = previous;
    } else if (options.length && !placeholder) {
      selectEl.value = options[0].value;
    } else {
      selectEl.value = "";
    }
  }

  function updateControlButtons() {
    const hasDevice = Boolean(controlDevice && controlDevice.value);
    const hasOrder = Boolean(controlWorkorder && controlWorkorder.value);
    for (const button of controlButtons) {
      const action = button.dataset.controlAction;
      const needsOrder = action === "dispatch";
      button.disabled =
        controlBusy || !hasDevice || (needsOrder && !hasOrder);
    }
  }

  function showFeedback(el, text, isError) {
    if (!el) return;
    el.textContent = text;
    el.className = `form-feedback ${isError ? "is-error" : "is-success"}`;
    el.hidden = false;
  }

  function showControlFeedback(text, isError) {
    showFeedback(controlFeedback, text, isError);
    if (feedbackTimer) window.clearTimeout(feedbackTimer);
    feedbackTimer = window.setTimeout(() => {
      if (controlFeedback) controlFeedback.hidden = true;
    }, 6000);
  }

  async function readJson(response) {
    try {
      return await response.json();
    } catch (error) {
      return {};
    }
  }

  function renderSummary(summary) {
    const setText = (id, value) => {
      const el = document.getElementById(id);
      if (el) el.textContent = String(value);
    };
    setText("sum-orders", summary.workorders ?? 0);
    setText("sum-devices-online", summary.devices_online ?? 0);
    setText("sum-results", summary.results ?? 0);
    setText("sum-results-failed", summary.results_failed ?? 0);
  }

  function renderWorkOrders(workorders) {
    const rows = workorders.map((item) => ({
      id: item.id,
      code: item.code,
      name: item.name,
      plan_file: item.plan_file,
      plan_file_name: item.plan_file_name,
      customer_id: item.customer_id,
      customer_name: item.customer ? item.customer.name : "",
      creator: item.creator ? item.creator.name || item.creator.username : "",
      created_at: item.created_at,
      status: item.status,
      status_label: item.status_label,
      dispatched_device:
        item.dispatched_device && item.dispatched_device.device_key
          ? item.dispatched_device.device_key
          : "",
    }));
    const count = document.getElementById("workorders-count");
    if (count) count.textContent = `共 ${rows.length} 条`;
    renderTable(
      document.getElementById("workorders-body"),
      document.getElementById("workorders-empty"),
      rows,
      (row) => [
        cell(row.id, "is-numeric"),
        cell(row.code, "is-mono"),
        cell(row.name),
        linkCell(row.plan_file, row.plan_file_name || "下载", row.plan_file_name),
        cell(row.customer_id, "is-numeric"),
        cell(row.customer_name),
        cell(row.creator),
        cell(formatTime(row.created_at), "time-cell", row.created_at),
        nodeCell([
          tag(
            row.status_label,
            `tag-status tag-status-${row.status}`,
            row.status
          ),
        ]),
        cell(row.dispatched_device, "is-mono"),
      ]
    );
  }

  function renderDevices(devices) {
    const rows = devices.map((item) => ({
      device_key: item.device_key || item.device_id,
      position: item.position,
      cabinet_no: item.cabinet_no,
      ip: item.ip,
      platform: item.platform,
      station_no: item.station_no,
      online: item.online,
      status: item.status,
      status_label: item.status_label,
      run_status: item.run_status,
      run_status_label: item.run_status_label,
      dimm_temperature_text: item.dimm_temperature_text,
      chamber_temperature_text: item.chamber_temperature_text,
      dimm_present_text: item.dimm_present_text,
      current_item: item.current_item,
      process_status: item.process_status,
      process_status_label: item.process_status_label,
      memory_confirmed: item.memory_confirmed,
      work_order: item.work_order,
      cells: item.cells,
    }));
    const online = rows.filter((item) => item.online).length;
    const count = document.getElementById("devices-count");
    if (count) count.textContent = `在线 ${online} / 共 ${rows.length} 台`;
    const cellTitle = (cells) => {
      try {
        return JSON.stringify(cells || []);
      } catch (error) {
        return "";
      }
    };
    renderTable(
      document.getElementById("devices-body"),
      document.getElementById("devices-empty"),
      rows,
      (row) => {
        const workOrderText = row.work_order
          ? `${row.process_status_label} · ${row.work_order.code} ${row.work_order.name}`
          : row.process_status_label;
        const processNodes = [
          tag(workOrderText, `tag-status tag-status-${row.process_status}`),
        ];
        if (row.memory_confirmed) {
          processNodes.push(tag("内存已确认", "tag-memory"));
        }
        return [
          cell(row.device_key, "is-mono"),
          cell(row.position),
          cell(row.cabinet_no),
          cell(row.ip, "is-mono"),
          cell(row.platform),
          cell(row.station_no, "is-mono"),
          nodeCell([
            tag(
              row.status_label,
              row.online ? "tag-online" : "tag-offline",
              row.status
            ),
          ]),
          nodeCell([
            tag(
              row.run_status_label,
              `tag-run tag-run-${row.run_status || "unknown"}`,
              row.run_status
            ),
          ]),
          cell(row.dimm_temperature_text, "is-wrap", cellTitle(row.cells)),
          cell(row.chamber_temperature_text, "is-wrap", cellTitle(row.cells)),
          cell(row.dimm_present_text, "is-wrap", cellTitle(row.cells)),
          cell(row.current_item, "is-wrap"),
          nodeCell(processNodes, "is-wrap"),
        ];
      }
    );
  }

  function renderResults(results) {
    const rows = results.map((item) => ({
      id: item.id,
      work_order_id: item.work_order_id,
      work_order: `${item.work_order_code || ""} ${item.work_order_name || ""}`.trim(),
      device:
        [
          item.device_key,
          item.device_position,
          item.device_cabinet_no,
        ]
          .filter(Boolean)
          .join(" · ") || "",
      cell_no: item.cell_no,
      dimm_no: item.dimm_no,
      serial_number: item.serial_number,
      test_item: item.test_item,
      status: item.status,
      status_label: item.status_label,
      recorded_at: item.recorded_at,
      message: item.message,
      metrics: item.metrics,
    }));
    const count = document.getElementById("results-count");
    if (count) count.textContent = `最近 ${rows.length} 条`;
    let metricsText = "";
    renderTable(
      document.getElementById("results-body"),
      document.getElementById("results-empty"),
      rows,
      (row) => {
        try {
          metricsText =
            row.metrics && Object.keys(row.metrics).length
              ? JSON.stringify(row.metrics)
              : "";
        } catch (error) {
          metricsText = "";
        }
        const detailText = [row.message, metricsText].filter(Boolean).join(" · ");
        return [
          cell(row.id, "is-numeric"),
          cell(row.work_order_id, "is-numeric"),
          cell(row.work_order),
          cell(row.device, "is-wrap"),
          cell(row.cell_no, "is-mono"),
          cell(row.dimm_no, "is-mono"),
          cell(row.serial_number, "is-mono"),
          cell(row.test_item),
          nodeCell([
            tag(
              row.status_label,
              `tag-result tag-result-${row.status}`,
              row.status
            ),
          ]),
          cell(formatTime(row.recorded_at), "time-cell", row.recorded_at),
          cell(
            detailText,
            "is-wrap detail-cell",
            metricsText ? JSON.stringify(row.metrics) : row.message
          ),
        ];
      }
    );
  }

  function renderCustomers(customers) {
    const rows = customers.map((item) => ({
      id: item.id,
      name: item.name,
      code: item.code,
      contact_person: item.contact_person,
      phone: item.phone,
    }));
    const count = document.getElementById("customers-count");
    if (count) count.textContent = `${rows.length} 位`;
    renderTable(
      document.getElementById("customers-body"),
      document.getElementById("customers-empty"),
      rows,
      (row) => [
        cell(row.id, "is-numeric"),
        cell(row.name),
        cell(row.code, "is-mono"),
        cell(row.contact_person),
        cell(row.phone),
      ]
    );
  }

  function renderUsers(users) {
    const rows = users.map((item) => ({
      id: item.id,
      name: item.name || item.username,
      phone: item.phone,
      email: item.email,
      role: item.role,
      role_label: item.role_label,
    }));
    const count = document.getElementById("users-count");
    if (count) count.textContent = `${rows.length} 人`;
    renderTable(
      document.getElementById("users-body"),
      document.getElementById("users-empty"),
      rows,
      (row) => [
        cell(row.id, "is-numeric"),
        cell(row.name),
        cell(row.phone, "is-mono"),
        cell(row.email),
        nodeCell([
          tag(
            row.role_label,
            `tag-role tag-role-${row.role}`,
            row.role
          ),
        ]),
      ]
    );
  }

  function renderSelects(data) {
    const devices = data.devices || [];
    const workorders = data.workorders || [];
    const customers = data.customers || [];
    const users = data.users || [];

    const deviceOptions = devices.map((item) => ({
      value: item.device_key || item.device_id,
      label: [
        item.device_key || item.device_id,
        item.position,
        item.cabinet_no ? `机柜 ${item.cabinet_no}` : "",
        item.station_no ? `站号 ${item.station_no}` : "",
        item.online ? "在线" : "离线",
      ]
        .filter(Boolean)
        .join(" · "),
    }));
    syncSelect(
      controlDevice,
      deviceOptions,
      deviceOptions.length ? null : "暂无设备上报"
    );

    const orderOptions = workorders.map((item) => ({
      value: String(item.id),
      label: `#${item.id} ${item.code} · ${item.name}（${item.status_label}）`,
    }));
    syncSelect(
      controlWorkorder,
      orderOptions,
      orderOptions.length ? "请选择工单" : "暂无工单"
    );

    const customerOptions = customers.map((item) => ({
      value: String(item.id),
      label: `#${item.id} ${item.name}`,
    }));
    syncSelect(
      document.getElementById("workorder-customer"),
      customerOptions,
      customerOptions.length ? "请选择客户" : "请先新增客户"
    );

    const creatorOptions = users.map((item) => ({
      value: String(item.id),
      label: `#${item.id} ${item.name || item.username}（${item.role_label}）`,
    }));
    syncSelect(
      document.getElementById("workorder-creator"),
      creatorOptions,
      "默认管理员"
    );
    updateControlButtons();
  }

  async function pull(force) {
    if (inFlight) return;
    inFlight = true;
    try {
      const response = await fetch(OVERVIEW_URL, {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      const data = await readJson(response);
      if (!response.ok) {
        throw new Error(data.detail || `请求失败（HTTP ${response.status}）`);
      }
      if (errorBanner) errorBanner.hidden = true;
      if (updatedLabel) {
        updatedLabel.classList.remove("is-error");
        updatedLabel.textContent = `更新于 ${shortTime(new Date())}`;
      }
      renderSummary(data.summary || {});
      renderSelects(data);
      renderWorkOrders(data.workorders || []);
      renderDevices(data.devices || []);
      renderResults(data.results || []);
      renderCustomers(data.customers || []);
      renderUsers(data.users || []);
    } catch (error) {
      if (errorBanner) {
        errorBanner.textContent = `无法连接后端服务：${error.message || error}`;
        errorBanner.hidden = false;
      }
      if (updatedLabel) {
        updatedLabel.textContent = "连接失败";
        updatedLabel.classList.add("is-error");
      }
    } finally {
      inFlight = false;
    }
  }

  async function runControl(action) {
    if (controlBusy) return;
    const deviceId = controlDevice ? controlDevice.value : "";
    const workOrderId = controlWorkorder ? controlWorkorder.value : "";
    if (!deviceId) {
      showControlFeedback("请先选择测试设备。", true);
      return;
    }
    if (action === "dispatch" && !workOrderId) {
      showControlFeedback("下发工单前请先选择工单。", true);
      return;
    }
    const labels = {
      dispatch: "下发工单",
      confirm_memory: "上内存确认",
      start: "开始",
      abort: "中止",
    };
    controlBusy = true;
    updateControlButtons();
    try {
      const payload = { action, device_id: deviceId };
      if (action === "dispatch") payload.work_order_id = Number(workOrderId);
      const response = await fetch(CONTROL_URL, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify(payload),
      });
      const data = await readJson(response);
      if (!response.ok) {
        throw new Error(data.detail || `操作失败（HTTP ${response.status}）`);
      }
      showControlFeedback(data.message || `${labels[action] || "操作"}成功`, false);
      await pull(true);
    } catch (error) {
      showControlFeedback(error.message || String(error), true);
    } finally {
      controlBusy = false;
      updateControlButtons();
    }
  }

  for (const button of controlButtons) {
    button.addEventListener("click", () => {
      runControl(button.dataset.controlAction);
    });
  }
  if (controlDevice) controlDevice.addEventListener("change", updateControlButtons);
  if (controlWorkorder) {
    controlWorkorder.addEventListener("change", updateControlButtons);
  }

  function bindForm(formId, url, mode, successText) {
    const form = document.getElementById(formId);
    if (!form) return;
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const feedback = form.querySelector("[data-form-feedback]");
      const submit = form.querySelector('button[type="submit"]');
      if (submit) submit.disabled = true;
      try {
        let options;
        if (mode === "multipart") {
          options = {
            method: "POST",
            headers: { Accept: "application/json" },
            body: new FormData(form),
          };
        } else {
          const payload = {};
          for (const element of form.elements) {
            if (!element.name) continue;
            if (element.type === "password") {
              payload[element.name] = element.value;
            } else {
              payload[element.name] = element.value.trim();
            }
          }
          options = {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              Accept: "application/json",
            },
            body: JSON.stringify(payload),
          };
        }
        const response = await fetch(url, options);
        const data = await readJson(response);
        if (!response.ok) {
          throw new Error(data.detail || `保存失败（HTTP ${response.status}）`);
        }
        form.reset();
        showFeedback(feedback, successText, false);
        await pull(true);
      } catch (error) {
        showFeedback(feedback, error.message || String(error), true);
      } finally {
        if (submit) submit.disabled = false;
      }
    });
  }

  bindForm("customer-form", CUSTOMERS_URL, "json", "客户已保存");
  bindForm("user-form", USERS_URL, "json", "用户已保存");
  bindForm("workorder-form", WORKORDERS_URL, "multipart", "工单已创建");

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) pull(true);
  });

  pull();
  window.setInterval(() => {
    if (!document.hidden) pull();
  }, POLL_INTERVAL_MS);
})();
