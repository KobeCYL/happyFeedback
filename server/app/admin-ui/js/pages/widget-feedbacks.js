// Widget Feedbacks - 反馈插件管理页（列表 + 高频榜 + 项目管理）；详情在 #page-detail（双栏闭环版）
// 模块版本统一走 index.html 的 import map（#api/#ui/#page-*），本文件不再手写 ?v=
import { api } from '#api';
import { showDetailModal } from '#page-detail';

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
                b.addEventListener('click', () => showDetailModal(b.dataset.id, () => loadList())));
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
function pickedList(fb) {
    // 新数据在 pickedElements 数组；旧数据回落单元素 pickedElement
    if (Array.isArray(fb.pickedElements) && fb.pickedElements.length) return fb.pickedElements;
    return fb.pickedElement ? [fb.pickedElement] : [];
}
function truncate(s, n) {
    if (!s) return '';
    s = String(s);
    return s.length > n ? s.slice(0, n) + '…' : s;
}
