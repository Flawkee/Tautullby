$(function () {
    const controls = $('#branding-logo-controls');
    const logoFile = $('#branding-logo-file');
    const uploadLogo = $('#branding-logo-upload');
    const resetLogo = $('#branding-logo-reset');
    const logoStatus = $('#branding-logo-status');
    const maxBytes = Number(controls.attr('data-max-bytes'));
    let hasCustomLogo = !resetLogo.prop('disabled');

    logoFile.on('change', function (event) {
        event.stopPropagation();
        uploadLogo.prop('disabled', !this.files.length);
        logoStatus.text('');
    });

    function updateBrandingLogo(reset) {
        const file = logoFile[0].files[0];
        if (!reset && !file) {
            return;
        }
        if (!reset && file.size > maxBytes) {
            logoStatus.text('The logo must be ' + maxBytes.toLocaleString('en-US') + ' bytes or smaller.');
            return;
        }

        const data = new FormData();
        if (reset) {
            data.append('reset', '1');
        } else {
            data.append('logo', file);
        }

        uploadLogo.add(resetLogo).add(logoFile).prop('disabled', true);
        logoStatus.text(reset ? 'Restoring the default logo…' : 'Uploading logo…');
        $.ajax({
            url: controls.attr('data-update-url'),
            type: 'POST',
            data: data,
            processData: false,
            contentType: false,
            dataType: 'json'
        }).done(function (response) {
            hasCustomLogo = Boolean(response.logo_url);
            $('img[data-default-logo]').each(function () {
                this.src = response.logo_url || this.dataset.defaultLogo;
            });
            logoFile.val('');
            logoStatus.text(reset ? 'Default logo restored.' : 'Custom logo saved.');
        }).fail(function (xhr) {
            logoStatus.text((xhr.responseJSON && xhr.responseJSON.message) || 'Unable to update the logo.');
        }).always(function () {
            logoFile.prop('disabled', false);
            uploadLogo.prop('disabled', !logoFile[0].files.length);
            resetLogo.prop('disabled', !hasCustomLogo);
        });
    }

    uploadLogo.on('click', function () { updateBrandingLogo(false); });
    resetLogo.on('click', function () { updateBrandingLogo(true); });
});
