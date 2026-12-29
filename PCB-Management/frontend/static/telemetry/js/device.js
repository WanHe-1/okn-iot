(() => {
  "use strict";

  const POLL_INTERVAL_MS = 2000;
  const REQUEST_TIMEOUT_MS = 5000;
  const PALETTE = [
    "#0f9f8f",
    "#3b82f6",
    "#e59a1a",
    "#8b5cf6",
    "#e05252",
    "#0891b2",
    "#65a30d",
    "#d946ef",
  ];

  const root = document.getElementById("app");
  if (!root) return;

  const deviceId = root.dataset.deviceId;
  const apiUrl = root.dataset.apiUrl;
  const dashboardUrl = root.dataset.dashboardUrl;

  const titleEl = document.getElementById("device-title");
  const subtitleEl = document.getElementById("device-subtitle");
  const statusWindowEl = document.getElementById("detail-status-window");
  const errorEl = document.getElementById("detail-error");
  const detailContentEl = document.getElementById("detail-content");
  const deleteBtnEl = document.getElementById("device-delete");

  const infoLastSeenEl = document.getElementById("info-last-seen");
  const infoLastSeenAbsEl = document.getElementById("info-last-seen-abs");
  const infoLastDataEl = document.getElementById("info-last-data");
  const infoLastDataAbsEl = document.getElementById("info-last-data-abs");
  const infoLastIpEl = document.getElementById("info-last-ip");
  const infoReadingsCountEl = document.getElementById("info-readings-count");
  const infoLimitHintEl = document.getElementById("info-limit-hint");

  const latestTimeEl = document.getElementById("latest-time");
  const metricGridEl = document.getElementById("metric-grid");
  const metricTabsEl = document.getElementById("metric-tabs");
  const chartCanvas = document.getElementById("trend-chart");
  const chartEmptyEl = document.getElementById("chart-empty");
  const readingsCountEl = document.getElementById("readings-count");
  const tableWrapperEl = document.getElementById("table-wrapper");
  const tableEl = document.getElementById("readings-table");
  const tableEmptyEl = document.getElementById("table-empty");

  const state = {
    data: null,
    selectedMetric: null,
    numericMetrics: [],
  };

  let loading = false;
  let resizeFrame = null;
  let tabsSignature = null;
  let metricCardsSignature = null;
  let tableSignature = null;

  function escapeHtml(value) {
    return String(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function pad2(value) {
    return String(value).padStart(2, "0");
  }

  function toValidDate(isoValue) {
    if (!isoValue) return null;
    const date = new Date(isoValue);
    return Number.isNaN(date.getTime()) ? null : date;
  }

  function formatClock(date) {
    return `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
  }

  function formatDateTime(isoValue) {
    const date = toValidDate(isoValue);
    if (!date) return "—";
    return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(
      date.getDate()
    )} ${formatClock(date)}`;
  }

  function formatChartTime(timestamp, spanMs) {
    const date = new Date(timestamp);
    if (spanMs >= 24 * 60 * 60 * 1000) {
      return `${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(
        date.getHours()
      )}:${pad2(date.getMinutes())}`;
    }
    if (spanMs >= 60 * 60 * 1000) {
      return `${pad2(date.getHours())}:${pad2(date.getMinutes())}`;
    }
    return formatClock(date);
  }

  function relativeTime(isoValue, fallback) {
    const date = toValidDate(isoValue);
    if (!date) return fallback;

    const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
    if (seconds < 5) return "刚刚";
    if (seconds < 60) return `${seconds} 秒前`;

    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} 分钟前`;

    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} 小时前`;

    return `${Math.floor(hours / 24)} 天前`;
  }

  function formatNumber(value) {
    if (typeof value !== "number" || !Number.isFinite(value)) {
      return String(value);
    }

    const abs = Math.abs(value);
    let digits = 2;
    if (abs >= 1000) digits = 0;
    else if (abs >= 100) digits = 1;
    else if (abs > 0 && abs < 0.01) digits = 4;
    else if (abs < 1) digits = 3;

    let text = value.toFixed(digits);
    if (text.includes(".")) {
      text = text.replace(/0+$/, "").replace(/\.$/, "");
    }
    return text === "-0" ? "0" : text;
  }

  function getMeta(key) {
    const catalog = (state.data && state.data.catalog) || {};
    const item = catalog[key];
    return {
      label: (item && item.label) || key,
      unit: (item && item.unit) || "",
    };
  }

  function formatValueInfo(key, value) {
    const meta = getMeta(key);

    if (value === null || value === undefined) {
      return { text: "—", unit: "", isNumeric: false };
    }
    if (typeof value === "boolean") {
      return { text: value ? "是" : "否", unit: "", isNumeric: false };
    }
    if (typeof value === "number" && Number.isFinite(value)) {
      return { text: formatNumber(value), unit: meta.unit, isNumeric: true };
    }
    return { text: String(value), unit: "", isNumeric: false };
  }

  function hexToRgba(hex, alpha) {
    const normalized = hex.replace("#", "");
    const value = parseInt(normalized, 16);
    const red = (value >> 16) & 255;
    const green = (value >> 8) & 255;
    const blue = value & 255;
    return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
  }

  async function requestJson(url) {
    const controller = new AbortController();
    const timeoutId = window.setTimeout(
      () => controller.abort(),
      REQUEST_TIMEOUT_MS
    );

    try {
      const response = await fetch(url, {
        method: "GET",
        headers: { Accept: "application/json" },
        cache: "no-store",
        credentials: "same-origin",
        signal: controller.signal,
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch (_error) {
        payload = null;
      }

      if (!response.ok) {
        const requestError = new Error(
          (payload && payload.detail) || `HTTP ${response.status}`
        );
        requestError.status = response.status;
        throw requestError;
      }

      return payload;
    } catch (error) {
      if (error && error.name === "AbortError") {
        throw new Error("请求超时");
      }
      throw error;
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  function setStatusWindow(view) {
    // 原地更新内容，避免每 2 秒重建节点导致状态灯动画闪烁或焦点丢失。
    if (!statusWindowEl.querySelector(".status-window-body")) {
      statusWindowEl.innerHTML = `
        <div class="status-window-bar" aria-hidden="true">
          <span></span><span></span><span></span><em>host-status</em>
        </div>
        <div class="status-window-body">
          <span class="status-led" aria-hidden="true"></span>
          <div class="status-copy">
            <strong></strong>
            <small></small>
          </div>
          <span class="status-code"></span>
        </div>
      `;
    }

    const nextClass = `status-window detail-status ${view.className}`;
    if (statusWindowEl.className !== nextClass) {
      statusWindowEl.className = nextClass;
    }

    const titleNode = statusWindowEl.querySelector(".status-copy strong");
    const detailNode = statusWindowEl.querySelector(".status-copy small");
    const codeNode = statusWindowEl.querySelector(".status-code");
    if (titleNode.textContent !== view.title) titleNode.textContent = view.title;
    if (detailNode.textContent !== view.detail) detailNode.textContent = view.detail;
    if (codeNode.textContent !== view.code) codeNode.textContent = view.code;
  }

  function renderHeader(device) {
    const displayName = device.name || device.device_id;
    titleEl.textContent = displayName;
    document.title = `${displayName} · 设备机台监控`;

    const meta = [device.location].filter(Boolean).join(" · ");
    subtitleEl.textContent = meta || "Linux 采集节点";

    if (device.online) {
      setStatusWindow({
        className: "is-online",
        code: "ONLINE",
        title: "Linux 主机在线",
        detail: `最后心跳 ${relativeTime(device.last_seen, "刚刚")}`,
      });
    } else if (device.status === "disabled") {
      setStatusWindow({
        className: "is-disabled",
        code: "DISABLED",
        title: "设备已停用",
        detail: "请在后台启用该采集节点",
      });
    } else {
      setStatusWindow({
        className: "is-offline",
        code: "OFFLINE",
        title: "Linux 主机离线",
        detail: device.last_seen
          ? `最后心跳 ${relativeTime(device.last_seen, "未知时间")}`
          : "尚未收到任何心跳",
      });
    }
  }

  function renderInfo(data) {
    const device = data.device;
    const latest = data.latest;
    const readings = Array.isArray(data.readings) ? data.readings : [];

    infoLastSeenEl.textContent = relativeTime(device.last_seen, "尚未收到心跳");
    infoLastSeenAbsEl.textContent = device.last_seen
      ? formatDateTime(device.last_seen)
      : "设备上线后自动更新";

    infoLastDataEl.textContent = latest
      ? relativeTime(latest.recorded_at, "刚刚")
      : "暂无数据";
    infoLastDataAbsEl.textContent = latest
      ? formatDateTime(latest.recorded_at)
      : "等待首次采样";

    infoLastIpEl.textContent = device.last_ip || "—";
    infoReadingsCountEl.textContent = `${readings.length} 条`;
    if (infoLimitHintEl && Number.isFinite(Number(data.limit))) {
      infoLimitHintEl.textContent = `详情页最多展示最近 ${Number(data.limit)} 条`;
    }
  }

  function renderMetricCards(data) {
    const latest = data.latest;
    const previous =
      data.readings && data.readings.length > 1 ? data.readings[1] : null;
    const signature = latest
      ? `${latest.id}|${JSON.stringify(latest.metrics || {})}|${
          previous ? previous.id : ""
        }|${latest.recorded_at}`
      : `empty|${data.device.online ? "online" : "offline"}`;

    if (signature === metricCardsSignature) return;
    metricCardsSignature = signature;

    const metrics =
      latest && latest.metrics && typeof latest.metrics === "object"
        ? latest.metrics
        : null;

    if (!metrics || Object.keys(metrics).length === 0) {
      const message = data.device.online
        ? "Linux 主机在线，但还没有收到传感器采样数据。采集端开始上报后，这里会自动显示最新读数。"
        : "尚未收到该设备的传感器数据。等 Linux 采集节点上线并开始采样后，这里会显示最新读数。";
      metricGridEl.innerHTML = `<div class="metric-empty">${escapeHtml(message)}</div>`;
      latestTimeEl.textContent = "等待数据上报…";
      return;
    }

    const keys = Object.keys(metrics);

    metricGridEl.innerHTML = keys
      .map((key, index) => {
        const value = metrics[key];
        const meta = getMeta(key);
        const info = formatValueInfo(key, value);
        const accent = PALETTE[index % PALETTE.length];
        let foot = "本次为最新采样";

        if (
          info.isNumeric &&
          previous &&
          previous.metrics &&
          typeof previous.metrics[key] === "number" &&
          Number.isFinite(previous.metrics[key])
        ) {
          const diff = value - previous.metrics[key];
          const unitText = meta.unit ? ` ${meta.unit}` : "";
          if (Math.abs(diff) < 1e-9) {
            foot = '较上次 <span class="delta-flat">持平</span>';
          } else if (diff > 0) {
            foot = `较上次 <span class="delta-up">▲ +${escapeHtml(
              formatNumber(diff)
            )}${escapeHtml(unitText)}</span>`;
          } else {
            foot = `较上次 <span class="delta-down">▼ -${escapeHtml(
              formatNumber(Math.abs(diff))
            )}${escapeHtml(unitText)}</span>`;
          }
        }

        return `
          <article class="metric-card${info.isNumeric ? "" : " is-text"}" style="--accent: ${accent}">
            <div class="metric-card-top">
              <span class="metric-label"><i class="metric-dot" aria-hidden="true"></i>${escapeHtml(
                meta.label
              )}</span>
              <span class="metric-key">${escapeHtml(key)}</span>
            </div>
            <div class="metric-value">
              <strong>${escapeHtml(info.text)}</strong>
              ${info.unit ? `<span class="metric-unit">${escapeHtml(info.unit)}</span>` : ""}
            </div>
            <div class="metric-foot">${foot}</div>
          </article>
        `;
      })
      .join("");

    latestTimeEl.textContent = `采集于 ${formatDateTime(latest.recorded_at)}`;
  }

  function computeNumericMetrics(readings) {
    const keys = [];
    const seen = new Set();

    for (const reading of readings) {
      const metrics =
        reading && reading.metrics && typeof reading.metrics === "object"
          ? reading.metrics
          : {};
      for (const [key, value] of Object.entries(metrics)) {
        if (
          !seen.has(key) &&
          typeof value === "number" &&
          Number.isFinite(value)
        ) {
          seen.add(key);
          keys.push(key);
        }
      }
    }
    return keys;
  }

  function renderMetricTabs() {
    const signature = state.numericMetrics.join("\u0001");

    if (signature !== tabsSignature) {
      tabsSignature = signature;
      if (state.numericMetrics.length === 0) {
        metricTabsEl.innerHTML = "";
        return;
      }

      metricTabsEl.innerHTML = state.numericMetrics
        .map((key) => {
          const meta = getMeta(key);
          const active = key === state.selectedMetric;
          const unit = meta.unit
            ? `<span class="unit-hint">${escapeHtml(meta.unit)}</span>`
            : "";
          return `<button type="button" class="metric-tab${
            active ? " is-active" : ""
          }" role="tab" aria-selected="${active}" data-metric="${escapeHtml(
            key
          )}">${escapeHtml(meta.label)}${unit}</button>`;
        })
        .join("");
      return;
    }

    for (const button of metricTabsEl.querySelectorAll("button[data-metric]")) {
      const active = button.getAttribute("data-metric") === state.selectedMetric;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", String(active));
    }
  }

  function renderTable(readings) {
    const signature = readings.map((reading) => reading.id).join(",");
    if (signature === tableSignature) return;
    tableSignature = signature;

    if (!readings.length) {
      tableWrapperEl.hidden = true;
      tableEmptyEl.hidden = false;
      readingsCountEl.textContent = "共 0 条";
      return;
    }

    const scrollTop = tableWrapperEl.scrollTop;
    const scrollLeft = tableWrapperEl.scrollLeft;

    tableWrapperEl.hidden = false;
    tableEmptyEl.hidden = true;
    readingsCountEl.textContent = `最近 ${readings.length} 条`;

    const keys = [];
    const seen = new Set();
    for (const reading of readings) {
      const metrics =
        reading && reading.metrics && typeof reading.metrics === "object"
          ? reading.metrics
          : {};
      for (const key of Object.keys(metrics)) {
        if (!seen.has(key)) {
          seen.add(key);
          keys.push(key);
        }
      }
    }

    const columns = keys.map((key) => {
      const values = readings
        .map((reading) =>
          reading.metrics && Object.prototype.hasOwnProperty.call(reading.metrics, key)
            ? reading.metrics[key]
            : undefined
        )
        .filter((value) => value !== undefined && value !== null);
      const numeric =
        values.length > 0 &&
        values.every(
          (value) => typeof value === "number" && Number.isFinite(value)
        );
      return { key, numeric };
    });

    const headCells = columns
      .map(({ key, numeric }) => {
        const meta = getMeta(key);
        const unit = meta.unit
          ? `<span class="unit-hint">/ ${escapeHtml(meta.unit)}</span>`
          : "";
        return `<th scope="col"${numeric ? ' class="is-numeric"' : ""}>${escapeHtml(
          meta.label
        )}${unit}</th>`;
      })
      .join("");

    const bodyRows = readings
      .map((reading) => {
        const metrics =
          reading && reading.metrics && typeof reading.metrics === "object"
            ? reading.metrics
            : {};
        const received = reading.received_at
          ? `服务器接收：${formatDateTime(reading.received_at)}`
          : "";

        const cells = columns
          .map(({ key, numeric }) => {
            const hasValue = Object.prototype.hasOwnProperty.call(metrics, key);
            const info = formatValueInfo(key, hasValue ? metrics[key] : null);
            const className = numeric ? "is-numeric" : "is-text";
            const title = !numeric && info.text.length > 18
              ? ` title="${escapeHtml(info.text)}"`
              : "";
            return `<td class="${className}"${title}>${escapeHtml(info.text)}</td>`;
          })
          .join("");

        return `<tr>
          <td class="time-cell" title="${escapeHtml(received)}">${escapeHtml(
            formatDateTime(reading.recorded_at)
          )}</td>
          ${cells}
        </tr>`;
      })
      .join("");

    tableEl.querySelector("thead").innerHTML = `<tr><th scope="col">采集时间</th>${headCells}</tr>`;
    tableEl.querySelector("tbody").innerHTML = bodyRows;
    tableWrapperEl.scrollTop = scrollTop;
    tableWrapperEl.scrollLeft = scrollLeft;
  }

  function niceScale(minValue, maxValue, tickCount) {
    let min = minValue;
    let max = maxValue;

    if (min === max) {
      const pad = Math.abs(min) > 1e-9 ? Math.abs(min) * 0.1 : 1;
      min -= pad;
      max += pad;
    }

    const range = max - min;
    const roughStep = range / tickCount;
    const magnitude = Math.pow(10, Math.floor(Math.log10(roughStep)));
    const normalized = roughStep / magnitude;

    let step;
    if (normalized <= 1) step = 1;
    else if (normalized <= 2) step = 2;
    else if (normalized <= 2.5) step = 2.5;
    else if (normalized <= 5) step = 5;
    else step = 10;
    step *= magnitude;

    const niceMin = Math.floor(min / step) * step;
    const niceMax = Math.ceil(max / step) * step;
    return { min: niceMin, max: niceMax, step };
  }

  function drawChart() {
    const readings = state.data ? state.data.readings : [];
    const metric = state.selectedMetric;
    const points = [];

    if (metric) {
      for (const reading of readings || []) {
        const metrics =
          reading && reading.metrics && typeof reading.metrics === "object"
            ? reading.metrics
            : {};
        const value = metrics[metric];
        if (typeof value !== "number" || !Number.isFinite(value)) continue;
        const date = toValidDate(reading.recorded_at);
        if (!date) continue;
        points.push({ t: date.getTime(), v: value });
      }
      points.sort((a, b) => a.t - b.t);
    }

    const rect = chartCanvas.getBoundingClientRect();
    const width = rect.width;
    const height = rect.height;
    if (width <= 0 || height <= 0) return;

    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    chartCanvas.width = Math.round(width * dpr);
    chartCanvas.height = Math.round(height * dpr);
    const ctx = chartCanvas.getContext("2d");
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, width, height);

    if (!metric || points.length === 0) {
      chartEmptyEl.hidden = false;
      chartEmptyEl.textContent = metric
        ? "暂无可绘制的数值数据"
        : "等待采样数据上报…";
      return;
    }
    chartEmptyEl.hidden = true;

    const accentIndex = Math.max(state.numericMetrics.indexOf(metric), 0);
    const accent = PALETTE[accentIndex % PALETTE.length];
    const meta = getMeta(metric);
    const compact = width < 520;
    const padding = {
      top: 22,
      right: 20,
      bottom: 34,
      left: compact ? 46 : 60,
    };
    const plotWidth = Math.max(width - padding.left - padding.right, 10);
    const plotHeight = Math.max(height - padding.top - padding.bottom, 10);
    const plotRight = padding.left + plotWidth;
    const plotBottom = padding.top + plotHeight;

    const values = points.map((point) => point.v);
    const scale = niceScale(Math.min(...values), Math.max(...values), 4);
    const timeMin = points[0].t;
    const timeMax = points[points.length - 1].t;
    const timeSpan = Math.max(timeMax - timeMin, 0);

    const xForTime = (time) => {
      if (timeSpan === 0) return padding.left + plotWidth / 2;
      return padding.left + ((time - timeMin) / timeSpan) * plotWidth;
    };
    const yForValue = (value) => {
      const ratio = (value - scale.min) / (scale.max - scale.min);
      return padding.top + plotHeight - ratio * plotHeight;
    };

    // 横向网格与 Y 轴刻度
    const tickCount = Math.round((scale.max - scale.min) / scale.step);
    ctx.font = '11px "Cascadia Code", "JetBrains Mono", Consolas, monospace';
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    ctx.lineWidth = 1;

    for (let index = 0; index <= tickCount; index += 1) {
      const tickValue = scale.min + index * scale.step;
      const y = Math.round(yForValue(tickValue)) + 0.5;
      ctx.beginPath();
      ctx.moveTo(padding.left, y);
      ctx.lineTo(plotRight, y);
      ctx.strokeStyle = "rgba(15, 27, 45, 0.08)";
      ctx.stroke();
      ctx.fillStyle = "#7c8aa0";
      ctx.fillText(formatNumber(tickValue), padding.left - 10, y);
    }

    // X 轴时间刻度
    const maxTimeTicks = Math.min(compact ? 4 : 5, points.length);
    const tickIndexes = [];
    for (let index = 0; index < maxTimeTicks; index += 1) {
      const pointIndex =
        maxTimeTicks === 1
          ? 0
          : Math.round((index * (points.length - 1)) / (maxTimeTicks - 1));
      if (!tickIndexes.includes(pointIndex)) tickIndexes.push(pointIndex);
    }

    ctx.fillStyle = "#7c8aa0";
    ctx.textBaseline = "top";
    tickIndexes.forEach((pointIndex, index) => {
      const x = xForTime(points[pointIndex].t);
      let textAlign = "center";
      let labelX = x;
      if (tickIndexes.length > 1) {
        if (index === 0) {
          textAlign = "left";
          labelX = padding.left;
        } else if (index === tickIndexes.length - 1) {
          textAlign = "right";
          labelX = plotRight;
        }
      }
      ctx.textAlign = textAlign;
      ctx.fillText(
        formatChartTime(points[pointIndex].t, timeSpan),
        labelX,
        plotBottom + 12
      );
    });

    const xs = points.map((point) => xForTime(point.t));
    const ys = points.map((point) => yForValue(point.v));

    if (points.length > 1) {
      const fillGradient = ctx.createLinearGradient(
        0,
        padding.top,
        0,
        plotBottom
      );
      fillGradient.addColorStop(0, hexToRgba(accent, 0.24));
      fillGradient.addColorStop(1, hexToRgba(accent, 0.01));
      ctx.beginPath();
      ctx.moveTo(xs[0], plotBottom);
      xs.forEach((x, index) => ctx.lineTo(x, ys[index]));
      ctx.lineTo(xs[xs.length - 1], plotBottom);
      ctx.closePath();
      ctx.fillStyle = fillGradient;
      ctx.fill();

      ctx.beginPath();
      xs.forEach((x, index) => {
        if (index === 0) ctx.moveTo(x, ys[index]);
        else ctx.lineTo(x, ys[index]);
      });
      ctx.strokeStyle = accent;
      ctx.lineWidth = 2.5;
      ctx.lineJoin = "round";
      ctx.lineCap = "round";
      ctx.stroke();

      if (points.length <= 24) {
        ctx.fillStyle = "#ffffff";
        ctx.lineWidth = 2;
        for (let index = 0; index < points.length; index += 1) {
          ctx.beginPath();
          ctx.arc(xs[index], ys[index], 3, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = accent;
          ctx.stroke();
        }
      }
    }

    // 最新数据点高亮
    const lastX = xs[xs.length - 1];
    const lastY = ys[ys.length - 1];
    ctx.beginPath();
    ctx.arc(lastX, lastY, 9, 0, Math.PI * 2);
    ctx.fillStyle = hexToRgba(accent, 0.16);
    ctx.fill();
    ctx.beginPath();
    ctx.arc(lastX, lastY, 4, 0, Math.PI * 2);
    ctx.fillStyle = "#ffffff";
    ctx.fill();
    ctx.lineWidth = 2.5;
    ctx.strokeStyle = accent;
    ctx.stroke();

    // 当前值标签，显示在图表左上角
    const latestValue = points[points.length - 1].v;
    ctx.font = '600 12px "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif';
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillStyle = "#334155";
    const unitSuffix = meta.unit ? ` ${meta.unit}` : "";
    ctx.fillText(
      `${meta.label}  最新 ${formatNumber(latestValue)}${unitSuffix}`,
      padding.left,
      4
    );
  }

  function render(data) {
    state.data = data;

    const readings = Array.isArray(data.readings) ? data.readings : [];
    state.numericMetrics = computeNumericMetrics(readings);
    if (
      !state.selectedMetric ||
      !state.numericMetrics.includes(state.selectedMetric)
    ) {
      state.selectedMetric = state.numericMetrics[0] || null;
    }

    detailContentEl.hidden = false;

    renderHeader(data.device);
    renderInfo(data);
    renderMetricCards(data);
    renderMetricTabs();
    renderTable(readings);

    window.requestAnimationFrame(drawChart);
  }

  async function loadDevice() {
    if (loading) return;
    loading = true;

    try {
      const data = await requestJson(apiUrl);
      errorEl.hidden = true;
      render(data);
    } catch (error) {
      if (error && error.status === 404) {
        detailContentEl.hidden = true;
        errorEl.hidden = true;
        subtitleEl.textContent = "该设备编号不存在，或已被删除。";
        setStatusWindow({
          className: "is-offline",
          code: "404",
          title: "设备不存在",
          detail: "请返回设备列表重新选择",
        });
        return;
      }

      const message = error && error.message ? error.message : "网络异常";
      errorEl.hidden = false;
      errorEl.textContent = `无法连接后端服务（${message}），页面会自动重试。请确认服务器上的 Django 服务正在运行，并且当前电脑与服务器在同一局域网。`;

      if (!state.data) {
        subtitleEl.textContent = `正在尝试连接设备 ${deviceId}…`;
        setStatusWindow({
          className: "is-loading",
          code: "RETRY",
          title: "无法连接后端",
          detail: "正在自动重试…",
        });
      }
    } finally {
      loading = false;
    }
  }

  async function poll() {
    if (!document.hidden) {
      await loadDevice();
    }
    window.setTimeout(poll, POLL_INTERVAL_MS);
  }

  async function deleteDevice() {
    const device = state.data ? state.data.device : null;
    const displayName = device
      ? device.name || device.device_id
      : deviceId;

    const confirmed = window.confirm(
      `确定要删除机台「${displayName}」吗？\n删除后其全部历史采集数据也会一并删除，且无法恢复。`
    );
    if (!confirmed) return;

    deleteBtnEl.disabled = true;
    const controller = new AbortController();
    const timeoutId = window.setTimeout(
      () => controller.abort(),
      REQUEST_TIMEOUT_MS
    );

    try {
      const response = await fetch(apiUrl, {
        method: "DELETE",
        headers: { Accept: "application/json" },
        credentials: "same-origin",
        signal: controller.signal,
      });

      let payload = null;
      try {
        payload = await response.json();
      } catch (_error) {
        payload = null;
      }

      if (!response.ok) {
        const requestError = new Error(
          (payload && payload.detail) || `HTTP ${response.status}`
        );
        throw requestError;
      }

      window.location.assign(dashboardUrl);
    } catch (error) {
      const message =
        error && error.name === "AbortError"
          ? "请求超时"
          : error && error.message
            ? error.message
            : "网络异常";
      window.alert(`删除失败：${message}`);
      deleteBtnEl.disabled = false;
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  deleteBtnEl.addEventListener("click", deleteDevice);

  metricTabsEl.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-metric]");
    if (!button) return;

    const metric = button.getAttribute("data-metric");
    if (!metric || !state.numericMetrics.includes(metric)) return;

    state.selectedMetric = metric;
    renderMetricTabs();
    drawChart();
  });

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      loadDevice();
    }
  });

  window.addEventListener("resize", () => {
    if (resizeFrame !== null) {
      window.cancelAnimationFrame(resizeFrame);
    }
    resizeFrame = window.requestAnimationFrame(() => {
      resizeFrame = null;
      drawChart();
    });
  });

  poll();
})();
