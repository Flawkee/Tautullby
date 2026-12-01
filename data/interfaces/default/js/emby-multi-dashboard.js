(() => {
    const root = document.querySelector('.multi-instance-view');
    const mode = root.dataset.mode;
    const status = document.querySelector('#multi-instance-status');
    const columns = {
        history: ['Title', 'Viewer', 'Date', 'Watch Time', 'Server'],
        libraries: ['Library', 'Type', 'Items', 'Server'],
        users: ['Viewer', 'Account', 'Server']
    };
    let start = 0;
    let pending;
    const pageSize = 25;

    function localLink(label, path, instance, values = {}) {
        if (!instance) return label || '—';
        const link = document.createElement('a');
        link.textContent = label || '—';
        link.href = path + '?' + new URLSearchParams({...values, instance_id: instance});
        return link;
    }

    function cells(table, values, tag = 'td') {
        const row = document.createElement('tr');
        for (const value of values) {
            const cell = document.createElement(tag);
            if (value instanceof Node) cell.append(value);
            else cell.textContent = value ?? '—';
            row.append(cell);
        }
        table.append(row);
    }

    function itemLink(row, text, history = false) {
        if (!row.rating_key) return text;
        const values = {rating_key: row.rating_key};
        if (history) values.source = 'history';
        return localLink(text, 'info', row.instance_id, values);
    }

    const server = (row) => localLink(row.instance_name, 'home', row.instance_id);
    const minutes = (seconds) => Math.round((seconds || 0) / 60) + ' min';

    function rankings(list, rows) {
        list.replaceChildren();
        for (const row of rows) {
            const item = document.createElement('li');
            item.append(row.title, ' · ' + row.plays + ' plays · ' + minutes(row.seconds) + ' · ');
            row.copies.forEach((copy, index) => {
                if (index) item.append(', ');
                item.append(itemLink(copy, copy.instance_name));
            });
            list.append(item);
        }
    }

    function home(data) {
        const servers = document.querySelector('#all-emby-servers');
        servers.replaceChildren();
        for (const item of data.instances) {
            const link = localLink(item.name + (item.online === false ? ' · Offline' : ''), 'home', item.id);
            link.className = 'btn btn-dark';
            servers.append(link);
        }
        const activity = document.querySelector('#multi-activity');
        const recent = document.querySelector('#multi-recent');
        activity.replaceChildren();
        recent.replaceChildren();
        for (const row of data.activity.sessions) cells(activity, [itemLink(row, row.full_title || row.title), row.friendly_name || row.user, row.player, server(row)]);
        if (!data.activity.sessions.length) cells(activity, ['No active sessions', '', '', '']);
        for (const row of data.recently_added) cells(recent, [itemLink(row, row.full_title || row.title), server(row)]);
        const stats = data.stats;
        document.querySelector('#multi-stats-total').textContent = stats.plays + ' plays · ' + stats.viewers + ' viewers · ' + minutes(stats.watch_seconds);
        rankings(document.querySelector('#multi-movies'), stats.rankings.movie);
        rankings(document.querySelector('#multi-series'), stats.rankings.series);
    }

    function list(data) {
        const table = document.querySelector('#multi-list');
        table.replaceChildren();
        for (const row of data.data) {
            const values = mode === 'libraries'
                ? [localLink(row.section_name, 'library', row.instance_id, {section_id: row.section_id}), row.section_type, row.count]
                : mode === 'users'
                    ? [localLink(row.friendly_name || row.username, 'user', row.instance_id, {user_id: row.user_id}), row.username]
                    : [itemLink(row, row.full_title, true), row.friendly_name,
                        new Date(row.date * 1000).toLocaleString(), minutes(row.play_duration)];
            cells(table, [...values, server(row)]);
        }
        if (mode === 'history') {
            const count = data.recordsFiltered;
            status.textContent = count ? (start + 1) + '–' + (start + data.data.length) + ' of ' + count + ' records' : 'No matching records.';
            document.querySelector('#multi-prev').disabled = start === 0;
            document.querySelector('#multi-next').disabled = start + pageSize >= count;
        }
    }

    function refresh() {
        if (pending) pending.abort();
        const form = document.querySelector('#multi-history-search, #multi-window');
        const query = new URLSearchParams(form ? new FormData(form) : undefined);
        query.set('mode', mode);
        query.set('start', start);
        query.set('length', pageSize);
        pending = $.getJSON('get_multi_instance_view', query.toString()).done((data) => {
            status.textContent = '';
            (mode === 'home' ? home : list)(data);
        }).fail((_, reason) => {
            if (reason !== 'abort') status.textContent = 'Unable to load the combined Emby view.';
        });
    }

    if (!status) return;
    if (columns[mode]) cells(document.querySelector('#multi-list-header'), columns[mode], 'th');
    document.querySelector('#multi-history-search, #multi-window')?.addEventListener('submit', (event) => {
        event.preventDefault();
        start = 0;
        refresh();
    });
    document.querySelector('#multi-prev')?.addEventListener('click', () => { start = Math.max(0, start - pageSize); refresh(); });
    document.querySelector('#multi-next')?.addEventListener('click', () => { start += pageSize; refresh(); });
    if (mode === 'home') setInterval(() => { if (!document.hidden) refresh(); }, 10000);
    refresh();
})();
