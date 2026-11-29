/* ============================================================
   Member dashboard - vanilla JS, no build step.
   Every value from the API is written with textContent, never
   innerHTML, so a service name or file name cannot inject markup.
   ============================================================ */
(function () {
    'use strict';

    var $ = function (id) { return document.getElementById(id); };
    var state = { user: null, stats: null, resetToken: '' };

    function notice(message, kind, link) {
        var box = $('notice');
        box.textContent = '';
        if (!message) {
            box.className = 'notice hidden';
            return;
        }
        box.className = 'notice' + (kind ? ' ' + kind : '');
        box.appendChild(document.createTextNode(message));
        if (link) {
            var anchor = document.createElement('a');
            anchor.href = link;
            anchor.textContent = ' Open the link';
            box.appendChild(anchor);
        }
    }

    async function api(path, options) {
        var opts = options || {};
        var response = await fetch(path, {
            method: opts.method || 'GET',
            headers: opts.headers || {},
            body: opts.body,
            credentials: 'same-origin'
        });
        var text = await response.text();
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
        if (!response.ok) {
            var error = new Error((data && data.message) ||
                ('Request failed (' + response.status + ')'));
            error.status = response.status;
            error.code = data && data.error;
            throw error;
        }
        return data;
    }

    function money(cents, currency) {
        return (currency || 'ZAR') + ' ' + ((Number(cents) || 0) / 100).toFixed(2);
    }

    function fileSize(size) {
        var value = Number(size) || 0;
        if (value < 1024) { return value + ' B'; }
        if (value < 1024 * 1024) { return (value / 1024).toFixed(1) + ' KB'; }
        return (value / 1024 / 1024).toFixed(1) + ' MB';
    }

    function shortDate(value) {
        if (!value) { return '—'; }
        var parsed = new Date(value);
        if (isNaN(parsed.getTime())) { return '—'; }
        return parsed.toLocaleDateString('en-ZA',
            { year: 'numeric', month: 'short', day: 'numeric' });
    }

    function showPanel(name) {
        ['authPanel', 'resetPanel', 'accountPanel'].forEach(function (id) {
            $(id).classList.add('hidden');
        });
        if (name) { $(name).classList.remove('hidden'); }
    }

    function setBusy(button, busy, label) {
        if (!button) { return; }
        if (busy) {
            button.setAttribute('data-label', button.textContent);
            button.textContent = label || 'Working…';
            button.disabled = true;
        } else {
            button.textContent = button.getAttribute('data-label') || button.textContent;
            button.disabled = false;
        }
    }

    function showAuthTab(which) {
        var signin = which !== 'signup';
        $('signinForm').classList.toggle('hidden', !signin);
        $('signupForm').classList.toggle('hidden', signin);
        $('forgotForm').classList.add('hidden');
        $('tabSignin').classList.toggle('active', signin);
        $('tabSignup').classList.toggle('active', !signin);
        $('tabSignin').setAttribute('aria-selected', signin ? 'true' : 'false');
        $('tabSignup').setAttribute('aria-selected', signin ? 'false' : 'true');
    }

    function renderProfile() {
        var user = state.user || {};
        var stats = state.stats || {};
        $('profileName').textContent = user.fullName || 'Member';
        $('profileEmail').textContent = user.email || '';
        $('profileMeta').textContent =
            (user.emailVerified ? 'Email confirmed' : 'Email not confirmed yet') +
            ' · joined ' + shortDate(user.createdAt) +
            (user.role === 'admin' ? ' · administrator' : '');
        $('statOrders').textContent = String(stats.orders || 0);
        $('statOpen').textContent = String(stats.openOrders || 0);
        $('statFiles').textContent = String(stats.uploads || 0);
        $('statBytes').textContent = fileSize(stats.uploadBytes || 0);
    }

    function renderOrders(orders) {
        var body = $('ordersBody');
        body.textContent = '';
        $('ordersEmpty').classList.toggle('hidden', orders.length > 0);
        orders.forEach(function (order) {
            var row = document.createElement('tr');

            var reference = document.createElement('td');
            reference.textContent = order.reference;
            row.appendChild(reference);

            var service = document.createElement('td');
            service.textContent = order.service;
            row.appendChild(service);

            var status = document.createElement('td');
            var badge = document.createElement('span');
            badge.className = 'badge ' + order.status;
            badge.textContent = String(order.status).replace('_', ' ');
            status.appendChild(badge);
            row.appendChild(status);

            var amount = document.createElement('td');
            amount.textContent = money(order.amountCents, order.currency);
            row.appendChild(amount);

            var placed = document.createElement('td');
            placed.textContent = shortDate(order.createdAt);
            row.appendChild(placed);

            var actions = document.createElement('td');
            if (order.status === 'pending' || order.status === 'in_progress') {
                var cancel = document.createElement('button');
                cancel.type = 'button';
                cancel.className = 'btn btn-outline btn-sm';
                cancel.textContent = 'Cancel';
                cancel.addEventListener('click', function () {
                    cancelOrder(order.id, cancel);
                });
                actions.appendChild(cancel);
            }
            row.appendChild(actions);

            body.appendChild(row);
        });
    }

    function renderUploads(uploads, usage) {
        var list = $('fileList');
        list.textContent = '';
        $('filesEmpty').classList.toggle('hidden', uploads.length > 0);
        $('uploadUsage').textContent = usage
            ? usage.files + ' of ' + usage.maxFiles + ' files · ' +
              fileSize(usage.bytes) + ' of ' + fileSize(usage.maxBytes) +
              ' used · ' + fileSize(usage.maxFileBytes) + ' per file'
            : '';

        uploads.forEach(function (file) {
            var item = document.createElement('li');

            var meta = document.createElement('span');
            var name = document.createElement('strong');
            name.textContent = file.filename;
            meta.appendChild(name);
            var detail = document.createElement('span');
            detail.className = 'file-meta';
            detail.textContent = ' · ' + fileSize(file.byteSize) + ' · ' +
                shortDate(file.createdAt);
            meta.appendChild(detail);
            item.appendChild(meta);

            var actions = document.createElement('span');
            var download = document.createElement('a');
            download.className = 'btn btn-outline btn-sm';
            download.href = '/api/uploads/' + encodeURIComponent(file.id);
            download.textContent = 'Download';
            actions.appendChild(download);

            var remove = document.createElement('button');
            remove.type = 'button';
            remove.className = 'btn btn-sm';
            remove.style.marginLeft = '8px';
            remove.textContent = 'Delete';
            remove.addEventListener('click', function () {
                deleteUpload(file.id, remove);
            });
            actions.appendChild(remove);

            item.appendChild(actions);
            list.appendChild(item);
        });
    }

    async function loadAccount() {
        try {
            var data = await api('/api/auth/me');
            state.user = data.user || null;
            state.stats = data.stats || null;
            renderProfile();
            showPanel('accountPanel');
            await Promise.all([loadOrders(), loadUploads()]);
        } catch (err) {
            state.user = null;
            state.stats = null;
            showPanel('authPanel');
            showAuthTab('signin');
            notice(err.status === 401 ? '' : err.message, 'error');
        }
    }

    async function loadOrders() {
        var data = await api('/api/orders?limit=50');
        renderOrders(data.orders || []);
    }

    async function loadUploads() {
        var data = await api('/api/uploads');
        renderUploads(data.uploads || [], data.usage);
    }

    async function cancelOrder(id, button) {
        setBusy(button, true, 'Cancelling…');
        try {
            await api('/api/orders/' + encodeURIComponent(id), {
                method: 'PATCH',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ status: 'cancelled' })
            });
            notice('Order cancelled.', 'success');
            await loadAccount();
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function deleteUpload(id, button) {
        setBusy(button, true, 'Deleting…');
        try {
            await api('/api/uploads/' + encodeURIComponent(id), { method: 'DELETE' });
            notice('File deleted.', 'success');
            await loadAccount();
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onSignin(event) {
        event.preventDefault();
        var email = $('signinEmail').value.trim();
        var password = $('signinPassword').value;
        if (!email || !password) {
            notice('Enter your email and password.', 'error');
            return;
        }
        var button = $('signinButton');
        setBusy(button, true, 'Signing in…');
        try {
            await api('/api/auth/login', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ email: email, password: password })
            });
            $('signinForm').reset();
            notice('');
            await loadAccount();
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onSignup(event) {
        event.preventDefault();
        var email = $('signupEmail').value.trim();
        var password = $('signupPassword').value;
        var fullName = $('signupName').value.trim();
        if (!email || !password) {
            notice('Enter an email address and a password.', 'error');
            return;
        }
        var button = $('signupButton');
        setBusy(button, true, 'Creating…');
        try {
            var data = await api('/api/auth/signup', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ email: email, password: password, fullName: fullName })
            });
            $('signupForm').reset();
            if (data.verificationRequired) {
                notice('Account created. Check your inbox and click the link to confirm the address.',
                    'success', data.verifyUrl || '');
            } else {
                notice('Account created. You are signed in.', 'success');
                await loadAccount();
            }
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onForgot(event) {
        event.preventDefault();
        var email = $('forgotEmail').value.trim();
        if (!email) { notice('Enter the email address on your account.', 'error'); return; }
        var button = $('forgotButton');
        setBusy(button, true, 'Sending…');
        try {
            var data = await api('/api/auth/forgot', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ email: email })
            });
            notice(data.message || 'If that address has an account, a reset link is on its way.',
                'success', data.resetUrl || '');
            $('forgotForm').reset();
            showAuthTab('signin');
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onReset(event) {
        event.preventDefault();
        var password = $('resetPassword').value;
        if (!state.resetToken) { notice('This reset link is incomplete.', 'error'); return; }
        var button = $('resetButton');
        setBusy(button, true, 'Saving…');
        try {
            await api('/api/auth/reset', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ token: state.resetToken, password: password })
            });
            state.resetToken = '';
            window.history.replaceState({}, '', window.location.pathname);
            $('resetForm').reset();
            notice('Password updated. Sign in with the new one.', 'success');
            showPanel('authPanel');
            showAuthTab('signin');
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onCreateOrder(event) {
        event.preventDefault();
        var service = $('orderService').value;
        if (!service) { notice('Choose a service first.', 'error'); return; }
        var button = $('orderButton');
        setBusy(button, true, 'Creating…');
        try {
            var body = { service: service };
            var amount = $('orderAmount').value;
            if (amount) { body.amountCents = Math.round(Number(amount) * 100); }
            var notes = $('orderDetails').value.trim();
            if (notes) { body.details = { notes: notes }; }
            var data = await api('/api/orders', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify(body)
            });
            $('orderForm').reset();
            notice('Order ' + data.order.reference + ' created.', 'success');
            await loadAccount();
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onUpload(event) {
        event.preventDefault();
        var input = $('uploadFile');
        var file = input.files && input.files[0];
        if (!file) { notice('Choose a file first.', 'error'); return; }
        if (file.size > 4 * 1024 * 1024) {
            notice('Files are limited to 4 MB. Choose a smaller file.', 'error');
            return;
        }
        var button = $('uploadButton');
        setBusy(button, true, 'Uploading…');
        try {
            var declared = file.type || 'application/octet-stream';
            // Vercel parses JSON and urlencoded request bodies before the
            // function runs, which would rewrite those files. Send the bytes
            // raw and carry the real type in x-content-type.
            var rawTypes = ['application/json', 'application/x-www-form-urlencoded'];
            await api('/api/uploads', {
                method: 'POST',
                headers: {
                    'content-type': rawTypes.indexOf(declared) === -1
                        ? declared : 'application/octet-stream',
                    'x-content-type': declared,
                    'x-filename': encodeURIComponent(file.name)
                },
                body: file
            });
            notice('"' + file.name + '" uploaded.', 'success');
            input.value = '';
            await loadAccount();
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onChangePassword(event) {
        event.preventDefault();
        var current = $('currentPassword').value;
        var next = $('newPassword').value;
        if (!current || !next) {
            notice('Enter your current and new password.', 'error');
            return;
        }
        var button = $('passwordButton');
        setBusy(button, true, 'Saving…');
        try {
            var data = await api('/api/account/password', {
                method: 'POST',
                headers: { 'content-type': 'application/json' },
                body: JSON.stringify({ currentPassword: current, newPassword: next })
            });
            $('passwordForm').reset();
            notice(data.message || 'Password changed. Other devices were signed out.',
                'success');
        } catch (err) {
            notice(err.message, 'error');
        } finally {
            setBusy(button, false);
        }
    }

    async function onSignOut() {
        try {
            await api('/api/auth/logout', { method: 'POST' });
        } catch (err) {
            // Signing out locally matters more than the request succeeding.
        }
        state.user = null;
        state.stats = null;
        notice('Signed out.', 'success');
        showPanel('authPanel');
        showAuthTab('signin');
    }

    function wire() {
        $('tabSignin').addEventListener('click', function () { showAuthTab('signin'); });
        $('tabSignup').addEventListener('click', function () { showAuthTab('signup'); });
        $('forgotLink').addEventListener('click', function (event) {
            event.preventDefault();
            $('signinForm').classList.add('hidden');
            $('signupForm').classList.add('hidden');
            $('forgotForm').classList.remove('hidden');
            $('forgotEmail').value = $('signinEmail').value;
        });
        $('signinForm').addEventListener('submit', onSignin);
        $('signupForm').addEventListener('submit', onSignup);
        $('forgotForm').addEventListener('submit', onForgot);
        $('resetForm').addEventListener('submit', onReset);
        $('orderForm').addEventListener('submit', onCreateOrder);
        $('uploadForm').addEventListener('submit', onUpload);
        $('passwordForm').addEventListener('submit', onChangePassword);
        $('signOutButton').addEventListener('click', onSignOut);
    }

    async function init() {
        wire();
        var params = new URLSearchParams(window.location.search);
        state.resetToken = params.get('reset') || '';
        if (params.get('verified')) {
            notice('Your email address is confirmed. Welcome aboard.', 'success');
            window.history.replaceState({}, '', window.location.pathname);
        }

        // On a host without the API (plain GitHub Pages today) say so plainly
        // instead of showing a sign-in form that cannot work.
        try {
            await api('/api/health');
        } catch (err) {
            notice('This site is live, but the members API is not deployed on this ' +
                'host yet. Accounts, orders and uploads need the Vercel + Postgres ' +
                'backend described in docs/backend.md.', 'error');
            showPanel(null);
            return;
        }

        if (state.resetToken) {
            showPanel('resetPanel');
            return;
        }
        await loadAccount();
    }

    init();
})();
