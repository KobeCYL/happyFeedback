// users.js — 后台成员账号管理（仅 admin 可见此页；服务端同样强校验）
import { api } from '#api';
import { openModal, toast } from '#ui';

const ROLE_LABELS = { admin: '🛡️ 管理员', pm: '🧭 产品', dev: '👨‍💻 开发', tester: '🧪 测试' };
const ROLE_BADGE = { admin: 'badge-red', pm: 'badge-yellow', dev: 'badge-blue', tester: 'badge-green' };

function esc(s) { return window.escapeHtml(s); }

export async function renderUsers(container) {
    container.innerHTML = `
    <div class="card">
        <div class="filter-bar">
            <span style="font-size:13px;color:#4e5969">成员账号（角色决定可做的验收动作；关联项目决定可见范围，留空=全部）</span>
            <button class="btn btn-primary btn-sm" id="uAddBtn" style="margin-left:auto">＋ 新建成员</button>
        </div>
        <div class="table-wrap">
            <table>
                <thead><tr><th>#</th><th>用户名</th><th>显示名</th><th>角色</th><th>关联项目</th><th>状态</th><th>最近登录</th><th style="width:190px">操作</th></tr></thead>
                <tbody id="uBody"><tr><td colspan="8" class="loading"><div class="spinner"></div></td></tr></tbody>
            </table>
        </div>
    </div>`;
    document.getElementById('uAddBtn').addEventListener('click', () => showForm(null));
    load();

    async function load() {
        const tbody = document.getElementById('uBody');
        try {
            const res = await api.request('/widget/users');
            const list = res.data?.list || [];
            let projects = [];
            try { projects = (await api.getWidgetProjects()).data?.list || []; } catch (e) { /* ignore */ }
            const pid2name = {}; projects.forEach(p => pid2name[p.id] = p.name || p.projectKey);
            if (!list.length) {
                tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;color:#86909c;padding:30px">还没有成员，点「＋ 新建成员」创建（登录走成员账号或 env 引导账号）</td></tr>';
                return;
            }
            tbody.innerHTML = list.map((u, i) => `
                <tr>
                    <td>${i + 1}</td>
                    <td><strong>${esc(u.username)}</strong></td>
                    <td>${esc(u.displayName || '-')}</td>
                    <td><span class="badge ${ROLE_BADGE[u.role] || 'badge-gray'}">${ROLE_LABELS[u.role] || u.role}</span></td>
                    <td>${u.projectIds?.length ? esc(u.projectIds.map(id => pid2name[id] || id.slice(0, 6)).join('、')) : '<span style="color:#86909c">全部项目</span>'}</td>
                    <td>${u.enabled ? '<span class="badge badge-green">启用</span>' : '<span class="badge badge-gray">停用</span>'}</td>
                    <td>${esc(u.lastLoginAt ? u.lastLoginAt.replace('T', ' ') : '-')}</td>
                    <td>
                        <button class="btn btn-secondary btn-sm u-edit" data-u='${esc(JSON.stringify(u))}'>编辑</button>
                        <button class="btn btn-secondary btn-sm u-toggle" data-id="${u.id}" data-to="${u.enabled ? 0 : 1}">${u.enabled ? '停用' : '启用'}</button>
                        <button class="btn btn-secondary btn-sm u-reset" data-id="${u.id}">重置密码</button>
                    </td>
                </tr>`).join('');
            tbody.querySelectorAll('.u-edit').forEach(b => b.addEventListener('click', () => showForm(JSON.parse(b.dataset.u))));
            tbody.querySelectorAll('.u-toggle').forEach(b => b.addEventListener('click', async () => {
                try {
                    const u = list.find(x => x.id === b.dataset.id);
                    await api.request(`/widget/users/${b.dataset.id}`, { method: 'PUT', body: JSON.stringify({ ...u, enabled: b.dataset.to === '1' }) });
                    toast(b.dataset.to === '1' ? '已启用' : '已停用', 'success');
                    load();
                } catch (e) { toast('操作失败：' + e.message, 'error'); }
            }));
            tbody.querySelectorAll('.u-reset').forEach(b => b.addEventListener('click', () => {
                const pwd = prompt('输入新密码（至少 6 位）');
                if (!pwd) return;
                const u = list.find(x => x.id === b.dataset.id);
                api.request(`/widget/users/${b.dataset.id}`, { method: 'PUT', body: JSON.stringify({ ...u, password: pwd }) })
                    .then(() => toast('密码已重置', 'success'))
                    .catch(e => toast('重置失败：' + e.message, 'error'));
            }));
        } catch (e) {
            tbody.innerHTML = `<tr><td colspan="8" style="color:#f53f3f;padding:20px">${esc(e.message)}</td></tr>`;
        }
    }

    function showForm(user) {
        let projectOpts = [];
        api.getWidgetProjects().then(res => {
            projectOpts = res.data?.list || [];
            render();
        }).catch(render);

        function render() {
            const sel = user?.projectIds || [];
            const { bodyEl, close } = openModal({
                title: user ? `编辑成员：${esc(user.username)}` : '新建成员',
                cardClass: 'wf-project-form-card',
                footer: '<button class="btn btn-secondary" id="uCancel">取消</button><button class="btn btn-primary" id="uSave">保存</button>',
            });
            bodyEl.innerHTML = `
                <div class="form-item"><label>登录名 *（创建后不可改）</label>
                    <input class="form-input" id="uUsername" value="${esc(user?.username || '')}" ${user ? 'disabled' : ''}></div>
                <div class="form-item"><label>${user ? '新密码（留空=不修改）' : '密码 *（≥6 位）'}</label>
                    <input class="form-input" id="uPwd" type="password"></div>
                <div class="form-item"><label>显示名</label>
                    <input class="form-input" id="uDisplay" value="${esc(user?.displayName || '')}"></div>
                <div class="form-item"><label>角色 *</label>
                    <select class="form-input" id="uRole">
                        ${Object.keys(ROLE_LABELS).map(r => `<option value="${r}" ${user?.role === r ? 'selected' : ''}>${ROLE_LABELS[r]}</option>`).join('')}
                    </select></div>
                <div class="form-item"><label>关联项目（按住 Ctrl 多选；不选=全部项目）</label>
                    <select class="form-input" id="uProjects" multiple size="4">
                        ${projectOpts.map(p => `<option value="${esc(p.id)}" ${sel.includes(p.id) ? 'selected' : ''}>${esc(p.name)}（${esc(p.projectKey)}）</option>`).join('')}
                    </select></div>
                <div class="form-item"><label>启用</label>
                    <select class="form-input" id="uEnabled"><option value="1" ${!user || user.enabled ? 'selected' : ''}>启用</option><option value="0" ${user && !user.enabled ? 'selected' : ''}>停用</option></select></div>`;
            document.getElementById('uCancel').addEventListener('click', close);
            document.getElementById('uSave').addEventListener('click', async () => {
                const selected = [...document.getElementById('uProjects').selectedOptions].map(o => o.value);
                const payload = {
                    username: document.getElementById('uUsername').value.trim(),
                    password: document.getElementById('uPwd').value || undefined,
                    displayName: document.getElementById('uDisplay').value.trim(),
                    role: document.getElementById('uRole').value,
                    projectIds: selected,
                    enabled: document.getElementById('uEnabled').value === '1',
                };
                try {
                    if (user) {
                        delete payload.username;
                        await api.request(`/widget/users/${user.id}`, { method: 'PUT', body: JSON.stringify(payload) });
                    } else {
                        await api.request('/widget/users', { method: 'POST', body: JSON.stringify(payload) });
                    }
                    toast('已保存', 'success');
                    close();
                    load();
                } catch (e) { toast('保存失败：' + e.message, 'error'); }
            });
        }
    }
}
