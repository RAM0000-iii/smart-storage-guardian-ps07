// Smart Storage Guardian (PS-07) — MV3 Background Service Worker
// Deduplicates 3-zone Wokwi packets and POSTs them to the configured /api/readings endpoint.

const DEFAULT_TARGET_URL = 'http://127.0.0.1:8000/api/readings';
const MAX_RECENT_KEYS = 256;
const recentKeys = new Set();
const recentQueue = [];
let statsQueue = Promise.resolve();

function isLoopbackHost(hostname) {
  return hostname === '127.0.0.1' || hostname === 'localhost' || hostname === '::1';
}

function serializeStatsUpdate(fn) {
  const next = statsQueue.then(fn, fn);
  statsQueue = next.catch(() => {});
  return next;
}

async function loadRecentKeys() {
  if (recentKeys.size > 0) return;
  const data = await chrome.storage.session?.get({ recentFrameKeys: [] }).catch(() => ({ recentFrameKeys: [] }));
  for (const k of data?.recentFrameKeys || []) trackKey(k);
}

function persistRecentKeys() {
  chrome.storage.session?.set({ recentFrameKeys: recentQueue.slice(-MAX_RECENT_KEYS) }).catch(() => {});
}

function trackKey(key) {
  if (!key || recentKeys.has(key)) return;
  recentKeys.add(key);
  recentQueue.push(key);
  while (recentQueue.length > MAX_RECENT_KEYS) {
    const old = recentQueue.shift();
    recentKeys.delete(old);
  }
}

async function getConfig() {
  return await chrome.storage.local.get({
    targetUrl: DEFAULT_TARGET_URL,
    deviceApiKey: '',
    enabled: true,
    forwardedCount: 0,
    rejectedCount: 0,
    duplicatesCount: 0,
    lastHttpStatus: null,
    lastStatusText: 'Idle — waiting for Wokwi Serial frames',
    lastFrameAt: null,
    lastZonesSummary: ''
  });
}

function validateTargetUrl(rawUrl) {
  const trimmed = String(rawUrl || '').trim() || DEFAULT_TARGET_URL;
  let parsed;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error('Invalid Target URL');
  }
  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('Target URL must use http:// or https://');
  }
  if (parsed.username || parsed.password) {
    throw new Error('Embedded URL credentials are not allowed');
  }
  if (parsed.protocol === 'http:' && !isLoopbackHost(parsed.hostname)) {
    throw new Error('Remote target URL must use https:// (to protect X-Device-API-Key)');
  }
  return parsed.toString();
}

function summarizeRows(rows) {
  return rows
    .filter((r) => r && typeof r === 'object' && typeof r.zone_id === 'string')
    .map((r) => {
      const t = r.temperature_c == null ? 'OFFLINE' : `${Number(r.temperature_c).toFixed(1)}°C`;
      const c = r.grain_probe_temp_c == null ? '' : ` / core ${Number(r.grain_probe_temp_c).toFixed(1)}°C`;
      return `${r.zone_id.replace('ZONE-', '')}: ${t}${c} (seq ${r.seq_id})`;
    })
    .join(' · ');
}

chrome.runtime.onInstalled.addListener(async () => {
  const cfg = await getConfig();
  await chrome.storage.local.set(cfg);
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (!msg || typeof msg !== 'object') return false;

  if (sender.id !== chrome.runtime.id) return false;

  if (msg.type === 'SSG_PING_HEALTH') {
    (async () => {
      try {
        const targetUrl = validateTargetUrl(msg.targetUrl);
        const u = new URL(targetUrl);
        const healthUrl = `${u.origin}/api/health`;
        const res = await fetch(healthUrl, {
          method: 'GET',
          redirect: 'error',
          signal: AbortSignal.timeout(5000)
        });
        const data = await res.json().catch(() => ({}));
        sendResponse({
          ok: res.ok,
          httpStatus: res.status,
          dbMode: data.db_mode || 'unknown'
        });
      } catch (err) {
        sendResponse({
          ok: false,
          httpStatus: 0,
          error: (err && err.message) || 'Backend unreachable'
        });
      }
    })();
    return true;
  }

  if (msg.type === 'SSG_RESET_STATS') {
    recentKeys.clear();
    recentQueue.length = 0;
    persistRecentKeys();
    chrome.tabs.query({ url: 'https://wokwi.com/projects/*' }, (tabs) => {
      for (const tab of tabs || []) {
        if (tab.id != null) chrome.tabs.sendMessage(tab.id, { type: 'SSG_CLEAR_SEEN' }).catch(() => {});
      }
    });
    serializeStatsUpdate(() =>
      chrome.storage.local.set({
        forwardedCount: 0,
        rejectedCount: 0,
        duplicatesCount: 0,
        lastHttpStatus: null,
        lastStatusText: 'Counters reset — waiting for frames',
        lastFrameAt: null,
        lastZonesSummary: ''
      })
    ).then(() => sendResponse({ ok: true }));
    return true;
  }

  if (msg.type !== 'SSG_FORWARD_FRAME') return false;
  if (!sender.url || !sender.url.startsWith('https://wokwi.com/projects/')) return false;

  const { rows, frameKey } = msg;
  if (!Array.isArray(rows) || rows.length !== 3 || rows.some((r) => !r || typeof r !== 'object' || typeof r.zone_id !== 'string')) {
    sendResponse({ ok: false, httpStatus: 422, error: 'Expected 3-zone JSON array' });
    return false;
  }

  (async () => {
    await loadRecentKeys();
    if (frameKey && recentKeys.has(frameKey)) {
      sendResponse({ ok: true, skippedDuplicate: true });
      return;
    }

    const cfg = await getConfig();
    if (!cfg.enabled) {
      sendResponse({ ok: false, httpStatus: 0, error: 'Bridge paused in popup' });
      return;
    }

    let targetUrl;
    try {
      targetUrl = validateTargetUrl(cfg.targetUrl);
    } catch (e) {
      sendResponse({ ok: false, httpStatus: 0, error: e.message });
      return;
    }

    const headers = { 'Content-Type': 'application/json' };
    if (cfg.deviceApiKey && String(cfg.deviceApiKey).trim()) {
      headers['X-Device-API-Key'] = String(cfg.deviceApiKey).trim();
    }

    try {
      const res = await fetch(targetUrl, {
        method: 'POST',
        redirect: 'error',
        headers,
        body: JSON.stringify(rows),
        signal: AbortSignal.timeout(7000)
      });

      const body = await res.json().catch(() => null);
      const nowIso = new Date().toISOString();

      if (res.ok && body && typeof body.accepted === 'number') {
        trackKey(frameKey);
        persistRecentKeys();
        const accepted = body.accepted;
        const dupes = Number(body.duplicates_skipped ?? 0);
        let nextForwarded = 0;
        await serializeStatsUpdate(async () => {
          const latest = await getConfig();
          nextForwarded = latest.forwardedCount + (accepted > 0 ? 1 : 0);
          const nextDupes = latest.duplicatesCount + (accepted === 0 && dupes > 0 ? 1 : 0);
          const levels = Array.isArray(body.results)
            ? body.results.map((x) => `${x.reading?.zone_id?.replace('ZONE-', '')}:${x.risk?.risk_level}`).join(' · ')
            : '';
          const statusText =
            accepted > 0
              ? `Accepted ${accepted}/3 zones (${levels || '200 OK'})`
              : `Duplicate frame skipped (${dupes} duplicates)`;
          await chrome.storage.local.set({
            forwardedCount: nextForwarded,
            duplicatesCount: nextDupes,
            lastHttpStatus: res.status,
            lastStatusText: statusText,
            lastFrameAt: nowIso,
            lastZonesSummary: summarizeRows(rows)
          });
        });

        sendResponse({
          ok: true,
          httpStatus: res.status,
          forwardedCount: nextForwarded,
          duplicatesOnly: accepted === 0 && dupes > 0
        });
      } else if (res.ok) {
        await serializeStatsUpdate(async () => {
          const latest = await getConfig();
          await chrome.storage.local.set({
            rejectedCount: latest.rejectedCount + 1,
            lastHttpStatus: res.status,
            lastStatusText: 'Unexpected non-Guardian 200 OK response (check target URL)',
            lastFrameAt: nowIso
          });
        });
        sendResponse({ ok: false, httpStatus: res.status, error: 'Invalid API response' });
      } else {
        const detail =
          body && typeof body.detail === 'string'
            ? body.detail
            : body && Array.isArray(body.detail)
              ? body.detail.map((d) => d.msg || JSON.stringify(d)).join('; ')
              : `HTTP ${res.status}`;
        await serializeStatsUpdate(async () => {
          const latest = await getConfig();
          await chrome.storage.local.set({
            rejectedCount: latest.rejectedCount + 1,
            lastHttpStatus: res.status,
            lastStatusText: `Rejected (${res.status}): ${detail.slice(0, 140)}`,
            lastFrameAt: nowIso,
            lastZonesSummary: summarizeRows(rows)
          });
        });
        sendResponse({
          ok: false,
          httpStatus: res.status,
          error: detail.slice(0, 90)
        });
      }
    } catch (err) {
      const msgTxt =
        err && err.name === 'TimeoutError'
          ? 'Request timed out (is FastAPI running on target URL?)'
          : 'Cannot reach backend — run start_demo.bat or present.py';
      await serializeStatsUpdate(() =>
        chrome.storage.local.set({
          lastHttpStatus: 0,
          lastStatusText: msgTxt
        })
      );
      sendResponse({ ok: false, httpStatus: 0, error: msgTxt });
    }
  })();

  return true;
});
