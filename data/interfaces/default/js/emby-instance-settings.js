(() => {
    const panel = document.querySelector('.emby-instances-settings');
    if (!panel) return;
    const addButton = document.querySelector('#add-emby-instance');
    const draft = document.querySelector('#new-emby-instance');
    const cards = [...panel.querySelectorAll('details')];
    let previousCard;

    for (const card of cards) {
        card.addEventListener('toggle', () => {
            if (card.open) cards.forEach((other) => { if (other !== card) other.open = false; });
        });
    }
    addButton.addEventListener('click', () => {
        previousCard = cards.find((card) => card !== draft && card.open) || previousCard;
        draft.hidden = false;
        draft.open = true;
        draft.querySelector('[name=host]').focus();
    });
    document.querySelector('#cancel-emby-instance').addEventListener('click', () => {
        draft.open = false;
        draft.hidden = true;
        if (previousCard) previousCard.open = true;
        addButton.focus();
    });
    if (panel.dataset.show === 'api-key') panel.querySelector('details[open] [name=key]')?.focus();

    $('#backup-emby-installation').on('click', () => {
        $('#instance-status').text('Creating a backup…');
        $.post('backup_emby_installation').done((data) =>
            $('#instance-status').text('Saved ' + data.file + ' to the configured backup folder.'))
            .fail(() => $('#instance-status').text('Unable to create the installation backup.'));
    });

    function connectionUrl(fields) {
        let host = fields.host.value.trim();
        if (host.includes(':') && !host.startsWith('[')) host = '[' + host + ']';
        const scheme = fields.secure.checked ? 'https' : 'http';
        return scheme + '://' + host + ':' + fields.port.value + fields.prefix.value.trim();
    }

    $('.emby-instance-form').each(function () {
        const form = this;
        const fields = form.elements;
        const feedback = form.querySelector('.emby-instance-feedback');
        const url = form.querySelector('[data-connection-url]');
        function showUrl() {
            url.textContent = fields.host.value.trim() ? connectionUrl(fields) : '—';
        }
        for (const field of [fields.host, fields.port, fields.secure, fields.prefix]) {
            field.addEventListener('change', showUrl);
        }
        fields.host.addEventListener('change', () => {
            if (!/^https?:\/\//i.test(fields.host.value.trim())) return;
            try {
                const address = new URL(fields.host.value.trim());
                if (address.username || address.password || address.search || address.hash) return;
                fields.host.value = address.hostname;
                fields.secure.checked = address.protocol === 'https:';
                fields.port.value = address.port || (fields.secure.checked ? '443' : '80');
                fields.prefix.value = address.pathname === '/' ? '' : address.pathname;
                showUrl();
            } catch {
                feedback.textContent = 'Enter a valid Emby host or URL.';
            }
        });
        form.querySelector('[data-test-web-url]').addEventListener('click', () => {
            try {
                const address = new URL(fields.web_url.value.trim() || connectionUrl(fields).replace(/\/$/, '') + '/web/index.html');
                if (!['http:', 'https:'].includes(address.protocol) || address.username || address.password) throw new Error();
                window.open(address.href, '_blank', 'noopener,noreferrer');
            } catch {
                feedback.textContent = 'Enter a valid Emby Web URL or server address first.';
            }
        });
        $(form).on('submit', (event) => {
            event.preventDefault();
            const button = event.originalEvent.submitter;
            const operation = button.value;
            if (operation === 'archived' && !confirm('Archive this instance and stop monitoring and delivery?')) return;
            const values = new URLSearchParams(new FormData(form));
            for (const checkbox of form.querySelectorAll('input[type=checkbox][name]')) {
                values.set(checkbox.name, checkbox.checked ? '1' : '0');
            }
            values.set('operation', operation);
            const id = values.get('target');
            const path = 'update_emby_instance' + (id ? '?instance_id=' + encodeURIComponent(id) : '');
            button.disabled = true;
            feedback.textContent = operation === 'test' ? 'Testing the connection…' : 'Saving changes…';
            $.post(path, values.toString()).done((data) => {
                if (operation === 'test') {
                    feedback.textContent = 'Connected to ' + data.name + '.';
                    url.textContent = data.url;
                    form.querySelector('[data-emby-version]').textContent = data.version || '—';
                    form.querySelector('[data-emby-identifier]').textContent = data.identifier;
                } else {
                    window.location.assign('emby_instances?instance_id=' + encodeURIComponent(data.instance.id));
                }
            }).fail((xhr) => {
                feedback.textContent = xhr.responseJSON?.message || 'Could not update the Emby instance.';
            }).always(() => { button.disabled = false; });
        });
    });

    const deleteModal = $('#delete-emby-instance-modal');
    panel.querySelectorAll('[data-delete-instance]').forEach(button => {
        button.addEventListener('click', () => {
            deleteModal.data('instanceId', button.closest('[data-instance]').dataset.instance);
            $('#delete-emby-instance-name').text(button.dataset.deleteInstance);
            $('#delete-emby-instance-error').empty();
            deleteModal.modal('show');
        });
    });
    $('#confirm-delete-emby-instance').on('click', function () {
        const target = deleteModal.data('instanceId');
        this.disabled = true;
        $.post('update_emby_instance?instance_id=' + encodeURIComponent(target), {
            operation: 'delete', target, confirm_delete: '1'
        }).done(data => {
            deleteModal.modal('hide');
            postAndShowPage('restart?instance_id=' + encodeURIComponent(data.restart_instance));
        }).fail(xhr => {
            $('#delete-emby-instance-error').text(xhr.responseJSON?.message || 'Could not delete the Emby instance.');
        }).always(() => { this.disabled = false; });
    });
})();
