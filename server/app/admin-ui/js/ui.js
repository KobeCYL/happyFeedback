// ui.js — 共享 UI 组件（modal / toast），替代散落各页的手写 overlay 与 alert()
// 用法：import { openModal, toast } from '#ui';

export function openModal({ title = '', body = '', footer = '', cardClass = '', mode = '', onClose = null } = {}) {
    const overlay = document.createElement('div');
    overlay.className = 'modal-overlay';
    if (mode === 'drawer-left') overlay.classList.add('drawer-left');
    const drawerCls = mode === 'drawer-left' ? ' modal-drawer-left' : '';
    overlay.innerHTML = `
        <div class="modal-card ${cardClass}${drawerCls}">
            <div class="modal-header"><h3>${title}</h3><button class="modal-close" title="关闭">&times;</button></div>
            <div class="modal-body"></div>
            ${footer ? '<div class="modal-footer"></div>' : ''}
        </div>`;
    const bodyEl = overlay.querySelector('.modal-body');
    if (typeof body === 'string') bodyEl.innerHTML = body; else bodyEl.appendChild(body);
    if (footer) {
        const footerEl = overlay.querySelector('.modal-footer');
        if (typeof footer === 'string') footerEl.innerHTML = footer; else footerEl.appendChild(footer);
    }
    let closed = false;
    const close = () => {
        if (closed) return;
        closed = true;
        document.removeEventListener('keydown', onKey);
        document.body.style.overflow = '';
        overlay.remove();
        if (onClose) onClose();
    };
    const onKey = (e) => { if (e.key === 'Escape') close(); };
    overlay.querySelector('.modal-close').addEventListener('click', close);
    overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(); });  // 点遮罩关
    document.addEventListener('keydown', onKey);
    document.body.style.overflow = 'hidden';  // 滚动锁
    document.body.appendChild(overlay);
    return { overlay, close, bodyEl };
}

let toastHost = null;
export function toast(message, type = 'info', duration = 2600) {
    if (!toastHost || !document.body.contains(toastHost)) {
        toastHost = document.createElement('div');
        toastHost.id = 'fwToastHost';
        document.body.appendChild(toastHost);
    }
    const item = document.createElement('div');
    item.className = `fw-toast fw-toast-${type}`;
    item.textContent = message;
    toastHost.appendChild(item);
    setTimeout(() => {
        item.classList.add('fw-toast-out');
        setTimeout(() => item.remove(), 300);
    }, duration);
}
