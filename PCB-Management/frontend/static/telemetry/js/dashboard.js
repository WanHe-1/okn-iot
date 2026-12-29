(() => {
  "use strict";

  const POLL_INTERVAL_MS = 2000;
  const REQUEST_TIMEOUT_MS = 5000;

  const root = document.getElementById("app");
  if (!root) return;

  const listUrl = root.dataset.deviceListUrl;
  const deviceBaseUrl = root.dataset.deviceBaseUrl;

  const grid = document.getElementById("device-grid");
  const loadingEl = document.getElementById("dashboard-loading");
  const emptyEl = document.getElementById("dashboard-empty");
  const errorBox = document.getElementById("dashboard-error");
  const updatedEl = document.getElementById("dashboard-updated");

  const summaryEls = {
    total: document.getElementById("summary-total"),
    online: document.getElementById("summary-online"),
    offline: document.getElementById("summary-offline"),
  };

  const cards = new Map();
  let loading = false;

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

  function formatClock(date) {
    return `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
  }

  function relativeTime(isoValue) {
    if (!isoValue) return "刚刚";
    const timestamp = new Date(isoValue).getTime();
    if (Number.isNaN(timestamp)) return "未知时间";

    const seconds = Math.max(0, Math.round((Date.now() - timestamp) / 1000));
    if (seconds < 5) return "刚刚";
    if (seconds < 60) return `${seconds} 秒前`;

    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} 分钟前`;

    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} 小时前`;

    return `${Math.floor(hours / 24)} 天前`;
  }

  function buildDetailHref(deviceId) {
    return deviceBaseUrl.replace("__DEVICE__", encodeURIComponent(deviceId));
  }

  function getStatusView(device) {
    if (device.online) {
      return {
        cardClass: "is-online",
        windowClass: "is-online",
        code: "ONLINE",
        title: "Linux 主机在线",
        heartbeat: `最后心跳 ${relativeTime(device.last_seen)}`,
      };
    }

    if (device.status === "disabled") {
      return {
        cardClass: "is-disabled",
        windowClass: "is-disabled",
        code: "DISABLED",
        title: "设备已停用",
        heartbeat: "请在后台启用该采集节点",
      };
    }

    return {
      cardClass: "is-offline",
      windowClass: "is-offline",
      code: "OFFLINE",
      title: "Linux 主机离线",
      heartbeat: device.last_seen
        ? `最后心跳 ${relativeTime(device.last_seen)}`
        : "尚未收到任何心跳",
    };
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

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      return await response.json();
    } catch (error) {
      if (error && error.name === "AbortError") {
        throw new Error("请求超时");
      }
      throw error;
    } finally {
      window.clearTimeout(timeoutId);
    }
  }

  function updateCard(card, device) {
    const view = getStatusView(device);
    const displayName = device.name || device.device_id;
    const eyebrow = device.name ? "设备名称" : "设备编号";
    const meta = [device.location].filter(Boolean).join(" · ");
    const metaFallback = device.name ? "未设置位置" : "未设置名称与位置";

    card.href = buildDetailHref(device.device_id);
    const nextClass = `device-card ${view.cardClass}`;
    if (card.className !== nextClass) {
      card.className = nextClass;
    }
    card.setAttribute(
      "aria-label",
      `设备 ${displayName}，${view.title}，点击查看传感器数据`
    );

    card.innerHTML = `
      <div class="device-card-head">
        <span class="eyebrow">${escapeHtml(eyebrow)}</span>
        <span class="device-open">查看数据 <span aria-hidden="true">→</span></span>
      </div>
      <div class="device-id">${escapeHtml(displayName)}</div>
      <div class="device-meta${meta ? "" : " is-placeholder"}">${escapeHtml(
        meta || metaFallback
      )}</div>
      <div class="status-window ${view.windowClass}">
        <div class="status-window-bar" aria-hidden="true">
          <span></span><span></span><span></span><em>host-status</em>
        </div>
        <div class="status-window-body">
          <span class="status-led" aria-hidden="true"></span>
          <div class="status-copy">
            <strong>${escapeHtml(view.title)}</strong>
            <small>${escapeHtml(view.heartbeat)}</small>
          </div>
          <span class="status-code">${view.code}</span>
        </div>
      </div>
    `;
  }

  function renderSummary(data) {
    const online = Number(data.online) || 0;
    const total = Number(data.total) || 0;
    const offline = Number.isFinite(Number(data.offline))
      ? Number(data.offline)
      : Math.max(total - online, 0);

    summaryEls.total.textContent = String(total);
    summaryEls.online.textContent = String(online);
    summaryEls.offline.textContent = String(offline);
  }

  function renderDevices(devices) {
    const seenIds = new Set();

    devices.forEach((device, index) => {
      seenIds.add(device.device_id);

      let card = cards.get(device.device_id);
      if (!card) {
        card = document.createElement("a");
        cards.set(device.device_id, card);
      }

      updateCard(card, device);

      const currentAtIndex = grid.children[index] || null;
      if (currentAtIndex !== card) {
        grid.insertBefore(card, currentAtIndex);
      }
    });

    for (const [deviceId, card] of cards.entries()) {
      if (!seenIds.has(deviceId)) {
        card.remove();
        cards.delete(deviceId);
      }
    }

    const isEmpty = devices.length === 0;
    grid.hidden = isEmpty;
    emptyEl.hidden = !isEmpty;
  }

  function renderSuccess(data) {
    const devices = Array.isArray(data.devices) ? data.devices : [];

    renderSummary({
      total: data.total,
      online: data.online,
      offline: data.offline,
    });
    renderDevices(devices);

    loadingEl.hidden = true;
    errorBox.hidden = true;
    updatedEl.classList.remove("is-error");
    updatedEl.textContent = `已更新 ${formatClock(new Date())}`;
  }

  function renderError(error) {
    const detail = error && error.message ? error.message : "网络异常";

    loadingEl.hidden = true;
    errorBox.hidden = false;
    errorBox.textContent = `无法连接后端服务（${detail}），页面会自动重试。请确认服务器上的 Django 服务正在运行，并且当前电脑与服务器在同一局域网。`;
    updatedEl.classList.add("is-error");
    updatedEl.textContent = "连接中断，重试中…";
  }

  async function loadDevices() {
    if (loading) return;
    loading = true;

    try {
      const data = await requestJson(listUrl);
      renderSuccess(data);
    } catch (error) {
      renderError(error);
    } finally {
      loading = false;
    }
  }

  async function poll() {
    if (!document.hidden) {
      await loadDevices();
    }
    window.setTimeout(poll, POLL_INTERVAL_MS);
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      loadDevices();
    }
  });

  poll();
})();
