(() => {
    const scope = document.querySelector('meta[name="emby-instance"]')?.content;
    const defaultInstance = document.querySelector('meta[name="emby-default-instance"]')?.content;
    const selector = document.querySelector('#emby-instance-selector');
    const overview = new Set(['home', 'history', 'graphs', 'libraries', 'users', 'settings', 'emby_instances', 'search']);
    const aggregateRequests = new Set(['get_multi_instance_view', 'get_plays_by_genre', 'get_user_names',
        'get_user_list', 'get_library_list', 'get_history', 'history_table_modal', 'refresh_users_list', 'refresh_libraries_list',
        'get_plays_by_dayofweek', 'get_plays_by_hourofday', 'get_plays_by_top_10_platforms', 'get_plays_by_top_10_users',
        'get_plays_by_stream_type', 'get_concurrent_streams_by_stream_type', 'get_plays_by_source_resolution',
        'get_plays_by_stream_resolution', 'get_stream_type_by_top_10_platforms', 'get_stream_type_by_top_10_users',
        'get_plays_by_date', 'get_plays_per_month', 'get_activity', 'home_stats', 'library_stats',
        'get_recently_added', 'get_search_results_children', 'configUpdate']);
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
        if (section !== 'search') next.search = '';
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

function embyRowUrl(url, row) {
    if (!row.instance_id) return url;
    const scoped = new URL(url, window.location.href);
    scoped.searchParams.set('instance_id', row.instance_id);
    return scoped.toString();
}

function embyRowPage(row, ...args) {
    return embyRowUrl(page(...args), row);
}

function embyRowBadge(row) {
    if (!row.instance_name) return '';
    return $('<span>', {class: 'label dashboard-instance-badge instance-table-badge'})
        .text(row.instance_name).attr('title', row.instance_name)[0].outerHTML;
}

function embyRowKey(row, id = row.row_id) {
    return row.instance_id && id != null ? row.instance_id + ':' + id : id;
}

function embyRowDomId(row, localId) {
    return row.instance_id ? row.instance_id + '-' + localId : String(localId);
}

function postEmbyRows(options) {
    const groups = new Map();
    for (const value of options.data.row_ids.split(',')) {
        const [first, second] = value.split(':');
        const instance = second === undefined ? '' : first;
        if (!groups.has(instance)) groups.set(instance, []);
        groups.get(instance).push(second ?? first);
    }
    for (const [instance, ids] of groups) {
        $.ajax({...options, url: embyRowUrl(options.url, {instance_id: instance}), data: {row_ids: ids.join(',')}});
    }
}
