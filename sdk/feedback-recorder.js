/**
 * HappyFeedback 重度采集器（测试级专用，由 feedback-widget.js 按需懒加载）
 *
 * 职责：
 *   1. 🎬 会话录制：rrweb 分段环形缓冲（每 10s 一段，最多 12 段 ≈ 120s，总字节 ≤6MB）
 *   2. 🌐 网络诊断：请求/响应体摘要（由 widget 的 fetch/XHR 包装回调 onApi 送入）
 *   3. 💥 console：error/warn 存档（≤60 条）
 *   4. 💾 存储快照：localStorage/sessionStorage/cookie/IndexedDB 库名（collect 时拍一次）
 *
 * 隐私：密码框恒掩码（rrweb maskInputOptions.password）；存储/请求体里
 *   password/token/secret 类键值一律 *** 掩码；仅测试级项目启用。
 *
 * 对外接口：window.__fbRecorder = { start, onApi, onConsole, collect }
 */
(function () {
  'use strict';
  if (window.__fbRecorder) return; // 防双载

  var MAX_SEGMENTS = 12;           // 最多保留段数（每段 ~10s）
  var SEG_MS = 10000;
  var MAX_BYTES = 6 * 1024 * 1024; // 录制事件总字节上限（超出丢最旧段）
  var MAX_NET = 80, NET_SNIPPET = 800;
  var MAX_CONSOLE = 60, CONSOLE_LEN = 600;
  var MAX_STORAGE_KEYS = 40, STORAGE_VAL = 120;
  var SENSITIVE_RE = /(passwo?rd|passwd|pwd|token|secret|authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id)/i;

  var segments = [];   // [{startMs, events: []}]
  var segBytes = 0;    // 各段字节近似合计
  var netLog = [];
  var consoleLog = [];
  var startedAt = 0;
  var recording = false;
  var manualMode = false;      // 手动监测：不淘汰，100% 覆盖所选时段
  var frozenSegments = null;   // stopManual 后固化的完整段（提交优先用）
  var frozenMeta = null;
  var _rrwebError = null;      // 录制启动失败原因（可诊断：后台可见）

  function redact(text) {
    if (!text) return text;
    return String(text).replace(
      /("(?:password|passwd|pwd|token|secret|authorization|api[_-]?key|access[_-]?token|refresh[_-]?token|session[_-]?id)"\s*:\s*")[^"]*(")/ig,
      '$1***$2');
  }

  // ---------- 🎬 rrweb 分段环形缓冲 ----------
  function start(vendorBase) {
    if (recording) return;
    recording = true;
    startedAt = Date.now();
    _vendorBase = vendorBase || '';
    loadRrweb().then(function () {
      if (!window.rrweb || typeof window.rrweb.record !== 'function') return;
      try {
        if (!window.rrweb || typeof window.rrweb.record !== 'function') {
          _rrwebError = _rrwebError || 'rrweb global missing after load';
          return;
        }
        window.rrweb.record({
          emit: onEvent,
          checkoutEveryNms: SEG_MS,               // 每 10s 强制完整快照 → 每段自含起点，
                                                  // 环形淘汰旧段后回放仍从有效快照重建（防内容错位）
          sampling: { mousemove: 50, scroll: 150 }, // 鼠标轨迹 50ms 采样（回放轨迹平滑连贯）+ 滚动采样
          maskInputOptions: { password: true },   // 密码框恒掩码
          blockSelector: '[data-fw-ignore]',      // 反馈面板自己不入镜
          slimDOMOptions: { script: true, comment: true }, // 裁剪噪音
        });
      } catch (e) { _rrwebError = 'record error: ' + String(e && e.message || e).slice(0, 120); /* 录制失败不影响页面 */ }
    });
  }

  var _vendorBase = '';
  function loadRrweb() {
    return new Promise(function (resolve) {
      if (window.rrweb) return resolve();
      // vendor 域优先级：widget 显式传入(apiBase) > recorder script 所在域 > 页面域
      var origin = _vendorBase;
      if (!origin) {
        try {
          var mine = document.querySelector('script[src*="feedback-recorder"]');
          origin = mine ? new URL(mine.src).origin : location.origin;
        } catch (e) { origin = location.origin; }
      }
      var s = document.createElement('script');
      s.src = origin.replace(/\/+$/, '') + '/widget-sdk/vendor/rrweb/rrweb.umd.min.js?v=2.3.1';
      s.onload = function () {
        if (!window.rrweb) _rrwebError = 'rrweb script loaded but global missing';
        resolve();
      };
      s.onerror = function () {
        _rrwebError = 'rrweb script load failed: ' + (origin.replace(/\/+$/, '') + '/widget-sdk/vendor/rrweb/rrweb.umd.min.js');
        resolve();
      }; // 加载失败：无录制，诊断仍可用
      document.head.appendChild(s);
    });
  }

  function segBytesOf(seg) {
    try { return JSON.stringify(seg.events).length; } catch (e) { return 0; }
  }

  function onEvent(ev) {
    if (!recording || !ev) return;
    var ts = ev.timestamp || Date.now();
    // FullSnapshot（type=2）必须置顶为新段起点：段边界=快照边界，淘汰后才不会错位
    var seg = segments[segments.length - 1];
    if (!seg || ev.type === 2 || ts - seg.startMs >= SEG_MS) {
      seg = { startMs: ts, events: [] };
      segments.push(seg);
      segBytes += 0;
    }
    seg.events.push(ev);
    segBytes += segBytesOf({ events: [ev] });
    if (manualMode) return;  // 手动监测：全量保留，100% 覆盖
    // 环形淘汰：段数或总字节超限 → 丢最旧段
    while (segments.length > MAX_SEGMENTS || (segBytes > MAX_BYTES && segments.length > 1)) {
      var dropped = segments.shift();
      segBytes -= segBytesOf(dropped);
    }
  }

  // ---- 手动监测（开始/结束）：100% 覆盖所选时段，结束时固化 ----
  function startManual() {
    if (!recording) return false;
    manualMode = true;
    frozenSegments = null;
    frozenMeta = null;
    segments = [];
    segBytes = 0;
    try { if (window.rrweb && window.rrweb.takeFullSnapshot) window.rrweb.takeFullSnapshot(); } catch (e) { /* ignore */ }
    return true;
  }

  function stopManual() {
    if (!manualMode) return false;
    manualMode = false;
    if (segments.length) {
      frozenSegments = segments.map(function (s) { return { startMs: s.startMs, events: s.events.slice() }; });
      frozenMeta = { startMs: segments[0].startMs, durationMs: Date.now() - segments[0].startMs };
    }
    segments = [];
    segBytes = 0;
    return true;
  }

  function manualActive() { return manualMode; }

  // ---------- 🌐 网络诊断（widget fetch/XHR 包装回调） ----------
  function onApi(entry) {
    if (!entry) return;
    if (netLog.length >= MAX_NET) netLog.shift();
    netLog.push({
      method: String(entry.method || 'GET').slice(0, 8),
      url: String(entry.url || '').slice(0, 300),
      status: Number(entry.status) || 0,
      durationMs: Number(entry.durationMs) || 0,
      reqSnippet: redact(String(entry.reqSnippet || '')).slice(0, NET_SNIPPET) || undefined,
      respSnippet: redact(String(entry.respSnippet || '')).slice(0, NET_SNIPPET) || undefined,
    });
  }

  // ---------- 💥 console（widget 的 console 包装回调） ----------
  function onConsole(level, message) {
    if (consoleLog.length >= MAX_CONSOLE) consoleLog.shift();
    consoleLog.push({ level: level === 'warn' ? 'warn' : 'error', message: redact(String(message || '')).slice(0, CONSOLE_LEN) });
  }

  // ---------- 💾 存储快照 ----------
  function snapshotStorage(store) {
    var out = {};
    try {
      var n = 0;
      for (var i = 0; i < store.length && n < MAX_STORAGE_KEYS; i++) {
        var k = store.key(i);
        if (!k) continue;
        var v = store.getItem(k) || '';
        out[k] = SENSITIVE_RE.test(k) ? '***' : v.slice(0, STORAGE_VAL);
        n++;
      }
    } catch (e) { /* 隐私模式等 */ }
    return out;
  }

  function snapshotCookie() {
    var out = {};
    try {
      document.cookie.split(';').slice(0, MAX_STORAGE_KEYS).forEach(function (pair) {
        var idx = pair.indexOf('=');
        if (idx < 0) return;
        var k = pair.slice(0, idx).trim();
        var v = pair.slice(idx + 1).trim();
        if (!k) return;
        out[k] = SENSITIVE_RE.test(k) ? '***' : v.slice(0, 80);
      });
    } catch (e) { /* ignore */ }
    return out;
  }

  function snapshotIdbNames() {
    return new Promise(function (resolve) {
      try {
        if (!window.indexedDB || !window.indexedDB.databases) return resolve([]);
        window.indexedDB.databases().then(function (dbs) {
          resolve((dbs || []).map(function (d) { return d && d.name; }).filter(Boolean).slice(0, 20));
        }).catch(function () { resolve([]); });
      } catch (e) { resolve([]); }
    });
  }

  // ---------- 交付 ----------
  function collect() {
    var finish = null;
    try { finish = window.__fbRecStop || null; } catch (e) { /* ignore */ }
    return snapshotIdbNames().then(function (idbNames) {
      // 手动监测固化的段优先（100% 覆盖所选时段）；否则用滚动环形缓冲
      var useSegments = frozenSegments || segments;
      var duration = frozenMeta ? frozenMeta.durationMs : (Date.now() - startedAt);
      var recordingPayload = null;
      if (useSegments.length) {
        recordingPayload = {
          version: 2,   // v2=快照对齐分段（v1 旧数据分段可能错位）
          startedAt: (frozenMeta && frozenMeta.startMs) || startedAt,
          manual: !!frozenSegments,
          durationMs: duration,
          segments: useSegments.map(function (s) { return { startMs: s.startMs, events: s.events }; }),
        };
      }
      return {
        recording: recordingPayload,
        diagnostics: {
          version: 1,
          rrweb: { loaded: !!window.rrweb, started: recording, error: _rrwebError, segments: segments.length },
          net: netLog.slice(),
          console: consoleLog.slice(),
          storage: {
            local: snapshotStorage((function () { try { return window.localStorage; } catch (e) { return { length: 0, key: function () { return null; }, getItem: function () { return ''; } }; } })()),
            session: snapshotStorage((function () { try { return window.sessionStorage; } catch (e) { return { length: 0, key: function () { return null; }, getItem: function () { return ''; } }; } })()),
            cookie: snapshotCookie(),
            indexedDB: idbNames,
          },
        },
      };
    });
  }

  // 提取鼠标移动轨迹点（页面视口坐标，供截图上画轨迹线）
  function getMouseTrace() {
    const pts = [];
    for (const seg of segments) {
      for (const ev of seg.events) {
        if (ev.type === 3 && ev.data && ev.data.source === 1 && Array.isArray(ev.data.positions)) {
          for (const pos of ev.data.positions) {
            if (pos.x > 0 && pos.y > 0) pts.push({ x: Math.round(pos.x), y: Math.round(pos.y) });
          }
        }
      }
    }
    return pts;
  }

  window.__fbRecorder = { start: start, onApi: onApi, onConsole: onConsole, collect: collect,
                          startManual: startManual, stopManual: stopManual, manualActive: manualActive,
                          getMouseTrace: getMouseTrace };
})();
