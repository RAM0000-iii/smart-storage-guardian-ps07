// Smart Storage Guardian (PS-07) — Wokwi Serial Monitor Content Script
// Extracts complete 3-zone JSON frames emitted by circuit/sketch.ino, deduplicates
// by (zone_id, sensor_id, seq_id), and forwards them to background.js.
(() => {
  if (!location.pathname.startsWith('/projects/')) return;

  const REQUIRED_ZONES = ['ZONE-UPPER', 'ZONE-MID', 'ZONE-LOWER'];
  const MAX_SEEN_KEYS = 256;
  const seenOrder = [];
  const seenKeys = new Set();

  let busy = false;
  let lastForwardedAt = 0;
  let bridgeEnabled = true;
  let scanTimer = null;

  const existingPill = document.getElementById('ssg-wokwi-bridge-pill');
  if (existingPill) existingPill.remove();
  const pill = document.createElement('div');
  pill.id = 'ssg-wokwi-bridge-pill';
  pill.style.cssText = [
    'position:fixed',
    'top:62px',
    'right:12px',
    'z-index:99999',
    'background:#0b2236ee',
    'color:#e6f6ff',
    'border:1px solid #68eeff55',
    'padding:6px 12px',
    'border-radius:999px',
    'font:600 12px system-ui,-apple-system,Segoe UI,sans-serif',
    'box-shadow:0 4px 16px rgba(0,18,36,0.35)',
    'pointer-events:none',
    'transition:border-color 0.2s,color 0.2s'
  ].join(';');
  document.body.appendChild(pill);

  function setPill(text, tone = 'idle') {
    pill.textContent = 'Guardian Bridge • ' + text;
    if (tone === 'ok') {
      pill.style.borderColor = '#53e5a688';
      pill.style.color = '#b9fbe0';
    } else if (tone === 'warn') {
      pill.style.borderColor = '#ffb44399';
      pill.style.color = '#ffe2b0';
    } else if (tone === 'err') {
      pill.style.borderColor = '#ff696499';
      pill.style.color = '#ffd2d0';
    } else {
      pill.style.borderColor = '#68eeff55';
      pill.style.color = '#e6f6ff';
    }
  }

  setPill('Press Play & keep Serial Monitor visible', 'idle');

  chrome.storage.local.get({ enabled: true }, (cfg) => {
    bridgeEnabled = cfg.enabled !== false;
    if (!bridgeEnabled) setPill('Paused in popup', 'warn');
  });

  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'local' && changes.enabled) {
      bridgeEnabled = changes.enabled.newValue !== false;
      setPill(bridgeEnabled ? 'Listening for Serial JSON…' : 'Paused in popup', bridgeEnabled ? 'idle' : 'warn');
    }
  });

  function rememberKey(key) {
    if (seenKeys.has(key)) return;
    seenKeys.add(key);
    seenOrder.push(key);
    while (seenOrder.length > MAX_SEEN_KEYS) {
      const oldest = seenOrder.shift();
      seenKeys.delete(oldest);
    }
  }

  function buildFrameKey(rows) {
    return rows
      .map((r) => `${r.warehouse_id || 'TS-DEMO-01'}:${r.zone_id}:${r.sensor_id}:${r.seq_id}`)
      .sort()
      .join('|');
  }

  function isValidThreeZoneFrame(rows) {
    if (!Array.isArray(rows) || rows.length !== 3) return false;
    const zones = new Set();
    for (const item of rows) {
      if (!item || typeof item !== 'object') return false;
      if (!REQUIRED_ZONES.includes(item.zone_id)) return false;
      if (typeof item.sensor_id !== 'string' || !item.sensor_id.trim()) return false;
      if (typeof item.seq_id !== 'number' || !Number.isInteger(item.seq_id) || item.seq_id < 1) return false;
      if (item.source_mode !== 'wokwi_esp32' && item.source_mode !== 'esp32_hardware') return false;
      if (typeof item.timestamp !== 'string' || !item.timestamp.includes('T')) return false;
      zones.add(item.zone_id);
    }
    return zones.size === 3;
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'SSG_CLEAR_SEEN') {
      seenKeys.clear();
      seenOrder.length = 0;
      setPill('Counters reset — listening…', 'idle');
    }
  });

  function readSerialBuffer() {
    const xtermRows = document.querySelector('.xterm-rows');
    if (xtermRows && xtermRows.children && xtermRows.children.length > 0) {
      const joined = Array.from(xtermRows.children, (el) => (el.textContent || '').replace(/\u200b/g, '').trimEnd()).join('');
      if (joined.length > 0) return joined.slice(-64000);
    }
    const serialPre = document.querySelector('[class*="serial"] pre, .serial-monitor, .xterm');
    if (!serialPre) return '';
    return String(serialPre.textContent || '').slice(-64000);
  }

  function extractLatestFrame(bufferText) {
    if (!bufferText || !bufferText.includes('"ZONE-UPPER"')) return null;

    const starts = [];
    let idx = bufferText.indexOf('[{"');
    while (idx !== -1) {
      starts.push(idx);
      idx = bufferText.indexOf('[{"', idx + 3);
    }

    for (let s = starts.length - 1; s >= 0; s--) {
      const start = starts[s];
      let depth = 0;
      let inStr = false;
      let esc = false;
      let endPos = -1;
      for (let i = start; i < bufferText.length; i++) {
        const ch = bufferText[i];
        if (inStr) {
          if (esc) esc = false;
          else if (ch === '\\') esc = true;
          else if (ch === '"') inStr = false;
        } else if (ch === '"') {
          inStr = true;
        } else if (ch === '[') {
          depth++;
        } else if (ch === ']') {
          depth--;
          if (depth === 0) {
            endPos = i;
            break;
          }
        }
      }
      if (endPos === -1) continue;
      const candidate = bufferText.slice(start, endPos + 1).replace(/[\r\n\u200b]+/g, '');
      try {
        const parsed = JSON.parse(candidate);
        if (isValidThreeZoneFrame(parsed)) return parsed;
      } catch {
        // Skip incomplete or malformed candidate
      }
    }
    return null;
  }

  function scanSerial() {
    if (!bridgeEnabled || busy || !location.pathname.startsWith('/projects/')) return;

    const text = readSerialBuffer();
    const rows = extractLatestFrame(text);
    if (!rows) {
      if (lastForwardedAt && Date.now() - lastForwardedAt > 18000) {
        setPill('Waiting for fresh 3-zone Serial frame…', 'warn');
      }
      return;
    }

    const frameKey = buildFrameKey(rows);
    if (seenKeys.has(frameKey)) {
      return;
    }

    busy = true;
    chrome.runtime
      .sendMessage({ type: 'SSG_FORWARD_FRAME', frameKey, rows })
      .then((resp) => {
        if (resp && resp.ok) {
          rememberKey(frameKey);
          lastForwardedAt = Date.now();
          const statusNote = resp.duplicatesOnly
            ? `Duplicate skipped (${resp.httpStatus})`
            : `3 zones → HTTP ${resp.httpStatus} (#${resp.forwardedCount})`;
          setPill(statusNote + ' • ' + new Date().toLocaleTimeString(), 'ok');
        } else if (resp && resp.skippedDuplicate) {
          rememberKey(frameKey);
        } else {
          const codeLbl = resp && resp.httpStatus ? `HTTP ${resp.httpStatus}: ` : '';
          setPill(codeLbl + ((resp && resp.error) || 'Check server on port 8000'), 'err');
        }
      })
      .catch(() => {
        if (scanTimer) { clearInterval(scanTimer); scanTimer = null; }
        setPill('Extension reloaded — refresh Wokwi tab', 'warn');
      })
      .finally(() => {
        busy = false;
      });
  }

  scanTimer = setInterval(scanSerial, 900);
})();
