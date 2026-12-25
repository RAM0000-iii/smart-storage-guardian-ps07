// Smart Storage Guardian (PS-07) — Bridge Extension Popup Controller
const DEFAULT_TARGET_URL = 'http://127.0.0.1:8000/api/readings';

const $ = (id) => document.getElementById(id);

function renderState(cfg) {
  $('fwdCount').textContent = String(cfg.forwardedCount ?? 0);
  $('dupCount').textContent = String(cfg.duplicatesCount ?? 0);
  $('rejCount').textContent = String(cfg.rejectedCount ?? 0);
  $('enabledChk').checked = cfg.enabled !== false;
  $('statusText').textContent = cfg.lastStatusText || 'Idle — waiting for Wokwi Serial frames';
  $('zonesText').textContent = cfg.lastZonesSummary
    ? `${cfg.lastZonesSummary}${cfg.lastFrameAt ? ' • ' + new Date(cfg.lastFrameAt).toLocaleTimeString() : ''}`
    : 'Open Wokwi, press Play, and keep Serial Monitor visible.';

  const badge = $('httpBadge');
  const code = cfg.lastHttpStatus;
  if (code && code >= 200 && code < 300) {
    badge.textContent = `HTTP ${code}`;
    badge.className = 'badge ok';
  } else if (code && code >= 400) {
    badge.textContent = `HTTP ${code}`;
    badge.className = 'badge err';
  } else if (code === 0) {
    badge.textContent = 'OFFLINE';
    badge.className = 'badge err';
  } else {
    badge.textContent = cfg.enabled === false ? 'PAUSED' : 'READY';
    badge.className = 'badge';
  }
}

async function ensureHostPermission(urlStr) {
  const parsed = new URL(urlStr);
  const originPattern = `${parsed.protocol}//${parsed.host}/*`;
  const builtIn = ['http://127.0.0.1:8000/*', 'http://localhost:8000/*'];
  if (builtIn.includes(originPattern)) return true;
  const already = await chrome.permissions.contains({ origins: [originPattern] });
  if (already) return true;
  return await chrome.permissions.request({ origins: [originPattern] });
}

chrome.storage.local.get(
  {
    targetUrl: DEFAULT_TARGET_URL,
    deviceApiKey: '',
    enabled: true,
    forwardedCount: 0,
    duplicatesCount: 0,
    rejectedCount: 0,
    lastHttpStatus: null,
    lastStatusText: 'Idle — waiting for Wokwi Serial frames',
    lastFrameAt: null,
    lastZonesSummary: ''
  },
  (cfg) => {
    $('targetUrl').value = cfg.targetUrl || DEFAULT_TARGET_URL;
    $('apiKey').value = cfg.deviceApiKey || '';
    renderState(cfg);
  }
);

chrome.storage.onChanged.addListener((_changes, area) => {
  if (area !== 'local') return;
  chrome.storage.local.get(null, renderState);
});

$('enabledChk').addEventListener('change', async (e) => {
  await chrome.storage.local.set({ enabled: Boolean(e.target.checked) });
});

$('saveBtn').addEventListener('click', async () => {
  const raw = $('targetUrl').value.trim() || DEFAULT_TARGET_URL;
  try {
    const normalized = new URL(raw).toString();
    const granted = await ensureHostPermission(normalized);
    if (!granted) {
      $('saveMsg').textContent = 'Host permission was declined for ' + normalized;
      return;
    }
    await chrome.storage.local.set({
      targetUrl: normalized,
      deviceApiKey: $('apiKey').value.trim()
    });
    $('targetUrl').value = normalized;
    $('saveMsg').textContent = 'Saved target: ' + normalized;
  } catch {
    $('saveMsg').textContent = 'Enter a valid http:// or https:// URL ending in /api/readings';
  }
});

$('pingBtn').addEventListener('click', async () => {
  $('saveMsg').textContent = 'Checking /api/health…';
  const raw = $('targetUrl').value.trim() || DEFAULT_TARGET_URL;
  try {
    const normalized = new URL(raw).toString();
    const granted = await ensureHostPermission(normalized);
    if (!granted) {
      $('saveMsg').textContent = 'Host permission was declined for ' + normalized;
      return;
    }
    const resp = await chrome.runtime.sendMessage({
      type: 'SSG_PING_HEALTH',
      targetUrl: normalized
    });
    if (resp && resp.ok) {
      $('saveMsg').textContent = `Connected (HTTP ${resp.httpStatus}, db_mode=${resp.dbMode})`;
    } else {
      $('saveMsg').textContent = `Unreachable: ${(resp && resp.error) || 'Start server on port 8000'}`;
    }
  } catch {
    $('saveMsg').textContent = 'Invalid URL';
  }
});

$('resetBtn').addEventListener('click', async () => {
  await chrome.runtime.sendMessage({ type: 'SSG_RESET_STATS' });
  $('saveMsg').textContent = 'Counters reset.';
});
