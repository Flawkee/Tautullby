(() => {
    const modal = $('#browse-path-modal');
    const list = $('#browse-path-list');
    const pathField = $('#browse-path');
    const status = $('#browse-path-status-message');
    let target;
    let filter = '';

    function browse(key, path) {
        status.text('Loading folders…');
        $('#select-browse-file').prop('disabled', true);
        getBrowsePath(key, path, filter).then((data) => {
            if (data.result === 'error') {
                status.text(data.message);
                return;
            }
            status.empty();
            pathField.val(data.path);
            $('#select-browse-file').prop('disabled', false);
            list.empty().parent().scrollTop(0);
            for (const item of data.data) {
                $('<li>').addClass(item.type + ' pointer')
                    .append($('<i>').addClass('fa fa-fw fa-' + item.icon), document.createTextNode(' ' + item.title))
                    .on('click', () => {
                        pathField.val(item.path);
                        if (item.type === 'folder') browse(item.key, null);
                    }).appendTo(list);
            }
        }).fail(() => status.text('Unable to read this path.'));
    }

    $(document).on('click', '[data-toggle="browse"]', function () {
        target = $($(this).data('target'));
        filter = $(this).data('filter');
        const description = $(this).data('description') || $('label').filter((_, label) => label.htmlFor === target.attr('id')).text();
        $('#browse-path-type').text(description);
        pathField.val('');
        list.empty();
        modal.modal('show');
        browse(null, target.val());
    });
    $('#select-browse-file').on('click', () => {
        if (target && pathField.val()) target.val(pathField.val()).trigger('change');
        modal.modal('hide');
    });
})();
