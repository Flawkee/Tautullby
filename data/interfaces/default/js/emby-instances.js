(() => {
    const scope = document.querySelector('meta[name="emby-instance"]')?.content;
    const defaultInstance = document.querySelector('meta[name="emby-default-instance"]')?.content;
    const selector = document.querySelector('#emby-instance-selector');
    const overview = new Set(['home', 'history', 'graphs', 'libraries', 'users', 'settings', 'emby_instances']);
    const aggregateRequests = new Set(['get_multi_instance_view', 'get_plays_by_genre',
        'get_plays_by_date', 'get_plays_per_month', 'configUpdate']);
    const leaf = (url) => url.pathname.split('/').filter(Boolean).pop() || 'home';
    const instanceTabs = new Set(['notifications', 'notification_agents', 'newsletter_agents']);
    const settingsTab = (url) => url.hash.replace(/^#(?:tabs_tabs-|tab_tabs-|tabs-)/, '');
    const current = new URL(window.location.href);
    const tab = settingsTab(current);
    if (defaultInstance && leaf(current) === 'settings') {
        if (tab === 'emby_media_server') {
            const manager = new URL('emby_instances', current);
            manager.searchParams.set('instance_id', (scope && scope !== 'all') ? scope : defaultInstance);
            window.location.replace(manager);
            return;
        }
        if (scope === 'all' && instanceTabs.has(tab)) {
            current.searchParams.set('instance_id', defaultInstance);
            current.hash = 'tabs_tabs-' + tab;
            window.location.replace(current);
            return;
        }
    }

    window.embyScopedUrl = (input) => {
        if (!scope || !input || input.startsWith('#')) return input;
        const url = new URL(input, window.location.href);
        if (url.origin !== window.location.origin || url.searchParams.has('instance_id')) return input;
        if (/\/(auth|js|css|fonts|images)\//.test(url.pathname)) return input;
        if (scope === 'all' && !overview.has(leaf(url)) && !aggregateRequests.has(leaf(url))) return input;
        url.searchParams.set('instance_id', scope);
        return url.toString();
    };

    selector?.addEventListener('change', () => {
        const next = new URL(window.location.href);
        const section = leaf(next);
        if (!overview.has(leaf(next))) next.pathname = new URL('home', next).pathname;
        next.search = '';
        if (section === 'emby_instances' && selector.value === 'all') {
            next.pathname = new URL('settings', next).pathname;
        }
        if (section !== 'settings' || (selector.value === 'all' && instanceTabs.has(settingsTab(next)))) next.hash = '';
        next.searchParams.set('instance_id', selector.value);
        window.location.assign(next);
    });

    $.ajaxPrefilter((options) => {
        const fields = new URLSearchParams(typeof options.data === 'string' ? options.data : '');
        if (!fields.has('instance_id')) options.url = window.embyScopedUrl(options.url);
    });

    document.addEventListener('click', (event) => {
        const anchor = event.target.closest('a[href]');
        if (anchor && !anchor.hasAttribute('download')) anchor.href = window.embyScopedUrl(anchor.getAttribute('href'));
    }, true);
})();
