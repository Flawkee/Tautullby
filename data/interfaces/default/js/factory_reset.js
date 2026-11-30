$(function () {
    const modal = $('#factory-reset-modal');
    if (!modal.length) return;

    const panel = modal[0];
    const confirmation = $('#factory-reset-confirmation');
    const prepare = $('#factory-reset-prepare');
    const execute = $('#factory-reset-execute');
    const proceed = $('#factory-reset-continue');
    const credentials = $('#factory-reset-login');
    const status = $('#factory-reset-status');
    let token;
    let timer;
    let dialog = 0;

    function waitForSetup(deadline, attempt) {
        $.ajax({url: panel.dataset.loginUrl, dataType: 'html', cache: false, timeout: 4000})
            .done((_, __, response) => {
                if (attempt === dialog && response.getResponseHeader('X-Tautullby-Setup-Required') === '1') {
                    status.text('Factory Reset finished. Sign in to start setup.');
                    proceed.prop('hidden', false);
                }
            }).always(() => {
                if (attempt !== dialog || !proceed.prop('hidden')) return;
                if (Date.now() < deadline) timer = setTimeout(() => waitForSetup(deadline, attempt), 1500);
                else {
                    status.text('Setup is still unavailable. Check the service log for restart or reset errors.');
                    proceed.prop('hidden', false);
                }
            });
    }

    confirmation.on('input', function () {
        prepare.prop('disabled', this.value !== 'RESET');
    });

    prepare.on('click', () => {
        const attempt = dialog;
        prepare.prop('disabled', true);
        status.text('Preparing setup credentials…');
        $.ajax({url: panel.dataset.prepareUrl, method: 'POST', dataType: 'json',
            data: {confirmation: confirmation.val()}})
            .done(result => {
                if (attempt !== dialog) return;
                token = result.token;
                credentials.val('Username: ' + result.username + '\nPassword: ' + result.password);
                $('#factory-reset-warning').prop('hidden', true);
                $('#factory-reset-credentials').prop('hidden', false);
                prepare.prop('hidden', true);
                execute.prop('hidden', false);
                status.text('');
            }).fail(() => {
                if (attempt !== dialog) return;
                status.text('Unable to prepare a factory reset.');
                prepare.prop('disabled', false);
            });
    });

    $('#factory-reset-copy').on('click', async () => {
        try {
            await navigator.clipboard.writeText(credentials.val());
            status.text('Setup credentials copied.');
        } catch (_) {
            credentials[0].select();
            status.text('Setup credentials selected. Use your keyboard to copy them.');
        }
    });

    execute.on('click', () => {
        const attempt = dialog;
        execute.prop('disabled', true);
        status.text('Erasing data and restarting Tautullby…');
        $.ajax({url: panel.dataset.resetUrl, method: 'POST', dataType: 'json', data: {token: token}})
            .done(() => {
                if (attempt !== dialog) return;
                token = null;
                execute.prop('hidden', true);
                $('#factory-reset-cancel').text('Close');
                waitForSetup(Date.now() + 60000, attempt);
            }).fail(() => {
                if (attempt !== dialog) return;
                status.text('Unable to confirm the reset. Check the service log before trying again.');
                execute.prop('disabled', false);
            });
    });

    modal.on('hide.bs.modal', () => {
        dialog++;
        clearTimeout(timer);
    }).on('hidden.bs.modal', () => {
        token = null;
        confirmation.val('');
        credentials.val('');
        status.text('');
        $('#factory-reset-warning').prop('hidden', false);
        $('#factory-reset-credentials').prop('hidden', true);
        $('#factory-reset-cancel').text('Cancel');
        prepare.prop({hidden: false, disabled: true});
        execute.prop({hidden: true, disabled: false});
        proceed.prop('hidden', true);
    });
});
