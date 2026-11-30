$(function () {
    const modal = $('#process-monitor');
    if (!modal.length) return;

    const panel = modal[0];
    const rows = panel.querySelector('#process-rows');
    const search = panel.querySelector('#process-search');
    const active = panel.querySelector('#process-active');
    const status = panel.querySelector('#process-sampling-status');
    const pause = panel.querySelector('#process-pause');
    const detail = panel.querySelector('#process-detail');
    const parentButton = panel.querySelector('#process-open-parent');
    const pageSize = 40;
    const headings = Array.from(panel.querySelectorAll('[data-sort]'));
    const rateFields = {cpu: 'cpu_time', read: 'read_bytes', write: 'write_bytes'};
    const numericColumns = new Set(['pid', 'cpu', 'memory', 'read', 'write']);
    let open = false;
    let paused = false;
    let timer;
    let sampling;
    let inspecting;
    let previous;
    let processes = [];
    let selected;
    let page = 0;
    let sort = 'cpu';
    let descending = true;

    function key(process) {
        return process.pid + ':' + (process.identity || '');
    }

    function bytes(value, suffix = '') {
        if (value == null) return '—';
        const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
        let unit = 0;
        while (value >= 1024 && unit < units.length - 1) {
            value /= 1024;
            unit++;
        }
        return value.toLocaleString(undefined, {maximumFractionDigits: unit ? 1 : 0}) + ' ' + units[unit] + suffix;
    }

    function parentLabel(process) {
        if (!process.parent_pid) return '—';
        return process.parent_name ? process.parent_name + ' (' + process.parent_pid + ')' : String(process.parent_pid);
    }

    function sortableValue(process, field) {
        if (field === 'parent') return process.parent_name || (process.parent_pid ? String(process.parent_pid) : null);
        if (field === 'services') return process.services.join(', ') || null;
        return process[field];
    }

    function compare(a, b) {
        const left = sortableValue(a, sort);
        const right = sortableValue(b, sort);
        if (left == null || right == null) {
            return Number(left == null) - Number(right == null) || a.pid - b.pid;
        }
        const order = typeof left === 'string' ? left.localeCompare(right, undefined, {numeric: true}) : left - right;
        return (descending ? -order : order) || a.pid - b.pid;
    }

    function refreshRows() {
        const terms = search.value.toLocaleLowerCase().trim().split(/\s+/).filter(Boolean);
        const filtered = processes.filter(process => {
            if (active.checked && !['cpu', 'read', 'write'].some(field => process[field] > 0)) return false;
            const searchable = [process.name, process.pid, process.user, parentLabel(process), ...process.services]
                .join(' ').toLocaleLowerCase();
            return terms.every(term => searchable.includes(term));
        }).sort(compare);
        const lastPage = Math.max(0, Math.ceil(filtered.length / pageSize) - 1);
        page = Math.min(page, lastPage);
        const start = page * pageSize;
        const visible = filtered.slice(start, start + pageSize);
        const focused = document.activeElement.dataset.processKey;
        const fragment = document.createDocumentFragment();
        let restoreFocus;
        for (const process of visible) {
            const row = document.createElement('tr');
            const name = document.createElement('button');
            name.type = 'button';
            name.className = 'btn btn-link process-name';
            name.textContent = process.name || 'Process';
            name.dataset.processKey = key(process);
            name.setAttribute('aria-pressed', String(name.dataset.processKey === selected));
            name.addEventListener('click', () => inspect(process));
            if (name.dataset.processKey === focused) restoreFocus = name;
            row.insertCell().append(name);
            const values = [process.pid, process.cpu == null ? '—' : process.cpu.toFixed(1) + '%',
                bytes(process.memory), bytes(process.read, '/s'), bytes(process.write, '/s'),
                process.user || '—', parentLabel(process), process.services.join(', ') || '—'];
            values.forEach((value, index) => {
                const cell = row.insertCell();
                cell.textContent = value;
                if (index < 5) cell.className = 'process-number';
            });
            fragment.append(row);
        }
        rows.replaceChildren(fragment);
        if (restoreFocus) restoreFocus.focus({preventScroll: true});
        panel.querySelector('#process-result-count').textContent = filtered.length
            ? (start + 1) + '–' + (start + visible.length) + ' of ' + filtered.length
            : 'No matching processes';
        panel.querySelector('#process-prev').disabled = page === 0;
        panel.querySelector('#process-next').disabled = page === lastPage;
        headings.forEach(button => {
            if (button.dataset.sort === sort) button.parentElement.setAttribute('aria-sort', descending ? 'descending' : 'ascending');
            else button.parentElement.removeAttribute('aria-sort');
        });
    }

    function showDetail(field, value) {
        const element = detail.querySelector('[data-detail="' + field + '"]');
        if (element) element.textContent = value == null ? 'Unavailable' : value;
    }

    function parentOf(process) {
        return processes.find(row => row.pid === process.parent_pid && row.identity === process.parent_identity);
    }

    function showProcess(process) {
        detail.hidden = false;
        detail.querySelector('h5').textContent = (process.name || 'Process') + ' · PID ' + process.pid;
        showDetail('user', process.user);
        showDetail('services', process.services.join(', ') || '—');
        showDetail('parent', parentLabel(process));
        showDetail('started', process.started ? new Date(process.started * 1000).toLocaleString() : null);
        showDetail('threads', process.threads);
        showDetail('cpu_time', process.cpu_time == null ? null : process.cpu_time.toLocaleString(undefined, {maximumFractionDigits: 1}) + ' s');
        showDetail('state', process.state);
        parentButton.hidden = !parentOf(process);
    }

    function inspect(process) {
        selected = key(process);
        if (inspecting) inspecting.abort();
        showProcess(process);
        refreshRows();
        ['executable', 'directory'].forEach(field => showDetail(field, process.identity ? 'Loading…' : null));
        if (!process.identity || document.hidden || !open) return;
        const request = $.ajax({
            url: panel.dataset.detailUrl, method: 'POST', dataType: 'json', timeout: 5000,
            data: {pid: process.pid, identity: process.identity}
        });
        inspecting = request;
        request.done(info => {
            if (open && inspecting === request) ['executable', 'directory'].forEach(field => showDetail(field, info[field]));
        }).fail((xhr, reason) => {
            if (open && inspecting === request && reason !== 'abort') {
                ['executable', 'directory'].forEach(field => showDetail(field, null));
            }
        }).always(() => {
            if (inspecting === request) inspecting = null;
        });
    }

    function sample() {
        if (!open || paused || document.hidden || sampling) return;
        const request = $.ajax({url: panel.dataset.snapshotUrl, method: 'POST', dataType: 'json', timeout: 5000});
        sampling = request;
        let delay = 3000;
        request.done(result => {
            if (sampling !== request || !open || paused || document.hidden) return;
            const elapsed = previous ? result.sampled_at - previous.sampled_at : 0;
            const last = previous ? previous.processes : new Map();
            processes = result.processes.map(process => {
                const old = process.identity && last.get(key(process));
                for (const [field, counter] of Object.entries(rateFields)) {
                    process[field] = null;
                    if (elapsed > 0 && old && old[counter] != null && process[counter] != null && process[counter] >= old[counter]) {
                        const rate = (process[counter] - old[counter]) / elapsed;
                        process[field] = field === 'cpu' ? Math.min(100, rate * 100 / result.cores) : rate;
                    }
                }
                return process;
            });
            status.textContent = elapsed > 0
                ? 'CPU is a share of the host’s total capacity. Live rates update about every 3 seconds.'
                : 'Collecting a second sample for live CPU and I/O rates…';
            if (!previous) delay = 1100;
            previous = {sampled_at: result.sampled_at, processes: new Map(processes.map(process => [key(process), process]))};
            const current = processes.find(process => key(process) === selected);
            if (current) showProcess(current);
            else if (selected) {
                selected = null;
                detail.hidden = true;
                status.textContent = 'The selected process is no longer running.';
            }
            panel.querySelector('#process-io-scope').textContent = result.io_scope;
            refreshRows();
        }).fail((xhr, reason) => {
            if (open && sampling === request && reason !== 'abort') {
                previous = null;
                status.textContent = 'Unable to sample processes. Retrying…';
            }
        }).always(() => {
            if (sampling !== request) return;
            sampling = null;
            if (open && !paused && !document.hidden) timer = setTimeout(sample, delay);
        });
    }

    function stopSampling() {
        clearTimeout(timer);
        previous = null;
        const request = sampling;
        sampling = null;
        if (request) request.abort();
    }

    pause.addEventListener('click', () => {
        paused = !paused;
        pause.textContent = paused ? 'Resume collection' : 'Pause collection';
        if (paused) {
            stopSampling();
            status.textContent = processes.length ? 'Collection paused. Showing the last sample.' : 'Collection paused.';
        } else {
            status.textContent = 'Reading server processes…';
            sample();
        }
    });

    headings.forEach(button => button.addEventListener('click', () => {
        const column = button.dataset.sort;
        descending = sort === column ? !descending : numericColumns.has(column);
        sort = column;
        page = 0;
        refreshRows();
    }));
    search.addEventListener('input', () => { page = 0; refreshRows(); });
    active.addEventListener('change', () => { page = 0; refreshRows(); });
    panel.querySelector('#process-prev').addEventListener('click', () => { page--; refreshRows(); });
    panel.querySelector('#process-next').addEventListener('click', () => { page++; refreshRows(); });
    parentButton.addEventListener('click', () => {
        const process = processes.find(row => key(row) === selected);
        const parent = process && parentOf(process);
        if (parent) inspect(parent);
    });

    modal.on('shown.bs.modal', function () {
        open = true;
        paused = false;
        pause.textContent = 'Pause collection';
        status.textContent = 'Reading server processes…';
        refreshRows();
        search.focus();
        sample();
    }).on('hide.bs.modal', function () {
        open = false;
        stopSampling();
        if (inspecting) inspecting.abort();
        processes = [];
        selected = null;
        detail.hidden = true;
        rows.replaceChildren();
    });
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) stopSampling();
        else if (open) sample();
    });
});
