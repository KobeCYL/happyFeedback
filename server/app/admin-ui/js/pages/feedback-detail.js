// feedback-detail.js — 反馈详情（宽屏双栏：左证据 Tab / 右工作流三关闭环）
import { api } from '#api';
import { openModal, toast } from '#ui';

const PROBLEM_TYPE_LABELS = {
    bug: 'Bug', suggestion: '建议', experience: '体验', question: '咨询', other: '其他',
};
const ROLE_BADGE = {
    user: ['badge-blue', '👤 用户'],
    pm: ['badge-yellow', '🧭 产品'],
    tester: ['badge-green', '🧪 测试'],
};
const STATUS_LABELS = {
    pending_fix: '待修复', fixing: '修复中', fixed: '修复完', accepted: '验收完', wontfix: '不修复', spam: '垃圾',
};
const STATUS_BADGE = {
    pending_fix: 'badge-yellow', fixing: 'badge-blue', fixed: 'badge-teal',
    accepted: 'badge-purple', wontfix: 'badge-gray', spam: 'badge-red',
};
const GATE_LABEL = { ai: '🤖 AI', dev: '👨‍💻 开发', qa: '🧪 测试' };
const GATE_BADGE = { pending: 'badge-gray', passed: 'badge-green', failed: 'badge-red' };

function escapeHtml(s) { return window.escapeHtml(s); }

// 回放画面缩放重算（无状态全局：拖拽/全屏/任意时序统一调用）
// 用 transform（纯视觉变换）：zoom 属性会影响 rrweb rebuild 的布局测量导致静默失败
function refitReplayZoom(cardEl) {
    try {
        const pane = cardEl.querySelector('[data-pane="replay"]');
        const ifr = pane ? pane.querySelector('iframe') : null;
        if (!ifr) return;
        const stage = pane.querySelector('.fd-replay-stage');
        const iw = pane.__rpViewportW || 1280;   // 录制视口宽（startReplay 时挂 pane）
        const ih = pane.__rpViewportH || 800;
        const sw = (stage && stage.clientWidth) || cardEl.clientWidth - 44;
        if (!iw || !sw) return;
        const scale = Math.min(1.2, Math.max(0.2, sw / iw));
        stage.style.transform = 'scale(' + scale + ')';
        stage.style.transformOrigin = 'top left';
        stage.style.height = Math.round(ih * scale + 12) + 'px';
        stage.style.overflow = 'hidden';
    } catch (e) { /* ignore */ }
}
function truncate(s, n) {
    if (!s) return '';
    s = String(s);
    return s.length > n ? s.slice(0, n) + '…' : '';
}
function pickedList(fb) {
    if (Array.isArray(fb.pickedElements) && fb.pickedElements.length) return fb.pickedElements;
    return fb.pickedElement ? [fb.pickedElement] : [];
}
function safePercentStyle(v, fallback) {
    return typeof v === 'string' && /^\d{1,3}(\.\d{1,2})?%$/.test(v) ? v : fallback;
}
function renderElementCard(el, idx, total, hasScreenshot) {
    const rect = el.rect || {};
    // 有截图时红框已画在真实截图上（SDK 提交时标注），抽象位置图仅作无截图回落
    const inner = rect.w && rect.h && !hasScreenshot ? `
        <div class="wf-elem-box">
            <div class="wf-elem-mark" style="left:${safePercentStyle(rect.x, '50%')};top:${safePercentStyle(rect.y, '50%')};width:${safePercentStyle(rect.w, '20%')};height:${safePercentStyle(rect.h, '10%')}"></div>
        </div>` : '';
    const marked = hasScreenshot && rect.w ? `<div class="fd-marked">📍 已在提交截图上红框标注（🎯${idx + 1}）</div>` : '';
    const anc = Array.isArray(el.ancestors) && el.ancestors.length ? `
        <div class="fd-elem-anc">
            <span class="fd-elem-anc-t">结构位置：</span>
            ${el.ancestors.slice().reverse().map(a =>
                `<span class="fd-anc">&lt;${escapeHtml(a.tag)}${a.id ? '#' + escapeHtml(a.id) : ''}${a.cls ? '.' + escapeHtml(a.cls.split(' ').join('.')) : ''}&gt;</span>`).join('<span class="fd-anc-sep">›</span>')}
            <span class="fd-anc-sep">›</span>
            <span class="fd-anc fd-anc-target">&lt;${escapeHtml(el.tag || '')}${el.selector && el.selector.includes('#') ? '' : ''}&gt;</span>
        </div>` : '';
    const html = el.html ? `<pre class="fd-elem-html">${escapeHtml(el.html)}</pre>` : '';
    return `
    <div class="wf-element-card">
        <div class="wf-elem-desc"><b>&lt;${escapeHtml(el.tag || '元素')}&gt;</b> ${escapeHtml(el.text || '')}</div>
        <code class="wf-elem-selector">${escapeHtml(el.selector || '')}</code>
        ${anc}
        ${html}
        ${marked}
        ${inner}
    </div>`;
}

export async function showDetailModal(id, onSaved) {
    const { overlay, close, bodyEl } = openModal({
        title: '反馈详情',
        cardClass: 'wf-detail-card',
        mode: 'drawer-left',
        body: '<div class="loading"><div class="spinner"></div></div>',
        onClose: onSaved,
    });
    // 抽屉宽度可拖拽拉伸（记忆上次宽度；范围 600 ~ 视口-360）
    const cardEl = overlay.querySelector('.modal-card');
    const savedW = parseInt(localStorage.getItem('fb_drawer_w') || '0', 10);
    if (savedW >= 600) cardEl.style.width = Math.min(savedW, window.innerWidth - 360) + 'px';
    const handle = document.createElement('div');
    handle.className = 'fd-drawer-handle';
    handle.title = '拖拽调整宽度';
    cardEl.appendChild(handle);
    handle.addEventListener('mousedown', (e) => {
        e.preventDefault();
        const startX = e.clientX;
        const startW = cardEl.getBoundingClientRect().width;
        const onMove = (ev) => {
            const w = Math.min(window.innerWidth - 360, Math.max(600, startW + (ev.clientX - startX)));
            cardEl.style.width = w + 'px';
        };
        const onUp = () => {
            document.removeEventListener('mousemove', onMove);
            document.removeEventListener('mouseup', onUp);
            localStorage.setItem('fb_drawer_w', String(Math.round(cardEl.getBoundingClientRect().width)));
            if (panesEl) {
                const rp = panesEl.querySelector('[data-pane="replay"]');
                if (rp && rp.__fitReplay) rp.__fitReplay();
            }
        };
        document.addEventListener('mousemove', onMove);
        document.addEventListener('mouseup', onUp);
    });

    let fb;
    try {
        const res = await api.getWidgetFeedback(id);
        fb = res.data;
    } catch (e) {
        bodyEl.innerHTML = `<p style="color:#f53f3f">加载失败：${escapeHtml(e.message)}</p>`;
        return;
    }

    const gates = ['ai', 'dev', 'qa'].map(g =>
        `<span class="fd-gate"><span class="fd-gate-k">${GATE_LABEL[g]}</span>
         <span class="badge ${GATE_BADGE[fb[g + 'Acceptance']] || 'badge-gray'}">${(fb[g + 'Acceptance'] || 'pending') === 'pending' ? '⏳ 待验收' : (fb[g + 'Acceptance'] === 'passed' ? '✅ 通过' : '❌ 未过')}</span></span>`).join('');
    const report = fb.fixReport;
    const reportHtml = report ? `
        <div class="fd-report">
            <div class="fd-report-t">📋 AI 修复报告 <span class="badge ${report.verified ? 'badge-green' : 'badge-red'}">${report.verified ? 'AI 自验通过' : 'AI 自验失败'}</span></div>
            <div class="fd-report-sec"><b>现状：</b>${escapeHtml(report.currentStory || '-')}</div>
            <div class="fd-report-sec"><b>本质原因：</b>${escapeHtml(report.rootCause || '-')}</div>
            <div class="fd-report-sec"><b>未来期望（${(report.expectedStories || []).length}/5 个用户故事）：</b>
                <ol class="fd-report-stories">${(report.expectedStories || []).map(s => `<li>${escapeHtml(s)}</li>`).join('')}</ol></div>
            <div class="fd-report-sec"><b>解决方案：</b>${escapeHtml(report.solution || '-')}</div>
            ${report.submittedAt ? `<div class="fd-report-at">${escapeHtml(report.submittedAt)} · ${escapeHtml(report.from || '')}</div>` : ''}
        </div>` : '';

    bodyEl.innerHTML = `
    <div class="fd-layout fd-drawer-layout">
        <div class="fd-evidence">
            <div class="fd-tabs" id="fdTabs"></div>
            <div class="fd-tabpanes" id="fdPanes"></div>
        </div>
        <div class="fd-workflow">
            <div class="fd-status-row">
                <span class="badge ${STATUS_BADGE[fb.status] || 'badge-gray'}" style="font-size:13px">${STATUS_LABELS[fb.status] || fb.status}</span>
                <span class="badge ${fb.priority === 'P1' ? 'badge-red' : 'badge-gray'}">${fb.priority}${fb.hot ? ' 🔥' : ''}</span>
                ${fb.captureLevel === 'test' ? '<span class="badge badge-blue">🧪 测试级采集</span>' : ''}
            </div>
            <div class="wf-meta fd-meta">
                <div><span class="wf-meta-k">项目</span>${escapeHtml(fb.projectKey || fb.projectId)}</div>
                <div><span class="wf-meta-k">角色</span><span class="badge ${ROLE_BADGE[fb.reporterRole]?.[0] || 'badge-blue'}">${ROLE_BADGE[fb.reporterRole]?.[1] || '👤 用户'}</span></div>
                <div><span class="wf-meta-k">类型</span>${PROBLEM_TYPE_LABELS[fb.problemType] || fb.problemType}</div>
                <div><span class="wf-meta-k">用户</span>${escapeHtml(fb.hostUserId || '未绑定')}</div>
                <div><span class="wf-meta-k">联系</span>${escapeHtml(fb.contact || '-')}</div>
                <div><span class="wf-meta-k">时间</span>${escapeHtml((fb.createDate || '').replace('T', ' '))}</div>
                <div class="fd-meta-wide"><span class="wf-meta-k">页面</span>${escapeHtml(fb.pageUrl || '-')}</div>
                <div><span class="wf-meta-k">SDK</span>${escapeHtml(fb.sdkVersion || '旧版(未上报)')}</div>
                <div><span class="wf-meta-k">积分</span>${fb.rewardPoints > 0 ? '+' + fb.rewardPoints : '未发放'}</div>
                <div><span class="wf-meta-k">窗口</span>${fb.viewport?.w ? fb.viewport.w + '×' + fb.viewport.h : '-'}</div>
            </div>
            <div class="wf-content">${escapeHtml(fb.content)}</div>
            ${pickedList(fb).length ? `<div class="wf-section-title">🎯 圈选元素（${pickedList(fb).length} 个）</div>` : ''}
            ${pickedList(fb).map((el, i) => renderElementCard(el, i, pickedList(fb).length, fb.hasScreenshot)).join('')}
            ${fb.answerText ? `<div class="wf-answer"><b>RAGFlow 回答：</b>${escapeHtml(fb.answerText)}</div>` : ''}
            <div class="fd-gates"><span class="fd-gates-t">验收三关</span>${gates}</div>
            ${reportHtml}
            <div class="wf-section-title">✅ 处理</div>
            <div class="wf-actions">
                <textarea class="form-input wf-note" rows="2" placeholder="处理说明（回写留痕）">${escapeHtml(fb.adminNote || '')}</textarea>
                <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap" class="fd-status-btns">
                    ${fb.status === 'pending_fix' ? '<button class="btn btn-secondary btn-sm fd-set" data-status="fixing">▶ 开始修复</button>' : ''}
                    ${fb.status === 'fixing' ? '<button class="btn btn-primary btn-sm fd-set" data-status="fixed">✔ 标记修复完</button>' : ''}
                    ${['fixing', 'fixed'].includes(fb.status) ? '<button class="btn btn-secondary btn-sm fd-set" data-status="pending_fix">↩ 回待修复</button>' : ''}
                    ${fb.status === 'accepted' ? '<button class="btn btn-secondary btn-sm fd-set" data-status="fixing">↩ 回归失败重开</button>' : ''}
                    ${fb.status !== 'accepted' ? '<button class="btn btn-secondary btn-sm fd-acc" data-gate="dev" data-result="passed">👨‍💻 开发验收✓</button>' : ''}
                    ${fb.status !== 'accepted' ? '<button class="btn btn-secondary btn-sm fd-acc" data-gate="qa" data-result="passed">🧪 测试验收✓</button>' : ''}
                    ${['dev', 'qa'].map(g => (fb[g + 'Acceptance'] === 'passed' && fb.status !== 'accepted') ? `<button class="btn btn-secondary btn-sm fd-acc" data-gate="${g}" data-result="failed">${GATE_LABEL[g]} 打回✗</button>` : '').join('')}
                    <button class="btn btn-secondary btn-sm fd-set" data-status="wontfix">不修复</button>
                    <button class="btn btn-secondary btn-sm fd-set" data-status="spam">垃圾</button>
                    ${fb.priority !== 'P1' ? '<button class="btn btn-secondary btn-sm fd-p1">升至 P1</button>' : ''}
                </div>
            </div>
        </div>
    </div>`;

    // ---- 左栏证据 Tab ----
    const panes = [];
    if (fb.hasRecording) {
        const oldVer = (fb.recordingVersion || '1') !== '2';
        const tip = oldVer ? '<div class="fd-rec-warning">⚠️ 此录制来自旧版采集（分段未对齐，画面可能整体错位）。新提交的反馈回放已修复。</div>' : '';
        panes.push({ key: 'replay', icon: '🎬', label: '回放', html: tip + replayPaneHtml() });
    }
    if (fb.hasScreenshot) panes.push({ key: 'shot', icon: '📸', label: '截图', html: '<div id="wfShotBox" class="fd-pane-inner" style="text-align:center;background:#f2f3f5;border-radius:8px;padding:8px"><span style="color:#86909c;font-size:12px">截图加载中…</span></div>' });
    panes.push({ key: 'traj', icon: '🖱️', label: `轨迹(${fb.trajectory?.events?.length || 0})`, html: renderTrajectory(fb) });
    if (fb.diagnostics?.net?.length) panes.push({ key: 'net', icon: '🌐', label: `网络(${fb.diagnostics.net.length})`, html: renderNetPane(fb.diagnostics.net) });
    if (fb.diagnostics?.storage) panes.push({ key: 'storage', icon: '💾', label: '存储', html: renderStoragePane(fb.diagnostics.storage, fb.diagnostics.rrweb) });
    panes.push({ key: 'beh', icon: '📜', label: `行为流(${fb.behaviorEvents?.length || 0})`, html: renderBehavior(fb) });
    if (fb.hostDiagnostics?.length) panes.push({ key: 'host', icon: '🖥️', label: `后端(${fb.hostDiagnostics.length})`, html: renderHostPane(fb.hostDiagnostics) });
    panes.push({ key: 'reward', icon: '💰', label: '奖励', html: renderRewardEvents(fb) });

    const tabsEl = bodyEl.querySelector('#fdTabs');
    const panesEl = bodyEl.querySelector('#fdPanes');
    // ⛶ 全屏证据区：铺满整屏看细节（回放/截图必备）
    const fsBtn = document.createElement('button');
    fsBtn.className = 'fd-tab fd-fs-btn';
    fsBtn.title = '证据区全屏 / 还原';
    fsBtn.textContent = '⛶';
    fsBtn.addEventListener('click', () => {
        const ev = bodyEl.querySelector('.fd-evidence');
        const fs = ev.classList.toggle('fd-fullscreen');
        // 布局切换后多次重算 zoom（iframe 尺寸稳定需要几帧）
        const rpPane = panesEl.querySelector('[data-pane="replay"]');
        let tries = 0;
        const refit = () => {
            if (rpPane && rpPane.__fitReplay) rpPane.__fitReplay();
            if (++tries < 8) setTimeout(refit, 220);
        };
        setTimeout(refit, 80);
        fsBtn.classList.toggle('active', fs);
    });
    tabsEl.appendChild(fsBtn);
    panes.forEach((p, i) => {
        const btn = document.createElement('button');
        btn.className = 'fd-tab' + (i === 0 ? ' active' : '');
        btn.textContent = `${p.icon} ${p.label}`;
        btn.addEventListener('click', () => {
            tabsEl.querySelectorAll('.fd-tab').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            panesEl.querySelectorAll('.fd-pane').forEach(x => x.style.display = 'none');
            const pane = panesEl.querySelector(`[data-pane="${p.key}"]`);
            pane.style.display = 'block';
            if (p.key === 'replay') startReplay(pane, fb);
        });
        tabsEl.appendChild(btn);
        const pane = document.createElement('div');
        pane.className = 'fd-pane';
        pane.dataset.pane = p.key;
        pane.style.display = i === 0 ? 'block' : 'none';
        pane.innerHTML = p.html;
        panesEl.appendChild(pane);
        if (p.key === 'replay' && i === 0) startReplay(pane, fb);
    });
    bindClickMapToggle(panesEl);
    bindPaneActions(panesEl, fb);
    if (fb.hasScreenshot) renderScreenshot(panesEl, fb.id);

    // ---- 处理动作 ----
    bodyEl.querySelectorAll('.fd-set').forEach(b => b.addEventListener('click', async () => {
        const note = bodyEl.querySelector('.wf-note').value.trim();
        try {
            await api.patchWidgetFeedback(fb.id, { status: b.dataset.status, adminNote: note || undefined });
            toast('状态已更新', 'success');
            close();
        } catch (e) { toast('保存失败：' + e.message, 'error'); }
    }));
    bodyEl.querySelectorAll('.fd-acc').forEach(b => b.addEventListener('click', async () => {
        try {
            await api.patchWidgetFeedback(fb.id, { [b.dataset.gate + 'Acceptance']: b.dataset.result, adminNote: bodyEl.querySelector('.wf-note').value.trim() || undefined });
            toast(b.dataset.gate === 'dev' ? '开发验收已记录' : '测试验收已记录', 'success');
            close();
        } catch (e) { toast('操作失败：' + e.message, 'error'); }
    }));
    bodyEl.querySelector('.fd-p1')?.addEventListener('click', async () => {
        try {
            await api.patchWidgetFeedback(fb.id, { priority: 'P1', adminNote: bodyEl.querySelector('.wf-note').value.trim() || undefined });
            toast('已升至 P1', 'success');
            close();
        } catch (e) { toast('保存失败：' + e.message, 'error'); }
    });
}

// ---- 以下渲染器自旧版 showDetailModal 原样搬迁 ----

function renderBehavior(fb, all = false) {
    const evs = fb.behaviorEvents || [];
    if (!evs.length) return '<div style="color:#86909c;font-size:13px">无会话行为流（未开启 behavior_enabled 或该会话无上报）</div>';
    const icons = { pageview: '📄', click: '🖱️', api: '🌐', js_error: '❌', console_error: '💥' };
    const shown = all ? evs : evs.slice(-12);
    const line = ev => {
        const p = ev.payload || {};
        let desc = '';
        switch (ev.type) {
            case 'pageview': desc = `访问 <b>${escapeHtml(p.url || '')}</b>`; break;
            case 'click': desc = `点击 ${escapeHtml(p.target || p.selector || '')}`; break;
            case 'api': desc = `${escapeHtml(p.method || 'GET')} ${escapeHtml(p.url || '')} → <b>${Number(p.status) || 0}</b>${p.respSnippet ? `<div class="wf-snippet">${escapeHtml(truncate(p.respSnippet, 100))}</div>` : ''}`; break;
            case 'js_error': desc = `JS异常：${escapeHtml(p.message || '')}`; break;
            case 'console_error': desc = `console.error：${escapeHtml(p.message || '')}`; break;
            default: desc = escapeHtml(JSON.stringify(p).slice(0, 80));
        }
        const isErr = ev.type === 'js_error' || ev.type === 'console_error' || (ev.type === 'api' && (Number(p.status) >= 400 || Number(p.status) === 0));
        return `<div class="wf-ev ${isErr ? 'wf-ev-err' : ''}"><span class="wf-ev-t">${escapeHtml((ev.t || '').replace('T', ' ').slice(5, 16))}</span><span class="wf-ev-icon">${icons[ev.type] || '•'}</span><span class="wf-ev-desc">${desc}</span></div>`;
    };
    return `
        <div class="fd-pane-inner"><div class="wf-ev-list" style="max-height:420px">${shown.map(line).join('')}</div>
        ${!all && evs.length > shown.length ? `<button class="btn btn-secondary btn-sm fd-behavior-more" style="margin-top:8px">展开全部 ${evs.length} 条</button>` : ''}</div>`;
}

function bindPaneActions(panesEl, fb) {
    const moreBtn = panesEl.querySelector('.fd-behavior-more');
    moreBtn?.addEventListener('click', () => {
        moreBtn.closest('.fd-pane-inner').innerHTML = renderBehavior(fb, true);
    });
    panesEl.querySelectorAll('.fd-resend').forEach(b => b.addEventListener('click', async () => {
        try {
            await api.resendWidgetReward(b.dataset.id);
            toast('已发起重投，稍后刷新查看状态', 'success');
        } catch (e) { toast('重投失败：' + e.message, 'error'); }
    }));
}

function renderScreenshot(panesEl, fbId) {
    const box = panesEl.querySelector('#wfShotBox');
    if (!box) return;
    api.getWidgetFeedback(fbId + '?include_screenshot=true').then(res => {
        const shot = res.data?.screenshot;
        if (!shot) { box.innerHTML = '<span style="color:#86909c;font-size:12px">截图不可用</span>'; return; }
        box.innerHTML = `<img src="${shot}" style="max-width:100%;border-radius:6px" alt="页面截图">`;
    }).catch(() => {
        box.innerHTML = '<span style="color:#86909c;font-size:12px">截图加载失败</span>';
    });
}

function renderTrajectory(fb) {
    const events = (fb.trajectory && fb.trajectory.events) || [];
    if (!events.length) return '<div class="fd-pane-inner" style="color:#86909c;font-size:13px">无轨迹数据</div>';
    const icons = { pageview: '📄', click: '🖱️', api: '🌐', js_error: '❌', console_error: '💥' };
    let clickSeq = 0;
    const lines = events.map(ev => {
        const t = (ev.t / 1000).toFixed(1);
        let desc = '';
        let errClass = '';
        switch (ev.type) {
            case 'pageview':
                desc = `访问 <b>${escapeHtml(ev.url || '')}</b>${ev.via && ev.via !== 'init' ? '（路由跳转）' : ''}`;
                break;
            case 'click':
                clickSeq++;
                desc = `<b>第${clickSeq}步</b> 点击 ${escapeHtml(ev.target || ev.selector || '')}`;
                break;
            case 'api': {
                const ok = ev.status >= 200 && ev.status < 400;
                errClass = ok ? '' : 'wf-ev-err';
                const status = Number(ev.status) || 0;
                const dur = Number(ev.durationMs);
                desc = `${escapeHtml(ev.method || 'GET')} ${escapeHtml(ev.url || '')} → <b>${status}</b>（${Number.isFinite(dur) ? dur : '?'}ms）`;
                if (ev.respSnippet) desc += `<div class="wf-snippet" title="${escapeHtml(ev.respSnippet)}">${escapeHtml(truncate(ev.respSnippet, 120))}</div>`;
                break;
            }
            case 'js_error':
                errClass = 'wf-ev-err';
                desc = `JS异常：${escapeHtml(ev.message || '')}<div class="wf-snippet">${escapeHtml(ev.source || '')}</div>`;
                break;
            case 'console_error':
                errClass = 'wf-ev-err';
                desc = `console.error：${escapeHtml(ev.message || '')}${ev.stack ? `<div class="wf-snippet">${escapeHtml(truncate(ev.stack, 150))}</div>` : ''}`;
                break;
            default:
                desc = escapeHtml(JSON.stringify(ev).slice(0, 100));
        }
        return `<div class="wf-ev ${errClass}"><span class="wf-ev-t">${t}s</span><span class="wf-ev-icon">${icons[ev.type] || '•'}</span><span class="wf-ev-desc">${desc}</span></div>`;
    }).join('');
    return `
        <div class="fd-pane-inner"><div class="wf-ev-list" style="max-height:420px">${lines}</div>
        ${renderClickMap(fb, events)}
        <div class="wf-cm-toggle"><button class="btn btn-secondary btn-sm fd-cm-btn">🗺️ 收起/展开点击位置图</button></div>
        <div class="wf-clickmaps fd-clickmaps" style="display:none"></div></div>`;
}

function safePercent(v) {
    return typeof v === 'string' && /^\d{1,3}(\.\d{1,2})?%$/.test(v) ? v : '50%';
}

function renderClickMap(fb, events) {
    const clicks = events.filter(e => e.type === 'click');
    if (!clicks.length) return '';
    const byPage = {};
    clicks.forEach(c => { (byPage[c.pageUrl || fb.pageUrl || '/'] = byPage[c.pageUrl || fb.pageUrl || '/'] || []).push(c); });
    const errs = events.filter(e => e.type === 'js_error' || e.type === 'console_error'
        || (e.type === 'api' && (e.status >= 400 || e.status === 0)));
    let html = '<div class="wf-clickmaps-inline">';
    Object.entries(byPage).forEach(([page, cs]) => {
        const dots = cs.map((c, i) =>
            `<div class="wf-dot" style="left:${safePercent(c.x)};top:${safePercent(c.y)}" title="${escapeHtml(c.target)}"><span>${i + 1}</span></div>`).join('');
        const errDots = errs.filter(e => (e.pageUrl || page) === page).map((e) =>
            `<div class="wf-dot wf-dot-err" style="left:${safePercent(e.x)};top:${safePercent(e.y)}" title="${escapeHtml(e.message || e.url || 'error')}">✕</div>`).join('');
        const [w, h] = [fb.viewport?.w || 1280, fb.viewport?.h || 800];
        html += `
            <div class="wf-map-block">
                <div class="wf-map-page">${escapeHtml(page)}（${cs.length} 次点击${errs.length ? `，${errs.length} 个错误点✕` : ''}）</div>
                <div class="wf-map" style="aspect-ratio:${w}/${h}">
                    ${dots}${errDots}
                </div>
            </div>`;
    });
    return html + '</div>';
}

function bindClickMapToggle(panesEl) {
    const btn = panesEl.querySelector('.fd-cm-btn');
    const inline = panesEl.querySelector('.fd-clickmaps-inline');
    const folded = panesEl.querySelector('.fd-clickmaps');
    if (!btn) return;
    // 位置图默认直接跟在轨迹列表后（inline）；点击切换到折叠区显示
    btn.addEventListener('click', () => {
        if (inline) {
            const show = inline.style.display === 'none';
            inline.style.display = show ? '' : 'none';
            if (!show && folded) folded.innerHTML = '';
        }
    });
}

function renderRewardEvents(fb) {
    const evs = fb.rewardEvents || [];
    if (!evs.length) return '<div class="fd-pane-inner" style="color:#86909c;font-size:13px">无发奖通知（未配置回调或未满足发放条件）</div>';
    const badge = { success: 'badge-green', failed: 'badge-red', pending: 'badge-yellow' };
    return `<div class="fd-pane-inner">` + evs.map(ev => `
        <div class="wf-reward-item">
            <span class="badge ${badge[ev.status] || 'badge-gray'}">${ev.status}</span>
            <code style="font-size:11px">${escapeHtml(ev.eventId)}</code>
            <span style="font-size:12px;color:#86909c">尝试 ${ev.attempts} 次 ${ev.lastError ? '· ' + escapeHtml(truncate(ev.lastError, 60)) : ''}</span>
            ${ev.status !== 'success' ? `<button class="btn btn-secondary btn-sm fd-resend" data-id="${fb.id}">重投</button>` : ''}
        </div>`).join('') + `</div>`;
}

// ---- 🎬 回放（rrweb Replayer + 极简控制条；录制文件 gzip 拉取解压） ----

function replayPaneHtml() {
    return `
    <div class="fd-pane-inner fd-replay">
        <div class="fd-replay-stage" style="display:flex;justify-content:center;background:#0f172a;border-radius:8px;padding:6px;overflow:auto">
            <div class="fd-replay-target" style="width:100%;max-width:100%"></div>
        </div>
        <div class="fd-replay-bar" style="display:flex;align-items:center;gap:8px;margin-top:8px">
            <button class="btn btn-secondary btn-sm fd-rp-play">▶ 播放</button>
            <input type="range" class="fd-rp-seek" min="0" max="100" value="0" style="flex:1">
            <span class="fd-rp-time" style="font-size:11px;color:#86909c;font-family:monospace">0.0s</span>
            <select class="fd-rp-speed" style="font-size:12px">
                <option value="1">1×</option><option value="2">2×</option><option value="4">4×</option><option value="16">16×</option>
            </select>
        </div>
        <div class="fd-rp-status" style="font-size:11px;color:#86909c;margin-top:4px">回放加载中…</div>
    </div>`;
}

let replaySeq = 0;
async function startReplay(pane, fb) {
    if (pane.dataset.loaded) {  // 已初始化，仅重播
        const rp = pane.__replayer;
        if (rp) { try { rp.play(0); } catch (e) {} }
        return;
    }
    pane.dataset.loaded = '1';
    const seq = ++replaySeq;
    const stage = pane.querySelector('.fd-replay-target');
    const status = pane.querySelector('.fd-rp-status');
    try {
        const buf = await api.getWidgetRecording(fb.id);
        if (seq !== replaySeq) return;  // 已切走
        let text;
        try {
            const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream('gzip'));
            text = await new Response(stream).text();
        } catch (e) {
            text = new TextDecoder().decode(buf);  // plain 兜底
        }
        const payload = JSON.parse(text);
        const events = (payload.segments || []).flatMap(s => s.events || []);
        if (!events.length) throw new Error('录制无事件');
        status.textContent = `共 ${events.length} 个事件 · 覆盖 ${Math.round((payload.durationMs || 0) / 1000)}s`;
        await loadRrwebForAdmin();
        const replayer = new window.rrweb.Replayer(events, {
            root: stage,
            width: Math.min(1040, fb.viewport?.w || 1280),
            height: Math.min(520, fb.viewport?.h || 800),
            autoplay: false,
            showToolbar: false,
            mousemoveWait: 30,
        });
        pane.__replayer = replayer;
        pane.__rpFirstMs = events[0]?.timestamp || 0;
        pane.__rpLastMs = events[events.length - 1]?.timestamp || 0;
        // 回放布局与录制一致：wrapper 固定为录制视口宽（响应式页面不再重排 → 坐标 1:1 对应）
        if (fb.viewport?.w) {
            try { pane.querySelector('.replayer-wrapper').style.width = fb.viewport.w + 'px'; } catch (e) {}
        }
        // 🖱️ 鼠标轨迹可视化：mousemove 点（坐标+相对时间）+ 点击时刻（涟漪标记）。
        // 只显示已播放部分（随播放动态生长），不做全路径预展示。
        const tracePts = [];   // {x, y, t}
        const clickPts = [];   // {x, y, t}
        events.forEach(e => {
            if (e.type !== 3 || !e.data) return;
            const tRel = Math.max(0, (e.timestamp || 0) - (events[0]?.timestamp || 0));
            if (e.data.source === 1 && Array.isArray(e.data.positions)) {
                e.data.positions.forEach(pp => {
                    if (pp.x > 0 && pp.y > 0) tracePts.push({ x: Math.round(pp.x), y: Math.round(pp.y), t: tRel });
                });
            }
            if (e.data.source === 2 && e.data.type && String(e.data.type).toLowerCase().includes('click') && e.data.x && e.data.y) {
                clickPts.push({ x: Math.round(e.data.x), y: Math.round(e.data.y), t: tRel });
            }
        });
        let traceSvg = null, playedPath = null, cursorDot = null;
        if (tracePts.length > 1) {
            // 插入 rrweb wrapper 内部：与重建页面同坐标系（页面坐标 → 显示位置精确对应），
            // 且随 zoom/缩放容器一起变换，不会漂移
            const wrap = stage.querySelector('.replayer-wrapper');
            if (!wrap) return;
            const pageW = fb.viewport?.w || 1426;
            const pageH = fb.viewport?.h || 806;
            const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            svg.setAttribute('viewBox', '0 0 ' + pageW + ' ' + pageH);
            svg.style.cssText = 'position:absolute;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;';
            const sw2 = Math.max(3, Math.round(pageW / 200));
            // 只建已播放路径（动态生长）+ 光标点；点击涟漪播放越过时动态添加
            svg.innerHTML = '<path class="fd-played-path" fill="none" stroke="rgba(56,199,255,.95)" stroke-width="' + sw2 + '" stroke-linejoin="round" stroke-linecap="round"/>' +
                '<circle class="fd-cursor-dot" r="' + Math.round(pageW / 120) + '" fill="#38c7ff" stroke="#fff" stroke-width="' + Math.max(1, Math.round(pageW / 500)) + '" style="display:none"/>';
            wrap.appendChild(svg);
            traceSvg = svg;
            playedPath = svg.querySelector('.fd-played-path');
            cursorDot = svg.querySelector('.fd-cursor-dot');
        }
        // 平滑曲线（Catmull-Rom → bezier），轨迹连贯不生硬
        const smoothTracePath = (pts) => {
            if (!pts.length) return '';
            if (pts.length === 1) return 'M' + pts[0].x + ',' + pts[0].y;
            let d = 'M' + pts[0].x + ',' + pts[0].y;
            for (let i = 0; i < pts.length - 1; i++) {
                const p0 = pts[Math.max(0, i - 1)], p1 = pts[i], p2 = pts[i + 1], p3 = pts[Math.min(pts.length - 1, i + 2)];
                const c1x = p1.x + (p2.x - p0.x) / 6, c1y = p1.y + (p2.y - p0.y) / 6;
                const c2x = p2.x - (p3.x - p1.x) / 6, c2y = p2.y - (p3.y - p1.y) / 6;
                d += ' C' + c1x.toFixed(1) + ',' + c1y.toFixed(1) + ' ' + c2x.toFixed(1) + ',' + c2y.toFixed(1) + ' ' + p2.x + ',' + p2.y;
            }
            return d;
        };
        // 点击涟漪标记（播放越过点击时刻时触发扩散动画）
        const firedClicks = new Set();
        const spawnRipple = (cp) => {
            const key = cp.x + ',' + cp.y + ',' + cp.t;
            if (firedClicks.has(key)) return;
            firedClicks.add(key);
            const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
            c.setAttribute('cx', cp.x); c.setAttribute('cy', cp.y);
            c.setAttribute('fill', 'none');
            c.setAttribute('stroke', '#ffb84d');
            c.setAttribute('stroke-width', Math.max(2, Math.round(pageW / 350)));
            c.classList.add('fd-click-ripple');
            traceSvg.appendChild(c);
            setTimeout(() => c.remove(), 1600);
        };
        // 播放进度 → 已播轨迹平滑生长 + 光标位置 + 点击涟漪（tick 每 400ms 刷新）
        pane.__rpTraceTick = () => {
            if (!traceSvg) return;
            let ms = 0;
            try { ms = pane.__replayer.getCurrentTime ? pane.__replayer.getCurrentTime() : 0; } catch (e) {}
            const passed = tracePts.filter(p => p.t <= ms);
            if (playedPath) playedPath.setAttribute('d', smoothTracePath(passed));
            if (cursorDot) {
                const cur = passed.length ? passed[passed.length - 1] : null;
                if (cur) {
                    cursorDot.setAttribute('cx', cur.x);
                    cursorDot.setAttribute('cy', cur.y);
                    cursorDot.style.display = '';
                } else {
                    cursorDot.style.display = 'none';
                }
            }
            clickPts.filter(cp => cp.t <= ms).forEach(cp => spawnRipple(cp));
        };
        // 画面自适应：rrweb iframe 按宿主页面原始尺寸渲染（可能 1400+px 宽），
        // 不缩放会把控制条挤出面板可视区。scale 到 stage 宽度，等比缩小整体可见。
        const fitReplay = () => {
            try {
                const ifr = stage.querySelector('iframe');
                if (!ifr) return;
                const sw = stage.clientWidth || 600;
                const iw = ifr.offsetWidth || fb.viewport?.w || 1280;
                const ih = ifr.offsetHeight || fb.viewport?.h || 800;
                if (!iw || !ih) return;
                const scale = Math.min(1, sw / iw);
                ifr.style.transform = 'scale(' + scale + ')';
                ifr.style.transformOrigin = 'top left';
                stage.style.height = Math.round(ih * scale) + 10 + 'px';
            } catch (e) { /* ignore */ }
        };
        // rrweb 异步插入 iframe，布局就绪需要等待：有尺寸前每 120ms 重试（最多 ~4s）
        let fitTries = 0;
        const fitWhenReady = () => {
            if (pane.__rpFitDone) return;
            const ifr = stage.querySelector('iframe');
            if (!ifr || !ifr.offsetWidth) {
                if (++fitTries < 60) setTimeout(fitWhenReady, 200);
                return;
            }
            fitReplay();
            pane.__rpFitDone = !!(stage.style.height);
        };
        fitWhenReady();
        // 兜底：iframe 迟到时（懒加载/慢网），点击回放 tab 与播放时再试
        pane.addEventListener('click', () => { if (!pane.__rpFitDone) fitWhenReady(); });
        const playBtn = pane.querySelector('.fd-rp-play');
        const seek = pane.querySelector('.fd-rp-seek');
        const timeEl = pane.querySelector('.fd-rp-time');
        const speedSel = pane.querySelector('.fd-rp-speed');
        // 状态挂 DOM（跨作用域可靠）：play/pause/finish 只改 pane.__rpPlaying
        pane.__rpPlaying = false;
        const setPlaying = (p) => {
            pane.__rpPlaying = p;
            playBtn.textContent = p ? '⏸ 暂停' : '▶ 播放';
        };
        // 回放画面圈选元素红框标注（rect 百分比 → wrapper 内 absolute 自动跟随缩放）
        try {
            const wrap = pane.querySelector('.replayer-wrapper');
            const list = fb.pickedElements && fb.pickedElements.length ? fb.pickedElements
              : (fb.pickedElement ? [fb.pickedElement] : []);
            list.forEach((p, i) => {
                if (!p.rect || !p.rect.w) return;
                const box = document.createElement('div');
                box.style.cssText = 'position:absolute;pointer-events:none;z-index:50;' +
                  'left:' + (p.rect.x || '0%') + ';top:' + (p.rect.y || '0%') + ';' +
                  'width:' + (p.rect.w || '5%') + ';height:' + (p.rect.h || '3%') + ';' +
                  'border:2px solid #d92d20;border-radius:3px;box-sizing:border-box;';
                const tag = document.createElement('div');
                tag.style.cssText = 'position:absolute;top:-16px;left:-1px;background:#d92d20;color:#fff;' +
                  'font:bold 11px/16px sans-serif;padding:0 5px;border-radius:3px;white-space:nowrap;';
                tag.textContent = '🎯' + (i + 1) + ' ' + (p.tag || '');
                box.appendChild(tag);
                wrap.appendChild(box);
            });
        } catch (e) { /* ignore */ }
        playBtn.addEventListener('click', () => {
            if (pane.__rpPlaying) {
                try { replayer.pause(); } catch (e) {}
                setPlaying(false);
            } else {
                // 已播到尾部（或尚未开始）→ 从头重播；中途 → 续播
                let at = 0;
                try { at = typeof replayer.getCurrentTime === 'function' ? replayer.getCurrentTime() : 0; } catch (e) {}
                const span = Math.max(1, (pane.__rpLastMs || 0) - (pane.__rpFirstMs || 0));
                const restart = at >= span - 40 || at <= 0;
                try { replayer.play(restart ? 0 : undefined); } catch (e) {
                    try { replayer.play(0); } catch (e2) {}
                }
                setPlaying(true);
                // 关键时序：rrweb rebuild 完成后再缩放——zoom 在 rebuild 前设置会破坏其内部测量
                setTimeout(() => refitReplayZoom(cardEl), 600);
                setTimeout(() => refitReplayZoom(cardEl), 1500);
            }
        });
        seek.addEventListener('change', () => { try { replayer.play(Number(seek.value) === 0 ? 0 : undefined); } catch (e) {} });
        replayer.on('finish', () => setPlaying(false));
        // 进度时间：全局唯一 tick（rrweb 2.x 用 getCurrentTime）
        if (window.__fbReplayTick) clearInterval(window.__fbReplayTick);
        window.__fbReplayTick = setInterval(() => {
            const p = document.querySelector('[data-pane="replay"]');
            if (!p || !p.isConnected) { clearInterval(window.__fbReplayTick); return; }
            const rp = p.__replayer;
            if (!rp) return;
            if (p.__rpPlaying !== true) return;
            const total = Math.max(1, (p.__rpLastMs || 0) - (p.__rpFirstMs || 0));
            const t = typeof rp.getCurrentTime === 'function' ? (rp.getCurrentTime() || 0) : 0;
            const timeEl = p.querySelector('.fd-rp-time');
            if (timeEl) timeEl.textContent = (Math.min(t, total) / 1000).toFixed(1) + 's';
            if (typeof p.__rpTraceTick === 'function') p.__rpTraceTick();   // 轨迹线随播放生长
        }, 400);
        speedSel.addEventListener('change', () => { try { replayer.setSpeed(Number(speedSel.value)); } catch (e) {} });
    } catch (e) {
        status.textContent = '回放不可用：' + (e.message || '加载失败');
    }
}

function loadRrwebForAdmin() {
    return new Promise((resolve, reject) => {
        if (window.rrweb) return resolve();
        // rrweb 官方样式表（.replayer-wrapper 布局必需，缺了会错位/空白）
        const link = document.createElement('link');
        link.rel = 'stylesheet';
        link.href = '/widget-sdk/vendor/rrweb/style.css';
        document.head.appendChild(link);
        const s = document.createElement('script');
        s.src = '/widget-sdk/vendor/rrweb/rrweb.umd.min.js';
        s.onload = resolve;
        s.onerror = () => reject(new Error('rrweb 加载失败'));
        document.head.appendChild(s);
    });
}

// ---- 🌐 网络诊断面板 ----
function renderNetPane(net) {
    const rows = net.map(r => `
        <div class="wf-ev ${Number(r.status) >= 400 || Number(r.status) === 0 ? 'wf-ev-err' : ''}">
            <span class="fd-net-line">
                <b>${escapeHtml(r.method || 'GET')}</b> ${escapeHtml(truncate(r.url, 90))}
                → <b>${Number(r.status) || 0}</b>（${Number(r.durationMs) || 0}ms）
            </span>
            ${r.reqSnippet ? `<div class="wf-snippet">REQ: ${escapeHtml(truncate(r.reqSnippet, 300))}</div>` : ''}
            ${r.respSnippet ? `<div class="wf-snippet">RESP: ${escapeHtml(truncate(r.respSnippet, 300))}</div>` : ''}
        </div>`).join('');
    return `<div class="fd-pane-inner"><div class="wf-ev-list" style="max-height:420px">${rows}</div>
        <div style="font-size:11px;color:#86909c;margin-top:6px">请求/响应体仅测试级采集，敏感字段已掩码</div></div>`;
}

// ---- 💾 存储快照面板 ----
function renderStoragePane(storage, rrwebDiag) {
    const rr = rrwebDiag || null;
    const block = (title, obj) => {
        const keys = Object.keys(obj || {});
        const rows = keys.length
            ? keys.map(k => `<div class="fd-st-kv"><code class="fd-st-k">${escapeHtml(truncate(k, 40))}</code><span>${escapeHtml(truncate(obj[k] === '***' ? '***（敏感掩码）' : obj[k], 100))}</span></div>`).join('')
            : '<div style="color:#86909c;font-size:12px">空</div>';
        return `<div class="fd-st-block"><div class="wf-section-title" style="margin-top:6px">${title}（${keys.length}）</div>${rows}</div>`;
    };
    const rrBlock = rr ? `<div class="fd-rec-warning${rr.error ? '' : ' fd-rec-ok'}">🎬 录制引擎自诊断：${rr.error ? '加载/启动失败 — ' + escapeHtml(rr.error) : '正常（' + (rr.segments || 0) + ' 段）'}</div>` : '';
    return `<div class="fd-pane-inner">
        ${rrBlock}
        ${block('📦 localStorage', storage.local)}
        ${block('📦 sessionStorage', storage.session)}
        ${block('🍪 cookie', storage.cookie)}
        ${Array.isArray(storage.indexedDB) && storage.indexedDB.length ? `<div class="wf-section-title" style="margin-top:6px">🗃️ IndexedDB 库</div><div style="font-size:12px">${escapeHtml(storage.indexedDB.join('、'))}</div>` : ''}
    </div>`;
}

// ---- 🖥️ 宿主后端诊断面板 ----
function renderHostPane(rows) {
    const line = r => `
        <div class="wf-ev ${String(r.level).toUpperCase() === 'ERROR' ? 'wf-ev-err' : ''}">
            <span class="wf-ev-t">${escapeHtml((r.ts || '').slice(11, 19))}</span>
            <span class="wf-ev-icon">${r.kind === 'cache' ? '🗃️' : '📝'}</span>
            <span class="wf-ev-desc"><b>[${escapeHtml(r.level || r.kind)}]</b> ${escapeHtml(r.source || '')} ${escapeHtml(truncate(r.message || '', 200))}
            ${r.data ? `<div class="wf-snippet">${escapeHtml(JSON.stringify(r.data).slice(0, 200))}</div>` : ''}</span>
        </div>`;
    return `<div class="fd-pane-inner"><div class="wf-ev-list" style="max-height:420px">${rows.map(line).join('')}</div>
        <div style="font-size:11px;color:#86909c;margin-top:6px">来自宿主系统后端钩子（按 X-FB-Trace 关联）</div></div>`;
}
