/*!
 * feedback-widget.js — Sentry 式嵌入式用户反馈插件（零依赖单文件，无构建）
 *
 * 接入（一行）：
 *   <script src="https://t.feedback.new123.vip:8443/widget-sdk/feedback-widget.js"
 *           data-project-key="offerkiller" defer></script>
 *
 * 可选属性：
 *   data-api-base      上报地址 origin（默认 = 本脚本自身的域名，跨站嵌入无需配置）
 *   data-user-id       宿主系统用户 ID（也可运行时调 FeedbackWidget.identify(id)）
 *   data-position      悬浮球位置 br/bl/tr/tl（默认 br）
 *   data-accent        主题色（默认 #4f7cff）
 *   data-net-snippet   失败接口响应体片段采集，"off" 关闭（默认开）
 *   data-console-error console.error 采集，"off" 关闭（默认开）
 *   data-auto          是否自动显示悬浮球，"off" 关闭（默认开；宿主可自行调 open()）
 *
 * 全局 API：FeedbackWidget.open() / close() / identify(id) / setContact(c) / destroy()
 *
 * 隐私红线：不采集任何输入框内容、不采集请求体；接口只在失败时记录响应体片段并脱敏。
 */
(function () {
  'use strict';
  if (window.__feedbackWidgetLoaded) return;
  window.__feedbackWidgetLoaded = true;

  // ================== 配置 ==================
  var script = document.currentScript ||
    (function () {
      var list = document.querySelectorAll('script[src*="feedback-widget"]');
      return list[list.length - 1] || null;
    })();

  function attr(name, fallback) {
    var v = script && script.getAttribute(name);
    return v === null || v === undefined || v === '' ? fallback : v;
  }

  function deriveApiBase() {
    try { return new URL(script.src).origin; } catch (e) { return location.origin; }
  }

  var SDK_VERSION = '1.2.2';  // 模块级：buildPayload 上报与对外 version 共用（勿在闭包外引用字面量）
  var cfg = {
    projectKey: attr('data-project-key', ''),
    apiBase: String(attr('data-api-base', '') || deriveApiBase()).replace(/\/+$/, ''),
    position: attr('data-position', 'br'),
    accent: attr('data-accent', '#4f7cff'),
    netSnippet: attr('data-net-snippet', 'on') !== 'off',
    consoleError: attr('data-console-error', 'on') !== 'off',
    auto: attr('data-auto', 'on') !== 'off',
    // ---- 用户身份自动识别（免接线拿 host_user_id，积分才能对上人）----
    userProvider: attr('data-user-provider', ''),   // 宿主函数点路径，如 "window.getCurrentUser"，返回 id 或 {id,...}
    userEndpoint: attr('data-user-endpoint', ''),   // 同域用户端点，如 "/api/v1/auth/me"（GET，自动带 cookie）
    userIdField: attr('data-user-id-field', ''),    // 端点响应里 id 字段路径（如 "data.uid"），空=自动找
    userKeys: attr('data-user-keys', ''),           // 追加探测的 localStorage 键（逗号分隔）
    userGlobal: attr('data-user-global', ''),       // 追加探测的 window 变量名（逗号分隔）
    // ---- 增强采集（默认关，测试阶段开启；服务端 config 同样下发 behaviorEnabled/screenshotEnabled）----
    behavior: attr('data-behavior', 'auto'),        // on=始终开 off=关 auto=跟随服务端 config
    screenshot: attr('data-screenshot', 'auto'),    // on/off/auto：提交瞬间自动截图（懒加载 html2canvas）
    captureLevel: (attr('data-capture-level', 'auto') || 'auto').toLowerCase(),  // off=本页禁用重度采集；auto=跟随服务端（test 级才启用）
    defaultRole: (attr('data-default-role', 'user') || 'user').toLowerCase(),  // 默认反馈者身份 user/pm/tester
  };
  if (!cfg.projectKey) {
    console.warn('[FeedbackWidget] 缺少 data-project-key，插件未启动');
    return;
  }

  var PROBLEM_TYPES = [
    { value: 'bug', label: 'Bug', icon: '🐛' },
    { value: 'suggestion', label: '建议', icon: '💡' },
    { value: 'experience', label: '体验', icon: '😖' },
    { value: 'question', label: '咨询', icon: '❓' },
    { value: 'other', label: '其他', icon: '📝' },
  ];

  var PROBLEM_TYPE_LABELS = {
    bug: 'Bug', suggestion: '建议', experience: '体验', question: '咨询', other: '其他',
  };

  var REPORTER_ROLES = [
    { value: 'user', label: '用户', icon: '👤' },
    { value: 'pm', label: '产品', icon: '🧭' },
    { value: 'tester', label: '测试', icon: '🧪' },
  ];

  // ================== 状态 ==================
  var state = {
    hostUserId: attr('data-user-id', '') || null,
    userSource: attr('data-user-id', '') ? 'manual' : null,  // manual/provider/endpoint/jwt/localstorage/global
    contact: null,
    selectedType: 'bug',
    selectedRole: null,     // user/pm/tester（构建 UI 时取 cfg.defaultRole）
    pickedElements: [],     // 🎯 圈选的目标元素数组（≤MAX_PICKED 个）{tag,text,selector,rect,pageUrl}
    config: null,          // /public/config 返回
    submitting: false,
    sessionId: (function () {
      // SDK 页面会话：同一标签页存活期间共享（关联会话行为流）
      try {
        var k = 'fw_session_' + cfg.projectKey;
        var s = sessionStorage.getItem(k);
        if (!s) { s = 'sess_' + Date.now().toString(36) + Math.random().toString(36).slice(2, 8); sessionStorage.setItem(k, s); }
        return s;
      } catch (e) { return 'sess_' + Date.now().toString(36); }
    })(),
  };

  var LS_FP = 'fw_fp_' + cfg.projectKey;
  var LS_UID = 'fw_uid_' + cfg.projectKey;

  function getFingerprint() {
    try {
      var fp = localStorage.getItem(LS_FP);
      if (!fp) {
        fp = 'fp_' + Math.random().toString(36).slice(2) + Date.now().toString(36);
        localStorage.setItem(LS_FP, fp);
      }
      return fp;
    } catch (e) { return 'fp_anon'; }
  }

  function loadPersistedUser() {
    try {
      var uid = localStorage.getItem(LS_UID);
      if (uid) { state.hostUserId = uid; state.userSource = 'manual'; }
    } catch (e) { /* ignore */ }
  }
  loadPersistedUser();

  // ================== 用户身份识别管道（自动认人，积分才能对上账） ==================
  // 优先级：identify()手动 > provider函数 > userEndpoint端点 > localStorage/JWT > window全局
  var USER_ID_FIELDS = ['id', 'userId', 'user_id', 'uid', 'sub'];
  var LS_USER_KEYS = ['ok_token', 'token', 'access_token', 'auth_token', 'jwt', 'userInfo', 'user_info', 'user', 'currentUser', 'loginUser'];
  var GLOBAL_USER_KEYS = ['currentUser', 'user', 'APP_USER', '__USER__'];
  var _endpointCache = { t: 0, id: null, source: null };
  var _userProviderFn = null;

  function pickId(obj, depth) {
    // 从任意结构里找第一个像用户ID的字段（id/userId/user_id/uid/sub，向下钻3层）
    if (obj == null || depth > 3) return null;
    if (typeof obj === 'number' && isFinite(obj)) return String(obj);
    if (typeof obj === 'string') return obj.trim() ? obj.trim().slice(0, 128) : null;
    if (typeof obj !== 'object') return null;
    for (var i = 0; i < USER_ID_FIELDS.length; i++) {
      var v = obj[USER_ID_FIELDS[i]];
      if (v !== null && v !== undefined && (typeof v === 'number' || typeof v === 'string')) {
        var s = String(v).trim();
        if (s) return s.slice(0, 128);
      }
    }
    for (var k in obj) {
      if (Object.prototype.hasOwnProperty.call(obj, k) && typeof obj[k] === 'object') {
        var r = pickId(obj[k], depth + 1);
        if (r) return r;
      }
    }
    return null;
  }

  function parseJwtPayload(token) {
    try {
      var parts = token.split('.');
      if (parts.length < 2) return null;
      var b64 = parts[1].replace(/-/g, '+').replace(/_/g, '/');
      var json = decodeURIComponent(escape(atob(b64)));
      return JSON.parse(json);
    } catch (e) { return null; }
  }

  function looksLikeJwt(s) {
    return typeof s === 'string' && s.length > 20 && s.indexOf('.') > 0 && s[0] !== '{' && s.indexOf(' ') < 0;
  }

  function _extraKeys(attrName, fallback) {
    var extra = String(attr(attrName, '') || '').trim();
    if (!extra) return fallback;
    return extra.split(',').map(function (s) { return s.trim(); }).filter(Boolean).concat(fallback);
  }

  function detectFromStorage() {
    var keys = _extraKeys('data-user-keys', LS_USER_KEYS);
    for (var i = 0; i < keys.length; i++) {
      var raw = null;
      try { raw = localStorage.getItem(keys[i]) || sessionStorage.getItem(keys[i]); } catch (e) { /* ignore */ }
      if (!raw || typeof raw !== 'string') continue;
      if (looksLikeJwt(raw)) {
        var p = parseJwtPayload(raw);
        var id = p && pickId(p, 0);
        if (id) return { id: id, source: 'jwt' };
      } else if (raw.charAt(0) === '{' || raw.charAt(0) === '[') {
        try {
          var id2 = pickId(JSON.parse(raw), 0);
          if (id2) return { id: id2, source: 'localstorage' };
        } catch (e) { /* ignore */ }
      } else if (raw.length <= 128 && raw.indexOf(' ') < 0 && !/[<>;"']/.test(raw)) {
        return { id: raw, source: 'localstorage' };  // 纯 id 字符串
      }
    }
    return null;
  }

  function detectFromGlobal() {
    var keys = _extraKeys('data-user-global', GLOBAL_USER_KEYS);
    for (var i = 0; i < keys.length; i++) {
      try {
        var v = window[keys[i]];
        var id = v && pickId(v, 0);
        if (id) return { id: id, source: 'global' };
      } catch (e) { /* ignore */ }
    }
    return null;
  }

  function getProviderFn() {
    if (_userProviderFn) return _userProviderFn;
    var path = cfg.userProvider;
    if (!path) return null;
    try {
      var parts = path.replace(/^window\./, '').split('.');
      var fn = window;
      for (var i = 0; i < parts.length; i++) { fn = fn && fn[parts[i]]; }
      return typeof fn === 'function' ? fn : null;
    } catch (e) { return null; }
  }

  async function resolveFromEndpoint() {
    if (!cfg.userEndpoint) return null;
    var now = Date.now();
    if (now - _endpointCache.t < 60000) {
      return _endpointCache.id ? { id: _endpointCache.id, source: _endpointCache.source } : null;
    }
    try {
      var resp = await fetch(cfg.userEndpoint, { credentials: 'include' });
      if (!resp.ok) { _endpointCache.t = now; return null; }
      var data = await resp.json();
      var id = null;
      if (cfg.userIdField) {
        var cur = data;
        var path = cfg.userIdField.split('.');
        for (var i = 0; i < path.length && cur != null; i++) cur = cur[path[i]];
        if (cur !== null && cur !== undefined) id = pickId(cur, 0) || String(cur).slice(0, 128);
      } else {
        id = pickId(data, 0);
      }
      _endpointCache.t = now;
      _endpointCache.id = id;
      _endpointCache.source = 'endpoint';
      return id ? { id: id, source: 'endpoint' } : null;
    } catch (e) {
      _endpointCache.t = now;
      return null;
    }
  }

  // 每次打开面板实时解析（登录态变化自动跟随）；identify() 手动设置的不覆盖
  async function resolveUser() {
    if (state.hostUserId && state.userSource === 'manual') return state.hostUserId;
    var found = null;
    var fn = getProviderFn();
    if (fn) {
      try {
        var id = pickId(fn(), 0);
        if (id) found = { id: id, source: 'provider' };
      } catch (e) { /* ignore */ }
    }
    if (!found) found = await resolveFromEndpoint();
    if (!found) found = detectFromStorage();
    if (!found) found = detectFromGlobal();
    if (found) {
      if (state.hostUserId !== found.id) {
        state.hostUserId = found.id;
        state.userSource = found.source;
        if (host && els.hint) applyConfig();
      }
      return state.hostUserId;
    }
    if (state.userSource !== 'manual') {
      state.hostUserId = null;
      state.userSource = null;
      if (host && els.hint) applyConfig();
    }
    return null;
  }

  // ================== 轨迹记录（20s 环形缓冲） ==================
  var WINDOW_MS = 20000;
  var MAX_EVENTS = 60;
  var MAX_JSON_BYTES = 32 * 1024;
  var MAX_API_EVENTS = 15;
  var MAX_SNIPPETS = 5;
  var SNIPPET_LEN = 300;
  var MAX_ERROR_EVENTS = 5;

  var buffer = [];
  var t0 = Date.now();
  var apiCount = 0;
  var snippetCount = 0;
  var errorCount = 0;

  function nowOffset() { return Date.now() - t0; }

  function prune() {
    var cutoff = nowOffset() - WINDOW_MS;
    while (buffer.length && buffer[0].t < cutoff) {
      var evicted = buffer.shift();
      if (behaviorOn() && evicted) behaviorQueue.push(evicted);  // 过期事件转入持续行为流
    }
    while (buffer.length > MAX_EVENTS) {
      var evicted2 = buffer.shift();
      if (behaviorOn() && evicted2) behaviorQueue.push(evicted2);
    }
  }

  // ---- 会话行为流（测试阶段排障 + AI 修复历史背景；默认关，跟随服务端开关）----
  var behaviorQueue = [];
  var behaviorTimer = null;

  function behaviorOn() {
    if (cfg.behavior === 'on') return true;
    if (cfg.behavior === 'off') return false;
    if (!state.config) return true;  // config 未返回时 fail-open（快速提交不丢采集）
    return !!state.config.behaviorEnabled;  // auto: 跟随服务端
  }

  function flushBehavior(sync) {
    if (!behaviorOn() || !behaviorQueue.length) return;
    var events = behaviorQueue.splice(0, 50);
    var payload = JSON.stringify({
      projectKey: cfg.projectKey,
      sessionId: state.sessionId,
      fingerprint: getFingerprint(),
      hostUserId: state.hostUserId,
      events: events.slice(0, 50),
    });
    try {
      // sendBeacon 强制 credentials=include，跨域时要求服务端回显具体 Origin——
      // 为兼容通配 CORS，仅同源时用 sendBeacon；跨域一律 fetch keepalive（same-origin 凭证）
      var sameOrigin = true;
      try { sameOrigin = new URL(cfg.apiBase, location.href).origin === location.origin; } catch (e) { /* ignore */ }
      if (sync && sameOrigin && navigator.sendBeacon) {
        navigator.sendBeacon(cfg.apiBase + '/api/v1/widget/public/behavior',
          new Blob([payload], { type: 'application/json' }));
      } else {
        fetch(cfg.apiBase + '/api/v1/widget/public/behavior', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: payload,
          keepalive: true,
        }).catch(function () { });
      }
    } catch (e) { /* 行为流是尽力而为，失败静默 */ }
  }

  function startBehavior() {
    if (behaviorTimer || !behaviorOn()) return;
    // 页面隐藏/关闭时兜底同步上报
    document.addEventListener('visibilitychange', function () {
      if (document.visibilityState === 'hidden') flushBehavior(true);
    });
    behaviorTimer = setInterval(function () {
      if (behaviorQueue.length) flushBehavior();
    }, 15000);
  }

  function push(ev) {
    ev.t = nowOffset();
    buffer.push(ev);
    prune();
    // 体积兜底：序列化超限则丢最旧
    try {
      while (buffer.length > 1 && JSON.stringify(snapshotBuffer()).length > MAX_JSON_BYTES) {
        buffer.shift();
      }
    } catch (e) { /* ignore */ }
  }

  function snapshotBuffer() {
    return { capturedWindowMs: Math.min(WINDOW_MS, nowOffset()), events: buffer.slice() };
  }

  function resetBuffer() {
    buffer = [];
    t0 = Date.now();
    apiCount = 0;
    snippetCount = 0;
    errorCount = 0;
    recordPageview('reset');
  }

  // ---- 元素描述（绝不读取输入框的值） ----
  function cssPath(el) {
    var parts = [];
    var node = el;
    var depth = 0;
    while (node && node.nodeType === 1 && depth < 4 && node !== document.body) {
      var part = node.tagName.toLowerCase();
      if (node.id) {
        part += '#' + node.id;
        parts.unshift(part);
        break;
      }
      var cls = (node.className && typeof node.className === 'string')
        ? node.className.trim().split(/\s+/).slice(0, 2).join('.') : '';
      if (cls) part += '.' + cls;
      var parent = node.parentElement;
      if (parent) {
        var siblings = Array.prototype.filter.call(parent.children, function (c) { return c.tagName === node.tagName; });
        if (siblings.length > 1) part += ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')';
      }
      parts.unshift(part);
      node = parent;
      depth++;
    }
    return parts.join('>') || el.tagName.toLowerCase();
  }

  function describeTarget(el) {
    if (!el || el.nodeType !== 1) return { target: '', selector: '' };
    var desc = '';
    var tag = el.tagName.toLowerCase();
    var type = (el.getAttribute('type') || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') {
      desc = '输入框(' + (type || tag) + ')';
    } else if (tag === 'a') {
      desc = '链接' + quote(textOf(el));
    } else if (tag === 'button' || (el.getAttribute('role') === 'button')) {
      desc = '按钮' + quote(textOf(el) || el.getAttribute('aria-label') || '');
    } else {
      desc = tag + quote(textOf(el) || el.getAttribute('aria-label') || '');
    }
    return { target: desc.slice(0, 60), selector: cssPath(el) };
  }

  // HTML 结构上下文：元素自身 outerHTML 片段 + 祖先链（AI 溯源定位用）
  var VOID_TAGS = { img: 1, input: 1, br: 1, hr: 1, meta: 1, link: 1, area: 1, base: 1, col: 1, embed: 1, source: 1, track: 1, wbr: 1 };
  function htmlSnippet(el) {
    var VOID_TAGS = { img: 1, input: 1, br: 1, hr: 1, meta: 1, link: 1, area: 1, base: 1, col: 1, embed: 1, source: 1, track: 1, wbr: 1 };
    var html = (el.outerHTML || '').replace(/\s+/g, ' ');
    var tag = el.tagName.toLowerCase();
    var openEnd = html.indexOf('>');
    if (openEnd < 0) return html.slice(0, 300);
    var open = html.slice(0, openEnd + 1);
    if (open.endsWith('/>') || VOID_TAGS[tag]) return open.slice(0, 300);
    return (open + '…</' + tag + '>').slice(0, 300);
  }
  function ancestorChain(el) {
    var chain = [];
    var node = el.parentElement;
    var depth = 0;
    while (node && node !== document.body && depth < 6) {
      var cls = (node.className && typeof node.className === 'string')
        ? node.className.trim().split(/\s+/).slice(0, 2).join(' ') : '';
      var item = { tag: node.tagName.toLowerCase() };
      if (node.id) item.id = node.id.slice(0, 64);
      if (cls) item.cls = cls.slice(0, 128);
      chain.push(item);
      node = node.parentElement;
      depth++;
    }
    return chain;
  }
  function textOf(el) {
    try {
      return (el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 40);
    } catch (e) { return ''; }
  }

  function quote(s) { return s ? '『' + s + '』' : ''; }

  function inOurWidget(el) {
    while (el) {
      if (el === host) return true;
      el = el.parentElement;
    }
    return false;
  }

  // ---- 点击采集 ----
  document.addEventListener('click', function (e) {
    var el = e.target;
    if (!el || el.nodeType !== 1 || inOurWidget(el)) return;
    if (el.closest && el.closest('[data-fw-ignore]')) return;
    var d = describeTarget(el);
    push({
      type: 'click', target: d.target, selector: d.selector,
      x: pct(e.clientX, window.innerWidth), y: pct(e.clientY, window.innerHeight),
      pageUrl: location.pathname,
    });
  }, true);

  function pct(v, total) {
    if (!total) return '0%';
    return Math.max(0, Math.min(100, (v / total) * 100)).toFixed(1) + '%';
  }

  // ---- 路由采集（SPA + MPA） ----
  function recordPageview(src) {
    push({ type: 'pageview', url: location.pathname + location.hash, title: document.title.slice(0, 80), via: src });
  }
  recordPageview('init');

  ['pushState', 'replaceState'].forEach(function (fn) {
    var orig = history[fn];
    if (typeof orig !== 'function') return;
    history[fn] = function () {
      var ret = orig.apply(this, arguments);
      recordPageview(fn);
      return ret;
    };
  });
  window.addEventListener('popstate', function () { recordPageview('popstate'); });
  window.addEventListener('hashchange', function () { recordPageview('hashchange'); });

  // ---- 文本脱敏 ----
  var SENSITIVE_RE = /("(?:password|passwd|pwd|token|secret|authorization|api[_-]?key|access[_-]?token|refresh[_-]?token)"\s*:\s*")[^"]*(")/ig;
  function redact(text) {
    if (!text) return text;
    return String(text).replace(SENSITIVE_RE, '$1***$2');
  }
  function snippet(respText) {
    if (snippetCount >= MAX_SNIPPETS) return undefined;
    if (!respText) return undefined;
    var head = respText.slice(0, 2048);
    if (/<html/i.test(head) || head.indexOf('\u0000') >= 0) return undefined; // html/二进制跳过
    snippetCount++;
    return redact(respText.slice(0, SNIPPET_LEN));
  }

  function isOwnApi(url) {
    return url && url.indexOf('/widget/public/') >= 0;
  }
  function shortUrl(u) {
    try {
      var o = new URL(u, location.href);
      return (o.pathname + o.search).slice(0, 200);
    } catch (e) { return String(u).slice(0, 200); }
  }

  // ---- fetch 采集（含失败响应体片段；不采请求体——测试级诊断模式除外，走 recorder 通道） ----
  function sameOrigin(url) {
    try { return new URL(url, location.href).origin === location.origin; } catch (e) { return false; }
  }
  var origFetch = window.fetch;
  if (typeof origFetch === 'function') {
    window.fetch = function (input, init) {
      var started = Date.now();
      var method = ((init && init.method) || (input && input.method) || 'GET').toUpperCase();
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var heavyArgs = null;
      if (isOwnApi(url)) return origFetch.apply(this, arguments);
      if (window.__fbHeavy) {
        // 测试级：同源请求注入追踪头（宿主后端钩子按它关联日志）
        if (sameOrigin(url)) {
          heavyArgs = arguments;
          try {
            var h2 = new Headers((init && init.headers) || (typeof Request !== 'undefined' && input instanceof Request ? input.headers : null) || {});
            if (!h2.has('X-FB-Trace') && state.traceId) {
              h2.set('X-FB-Trace', state.traceId);
              var args2 = Array.prototype.slice.call(arguments);
              args2[1] = Object.assign({}, init || {}, { headers: h2 });
              heavyArgs = args2;
            }
          } catch (e) { heavyArgs = arguments; }
        }
      }
      var callArgs = heavyArgs || arguments;
      return origFetch.apply(this, callArgs).then(function (resp) {
        var finish = function (sn, diagSn) {
          var ev = {
            type: 'api', method: method, url: shortUrl(url),
            status: resp.status, durationMs: Date.now() - started,
          };
          if (sn) ev.respSnippet = sn;
          push(ev);
          if (window.__fbRecorder) {
            window.__fbRecorder.onApi({
              method: method, url: shortUrl(url), status: resp.status,
              durationMs: Date.now() - started,
              reqSnippet: heavyArgs && init && typeof init.body === 'string' ? init.body.slice(0, 1000) : '',
              respSnippet: diagSn || '',
            });
          }
        };
        var failed = resp.status >= 400;
        var ct = resp.headers.get('content-type') || '';
        var readable = !ct || ct.indexOf('json') >= 0 || ct.indexOf('text') >= 0;
        var wantDiag = window.__fbHeavy && readable && !isOwnApi(url);
        if ((failed && cfg.netSnippet && readable) || wantDiag) {
          return resp.clone().text().then(
            function (t) {
              finish(snippet(t), t.slice(0, 2000));
              return resp;
            },
            function () { finish(undefined); return resp; }
          );
        }
        finish(undefined);
        return resp;
      }, function (err) {
        var ev = {
          type: 'api', method: method, url: shortUrl(url),
          status: 0, durationMs: Date.now() - started,
        };
        var errSn;
        if (cfg.netSnippet) {
          errSn = snippet(String((err && err.message) || 'network error'));
          if (errSn) ev.respSnippet = errSn;
        }
        push(ev);
        if (window.__fbRecorder) {
          window.__fbRecorder.onApi({ method: method, url: shortUrl(url), status: 0, durationMs: Date.now() - started, respSnippet: String((err && err.message) || 'network error').slice(0, 2000) });
        }
        throw err;
      });
    };
  }

  // ---- XHR 采集 ----
  var OrigXHR = window.XMLHttpRequest;
  if (OrigXHR && OrigXHR.prototype) {
    var proto = OrigXHR.prototype;
    var origOpen = proto.open;
    var origSend = proto.send;
    proto.open = function (method, url) {
      this.__fw = { method: String(method || 'GET').toUpperCase(), url: String(url || '') };
      if (window.__fbHeavy && state.traceId && sameOrigin(url)) {
        try { this.setRequestHeader('X-FB-Trace', state.traceId); } catch (e) { /* ignore */ }
      }
      return origOpen.apply(this, arguments);
    };
    proto.send = function () {
      var xhr = this;
      if (!xhr.__fw || isOwnApi(xhr.__fw.url)) return origSend.apply(this, arguments);
      var started = Date.now();
      var reqBody = window.__fbHeavy && typeof arguments[0] === 'string' ? arguments[0].slice(0, 1000) : '';
      xhr.addEventListener('loadend', function () {
        var info = xhr.__fw || {};
        var status = xhr.status;
        var ev = { type: 'api', method: info.method, url: shortUrl(info.url), status: status, durationMs: Date.now() - started };
        var failed = status >= 400 || status === 0;
        var diagSn = '';
        var ct = xhr.getResponseHeader ? (xhr.getResponseHeader('content-type') || '') : '';
        var readable = !ct || ct.indexOf('json') >= 0 || ct.indexOf('text') >= 0;
        var wantDiag = window.__fbHeavy && readable;
        if ((failed && cfg.netSnippet) || wantDiag) {
          if (!ct || ct.indexOf('json') >= 0 || ct.indexOf('text') >= 0) {
            var body = '';
            try {
              if (!xhr.responseType || xhr.responseType === 'text') body = xhr.responseText;
            } catch (e) { /* ignore */ }
            diagSn = (body || (status === 0 ? 'network error' : '')).slice(0, 2000);
            var sn = snippet(body || (status === 0 ? 'network error' : ''));
            if (sn) ev.respSnippet = sn;
          }
        }
        push(ev);
        if (window.__fbRecorder) {
          window.__fbRecorder.onApi({
            method: info.method, url: shortUrl(info.url), status: status,
            durationMs: Date.now() - started, reqSnippet: reqBody, respSnippet: diagSn,
          });
        }
      });
      return origSend.apply(this, arguments);
    };
  }

  // ---- JS 异常采集 ----
  window.addEventListener('error', function (e) {
    if (errorCount >= MAX_ERROR_EVENTS) return;
    if (!e || !e.message) return; // 资源加载错误无 message，跳过
    errorCount++;
    push({
      type: 'js_error',
      message: String(e.message).slice(0, 200),
      source: [e.filename ? e.filename.split('/').pop() : '', e.lineno, e.colno].join(':').slice(0, 120),
    });
  });
  window.addEventListener('unhandledrejection', function (e) {
    if (errorCount >= MAX_ERROR_EVENTS) return;
    var reason = e && e.reason;
    var msg = reason && reason.message ? reason.message : String(reason || 'unhandled rejection');
    errorCount++;
    push({ type: 'js_error', message: String(msg).slice(0, 200), source: 'unhandledrejection' });
  });

  // ---- console.error/warn 采集（保留原行为，旁路记录；warn 仅测试级诊断用） ----
  var origConsoleError = console.error;
  if (cfg.consoleError && typeof origConsoleError === 'function') {
    console.error = function () {
      try {
        var parts = [];
        for (var i = 0; i < arguments.length && i < 4; i++) {
          var a = arguments[i];
          parts.push(typeof a === 'string' ? a : (a && a.message) || safeJson(a));
        }
        var joined = parts.join(' | ').replace(/\s+/g, ' ');
        if (window.__fbRecorder) window.__fbRecorder.onConsole('error', joined.slice(0, 600));
        if (errorCount < MAX_ERROR_EVENTS) {
          var msg = redact(joined.slice(0, 200));
          if (msg.indexOf('FeedbackWidget') < 0) {
            errorCount++;
            var stack = '';
            if (arguments[0] && arguments[0].stack) stack = String(arguments[0].stack).split('\n').slice(0, 3).join('\n').slice(0, 300);
            push({ type: 'console_error', message: msg, stack: stack });
          }
        }
      } catch (e) { /* ignore */ }
      return origConsoleError.apply(console, arguments);
    };
  }
  var origConsoleWarn = console.warn;
  if (cfg.consoleError && typeof origConsoleWarn === 'function') {
    console.warn = function () {
      try {
        if (window.__fbRecorder) {
          var parts = [];
          for (var i = 0; i < arguments.length && i < 4; i++) {
            var a = arguments[i];
            parts.push(typeof a === 'string' ? a : (a && a.message) || safeJson(a));
          }
          window.__fbRecorder.onConsole('warn', parts.join(' | ').replace(/\s+/g, ' ').slice(0, 600));
        }
      } catch (e) { /* ignore */ }
      return origConsoleWarn.apply(console, arguments);
    };
  }

  function safeJson(v) { try { return JSON.stringify(v).slice(0, 100); } catch (e) { return String(v); } }

  // ================== 服务端配置 ==================
  function loadConfig(cb) {
    fetch(cfg.apiBase + '/api/v1/widget/public/config?project_key=' + encodeURIComponent(cfg.projectKey))
      .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function (res) {
        state.config = (res && res.data) || null;
        if (state.config && state.config.behaviorEnabled) startBehavior();
        if (heavyOn()) startHeavy();
        if (cb) cb(state.config);
      })
      .catch(function () { if (cb) cb(null); });
  }

  // ---- 🧪 测试级重度采集（captureLevel=test 启用；data-capture-level=off 本页可关）----
  // 含：rrweb 会话录制、网络请求/响应体摘要、console 存档、存储快照 → 提交后异步补传
  function heavyOn() {
    if (cfg.captureLevel === 'off') return false;
    return !!(state.config && state.config.captureLevel === 'test');
  }

  function startHeavy() {
    if (window.__fbHeavy) return;
    window.__fbHeavy = true;
    state.traceId = (state.sessionId || 'sess') + '-' + Date.now().toString(36);
    loadScriptOnce(cfg.apiBase + '/widget-sdk/feedback-recorder.js?v=1.3').then(function () {
      if (window.__fbRecorder && window.__fbRecorder.start) window.__fbRecorder.start(cfg.apiBase);
      showCaptureButton();
    });
    try {  // 页面角标：让被录制的测试同学知情（data-fw-ignore → 不入镜不上报）
      var badge = document.createElement('div');
      badge.setAttribute('data-fw-ignore', '1');
      badge.style.cssText = 'position:fixed;left:10px;bottom:10px;z-index:2147483599;background:#101828;color:#7dd3fc;' +
        'font-size:11px;padding:3px 8px;border-radius:6px;opacity:.85;pointer-events:none;';
      badge.id = 'fwCaptureBadge';
      badge.textContent = '🧪 测试采集运行中（录制 / 接口诊断，仅用于排查）';
      document.body.appendChild(badge);
    } catch (e) { /* ignore */ }
    try {
      if (els && els.note) {
        els.note.textContent += ' 本站点为测试级采集：操作录制与接口诊断将随反馈一并提供给处理人。';
      }
    } catch (e) { /* ignore */ }
  }

  function updateBadgeText() {
    try {
      var badge = document.getElementById('fwCaptureBadge');
      if (!badge) return;
      badge.textContent = window.__fbRecorder && window.__fbRecorder.manualActive()
        ? '🔴 手动监测中（100% 全程录制，直到点「结束监测」）'
        : '🧪 测试采集运行中（录制 / 接口诊断，仅用于排查）';
      badge.style.color = window.__fbRecorder && window.__fbRecorder.manualActive() ? '#ff8a8a' : '#7dd3fc';
    } catch (e) { /* ignore */ }
  }

  function showCaptureButton() {
    try {
      if (!els || !els.capBtn) return;
      els.capBtn.style.display = 'inline-block';
    } catch (e) { /* ignore */ }
  }

  function toggleManualCapture() {
    if (!window.__fbRecorder) return null;
    if (window.__fbRecorder.manualActive()) {
      window.__fbRecorder.stopManual();
      updateBadgeText();
      return { recording: false };
    }
    var ok = window.__fbRecorder.startManual();
    updateBadgeText();
    return { recording: ok };
  }

  function gzipText(text) {
    try {
      if (typeof CompressionStream !== 'function') return Promise.resolve(null);
      var cs = new CompressionStream('gzip');
      var stream = new Blob([new TextEncoder().encode(text)]).stream().pipeThrough(cs);
      return new Response(stream).arrayBuffer().then(function (buf) { return new Uint8Array(buf); });
    } catch (e) { return Promise.resolve(null); }
  }

  function collectAndUpload(feedbackId) {
    if (!window.__fbRecorder || !feedbackId) return;
    window.__fbRecorder.collect().then(function (data) {
      var base = {
        projectKey: cfg.projectKey, feedbackId: feedbackId,
        sessionId: state.sessionId, fingerprint: getFingerprint(),
        traceId: state.traceId || null,
      };
      // ① 诊断（JSON 直传；失败静默——尽力而为）
      try {
        fetch(cfg.apiBase + '/api/v1/widget/public/attachment/diagnostics', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(Object.assign({}, base, { payload: data.diagnostics })), keepalive: true,
        }).catch(function () { });
      } catch (e) { /* ignore */ }
      // ② 录制（gzip 优先，超限或压缩失败回退 plain；服务端 3MB 上限）
      if (!data.recording) return;
      var plain = JSON.stringify(data.recording);
      var eventCount = (data.recording.segments || []).reduce(function (n, s) { return n + (s.events ? s.events.length : 0); }, 0);
      var upload = function (encoding, body, attempt) {
        fetch(cfg.apiBase + '/api/v1/widget/public/attachment/recording' +
          '?project_key=' + encodeURIComponent(cfg.projectKey) + '&feedback_id=' + encodeURIComponent(feedbackId), {
          method: 'POST',
          headers: {
            'Content-Type': 'application/octet-stream', 'X-FB-Encoding': encoding,
            'X-FB-Session': state.sessionId || '', 'X-FB-Fingerprint': getFingerprint(),
            'X-FB-Duration-Ms': String(data.recording.durationMs || 0),
            'X-FB-Events': String(eventCount),
          },
          body: body, keepalive: true,
        }).catch(function () {
          // 尽力而为但失败重试一次（提交后异步到达，用户刷新后台才见回放的场景多为此因）
          if (!attempt) setTimeout(function () { upload(encoding, body, 1); }, 3000);
        });
      };
      gzipText(plain).then(function (gz) {
        if (gz && gz.length <= 3 * 1024 * 1024) upload('gzip', gz);
        else if (plain.length <= 3 * 1024 * 1024) upload('plain', plain);
      });
    }).catch(function () { /* ignore */ });
  }

  // ---- 截图（懒加载 html2canvas，加载失败静默跳过；仅测试阶段按开关启用）----
  function loadScriptOnce(src) {
    return new Promise(function (resolve) {
      if (window.__fwHtml2Canvas) { resolve(window.__fwHtml2Canvas); return; }
      var s = document.createElement('script');
      s.src = src;
      s.onload = function () { resolve(window.html2canvas || null); };
      s.onerror = function () { resolve(null); };
      document.head.appendChild(s);
    });
  }

  function takeScreenshot() {
    var want = cfg.screenshot === 'off' ? false
      : (cfg.screenshot === 'on' ? true
      : (state.config ? !!state.config.screenshotEnabled : true));  // auto: config 未返回时 fail-open
    if (!want) return Promise.resolve(null);
    return loadScriptOnce(cfg.apiBase + '/widget-sdk/vendor/html2canvas-pro.min.js').then(function (h2c) {
      if (!h2c) return null;
      var markers = insertPickMarkers();  // 圈选元素画进截图（红框+🎯序号，文档坐标）
      var render = function (opts) {
        return h2c(document.body, Object.assign({
          backgroundColor: '#ffffff',
          logging: false,
          useCORS: true,
        }, opts)).then(function (canvas) {
          // 鼠标轨迹线画进截图（蓝色折线+起点圈，与红框标注同一坐标系）
          var trace = (window.__fbRecorder && window.__fbRecorder.getMouseTrace) ? window.__fbRecorder.getMouseTrace() : [];
          if (trace.length > 1) {
            var ctx = canvas.getContext('2d');
            var sc = canvas.width / Math.max(1, window.innerWidth);
            ctx.strokeStyle = 'rgba(91,108,255,0.85)';
            ctx.lineWidth = Math.max(3, Math.round(6 * sc));
            ctx.lineJoin = 'round';
            ctx.beginPath();
            trace.forEach(function (p, i) {
              var x = p.x * sc, y = p.y * sc;
              if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
            });
            ctx.stroke();
            var s0 = trace[0];
            ctx.fillStyle = 'rgba(91,108,255,0.9)';
            ctx.beginPath();
            ctx.arc(s0.x * sc, s0.y * sc, Math.max(6, Math.round(10 * sc)), 0, Math.PI * 2);
            ctx.fill();
          }
          return canvas.toDataURL('image/jpeg', 0.5);
        });
      };
      // 降级链：整页(scale自适应) → 整页缩放0.6 → 仅视口
      var fullOpts = { scale: Math.min(1, 1280 / Math.max(1, window.innerWidth)) };
      var smallerOpts = { scale: Math.min(0.6, 1280 / Math.max(1, window.innerWidth)) };
      var viewportOpts = {
        scale: Math.min(1, 1280 / Math.max(1, window.innerWidth)),
        height: window.innerHeight,
        windowHeight: window.innerHeight,
      };
      var cap = 800000;  // 与服务端 widget.screenshot_max_bytes 默认一致
      return render(fullOpts)
        .then(function (data) { return data.length <= cap ? data : render(smallerOpts); })
        .then(function (data) { return data.length <= cap ? data : render(viewportOpts); })
        .then(function (data) { return data.length <= cap ? data : null; })
        .catch(function () { return null; })
        .then(function (data) { removePickMarkers(markers); return data; });
    });
  }

  // ---- 🎯 把圈选元素画成红框+序号（html2canvas 同坐标系 100% 精准）----
  function insertPickMarkers() {
    if (!state.pickedElements.length) return [];
    var markers = [];
    var pageX = window.scrollX || 0, pageY = window.scrollY || 0;
    for (var i = 0; i < state.pickedElements.length; i++) {
      var p = state.pickedElements[i];
      var left, top, width, height;
      var el = null;
      try { el = document.querySelector(p.selector); } catch (e) { /* ignore */ }
      if (el) {
        var r = el.getBoundingClientRect();
        left = r.left + pageX; top = r.top + pageY;
        width = r.width; height = r.height;
      } else {
        // 元素不在当前 DOM（如已路由切换）：用圈选时记录的视口百分比近似还原
        left = parseFloat(p.rect && p.rect.x) / 100 * window.innerWidth + pageX;
        top = parseFloat(p.rect && p.rect.y) / 100 * window.innerHeight + pageY;
        width = parseFloat(p.rect && p.rect.w) / 100 * window.innerWidth;
        height = parseFloat(p.rect && p.rect.h) / 100 * window.innerHeight;
      }
      if (!(width > 2 && height > 2)) continue;
      var box = document.createElement('div');
      box.setAttribute('data-fw-ignore', '1');
      box.style.cssText = 'position:absolute;pointer-events:none;z-index:2147482598;' +
        'border:3px solid #d92d20;border-radius:4px;box-sizing:border-box;' +
        'left:' + Math.round(left) + 'px;top:' + Math.round(top) + 'px;' +
        'width:' + Math.round(width) + 'px;height:' + Math.round(height) + 'px;';
      var tag = document.createElement('div');
      tag.style.cssText = 'position:absolute;top:-22px;left:-2px;background:#d92d20;color:#fff;' +
        'font:bold 14px/22px sans-serif;padding:0 8px;border-radius:4px;white-space:nowrap;box-sizing:border-box;height:22px;';
      tag.textContent = '🎯' + (i + 1) + ' ' + (p.tag || '');
      box.appendChild(tag);
      document.body.appendChild(box);
      markers.push(box);
    }
    return markers;
  }

  function removePickMarkers(markers) {
    for (var i = 0; i < markers.length; i++) {
      try { markers[i].parentNode && markers[i].parentNode.removeChild(markers[i]); } catch (e) { /* ignore */ }
    }
  }

  // ================== UI（Shadow DOM） ==================
  var host = null;
  var shadow = null;
  var els = {};

  var POS_CSS = {
    br: 'right:22px;bottom:22px;',
    bl: 'left:22px;bottom:22px;',
    tr: 'right:22px;top:22px;',
    tl: 'left:22px;top:22px;',
  };

  function buildStyles() {
    return '' +
      ':host{all:initial;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;}' +
      '.fw-launcher{position:fixed;' + (POS_CSS[cfg.position] || POS_CSS.br) + 'z-index:2147483000;' +
      'width:52px;height:52px;border-radius:50%;border:none;cursor:pointer;' +
      'background:' + cfg.accent + ';color:#fff;font-size:24px;line-height:52px;text-align:center;' +
      'box-shadow:0 4px 16px rgba(0,0,0,.22);transition:transform .15s ease;}' +
      '.fw-launcher:hover{transform:scale(1.08);}' +
      '.fw-panel{position:fixed;' + (POS_CSS[cfg.position] || POS_CSS.br) + 'z-index:2147483001;' +
      'width:min(360px,calc(100vw - 32px));background:#fff;border-radius:14px;' +
      'box-shadow:0 12px 48px rgba(0,0,0,.25);display:none;flex-direction:column;overflow:hidden;' +
      'max-height:min(560px,calc(100vh - 48px));}' +
      '.fw-panel.open{display:flex;}' +
      '.fw-head{display:flex;align-items:center;justify-content:space-between;padding:14px 16px 10px;}' +
      '.fw-title{font-size:15px;font-weight:600;color:#1f2329;}' +
      '.fw-sub{font-size:12px;color:#86909c;margin-top:2px;}' +
      '.fw-close{border:none;background:none;font-size:18px;color:#86909c;cursor:pointer;padding:4px;line-height:1;}' +
      '.fw-body{padding:0 16px 14px;overflow-y:auto;}' +
      '.fw-label{font-size:12px;color:#4e5969;margin:10px 0 6px;}' +
      '.fw-types{display:flex;flex-wrap:wrap;gap:6px;}' +
      '.fw-type{border:1px solid #e5e6eb;background:#f7f8fa;border-radius:16px;padding:5px 12px;font-size:13px;cursor:pointer;color:#4e5969;}' +
      '.fw-type.active{background:' + cfg.accent + ';border-color:' + cfg.accent + ';color:#fff;}' +
      '.fw-textarea{width:100%;box-sizing:border-box;min-height:84px;resize:vertical;border:1px solid #e5e6eb;' +
      'border-radius:8px;padding:8px 10px;font-size:13px;font-family:inherit;outline:none;}' +
      '.fw-textarea:focus{border-color:' + cfg.accent + ';}' +
      '.fw-input{width:100%;box-sizing:border-box;border:1px solid #e5e6eb;border-radius:8px;' +
      'padding:8px 10px;font-size:13px;outline:none;}' +
      '.fw-input:focus{border-color:' + cfg.accent + ';}' +
      '.fw-note{font-size:11px;color:#86909c;margin-top:8px;line-height:1.5;}' +
      '.fw-roles{display:flex;gap:6px;}' +
      '.fw-role{border:1px solid #e5e6eb;background:#f7f8fa;border-radius:16px;padding:5px 12px;font-size:13px;cursor:pointer;color:#4e5969;}' +
      '.fw-role.active{background:' + cfg.accent + ';border-color:' + cfg.accent + ';color:#fff;}' +
      '.fw-label-row{display:flex;align-items:center;justify-content:space-between;font-size:12px;color:#4e5969;margin:10px 0 6px;}' +
      '.fw-pick-btn{border:none;background:none;color:' + cfg.accent + ';cursor:pointer;font-size:12px;padding:0;font-weight:600;}' +
      '.fw-pick-btn:hover{text-decoration:underline;}' +
      '.fw-cap-btn{border:1px solid ' + cfg.accent + ';background:none;color:' + cfg.accent + ';border-radius:12px;cursor:pointer;font-size:11px;padding:2px 8px;font-weight:600;}' +
      '.fw-cap-btn.recording{background:#d92d20;border-color:#d92d20;color:#fff;animation:fwBlink 1.2s infinite;}' +
      '@keyframes fwBlink{50%{opacity:.7}}' +
      '.fw-picked{display:flex;flex-direction:column;gap:6px;margin-bottom:6px;}' +
      '.fw-picked-item{display:flex;align-items:center;gap:6px;background:#eef4ff;border:1px dashed ' + cfg.accent + ';border-radius:8px;padding:6px 10px;font-size:12px;color:#1f2329;}' +
      '.fw-picked-item .fw-picked-x{border:none;background:none;cursor:pointer;color:#86909c;font-size:15px;line-height:1;padding:0 2px;}' +
      '.fw-picked-item .fw-picked-tag{flex-shrink:0;font-weight:600;color:' + cfg.accent + ';}' +
      '.fw-hint{font-size:12px;color:#ff7d00;margin-top:8px;}' +
      '.fw-submit{width:100%;border:none;border-radius:8px;background:' + cfg.accent + ';color:#fff;' +
      'padding:10px 0;font-size:14px;font-weight:600;cursor:pointer;margin-top:12px;}' +
      '.fw-submit:disabled{opacity:.6;cursor:default;}' +
      '.fw-result{display:none;padding:20px 16px;text-align:center;}' +
      '.fw-result.show{display:block;}' +
      '.fw-result .emoji{font-size:40px;}' +
      '.fw-result .msg{font-size:14px;color:#1f2329;margin-top:8px;font-weight:600;}' +
      '.fw-result .detail{font-size:12px;color:#86909c;margin-top:6px;line-height:1.6;white-space:pre-wrap;}' +
      '.fw-answer{text-align:left;background:#f7f8fa;border-radius:8px;padding:10px;font-size:13px;color:#1f2329;' +
      'margin-top:10px;max-height:180px;overflow-y:auto;line-height:1.6;}' +
      '.fw-again{border:1px solid #e5e6eb;background:#fff;border-radius:8px;padding:8px 18px;font-size:13px;' +
      'cursor:pointer;margin-top:14px;color:#4e5969;}' +
      '.fw-error{color:#f53f3f;font-size:12px;margin-top:8px;display:none;}';
  }

  function buildUi() {
    if (host) return;
    host = document.createElement('div');
    host.setAttribute('data-fw-ignore', '1');
    host.id = 'feedback-widget-host';
    shadow = host.attachShadow({ mode: 'open' });

    var style = document.createElement('style');
    style.textContent = buildStyles();
    shadow.appendChild(style);

    var launcher = document.createElement('button');
    launcher.className = 'fw-launcher';
    launcher.title = '反馈问题';
    launcher.textContent = '💬';
    shadow.appendChild(launcher);

    var panel = document.createElement('div');
    panel.className = 'fw-panel';
    panel.innerHTML =
      '<div class="fw-head">' +
      '  <div><div class="fw-title">问题反馈</div><div class="fw-sub"></div></div>' +
      '  <button class="fw-close" title="关闭">&times;</button>' +
      '</div>' +
      '<div class="fw-body">' +
      '  <div class="fw-label">你的身份</div>' +
      '  <div class="fw-roles"></div>' +
      '  <div class="fw-label">问题类型</div>' +
      '  <div class="fw-types"></div>' +
      '  <div class="fw-label-row"><span>问题描述 <span style="color:#f53f3f">*</span></span>' +
      '    <span style="display:flex;gap:8px;align-items:center">' +
      '    <button class="fw-cap-btn" style="display:none" title="开始 100% 全程监测（手动模式：点开始后到点结束之间的操作全部保留）">⏺ 开始监测</button>' +
      '    <button class="fw-pick-btn" title="在页面上选中出问题的元素">🎯 圈选元素</button></span></div>' +
      '  <div class="fw-picked" style="display:none"></div>' +
      '  <textarea class="fw-textarea" placeholder="描述你遇到的问题或建议…"></textarea>' +
      '  <div class="fw-label">联系方式（选填）</div>' +
      '  <input class="fw-input fw-contact" placeholder="手机号 / 微信 / 邮箱" />' +
      '  <div class="fw-hint" style="display:none"></div>' +
      '  <div class="fw-note">提交时将自动附带最近 20 秒的操作轨迹（点击过的按钮、页面、接口报错），便于快速定位问题。不会记录你输入的任何内容。</div>' +
      '  <div class="fw-error"></div>' +
      '  <button class="fw-submit">提交反馈</button>' +
      '</div>' +
      '<div class="fw-result">' +
      '  <div class="emoji">🎉</div>' +
      '  <div class="msg"></div>' +
      '  <div class="detail"></div>' +
      '  <div class="fw-answer" style="display:none"></div>' +
      '  <button class="fw-again">再提一条</button>' +
      '</div>';
    shadow.appendChild(panel);

    els = {
      launcher: launcher,
      panel: panel,
      title: panel.querySelector('.fw-title'),
      sub: panel.querySelector('.fw-sub'),
      close: panel.querySelector('.fw-close'),
      roles: panel.querySelector('.fw-roles'),
      types: panel.querySelector('.fw-types'),
      pickBtn: panel.querySelector('.fw-pick-btn'),
      capBtn: panel.querySelector('.fw-cap-btn'),
      picked: panel.querySelector('.fw-picked'),
      textarea: panel.querySelector('.fw-textarea'),
      contact: panel.querySelector('.fw-contact'),
      hint: panel.querySelector('.fw-hint'),
      error: panel.querySelector('.fw-error'),
      submit: panel.querySelector('.fw-submit'),
      result: panel.querySelector('.fw-result'),
      resultEmoji: panel.querySelector('.fw-result .emoji'),
      resultMsg: panel.querySelector('.fw-result .msg'),
      resultDetail: panel.querySelector('.fw-result .detail'),
      answer: panel.querySelector('.fw-answer'),
      again: panel.querySelector('.fw-again'),
      body: panel.querySelector('.fw-body'),
    };

    // 身份按钮（默认取 cfg.defaultRole）
    if (!state.selectedRole) {
      var validRole = REPORTER_ROLES.some(function (r) { return r.value === cfg.defaultRole; });
      state.selectedRole = validRole ? cfg.defaultRole : 'user';
    }
    REPORTER_ROLES.forEach(function (r) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'fw-role' + (r.value === state.selectedRole ? ' active' : '');
      b.textContent = r.icon + ' ' + r.label;
      b.addEventListener('click', function () {
        state.selectedRole = r.value;
        els.roles.querySelectorAll('.fw-role').forEach(function (x) { x.classList.remove('active'); });
        b.classList.add('active');
      });
      els.roles.appendChild(b);
    });

    // 类型按钮
    PROBLEM_TYPES.forEach(function (t) {
      var b = document.createElement('button');
      b.className = 'fw-type' + (t.value === state.selectedType ? ' active' : '');
      b.textContent = t.icon + ' ' + t.label;
      b.addEventListener('click', function () {
        state.selectedType = t.value;
        els.types.querySelectorAll('.fw-type').forEach(function (x) { x.classList.remove('active'); });
        b.classList.add('active');
      });
      els.types.appendChild(b);
    });

    launcher.addEventListener('click', function () { panel.classList.contains('open') ? close() : open(); });
    els.close.addEventListener('click', close);
    els.again.addEventListener('click', showForm);
    els.submit.addEventListener('click', submit);
    els.pickBtn.addEventListener('click', function () { startPickMode(); });
    els.capBtn.addEventListener('click', function () {
      var res = toggleManualCapture();
      if (res && window.__fbRecorder) {
        var manual = window.__fbRecorder.manualActive();
        els.capBtn.classList.toggle('recording', manual);
        els.capBtn.textContent = manual ? '⏹ 结束监测' : '⏺ 开始监测';
        els.capBtn.title = manual ? '结束监测：固化本次时段（100% 覆盖），提交时优先携带'
                                  : '开始 100% 全程监测（手动模式）';
      }
    });

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') close();
    });

    document.body.appendChild(host);
  }

  // ================== 🎯 元素圈选（连续多选：点击锚定多个元素，Esc/✓ 完成） ==================
  var pickLayer = null, pickTip = null, pickTarget = null, picking = false;
  var pickBar = null, pickBarCount = null, pickBarMsg = null, pickMarks = [];
  var MAX_PICKED = 10; // 单条反馈最多圈选数（与服务端 MAX_PICKED_ELEMENTS 一致）

  function ensurePickLayer() {
    if (pickLayer) return;
    pickLayer = document.createElement('div');
    pickLayer.setAttribute('data-fw-ignore', '1');
    pickLayer.style.cssText = 'position:fixed;z-index:2147483600;pointer-events:none;display:none;' +
      'border:2px solid ' + cfg.accent + ';background:rgba(79,124,255,.10);border-radius:4px;';
    pickTip = document.createElement('div');
    pickTip.setAttribute('data-fw-ignore', '1');
    pickTip.style.cssText = 'position:fixed;z-index:2147483601;pointer-events:none;display:none;' +
      'background:#101828;color:#fff;font-size:12px;padding:4px 8px;border-radius:6px;max-width:60vw;' +
      'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;';
    // 圈选模式提示条：实时计数 + 完成按钮（可点击，不算页面元素）
    pickBar = document.createElement('div');
    pickBar.setAttribute('data-fw-ignore', '1');
    pickBar.style.cssText = 'position:fixed;top:14px;left:50%;transform:translateX(-50%);z-index:2147483602;' +
      'display:none;align-items:center;gap:12px;background:#101828;color:#fff;font-size:13px;' +
      'padding:8px 14px;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.28);white-space:nowrap;';
    pickBar.innerHTML = '<span>🎯 点击元素圈选 <b style="color:' + cfg.accent + '">' +
      '<span class="fw-pb-count">0/' + MAX_PICKED + '</span></b></span>' +
      '<span class="fw-pb-msg" style="color:#ffb84d;font-size:12px"></span>' +
      '<button type="button" style="border:none;border-radius:6px;background:' + cfg.accent + ';color:#fff;' +
      'font-size:12px;font-weight:600;padding:5px 12px;cursor:pointer;">✓ 完成</button>';
    pickBar.querySelector('button').addEventListener('click', function (e) {
      e.preventDefault(); e.stopPropagation(); stopPickMode();
    });
    pickBarCount = pickBar.querySelector('.fw-pb-count');
    pickBarMsg = pickBar.querySelector('.fw-pb-msg');
    document.body.appendChild(pickLayer);
    document.body.appendChild(pickTip);
    document.body.appendChild(pickBar);
  }

  function flashPickMsg(msg) {
    if (!pickBarMsg) return;
    pickBarMsg.textContent = msg;
    setTimeout(function () { if (pickBarMsg) pickBarMsg.textContent = ''; }, 1400);
  }

  function updatePickBar() {
    if (pickBarCount) pickBarCount.textContent = state.pickedElements.length + '/' + MAX_PICKED;
  }

  function inPickBar(el) {
    return !!pickBar && (el === pickBar || pickBar.contains(el));
  }

  // 已圈选元素挂虚线常驻框（圈选期间可见，随鼠标移动刷新位置）
  function syncPickMarks() {
    while (pickMarks.length < state.pickedElements.length) {
      var m = document.createElement('div');
      m.setAttribute('data-fw-ignore', '1');
      m.style.cssText = 'position:fixed;z-index:2147483600;pointer-events:none;display:none;' +
        'border:2px dashed ' + cfg.accent + ';border-radius:4px;';
      document.body.appendChild(m);
      pickMarks.push(m);
    }
    updatePickMarks();
  }

  function updatePickMarks() {
    for (var i = 0; i < pickMarks.length; i++) {
      var m = pickMarks[i], p = state.pickedElements[i];
      if (!p || !picking) { m.style.display = 'none'; continue; }
      var el = null;
      try { el = document.querySelector(p.selector); } catch (err) { /* 非法 selector */ }
      if (!el) { m.style.display = 'none'; continue; }
      var r = el.getBoundingClientRect();
      m.style.display = 'block';
      m.style.left = (r.left - 3) + 'px'; m.style.top = (r.top - 3) + 'px';
      m.style.width = (r.width + 6) + 'px'; m.style.height = (r.height + 6) + 'px';
    }
  }

  function stopPickMode() {
    if (!picking) return;
    picking = false;
    document.removeEventListener('mousemove', onPickMove, true);
    document.removeEventListener('click', onPickClick, true);
    document.removeEventListener('keydown', onPickKey, true);
    if (pickLayer) { pickLayer.style.display = 'none'; pickTip.style.display = 'none'; pickBar.style.display = 'none'; }
    for (var i = 0; i < pickMarks.length; i++) pickMarks[i].style.display = 'none';
    document.body.style.cursor = '';
    pickTarget = null;
    open();  // 结束圈选回到面板（已选 chips 保留，Esc=完成不清空）
  }

  function onPickMove(e) {
    if (!picking) return;
    var el = document.elementFromPoint(e.clientX, e.clientY);
    if (!el || inOurWidget(el) || el === pickLayer || el === pickTip || inPickBar(el)) {
      pickLayer.style.display = 'none'; pickTip.style.display = 'none'; pickTarget = null;
      updatePickMarks();
      return;
    }
    pickTarget = el;
    var r = el.getBoundingClientRect();
    pickLayer.style.display = 'block';
    pickLayer.style.left = r.left + 'px'; pickLayer.style.top = r.top + 'px';
    pickLayer.style.width = r.width + 'px'; pickLayer.style.height = r.height + 'px';
    var d = describeTarget(el);
    pickTip.style.display = 'block';
    pickTip.textContent = '🎯 ' + (d.target || el.tagName.toLowerCase()) + '（点击选中' +
      (state.pickedElements.length ? '，可连续多选' : '') + ' / Esc 完成）';
    pickTip.style.left = Math.max(8, r.left) + 'px';
    pickTip.style.top = (r.top > 30 ? r.top - 28 : r.bottom + 6) + 'px';
    updatePickMarks();
  }

  function onPickClick(e) {
    if (!picking) return;
    e.preventDefault(); e.stopPropagation();
    var el = pickTarget || document.elementFromPoint(e.clientX, e.clientY);
    if (!el || inOurWidget(el) || inPickBar(el)) { stopPickMode(); return; }
    var selector = cssPath(el);
    if (state.pickedElements.some(function (p) { return p.selector === selector; })) {
      flashPickMsg('该元素已圈选过'); return;
    }
    if (state.pickedElements.length >= MAX_PICKED) {
      flashPickMsg('最多圈选 ' + MAX_PICKED + ' 个，点 ✓ 完成吧'); return;
    }
    var r = el.getBoundingClientRect();
    state.pickedElements.push({
      tag: el.tagName.toLowerCase(),
      text: textOf(el),
      selector: selector,
      html: htmlSnippet(el),
      ancestors: ancestorChain(el),
      rect: {
        x: pct(e.clientX, window.innerWidth),
        y: pct(e.clientY, window.innerHeight),
        w: pct(r.width, window.innerWidth),
        h: pct(r.height, window.innerHeight),
      },
      pageUrl: location.pathname,
    });
    renderPickedChips();
    updatePickBar();
    syncPickMarks();
    flashPickMsg('✓ 已锚定');
  }

  function onPickKey(e) {
    if (e.key === 'Escape' && picking) { e.stopPropagation(); stopPickMode(); }
  }

  function startPickMode() {
    ensurePickLayer();
    picking = true;
    document.body.style.cursor = 'crosshair';
    document.addEventListener('mousemove', onPickMove, true);
    document.addEventListener('click', onPickClick, true);
    document.addEventListener('keydown', onPickKey, true);
    updatePickBar();
    pickBar.style.display = 'flex';
    syncPickMarks();
    close();  // 收起面板露出页面
  }

  function renderPickedChips() {
    if (!els.picked) return;
    if (!state.pickedElements.length) { els.picked.style.display = 'none'; els.picked.innerHTML = ''; return; }
    els.picked.style.display = 'flex';
    els.picked.innerHTML = '';
    for (var i = 0; i < state.pickedElements.length; i++) {
      (function (idx) {
        var p = state.pickedElements[idx];
        var row = document.createElement('div');
        row.className = 'fw-picked-item';
        var num = document.createElement('span');
        num.className = 'fw-picked-tag';
        num.textContent = '🎯' + (idx + 1);
        var span = document.createElement('span');
        span.style.cssText = 'flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;';
        span.textContent = (p.tag || '元素') + (p.text ? ' ' + p.text : '');
        span.title = p.selector || '';
        var x = document.createElement('button');
        x.type = 'button'; x.className = 'fw-picked-x'; x.textContent = '×'; x.title = '移除此元素';
        x.addEventListener('click', function () { state.pickedElements.splice(idx, 1); renderPickedChips(); });
        row.appendChild(num); row.appendChild(span); row.appendChild(x);
        els.picked.appendChild(row);
      })(i);
    }
  }

  function applyConfig() {
    var c = state.config;
    if (!c) return;
    els.sub.textContent = c.name || cfg.projectKey;
    var hint = els.hint;
    if (state.hostUserId) {
      hint.textContent = '将以身份「' + state.hostUserId + '」反馈，提交可获得 ' +
        (c.rewardPointsPerFeedback > 0 ? c.rewardPointsPerFeedback + ' 积分' : '奖励');
      hint.style.display = 'block';
    } else if (c.rewardPointsPerFeedback > 0) {
      hint.textContent = '登录后提交反馈可获得 ' + c.rewardPointsPerFeedback + ' 积分奖励';
      hint.style.display = 'block';
    } else {
      hint.style.display = 'none';
    }
  }

  function open() {
    buildUi();
    els.panel.classList.add('open');
    els.launcher.style.display = 'none';
    els.result.classList.remove('show');
    els.body.style.display = '';
    els.error.style.display = 'none';
    if (!state.configLoaded) {
      state.configLoaded = true;
      loadConfig(function (c) { applyConfig(); resolveUser().then(applyConfig); });
    } else {
      applyConfig();
      resolveUser().then(applyConfig);
    }
  }

  function close() {
    if (!host) return;
    els.panel.classList.remove('open');
    els.launcher.style.display = '';
  }

  function showForm() {
    els.result.classList.remove('show');
    els.body.style.display = '';
    els.textarea.value = '';
  }

  function showError(msg) {
    els.error.textContent = msg;
    els.error.style.display = 'block';
    els.submit.disabled = false;
    state.submitting = false;
  }

  function submit() {
    if (state.submitting) return;
    var content = els.textarea.value.trim();
    if (content.length < 2) {
      showError('请填写至少 2 个字的问题描述');
      return;
    }
    state.submitting = true;
    els.submit.disabled = true;
    els.error.style.display = 'none';

    var buildPayload = function (screenshot) {
      return {
        projectKey: cfg.projectKey,
        sdkVersion: SDK_VERSION,
        problemType: state.selectedType,
        content: content,
        contact: state.contact || (els.contact.value.trim() || null),
        hostUserId: state.hostUserId,
        userSource: state.userSource || null,
        reporterRole: state.selectedRole || 'user',
        pickedElements: state.pickedElements.slice(),
        pickedElement: state.pickedElements[0] || null,  // 旧字段兼容（=第一个）
        sessionId: state.sessionId,
        fingerprint: getFingerprint(),
        pageUrl: location.href.slice(0, 500),
        pageTitle: document.title.slice(0, 120),
        userAgent: navigator.userAgent.slice(0, 200),
        viewport: { w: window.innerWidth, h: window.innerHeight },
        trajectory: snapshotBuffer(),
        screenshot: screenshot,
      };
    };

    takeScreenshot().then(function (shot) {
      // 提交时同步上报行为流：把当前 20s 缓冲并入队列（短期会话也要有完整行为历史）
      if (behaviorOn() && buffer.length) {
        behaviorQueue.push.apply(behaviorQueue, buffer.slice());
      }
      flushBehavior(true);
      return fetch(cfg.apiBase + '/api/v1/widget/public/feedback', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(buildPayload(shot)),
      });
    }).then(function (r) {
      if (r.status === 429) throw new Error('反馈太频繁，请明天再来');
      if (r.status === 403) throw new Error('当前站点未开通反馈功能');
      if (!r.ok) throw new Error('提交失败(HTTP ' + r.status + ')');
      return r.json();
    }).then(function (res) {
      var data = (res && res.data) || {};
      state.submitting = false;
      els.submit.disabled = false;
      els.textarea.value = '';
      resetBuffer();
      state.pickedElements = [];
      renderPickedChips();
      if (window.__fbHeavy) { try { collectAndUpload(data.feedbackId); } catch (e) { /* ignore */ } }

      var lines = [];
      if (data.rewardPoints > 0) {
        lines.push('已奖励 ' + data.rewardPoints + ' 积分' + (data.balance !== null && data.balance !== undefined ? '，当前余额 ' + data.balance : ''));
      } else if (!state.hostUserId) {
        lines.push('登录后反馈可获得积分奖励');
      }
      if (data.priority) lines.push('优先级：' + data.priority + (data.hot ? '（高频问题已置顶）' : ''));

      els.resultEmoji.textContent = data.rewardPoints > 0 ? '🎉' : '✅';
      els.resultMsg.textContent = '反馈已提交，感谢！';
      els.resultDetail.textContent = lines.join('\n');
      if (data.answer) {
        els.answer.textContent = data.answer;
        els.answer.style.display = 'block';
        els.resultEmoji.textContent = '💡';
        els.resultMsg.textContent = PROBLEM_TYPE_LABELS[state.selectedType] + '已回答';
      } else {
        els.answer.style.display = 'none';
      }
      els.body.style.display = 'none';
      els.result.classList.add('show');
      try {
        window.dispatchEvent(new CustomEvent('feedbackwidget:submitted', { detail: data }));
      } catch (e) { /* ignore */ }
    }).catch(function (err) {
      showError((err && err.message) || '提交失败，请稍后重试');
    });
  }

  // ================== 全局 API ==================
  window.FeedbackWidget = {
    version: SDK_VERSION,
    open: open,
    close: close,
    identify: function (userId) {
      if (userId === null || userId === undefined) return;
      state.hostUserId = String(userId).slice(0, 128);
      state.userSource = 'manual';
      try { localStorage.setItem(LS_UID, state.hostUserId); } catch (e) { /* ignore */ }
      if (host && state.config) applyConfig();
    },
    setUserProvider: function (fn) {
      // 宿主运行时注册用户提供函数：() => userId 或 () => ({id:...})，优先级高于端点与自动探测
      _userProviderFn = typeof fn === 'function' ? fn : null;
    },
    pickElement: startPickMode,   // 进入连续圈选模式：点多个元素锚定，Esc/✓ 完成
    startCapture: function () {   // 手动开始 100% 全程监测（测试级专属；面板按钮同效）
      if (!window.__fbHeavy) { console.warn('[FeedbackWidget] startCapture 仅测试级采集可用'); return false; }
      var r = toggleManualCapture();
      if (els && els.capBtn && window.__fbRecorder) {
        els.capBtn.classList.add('recording');
        els.capBtn.textContent = '⏹ 结束监测';
      }
      return r && r.recording;
    },
    stopCapture: function () {    // 手动结束监测：固化时段，提交时优先携带
      if (!window.__fbRecorder) return false;
      var r = toggleManualCapture();
      if (els && els.capBtn) {
        els.capBtn.classList.remove('recording');
        els.capBtn.textContent = '⏺ 开始监测';
      }
      return r && !r.recording;
    },
    getPickedElements: function () { return state.pickedElements.slice(); },
    setRole: function (role) {
      var ok = REPORTER_ROLES.some(function (r) { return r.value === role; });
      if (!ok) return;
      state.selectedRole = role;
      if (els.roles) {
        var btns = els.roles.querySelectorAll('.fw-role');
        for (var i = 0; i < btns.length; i++) {
          btns[i].classList.toggle('active', i === REPORTER_ROLES.findIndex(function (r) { return r.value === role; }));
        }
      }
    },
    resolveUser: resolveUser,
    setContact: function (c) {
      state.contact = c ? String(c).slice(0, 128) : null;
    },
    destroy: function () {
      if (host && host.parentElement) host.parentElement.removeChild(host);
      host = null;
      shadow = null;
      window.__feedbackWidgetLoaded = false;
    },
  };

  if (cfg.auto && document.body) {
    buildUi();
  } else if (cfg.auto) {
    document.addEventListener('DOMContentLoaded', buildUi);
  }

  // 页面加载即拉取配置（此前只在首次 open 面板时拉）：测试级项目实现"打开页面即监测"，
  // 行为流/录制不再依赖用户点开反馈面板。
  if (cfg.auto) {
    var bootConfig = function () { loadConfig(function (c) { if (c) applyConfig(); }); };
    if (document.body) bootConfig();
    else document.addEventListener('DOMContentLoaded', bootConfig);
  }
})();
