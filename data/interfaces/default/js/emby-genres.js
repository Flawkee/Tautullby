(() => {
    const form = document.querySelector('#emby-genre-filters');
    const status = document.querySelector('#emby-genre-status');
    const chart = document.querySelector('#emby-genre-list');
    function render(result) {
        chart.replaceChildren();
        status.textContent = result.genres.length ? '' : 'No recorded playback in this period.';
        const field = result.metric === 'plays' ? 'plays' : 'seconds';
        const max = Math.max(1, ...result.genres.map((row) => row[field]));
        for (const row of result.genres) {
            const item = document.createElement('li');
            const label = document.createElement('span');
            const bar = document.createElement('meter');
            const value = row[field];
            label.textContent = row.label + ' · ' + (field === 'plays' ? value + ' plays' : Math.round(value / 60) + ' min');
            bar.max = max;
            bar.value = value;
            bar.setAttribute('aria-hidden', 'true');
            item.append(label, bar);
            chart.append(item);
        }
    }
    function refresh() {
        status.textContent = 'Loading genres…';
        $.getJSON('get_plays_by_genre', $(form).serialize()).done(render).fail(() => {
            chart.replaceChildren();
            status.textContent = 'Unable to load genre statistics.';
        });
    }
    form.addEventListener('submit', (event) => { event.preventDefault(); refresh(); });
    $.getJSON('get_multi_instance_view', {mode: 'genre_filters'}, (data) => {
        for (const [key, name] of [['libraries', 'section_id'], ['viewers', 'user_id'], ['devices', 'device']]) {
            const control = form.elements[name];
            const options = data[key] || [];
            for (const option of options) control.add(new Option(option.name ?? option, option.id ?? option));
            if (options.length) control.closest('label').hidden = false;
        }
    });
    refresh();

    const trendFilter = document.querySelector('#emby-trend-filters');
    if (!trendFilter) return;
    const trendStatus = document.querySelector('#emby-trend-status');
    let trendRequest;
    let trendChart;
    function loadTrend() {
        trendRequest?.abort();
        const metric = trendFilter.elements.metric.value;
        const duration = metric === 'duration';
        trendStatus.textContent = 'Loading playback history…';
        trendRequest = $.getJSON(trendFilter.elements.period.value, {y_axis: metric}).done((data) => {
            trendStatus.textContent = data.series.some((series) => series.data.some(Boolean)) ? '' : 'No recorded playback in this period.';
            trendChart?.destroy();
            trendChart = Highcharts.chart('emby-trend-chart', {
                chart: {type: 'line', backgroundColor: 'transparent'},
                title: {text: null},
                xAxis: {categories: data.categories},
                yAxis: {min: 0, title: {text: duration ? 'Hours watched' : 'Plays'}},
                tooltip: {shared: true, valueDecimals: duration ? 2 : 0},
                series: data.series.map((series) => ({
                    name: series.name,
                    data: duration ? series.data.map((value) => value / 3600) : series.data,
                })),
                credits: {enabled: false},
            });
        }).fail((_, reason) => {
            if (reason !== 'abort') trendStatus.textContent = 'Unable to load playback history.';
        });
    }
    trendFilter.addEventListener('change', loadTrend);
    loadTrend();
})();
