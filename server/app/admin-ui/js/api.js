// Admin API Client（独立项目自包含精简版）
const API_BASE = window.location.origin + '/api/v1';

class AdminAPI {
    constructor() {
        this.token = localStorage.getItem('fw_admin_token');
    }

    async login(username, password) {
        const res = await fetch(`${API_BASE}/auth/login`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password })
        });
        if (!res.ok) throw new Error('登录失败：用户名或密码错误');
        const data = await res.json();
        this.token = data.access_token;
        localStorage.setItem('fw_admin_token', data.access_token);
        localStorage.setItem('fw_admin_user', data.username);
        return data;
    }

    logout() {
        this.token = null;
        localStorage.removeItem('fw_admin_token');
        localStorage.removeItem('fw_admin_user');
    }

    get isSuperAdmin() { return true; }
    get username() { return localStorage.getItem('fw_admin_user') || 'admin'; }

    get headers() {
        return {
            'Content-Type': 'application/json',
            'Authorization': `Bearer ${this.token}`
        };
    }

    async request(url, options = {}) {
        const res = await fetch(`${API_BASE}${url}`, {
            ...options,
            headers: { ...this.headers, ...(options.headers || {}) }
        });
        if (res.status === 401) {
            this.logout();
            window.location.reload();
            throw new Error('Unauthorized');
        }
        if (!res.ok) {
            let msg = `HTTP ${res.status}`;
            try { const d = await res.json(); msg = d.detail || msg; } catch (e) {}
            throw new Error(msg);
        }
        return res.json();
    }

    // 二进制下载（录制文件 gzip）——不走 request（其固定 res.json()）
    async requestBinary(url) {
        const res = await fetch(`${API_BASE}${url}`, { headers: { Authorization: `Bearer ${this.token}` } });
        if (res.status === 401) {
            this.logout();
            window.location.reload();
            throw new Error('Unauthorized');
        }
        if (!res.ok) {
            let msg = `HTTP ${res.status}`;
            try { const d = await res.json(); msg = d.detail || msg; } catch (e) {}
            throw new Error(msg);
        }
        return res.arrayBuffer();
    }

    // ---- Widget ----
    getWidgetProjects() { return this.request('/widget/projects'); }
    createWidgetProject(data) { return this.request('/widget/projects', { method: 'POST', body: JSON.stringify(data) }); }
    updateWidgetProject(id, data) { return this.request(`/widget/projects/${id}`, { method: 'PUT', body: JSON.stringify(data) }); }
    getWidgetFeedbacks(params = '') { return this.request(`/widget/feedbacks${params ? '?' + params : ''}`); }
    getWidgetFeedback(id) { return this.request(`/widget/feedbacks/${id}`); }
    patchWidgetFeedback(id, data) { return this.request(`/widget/feedbacks/${id}`, { method: 'PATCH', body: JSON.stringify(data) }); }
    resendWidgetReward(id) { return this.request(`/widget/feedbacks/${id}/resend-reward`, { method: 'POST' }); }
    getWidgetStats(params = '') { return this.request(`/widget/stats${params ? '?' + params : ''}`); }
    getWidgetRecording(id) { return this.requestBinary(`/widget/feedbacks/${id}/recording`); }
}

export const api = new AdminAPI();
