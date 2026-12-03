// HappyFeedback 管理壳（登录 + 单页路由 + 按角色导航）
// 模块版本统一走 index.html 的 import map（#api/#ui/#page-*），本文件不再手写 ?v=
import { api } from '#api';
import { renderWidgetFeedbacks } from '#page-feedbacks';
import { renderDashboard } from '#page-dashboard';
import { renderUsers } from '#page-users';

function getRoute() {
    const hash = window.location.hash || '#/dashboard';
    return hash.substring(2).split('?')[0] || 'dashboard';
}

window.escapeHtml = function (s) {
    if (s === null || s === undefined) return '';
    return String(s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
};

// 页面注册表：title / 是否仅 admin
const PAGES = {
    dashboard: { title: '📊 项目看板', adminOnly: false },
    feedbacks: { title: '🛰️ 反馈管理', adminOnly: false },
    users: { title: '👥 用户管理', adminOnly: true },
};

async function renderApp() {
    const app = document.getElementById('app');
    if (!api.token) {
        app.innerHTML = `
        <div class="login-wrap">
            <form class="login-card" id="loginForm">
                <div class="fw-logo">💬</div>
                <h1>HappyFeedback</h1>
                <p class="login-sub">让反馈带着锚点飞</p>
                <input class="form-input" id="loginUser" placeholder="账号（成员账号或管理员）" autocomplete="username">
                <input class="form-input" id="loginPwd" type="password" placeholder="密码" autocomplete="current-password">
                <button class="btn btn-primary" type="button" id="loginBtn">登&nbsp;&nbsp;录</button>
                <div class="login-err" id="loginErr" style="display:none"></div>
            </form>
        </div>`;
        document.getElementById('loginBtn').addEventListener('click', doLogin);
        document.getElementById('loginPwd').addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
        return;
    }

    // 角色来自 /auth/me（JWT 解析失败时按 admin 降级；非 admin 也看不到 admin-only 导航）
    let me = { role: 'admin', username: api.username };
    try {
        me = (await api.request('/auth/me')).data;
    } catch (e) { /* keep fallback */ }
    api.role = me.role;
    window.__fbRole = me.role;

    const route = getRoute();
    const page = PAGES[route] || PAGES.dashboard;
    const isAdmin = me.role === 'admin';
    const navItems = Object.entries(PAGES)
        .filter(([, p]) => !p.adminOnly || isAdmin)
        .map(([key, p]) => `<a class="nav-item ${route === key ? 'active' : ''}" href="#/${key}">
            <span>${p.title}</span></a>`).join('');

    app.innerHTML = `
    <div class="layout">
        <aside class="sidebar">
            <div class="sidebar-brand"><h1>HappyFeedback</h1><p>让反馈带着锚点飞</p></div>
            <nav class="sidebar-nav">${navItems}</nav>
            <div class="sidebar-footer">
                <div>${escapeHtml(me.username)} <span class="badge ${isAdmin ? 'badge-red' : 'badge-blue'}" style="margin-left:4px">${escapeHtml(me.role)}</span></div>
                <a href="#" id="logoutLink">退出</a>
            </div>
        </aside>
        <div class="main">
            <header class="topbar"><div class="topbar-title">${page.title}</div></header>
            <div class="content" id="pageContent"></div>
        </div>
    </div>`;
    document.getElementById('logoutLink').addEventListener('click', (e) => {
        e.preventDefault();
        api.logout();
        renderApp();
    });
    const content = document.getElementById('pageContent');
    const mount = { dashboard: renderDashboard, feedbacks: renderWidgetFeedbacks, users: renderUsers }[route] || renderDashboard;
    mount(content);
}

async function doLogin() {
    const err = document.getElementById('loginErr');
    err.style.display = 'none';
    try {
        await api.login(
            document.getElementById('loginUser').value.trim(),
            document.getElementById('loginPwd').value
        );
        renderApp();
    } catch (ex) {
        err.textContent = ex.message;
        err.style.display = 'block';
    }
}

window.addEventListener('hashchange', () => {
    if (api.token) renderApp();
});
renderApp();
