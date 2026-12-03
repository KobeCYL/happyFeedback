// HappyFeedback 管理壳（登录 + 单页路由 + 反馈插件页）
// 模块版本统一走 index.html 的 import map（#api/#ui/#page-*），本文件不再手写 ?v=
import { api } from '#api';
import { renderWidgetFeedbacks } from '#page-feedbacks';

function getRoute() {
    const hash = window.location.hash || '#/feedbacks';
    return hash.substring(2).split('?')[0] || 'feedbacks';
}

window.escapeHtml = function (s) {
    if (s === null || s === undefined) return '';
    return String(s)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
};

function renderApp() {
    const app = document.getElementById('app');
    if (!api.token) {
        app.innerHTML = `
        <div class="login-wrap">
            <form class="login-card" id="loginForm">
                <div class="fw-logo">💬</div>
                <h1>反馈插件</h1>
                <p class="login-sub">FEEDBACK&nbsp;WIDGET&nbsp;OSS</p>
                <input class="form-input" id="loginUser" placeholder="管理员账号（ADMIN_USERNAME）" autocomplete="username">
                <input class="form-input" id="loginPwd" type="password" placeholder="密码（ADMIN_PASSWORD）" autocomplete="current-password">
                <button class="btn btn-primary" type="button" id="loginBtn">登&nbsp;&nbsp;录</button>
                <div class="login-err" id="loginErr" style="display:none"></div>
            </form>
        </div>`;
        document.getElementById('loginBtn').addEventListener('click', async () => {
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
        });
        return;
    }

    const route = getRoute();
    app.innerHTML = `
    <div class="layout">
        <aside class="sidebar">
            <div class="sidebar-brand"><h1>HappyFeedback</h1><p>让反馈带着锚点飞</p></div>
            <nav class="sidebar-nav">
                <a class="nav-item ${route === 'feedbacks' ? 'active' : ''}" href="#/feedbacks">
                    <span class="icon">🛰️</span><span>反馈管理</span></a>
            </nav>
            <div class="sidebar-footer">
                <div>${escapeHtml(api.username)}</div>
                <a href="#" id="logoutLink">退出</a>
            </div>
        </aside>
        <div class="main">
            <header class="topbar"><div class="topbar-title">反馈管理</div></header>
            <div class="content" id="pageContent"></div>
        </div>
    </div>`;
    document.getElementById('logoutLink').addEventListener('click', (e) => {
        e.preventDefault();
        api.logout();
        renderApp();
    });
    const content = document.getElementById('pageContent');
    switch (route) {
        case 'feedbacks':
        default:
            renderWidgetFeedbacks(content);
            break;
    }
}

window.addEventListener('hashchange', () => {
    if (api.token) renderApp();
});
renderApp();
