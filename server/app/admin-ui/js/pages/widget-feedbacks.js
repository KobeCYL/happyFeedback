// Widget Feedbacks - 反馈插件管理页（列表 + 轨迹查看器 + 高频榜 + 项目管理）
// 模块版本统一走 index.html 的 import map（#api/#ui/#page-*），本文件不再手写 ?v=
import { api } from '#api';

let currentPage = 1;
const pageSize = 20;
let cachedProjects = [];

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

export async function renderWidgetFeedbacks(container) {
    container.innerHTML = `
    <div class="card">
        <div class="filter-bar">
            <select id="wfFilterProject" class="form-input"><option value="">全部项目</option></select>
            <select id="wfFilterStatus" class="form-input">
                <option value="">全部状态</option>
                <option value="pending_fix">待修复</option>
                <option value="fixing">修复中</option>
                <option value="fixed">修复完</option>
                <option value="accepted">验收完</option>
                <option value="wontfix">不修复</option>
                <option value="spam">垃圾</option>
            </select>
            <select id="wfFilterType" class="form-input">
                <option value="">全部类型</option>
                <option value="bug">Bug</option>
                <option value="experience">体验</option>
                <option value="suggestion">建议</option>
                <option value="question">咨询</option>
                <option value="other">其他</option>
            </select>
            <select id="wfFilterRole" class="form-input">
                <option value="">全部角色</option>
                <option value="user">👤 用户</option>
                <option value="pm">🧭 产品</option>
                <option value="tester">🧪 测试</option>
            </select>
            <input id="wfFilterKeyword" class="form-input" placeholder="搜内容关键词" style="width:170px">
            <button class="btn btn-primary btn-sm" id="wfFilterBtn">查询</button>
            <button class="btn btn-secondary btn-sm" id="wfStatsBtn">📊 高频榜</button>
            <button class="btn btn-secondary btn-sm" id="wfProjectsBtn">⚙️ 项目管理</button>
        </div>
        <div class="table-wrap">
            <table>
                <thead>
                    <tr>
                        <th style="width:40px">#</th>
                        <th>时间</th>
                        <th>项目</th>
                        <th>角色</th>
                        <th>类型</th>
                        <th>优先级</th>
                        <th>内容</th>
                        <th>用户</th>
                        <th>页面</th>
                        <th>积分</th>
                        <th>状态</th>
                        <th style="width:70px">操作</th>
                    </tr>
                </thead>
                <tbody id="wfBody">
                    <tr><td colspan="12" class="loading"><div class="spinner"></div></td></tr>
                </tbody>
            </table>
        </div>
        <div id="wfPagination" class="pagination"></div>
    </div>`;

    document.getElementById('wfFilterBtn').addEventListener('click', () => { currentPage = 1; loadList(); });
    document.getElementById('wfStatsBtn').addEventListener('click', showStatsModal);
    document.getElementById('wfProjectsBtn').addEventListener('click', showProjectsModal);
    document.getElementById('wfFilterKeyword').addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { currentPage = 1; loadList(); }
    });

    await loadProjectOptions();
    loadList();
}

async function loadProjectOptions() {
    const select = document.getElementById('wfFilterProject');
    try {
        const res = await api.getWidgetProjects();
        cachedProjects = res.data?.list || [];
        select.innerHTML = '<option value="">全部项目</option>' + cachedProjects
            .map(p => `<option value="${escapeHtml(p.projectKey)}">${escapeHtml(p.name)}（${escapeHtml(p.projectKey)}）</option>`)
            .join('');
    } catch (e) {
        select.innerHTML = '<option value="">加载失败</option>';
    }
}

async function loadList() {
    const tbody = document.getElementById('wfBody');
    const params = new URLSearchParams();
    params.set('page', currentPage);
    params.set('page_size', pageSize);
    const projectKey = document.getElementById('wfFilterProject').value;
    const status = document.getElementById('wfFilterStatus').value;
    const type = document.getElementById('wfFilterType').value;
    const role = document.getElementById('wfFilterRole').value;
    const keyword = document.getElementById('wfFilterKeyword').value.trim();
    if (projectKey) params.set('project_key', projectKey);
    if (status) params.set('status', status);
    if (type) params.set('problem_type', type);
    if (role) params.set('reporter_role', role);
    if (keyword) params.set('keyword', keyword);

    tbody.innerHTML = '<tr><td colspan="12" class="loading"><div class="spinner"></div></td></tr>';
    try {
        const res = await api.getWidgetFeedbacks(params.toString());
        const { total, list } = res.data;
        if (!list.length) {
            tbody.innerHTML = '<tr><td colspan="12" style="text-align:center;color:#86909c;padding:30px">暂无反馈记录</td></tr>';
        } else {
            tbody.innerHTML = list.map((f, i) => `
                <tr>
                    <td>${(currentPage - 1) * pageSize + i + 1}</td>
                    <td>${escapeHtml((f.createDate || '').replace('T', ' '))}</td>
                    <td><strong>${escapeHtml(f.projectName || f.projectKey || '-')}</strong></td>
                    <td><span class="badge ${ROLE_BADGE[f.reporterRole]?.[0] || 'badge-gray'}">${ROLE_BADGE[f.reporterRole]?.[1] || '用户'}</span></td>
                    <td>${PROBLEM_TYPE_LABELS[f.problemType] || f.problemType}${pickedList(f).length ? ' 🎯' + (pickedList(f).length > 1 ? '×' + pickedList(f).length : '') : ''}</td>
                    <td><span class="badge ${f.priority === 'P1' ? 'badge-red' : f.priority === 'P2' ? 'badge-yellow' : 'badge-gray'}">${f.priority}${f.hot ? ' 🔥' : ''}</span></td>
                    <td title="${escapeHtml(f.content)}">${truncate(f.content, 36)}</td>
                    <td>${escapeHtml(f.hostUserId || '-')}${f.contact ? `<div style="font-size:11px;color:#86909c">${escapeHtml(f.contact)}</div>` : ''}</td>
                    <td title="${escapeHtml(f.pageUrl || '')}">${truncate(f.pageUrl || '-', 24)}</td>
                    <td>${f.rewardPoints > 0 ? `+${f.rewardPoints}` : '-'}</td>
                    <td><span class="badge ${STATUS_BADGE[f.status] || 'badge-gray'}">${STATUS_LABELS[f.status] || f.status}</span></td>
                    <td><button class="btn btn-secondary btn-sm" data-id="${f.id}">详情</button></td>
                </tr>`).join('');
            tbody.querySelectorAll('button[data-id]').forEach(b =>
                b.addEventListener('click', () => showDetailModal(b.dataset.id)));
            renderPagination(total);
        }
    } catch (e) {
        tbody.innerHTML = `<tr><td colspan="12" style="color:#f53f3f;padding:20px">加载失败：${escapeHtml(e.message)}</td></tr>`;
    }
}

function renderPagination(total) {
    const box = document.getElementById('wfPagination');
    const totalPages = Math.max(1, Math.ceil(total / pageSize));
    box.innerHTML = `
        <button class="btn btn-secondary btn-sm" ${currentPage <= 1 ? 'disabled' : ''} id="wfPrev">上一页</button>
        <span style="margin:0 10px">第 ${currentPage} / ${totalPages} 页（共 ${total} 条）</span>
        <button class="btn btn-secondary btn-sm" ${currentPage >= totalPages ? 'disabled' : ''} id="wfNext">下一页</button>`;
    document.getElementById('wfPrev')?.addEventListener('click', () => { if (currentPage > 1) { currentPage--; loadList(); } });
    document.getElementById('wfNext')?.addEventListener('click', () => { if (currentPage < totalPages) { currentPage++; loadList(); } });
}

// ============ 详情弹窗（含轨迹查看器） ============

async function showDetailModal(id) {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
    <div class="modal-card wf-detail-card">
        <div class="modal-header"><h3>反馈详情</h3><button class="modal-close">&times;</button></div>
        <div class="modal-body"><div class="loading"><div class="spinner"></div></div></div>
    </div>`;
    document.body.appendChild(overlay);
    const close = () => document.body.removeChild(overlay);
    overlay.querySelector('.modal-close').addEventListener('click', close);

    let fb;
    try {
        const res = await api.getWidgetFeedback(id);
        fb = res.data;
    } catch (e) {
        overlay.querySelector('.modal-body').innerHTML = `<p style="color:#f53f3f">加载失败：${escapeHtml(e.message)}</p>`;
        return;
    }

    const body = overlay.querySelector('.modal-body');
    body.innerHTML = `
        <div class="wf-meta">
            <div><span class="wf-meta-k">项目</span>${escapeHtml(fb.projectKey || fb.projectId)}</div>
            <div><span class="wf-meta-k">角色</span><span class="badge ${ROLE_BADGE[fb.reporterRole]?.[0] || 'badge-blue'}">${ROLE_BADGE[fb.reporterRole]?.[1] || '👤 用户'}</span></div>
            <div><span class="wf-meta-k">类型</span>${PROBLEM_TYPE_LABELS[fb.problemType] || fb.problemType}</div>
            <div><span class="wf-meta-k">优先级</span><span class="badge ${fb.priority === 'P1' ? 'badge-red' : 'badge-gray'}">${fb.priority}${fb.hot ? ' 🔥高频' : ''}</span></div>
            <div><span class="wf-meta-k">用户</span>${escapeHtml(fb.hostUserId || '未绑定')}</div>
            <div><span class="wf-meta-k">联系</span>${escapeHtml(fb.contact || '-')}</div>
            <div><span class="wf-meta-k">页面</span>${escapeHtml(fb.pageUrl || '-')}</div>
            <div><span class="wf-meta-k">时间</span>${escapeHtml((fb.createDate || '').replace('T', ' '))}</div>
            <div><span class="wf-meta-k">积分</span>${fb.rewardPoints > 0 ? '+' + fb.rewardPoints : '未发放'}</div>
            <div><span class="wf-meta-k">窗口</span>${fb.viewport?.w ? fb.viewport.w + '×' + fb.viewport.h : '-'}</div>
        </div>
        <div class="wf-content">${escapeHtml(fb.content)}</div>
        ${pickedList(fb).map((el, i) => renderElementCard(el, i, pickedList(fb).length)).join('')}
        ${fb.answerText ? `<div class="wf-answer"><b>RAGFlow 回答：</b>${escapeHtml(fb.answerText)}</div>` : ''}
        ${fb.hasScreenshot ? `<div class="wf-section-title">📸 页面截图（提交瞬间）</div><div id="wfShotBox" style="text-align:center;background:#f2f3f5;border-radius:8px;padding:8px"><span style="color:#86909c;font-size:12px">截图加载中…</span></div>` : ''}
        <div class="wf-section-title">🖱️ 操作轨迹（${fb.trajectory?.events?.length || 0} 条 / 最近 ${Math.round((fb.trajectory?.capturedWindowMs || 0) / 1000)}s）</div>
        <div class="wf-trajectory"></div>
        <div class="wf-section-title">📜 会话行为流（${fb.behaviorEvents?.length || 0} 条 / 用户此前的完整操作历史）</div>
        <div class="wf-behavior"></div>
        <div class="wf-section-title">💰 奖励通知</div>
        <div class="wf-rewards"></div>
        <div class="wf-section-title">✅ 处理</div>
        <div class="wf-actions">
            <textarea class="form-input wf-note" rows="2" placeholder="处理说明（回写留痕）">${escapeHtml(fb.adminNote || '')}</textarea>
            <div style="display:flex;gap:8px;margin-top:8px;flex-wrap:wrap">
                <button class="btn btn-secondary btn-sm wf-set" data-status="fixing">开始修复</button>
                <button class="btn btn-primary btn-sm wf-set" data-status="fixed">标记修复完</button>
                <button class="btn btn-secondary btn-sm wf-set" data-status="accepted">验收完成</button>
                <button class="btn btn-secondary btn-sm wf-set" data-status="wontfix">不修复</button>
                <button class="btn btn-secondary btn-sm wf-set" data-status="spam">标记垃圾</button>
                ${fb.priority !== 'P1' ? '<button class="btn btn-secondary btn-sm" id="wfP1">升至 P1</button>' : ''}
            </div>
            <div class="wf-save-msg" style="color:#059669;font-size:12px;margin-top:6px;display:none">已保存</div>
        </div>`;

    body.querySelector('.wf-trajectory').innerHTML = renderTrajectory(fb);
    bindClickMapToggle(body);
    renderRewardEvents(body, fb);
    bindStatusActions(body, fb, () => { close(); loadList(); });
    renderBehavior(body, fb);
    renderScreenshot(body, fb.id, fb.hasScreenshot);
}

function renderBehavior(body, fb) {
    const box = body.querySelector('.wf-behavior');
    if (!box) return;
    const evs = fb.behaviorEvents || [];
    if (!evs.length) {
        box.innerHTML = '<div style="color:#86909c;font-size:13px">无会话行为流（未开启 behavior_enabled 或该会话无上报）</div>';
        return;
    }
    const icons = { pageview: '📄', click: '🖱️', api: '🌐', js_error: '❌', console_error: '💥' };
    // 默认折叠只展示最近 12 条，点展开看全部（AI/人工复现完整历史）
    const shown = evs.slice(-12);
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
        return `<div class="wf-ev ${isErr ? 'wf-ev-err' : ''}"><span class="wf-ev-t">${escapeHtml((ev.t || '').replace('T', ' ').slice(5))}</span><span class="wf-ev-icon">${icons[ev.type] || '•'}</span><span class="wf-ev-desc">${desc}</span></div>`;
    };
    box.innerHTML = `
        <div class="wf-ev-list" style="max-height:220px">${shown.map(line).join('')}</div>
        ${evs.length > shown.length ? `<button class="btn btn-secondary btn-sm wf-behavior-more" style="margin-top:8px">展开全部 ${evs.length} 条</button>` : ''}`;
    box.querySelector('.wf-behavior-more')?.addEventListener('click', () => {
        box.querySelector('.wf-ev-list').innerHTML = evs.map(line).join('');
    });
}

function renderScreenshot(body, fbId, has) {
    const box = body.querySelector('#wfShotBox');
    if (!box || !has) return;
    // 截图 dataURL 较大，按需加载（点开详情才拉）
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
    if (!events.length) return '<div style="color:#86909c;font-size:13px">无轨迹数据</div>';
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
        <div class="wf-ev-list">${lines}</div>
        ${renderClickMap(fb, events)}
        <div class="wf-cm-toggle"><button class="btn btn-secondary btn-sm" id="wfCmBtn">🗺️ 收起/展开点击位置图</button></div>
        <div class="wf-clickmaps" style="display:none"></div>`;
}

function safePercent(v) {
    // 位置值只放行 "12.3%" 格式（服务端已校验，这里双保险防 CSS 注入）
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

function bindClickMapToggle(body) {
    const btn = body.querySelector('#wfCmBtn');
    const map = body.querySelector('.wf-clickmaps');
    const inline = body.querySelector('.wf-clickmaps-inline');
    if (!btn || !map) return;
    // 点击位置图默认放在轨迹列表之后（inline），toggle 只是折叠
    btn.addEventListener('click', () => {
        if (inline) inline.style.display = inline.style.display === 'none' ? '' : 'none';
    });
}

function renderRewardEvents(body, fb) {
    const box = body.querySelector('.wf-rewards');
    const evs = fb.rewardEvents || [];
    if (!evs.length) {
        box.innerHTML = '<div style="color:#86909c;font-size:13px">无发奖通知（未配置回调或未满足发放条件）</div>';
        return;
    }
    const badge = { success: 'badge-green', failed: 'badge-red', pending: 'badge-yellow' };
    box.innerHTML = evs.map(ev => `
        <div class="wf-reward-item">
            <span class="badge ${badge[ev.status] || 'badge-gray'}">${ev.status}</span>
            <code style="font-size:11px">${escapeHtml(ev.eventId)}</code>
            <span style="font-size:12px;color:#86909c">尝试 ${ev.attempts} 次 ${ev.lastError ? '· ' + escapeHtml(truncate(ev.lastError, 60)) : ''}</span>
            ${ev.status !== 'success' ? `<button class="btn btn-secondary btn-sm wf-resend" data-id="${fb.id}">重投</button>` : ''}
        </div>`).join('');
    box.querySelectorAll('.wf-resend').forEach(b => b.addEventListener('click', async () => {
        try {
            await api.resendWidgetReward(b.dataset.id);
            alert('已发起重投，稍后刷新查看状态');
        } catch (e) { alert('重投失败：' + e.message); }
    }));
}

function bindStatusActions(body, fb, onSaved) {
    body.querySelectorAll('.wf-set').forEach(b => b.addEventListener('click', async () => {
        const note = body.querySelector('.wf-note').value.trim();
        try {
            await api.patchWidgetFeedback(fb.id, { status: b.dataset.status, adminNote: note || undefined });
            body.querySelector('.wf-save-msg').style.display = 'block';
            setTimeout(onSaved, 500);
        } catch (e) { alert('保存失败：' + e.message); }
    }));
    const p1 = body.querySelector('#wfP1');
    p1?.addEventListener('click', async () => {
        const note = body.querySelector('.wf-note').value.trim();
        try {
            await api.patchWidgetFeedback(fb.id, { priority: 'P1', adminNote: note || undefined });
            setTimeout(onSaved, 400);
        } catch (e) { alert('保存失败：' + e.message); }
    });
}

// ============ 高频榜弹窗 ============

async function showStatsModal() {
    const projectKey = document.getElementById('wfFilterProject').value;
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
    <div class="modal-card wf-stats-card">
        <div class="modal-header"><h3>高频问题榜（近7天${projectKey ? ' · ' + escapeHtml(projectKey) : ''}）</h3><button class="modal-close">&times;</button></div>
        <div class="modal-body"><div class="loading"><div class="spinner"></div></div></div>
    </div>`;
    document.body.appendChild(overlay);
    overlay.querySelector('.modal-close').addEventListener('click', () => document.body.removeChild(overlay));
    try {
        const params = new URLSearchParams({ days: 7 });
        if (projectKey) params.set('project_key', projectKey);
        const res = await api.getWidgetStats(params.toString());
        const s = res.data;
        const typeChips = Object.entries(s.byType || {}).map(([k, v]) =>
            `<span class="badge badge-blue">${PROBLEM_TYPE_LABELS[k] || k} × ${v}</span>`).join(' ');
        const prChips = Object.entries(s.byPriority || {}).sort().map(([k, v]) =>
            `<span class="badge ${k === 'P1' ? 'badge-red' : 'badge-gray'}">${k} × ${v}</span>`).join(' ');
        const issues = (s.topIssues || []).map((t, i) => `
            <tr>
                <td>${i + 1}</td>
                <td>${PROBLEM_TYPE_LABELS[t.problemType] || t.problemType}</td>
                <td title="${escapeHtml(t.pageUrl)}">${escapeHtml(t.pageUrl || '-')}</td>
                <td><b>${t.count}</b>${t.hot ? ' <span class="badge badge-red">hot</span>' : ''}</td>
                <td>${(t.priorities || []).join('/')}</td>
            </tr>`).join('');
        overlay.querySelector('.modal-body').innerHTML = `
            <div style="margin-bottom:10px"><b>类型分布：</b>${typeChips || '-'}</div>
            <div style="margin-bottom:14px"><b>优先级分布：</b>${prChips || '-'}</div>
            <div class="table-wrap"><table>
                <thead><tr><th>#</th><th>类型</th><th>页面</th><th>条数</th><th>优先级</th></tr></thead>
                <tbody>${issues || '<tr><td colspan="5" style="text-align:center;color:#86909c">暂无数据</td></tr>'}</tbody>
            </table></div>`;
    } catch (e) {
        overlay.querySelector('.modal-body').innerHTML = `<p style="color:#f53f3f">加载失败：${escapeHtml(e.message)}</p>`;
    }
}

// ============ 项目管理弹窗 ============

async function showProjectsModal() {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    overlay.innerHTML = `
    <div class="modal-card wf-projects-card">
        <div class="modal-header">
            <h3>反馈插件 · 项目管理</h3>
            <div><button class="btn btn-primary btn-sm" id="wfAddProject">＋ 新建项目</button>
            <button class="modal-close" style="margin-left:10px">&times;</button></div>
        </div>
        <div class="modal-body"><div class="loading"><div class="spinner"></div></div></div>
    </div>`;
    document.body.appendChild(overlay);
    const close = () => document.body.removeChild(overlay);
    overlay.querySelector('.modal-close').addEventListener('click', close);
    overlay.querySelector('#wfAddProject').addEventListener('click', () => showProjectForm(overlay, null));

    try {
        const res = await api.getWidgetProjects();
        const list = res.data?.list || [];
        const body = overlay.querySelector('.modal-body');
        if (!list.length) {
            body.innerHTML = '<p style="color:#86909c">还没有项目，点右上角「新建项目」创建第一个。</p>';
            return;
        }
        body.innerHTML = `<div class="table-wrap"><table>
            <thead><tr><th>项目</th><th>project_key</th><th>积分/条</th><th>需绑定用户</th><th>回调</th><th>RAGFlow</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>${list.map(p => `
                <tr>
                    <td><b>${escapeHtml(p.name)}</b><div style="font-size:11px;color:#86909c">${(p.allowedOrigins || []).join('<br>')}</div></td>
                    <td><code>${escapeHtml(p.projectKey)}</code><div style="font-size:11px;color:#86909c" title="${escapeHtml(p.rewardCallbackSecret || '')}">secret: ${escapeHtml(truncate(p.rewardCallbackSecret || '-', 14))}…</div></td>
                    <td>${p.rewardPointsPerFeedback}</td>
                    <td>${p.rewardRequiresUser ? '✅' : '否'}</td>
                    <td>${p.rewardCallbackUrl ? '✅' : '-'}</td>
                    <td>${p.ragflowChatId ? '✅' : '-'}</td>
                    <td>${p.enabled ? '<span class="badge badge-green">启用</span>' : '<span class="badge badge-gray">停用</span>'}</td>
                    <td><button class="btn btn-secondary btn-sm wf-edit" data-key="${escapeHtml(p.projectKey)}">编辑</button></td>
                </tr>`).join('')}</tbody></table></div>`;
        body.querySelectorAll('.wf-edit').forEach(b => b.addEventListener('click', () => {
            showProjectForm(overlay, list.find(p => p.projectKey === b.dataset.key));
        }));
    } catch (e) {
        overlay.querySelector('.modal-body').innerHTML = `<p style="color:#f53f3f">加载失败：${escapeHtml(e.message)}</p>`;
    }
}

function showProjectForm(parentOverlay, project) {
    const isEdit = !!project;
    const formOverlay = document.createElement('div');
    formOverlay.className = 'modal-overlay';
    formOverlay.style.zIndex = 300;
    formOverlay.innerHTML = `
    <div class="modal-card wf-project-form-card">
        <div class="modal-header"><h3>${isEdit ? '编辑项目' : '新建项目'}</h3><button class="modal-close">&times;</button></div>
        <div class="modal-body">
            <div class="form-item"><label>项目名称 *</label><input class="form-input" id="wpName" value="${escapeHtml(project?.name || '')}"></div>
            <div class="form-item"><label>project_key（SDK data-project-key）${isEdit ? '' : ' * 留空按名称自动生成'}</label>
                <input class="form-input" id="wpKey" value="${escapeHtml(project?.projectKey || '')}" ${isEdit ? '' : 'placeholder="如 offerkiller"'}></div>
            <div class="form-item"><label>来源白名单（每行一个 origin，留空=不限制）</label>
                <textarea class="form-input" id="wpOrigins" rows="3">${escapeHtml((project?.allowedOrigins || []).join('\n'))}</textarea></div>
            <div class="form-item"><label>每条反馈奖励积分</label><input class="form-input" id="wpPoints" type="number" value="${project?.rewardPointsPerFeedback ?? 10}"></div>
            <div class="form-item"><label><input type="checkbox" id="wpRequiresUser" ${project?.rewardRequiresUser !== false ? 'checked' : ''}> 必须绑定用户ID才发积分（保证两边账本可对账）</label></div>
            <div class="form-item"><label>收奖回调地址（目标系统接口，选填）</label>
                <input class="form-input" id="wpCallback" value="${escapeHtml(project?.rewardCallbackUrl || '')}" placeholder="https://t.offerkiller.new123.vip:8443/api/rewards/callback"></div>
            <div class="form-item"><label>验签密钥 secret（留空自动生成）</label>
                <input class="form-input" id="wpSecret" value="${escapeHtml(project?.rewardCallbackSecret || '')}"></div>
            <div class="form-item"><label>RAGFlow 问答助手 chat_id（选填，「咨询」类自动回答）</label>
                <input class="form-input" id="wpRagflow" value="${escapeHtml(project?.ragflowChatId || '')}"></div>
            <div class="form-item"><label><input type="checkbox" id="wpEnabled" ${project?.enabled !== false ? 'checked' : ''}> 启用</label></div>
            <div class="form-item"><label>备注</label><input class="form-input" id="wpRemark" value="${escapeHtml(project?.remark || '')}"></div>
        </div>
        <div class="modal-footer"><button class="btn btn-secondary" id="wpCancel">取消</button><button class="btn btn-primary" id="wpSave">保存</button></div>
    </div>`;
    document.body.appendChild(formOverlay);
    const close = () => document.body.removeChild(formOverlay);
    formOverlay.querySelector('.modal-close').addEventListener('click', close);
    formOverlay.querySelector('#wpCancel').addEventListener('click', close);
    formOverlay.querySelector('#wpSave').addEventListener('click', async () => {
        const data = {
            name: formOverlay.querySelector('#wpName').value.trim(),
            projectKey: formOverlay.querySelector('#wpKey').value.trim(),
            allowedOrigins: formOverlay.querySelector('#wpOrigins').value.split('\n').map(s => s.trim()).filter(Boolean),
            rewardPointsPerFeedback: parseInt(formOverlay.querySelector('#wpPoints').value, 10) || 0,
            rewardRequiresUser: formOverlay.querySelector('#wpRequiresUser').checked,
            rewardCallbackUrl: formOverlay.querySelector('#wpCallback').value.trim(),
            rewardCallbackSecret: formOverlay.querySelector('#wpSecret').value.trim() || null,
            ragflowChatId: formOverlay.querySelector('#wpRagflow').value.trim(),
            enabled: formOverlay.querySelector('#wpEnabled').checked,
            remark: formOverlay.querySelector('#wpRemark').value.trim(),
        };
        if (!data.name) { alert('请填写项目名称'); return; }
        try {
            if (isEdit) await api.updateWidgetProject(project.id, data);
            else await api.createWidgetProject(data);
            close();
            document.body.removeChild(parentOverlay);
            await loadProjectOptions();
            loadList();
        } catch (e) { alert('保存失败：' + e.message); }
    });
}

// ---- utils ----
function safePercentStyle(v, fallback) {
    return typeof v === 'string' && /^\d{1,3}(\.\d{1,2})?%$/.test(v) ? v : fallback;
}

function pickedList(fb) {
    // 新数据在 pickedElements 数组；旧数据回落单元素 pickedElement
    if (Array.isArray(fb.pickedElements) && fb.pickedElements.length) return fb.pickedElements;
    return fb.pickedElement ? [fb.pickedElement] : [];
}
function renderElementCard(el, idx = 0, total = 1) {
    const rect = el.rect || {};
    const inner = rect.w && rect.h ? `
        <div class="wf-elem-box">
            <div class="wf-elem-mark" style="left:${safePercentStyle(rect.x, '50%')};top:${safePercentStyle(rect.y, '50%')};width:${safePercentStyle(rect.w, '20%')};height:${safePercentStyle(rect.h, '10%')}"></div>
        </div>` : '';
    return `
    <div class="wf-section-title">🎯 圈选元素${total > 1 ? `（${idx + 1}/${total}）` : ''}</div>
    <div class="wf-element-card">
        <div class="wf-elem-desc"><b>&lt;${escapeHtml(el.tag || '元素')}&gt;</b> ${escapeHtml(el.text || '')}</div>
        <code class="wf-elem-selector">${escapeHtml(el.selector || '')}</code>
        ${inner}
    </div>`;
}
function truncate(s, n) {
    if (!s) return '';
    s = String(s);
    return s.length > n ? s.slice(0, n) + '…' : s;
}
