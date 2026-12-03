// dashboard.js — 项目看板：KPI 卡 / 状态漏斗 / 角色×类型矩阵（点格弹明细）/ 三关验收 / Top 反馈者 / 趋势
import { api } from '#api';
import { openModal, toast } from '#ui';
import { showDetailModal } from '#page-detail';

const PROBLEM_TYPE_LABELS = { bug: 'Bug', suggestion: '建议', experience: '体验', question: '咨询', other: '其他' };
const STATUS_LABELS = { pending_fix: '待修复', fixing: '修复中', fixed: '修复完', accepted: '验收完', wontfix: '不修复', spam: '垃圾' };
const STATUS_BADGE = { pending_fix: 'badge-yellow', fixing: 'badge-blue', fixed: 'badge-teal', accepted: 'badge-purple', wontfix: 'badge-gray', spam: 'badge-red' };
const ROLE_LABELS = { user: '👤 用户', pm: '🧭 产品', tester: '🧪 测试' };

function esc(s) { return window.escapeHtml(s); }

export async function renderDashboard(container) {
    container.innerHTML = `
    <div class="card">
        <div class="filter-bar">
            <select id="dashProject" class="form-input"><option value="">全部项目</option></select>
            <select id="dashDays" class="form-input">
                <option value="7">近 7 天</option>
                <option value="30" selected>近 30 天</option>
                <option value="90">近 90 天</option>
            </select>
            <button class="btn btn-primary btn-sm" id="dashRefresh">刷新</button>
        </div>
        <div id="dashBody"><div class="loading"><div class="spinner"></div></div></div>
    </div>`;

    const projSel = document.getElementById('dashProject');
    try {
        const res = await api.getWidgetProjects();
        projSel.innerHTML = '<option value="">全部项目</option>' +
            (res.data?.list || []).map(p => `<option value="${esc(p.projectKey)}">${esc(p.name)}（${esc(p.projectKey)}）</option>`).join('');
    } catch (e) { /* 非 admin 拉不到项目列表就只看全部 */ }

    document.getElementById('dashRefresh').addEventListener('click', load);
    projSel.addEventListener('change', load);
    document.getElementById('dashDays').addEventListener('change', load);
    load();

    async function load() {
        const body = document.getElementById('dashBody');
        body.innerHTML = '<div class="loading"><div class="spinner"></div></div>';
        const params = new URLSearchParams({ days: document.getElementById('dashDays').value });
        const pk = document.getElementById('dashProject').value;
        if (pk) params.set('project_key', pk);
        let d;
        try {
            d = (await api.request(`/widget/dashboard?${params.toString()}`)).data;
        } catch (e) {
            body.innerHTML = `<p style="color:#f53f3f">加载失败：${esc(e.message)}</p>`;
            return;
        }
        renderBody(body, d, pk, Number(params.get('days')));
    }
}

function renderBody(body, d, projectKey, days) {
    const funnelOrder = ['pending_fix', 'fixing', 'fixed', 'accepted', 'wontfix', 'spam'];
    const kpis = funnelOrder.map(s =>
        `<div class="stat-card"><div class="stat-info">
            <div class="stat-label">${STATUS_LABELS[s]}</div>
            <div class="stat-value">${d.byStatus[s] || 0}</div>
        </div></div>`).join('');

    const types = Object.keys(PROBLEM_TYPE_LABELS);
    const matrixRows = ['user', 'pm', 'tester'].map(role => {
        const cells = types.map(t => {
            const n = d.byRoleType?.[role]?.[t] || 0;
            return `<td><button class="fd-mx-cell ${n ? 'has' : ''}" data-role="${role}" data-type="${t}" ${n ? '' : 'disabled'}>${n}</button></td>`;
        }).join('');
        const subtotal = types.reduce((s, t) => s + (d.byRoleType?.[role]?.[t] || 0), 0);
        return `<tr><td class="fd-mx-role">${ROLE_LABELS[role]}</td>${cells}<td class="fd-mx-sum">${subtotal}</td></tr>`;
    }).join('');

    const gateRow = ['ai', 'dev', 'qa'].map(g => {
        const label = { ai: '🤖 AI', dev: '👨‍💻 开发', qa: '🧪 测试' }[g];
        const acc = d.acceptance?.[g] || {};
        const passed = acc.passed || 0, failed = acc.failed || 0, pending = acc.pending || 0;
        const total = passed + failed + pending;
        const pct = total ? Math.round(passed / total * 100) : 0;
        return `<div class="fd-gate-prog"><b>${label}</b>
            <div class="fd-prog-track"><div class="fd-prog-fill" style="width:${pct}%"></div></div>
            <span class="fd-prog-num">${passed}/${total} 通过 · ${pending} 待验收${failed ? ` · ${failed} 未过` : ''}</span></div>`;
    }).join('');

    const trendMax = Math.max(1, ...(d.daily || []).map(x => x.count));
    const trend = (d.daily || []).slice(-30).map(x =>
        `<div class="trend-item"><div class="trend-value">${x.count}</div>
         <div class="trend-bar-wrap"><div class="trend-bar" style="height:${Math.round(x.count / trendMax * 44)}px"></div></div>
         <div class="trend-date">${esc(x.date.slice(5))}</div></div>`).join('');

    const topRep = (d.topReporters || []).map((r, i) => `
        <div class="fd-rep-row"><span class="fd-rep-rank">${i + 1}</span>
            <code style="font-size:11px">${esc(truncate(r.key, 26))}</code>
            <span class="fd-rep-roles">${(r.roles || []).map(x => ROLE_LABELS[x] || x).join(' ')}</span>
            <button class="btn btn-secondary btn-sm fd-rep-btn" data-key="${esc(r.key)}">${r.count} 条</button></div>`).join('')
        || '<div style="color:#86909c;font-size:13px">暂无数据</div>';

    body.innerHTML = `
        <div class="stat-grid fd-kpi-grid">${kpis}</div>
        <div class="fd-sec"><div class="wf-section-title" style="margin-top:0">👥 反馈者 × 类型矩阵（点数字看明细）</div>
            <table class="fd-mx"><thead><tr><th></th>${types.map(t => `<th>${PROBLEM_TYPE_LABELS[t]}</th>`).join('')}<th>合计</th></tr></thead>
            <tbody>${matrixRows}</tbody></table></div>
        <div class="fd-sec"><div class="wf-section-title" style="margin-top:0">✅ 验收三关进度</div>${gateRow}</div>
        <div class="fd-sec-two">
            <div class="fd-sec"><div class="wf-section-title" style="margin-top:0">🏆 Top 反馈者</div>${topRep}</div>
            <div class="fd-sec"><div class="wf-section-title" style="margin-top:0">📈 按日趋势</div>
                <div class="trend-bars fd-trend">${trend || '<div style="color:#86909c;font-size:13px">暂无数据</div>'}</div></div>
        </div>`;

    // 矩阵/Top 反馈者点击 → 明细弹窗
    const openList = async (title, params) => {
        const { overlay, bodyEl, close } = openModal({ title, cardClass: 'wf-stats-card', body: '<div class="loading"><div class="spinner"></div></div>' });
        try {
            const res = await api.getWidgetFeedbacks(params);
            const rows = (res.data?.list || []).map((f, i) => `
                <tr><td>${i + 1}</td><td>${esc((f.createDate || '').slice(0, 16).replace('T', ' '))}</td>
                <td><span class="badge ${STATUS_BADGE[f.status] || 'badge-gray'}">${STATUS_LABELS[f.status] || f.status}</span></td>
                <td>${PROBLEM_TYPE_LABELS[f.problemType] || f.problemType}</td>
                <td>${ROLE_LABELS[f.reporterRole] || f.reporterRole || '-'}</td>
                <td title="${esc(f.content)}">${esc(truncate(f.content, 40))}</td>
                <td><button class="btn btn-secondary btn-sm fd-d-btn" data-id="${f.id}">详情</button></td></tr>`).join('');
            bodyEl.innerHTML = `<table class="fd-list"><thead><tr><th>#</th><th>时间</th><th>状态</th><th>类型</th><th>角色</th><th>内容</th><th></th></tr></thead>
                <tbody>${rows || '<tr><td colspan="7" style="text-align:center;color:#86909c;padding:20px">无记录</td></tr>'}</tbody></table>`;
            bodyEl.querySelectorAll('.fd-d-btn').forEach(b => b.addEventListener('click', () => showDetailModal(b.dataset.id, () => { close(); load(); })));
        } catch (e) { bodyEl.innerHTML = `<p style="color:#f53f3f">${esc(e.message)}</p>`; }
    };
    body.querySelectorAll('.fd-mx-cell').forEach(b => b.addEventListener('click', () => {
        const p = new URLSearchParams({ reporter_role: b.dataset.role, problem_type: b.dataset.type, page_size: 50, days });
        if (projectKey) p.set('project_key', projectKey);
        openList(`${ROLE_LABELS[b.dataset.role]} × ${PROBLEM_TYPE_LABELS[b.dataset.type]} 明细`, p.toString());
    }));
    body.querySelectorAll('.fd-rep-btn').forEach(b => b.addEventListener('click', () => {
        const p = new URLSearchParams({ host_user_id: b.dataset.key, page_size: 50, days });
        if (projectKey) p.set('project_key', projectKey);
        openList(`反馈者 ${truncate(b.dataset.key, 20)} 的反馈`, p.toString());
    }));
}

function truncate(s, n) {
    if (!s) return '';
    s = String(s);
    return s.length > n ? s.slice(0, n) + '…' : s;
}
