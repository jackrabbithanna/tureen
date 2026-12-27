"""Collection-aware text imports and a bounded, sequential file review queue. A file is read here and handed to
the engine as an artifact, which extracts it as a job (`documents/extract`) and holds it for review; adding is the
engine's job too (`documents/import`). What an outside MCP server offers to read is imported the same way, from the bytes
the window holds (`save_resource`)."""
from gettext import gettext as _
from typing import NamedTuple

from gi.repository import Gtk, Gio, GLib

from ..directory import read_text, text_params, view_media, view_member
from ..engine.artifacts import write_whole
from ..image_files import texture
from ..knowledge import MAX_FILE, check_caption, make_document
from ..notifications import plain
from ..run_words import origin_words
from .json_view import TextEditor, code_view, editor_frame
from .collection_views import CollectionDestination
from .knowledge_common import WorkDialog, actions, button, field, label, plain_editor, preview_text


# The most characters a resource's name gives a document's title and file name.
NAME_MOST = 200


class TextImportDialog(TextEditor):
    def __init__(self, context, collection_id=None):
        super().__init__('', self.save, title=_('Add Text'),
                         hint=_('Paste text, choose a collection, and review it before adding.'),
                         apply_label=_('Add to Collection'))
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.closed = False
        self.waiting = None
        self.connect('closed', self._closed)
        self.destination = CollectionDestination(context, self, collection_id)
        self.title_entry = Gtk.Entry()
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        fields.append(self.destination)
        field(fields, _('Document title'), self.title_entry)
        self.content_box.prepend(fields)
        plain_editor(self)

    def _closed(self, *args):
        self.closed = True
        if self.waiting:
            self.waiting()

    def save(self, text):
        try:
            target = self.destination.require()
            make_document(self.title_entry.get_text(), text)  # what the engine refuses, said at once
        except ValueError as exc:
            self.show_error(exc)
            return False

        def started(result, error):
            if error:
                self.saved(None, error)
            elif not self.closed:
                self.waiting = self.directory.wait_job(result['jobId'], ended)

        def ended(job, error):
            self.waiting = None
            if error or job is None or job['state'] != 'completed':
                self.saved(None, error or (job or {}).get('error') or _('Operation stopped'))
            else:
                self.saved(job['result'], None)
        engine, title = self.engine, self.title_entry.get_text()
        self.directory.call(lambda: engine.import_document(dict(text_params(engine, text), title=title,
                                                                collectionId=target['id'])), started)
        self.apply_button.set_sensitive(False)
        self.destination.set_sensitive(False)
        self.title_entry.set_sensitive(False)
        self.editor.set_editable(False)
        return False

    def saved(self, result, error):
        if self.closed:
            return
        if error:
            self.show_error(error)
            self.apply_button.set_sensitive(True)
            self.destination.set_sensitive(True)
            self.title_entry.set_sensitive(True)
            self.editor.set_editable(True)
        elif result['warning']:
            self.show_error(_('Added to Collection — Needs Attention') + '\n' + result['warning'])
            self.apply_button.set_label(_('Close'))
            self.apply_button.set_sensitive(True)
            self.on_apply = lambda text: None
        else:
            self.close()


class Resource(NamedTuple):
    """What an outside MCP server gave, in the place of a file of `FileImportDialog`: its `name` as a file's, its bytes, and
    where it came from, the server's name and its address as shown, which the document keeps."""
    name: str
    data: bytes
    server: str
    address: str

    def get_basename(self):
        return self.name


def save_resource(context, parent, kind, data, served):
    """Open the library's import on a resource (`attached_text.Served`) read before: nothing is asked of its server. `kind`
    is `text`, `image` or `pdf`, which the import tells from the bytes and the end of the name: a text named as a PDF is
    given the end of a text's, and a PDF that of a PDF's."""
    name = ' '.join(plain(served.name).split()) or ' '.join(plain(served.address).split()) or _('Text')
    name = name[:NAME_MOST]
    is_pdf = name.lower().endswith('.pdf')
    if kind == 'text' and is_pdf:
        name += '.txt'
    elif kind == 'pdf' and not is_pdf:
        name += '.pdf'
    dialog = FileImportDialog(context, files=[Resource(name, data, served.server, served.address)],
                              title=_('Save to Collection'),
                              about=plain(origin_words({'kind': 'server', 'server': served.server, 'address': served.address})))
    dialog.present(parent)
    return dialog


class FileImportDialog(WorkDialog):
    """Files read here, extracted and reviewed one at a time, and added to the collection chosen. With `files`
    (`Gio.File`s, as Open with hands them over) they are in it already, named, and Import starts them once a
    collection is chosen; with none, Choose Files… picks them. A `Resource` stands among them as a file does; `title`
    and `about` are then the dialog's and the words under the choice of a collection."""
    def __init__(self, context, collection_id=None, files=None, title=None, about=None):
        super().__init__(title or _('Add Files'), width=760, height=720)
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.items = []
        self.current = None
        self.job = None
        self.destination = CollectionDestination(context, self, collection_id)
        self.box.append(self.destination)
        self.box.append(label(about or _('Import PDF or UTF-8 text files, including Markdown and source code, or images (PNG, JPEG, GIF, WebP) for a collection whose embedding model accepts images. Maximum size: 50 MiB per file. Review one file at a time before adding.')))
        self.given = list(files or ())
        self.choose = button(_('Import'), lambda *args: self.start_files(self.given)) if self.given else \
            button(_('Choose Files…'), self.choose_files)
        self.choose.add_css_class('suggested-action')
        self.header.pack_end(self.choose)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for file in self.given:
            self.rows.append(label(file.get_basename()))
        self.box.append(Gtk.ScrolledWindow(child=self.rows, max_content_height=120,
                        propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False)
        self.box.append(self.preview)
        self.filename = label()
        self.preview.append(self.filename)
        self.title_entry = Gtk.Entry()
        field(self.preview, _('Document title'), self.title_entry)
        self.picture = Gtk.Picture(can_shrink=True, height_request=240, visible=False)
        self.preview.append(self.picture)
        self.editor = code_view(language=None)
        self.content_label = label(_('Extracted content (read-only)'))
        self.preview.append(self.content_label)
        self.preview.append(editor_frame(self.editor, min_content_height=200))
        self.notice = label()
        self.preview.append(self.notice)
        self.add = button(_('Add to Collection'), self.save)
        self.add.add_css_class('suggested-action')
        self.skip_button = button(_('Skip'), self.skip)
        self.retry_button = button(_('Retry'), self.retry)
        self.footer = actions(self.add, self.skip_button, self.retry_button)
        for side in ('start', 'end', 'top', 'bottom'):
            getattr(self.footer, 'set_margin_' + side)(12)
        self.footer.set_visible(False)
        self.toolbar.add_bottom_bar(self.footer)
        self._disconnect = self.directory.connect('knowledge', self.update_saved)
        self.connect('closed', self.stop)

    def choose_files(self, *args):
        try:
            self.destination.require()
        except ValueError as exc:
            self.show_error(exc)
            return
        supported = Gtk.FileFilter(name=_('Text, PDF, and image files'))
        for mime in ('text/*', 'application/pdf', 'application/json', 'application/xml', 'application/javascript',
                     'image/png', 'image/jpeg', 'image/gif', 'image/webp'):
            supported.add_mime_type(mime)
        for pattern in ('*.md', '*.markdown', '*.txt', '*.py', '*.rs', '*.js', '*.ts', '*.json', '*.pdf'):
            supported.add_pattern(pattern)
        all_files = Gtk.FileFilter(name=_('All files'))
        all_files.add_pattern('*')
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(supported)
        filters.append(all_files)
        dialog = Gtk.FileDialog(title=_('Choose Text, PDF, or Image Files'), filters=filters)
        def selected(dialog, result):
            try:
                files = dialog.open_multiple_finish(result)
                if not self.closed:
                    self.start_files([files.get_item(n) for n in range(files.get_n_items())])
            except GLib.Error as exc:
                if not self.closed and not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                    self.show_error(exc)
        dialog.open_multiple(self.get_root(), self.cancel, selected)

    def start_files(self, files):
        if self.items or not files or self.closed:
            return
        try:
            self.collection_id = self.destination.require()['id']
        except ValueError as exc:
            self.show_error(exc)
            return
        self.destination.set_sensitive(False)
        self.destination.create.set_visible(False)
        self.choose.set_visible(False)
        self.error.set_visible(False)
        while self.rows.get_first_child() is not None:  # the files given, named before they were started
            self.rows.remove(self.rows.get_first_child())
        for file in files:
            status = label()
            self.rows.append(status)
            item = dict(file=file, status='queued', row=status, document=None, warnings=[])
            self.items.append(item)
            self.status(item, 'queued')
        self.advance()

    def status(self, item, state):
        item['status'] = state
        text = {'queued': _('Queued'), 'extracting': _('Extracting'), 'ready': _('Ready to Review'),
                'saving': _('Adding to Collection'), 'saved': _('Added to Collection — Preparing'),
                'failed': _('Needs Attention'), 'skipped': _('Skipped')}[state]
        item['row'].set_text(item['file'].get_basename() + ' · ' + text)

    def advance(self):
        self.current = next((i for i in self.items if i['status'] == 'queued'), None)
        self.preview.set_visible(self.current is not None)
        self.footer.set_visible(self.current is not None)
        if self.current:
            self.extract()
        else:
            self.box.append(label(_('Review complete. Added documents prepare in the background; their status is shown in the collection.')))

    def _job(self, item, call, params, title_error, done, left=None, stop=True):
        """Make `call(params)` on a worker, which begins the item's job; `done(result, error)` once it has ended,
        with what the job ended with, or why it did not complete. Closed meanwhile, the job is cancelled once its
        id arrives (`stop`), and is still followed: `left(job)` is told how it ended, to let go of what it left."""
        def ended(job, error):
            if self.closed:
                if left is not None and job is not None:
                    left(job)
                return
            if error or job is None or job['state'] != 'completed':
                done(None, error or (job or {}).get('error') or title_error)
            else:
                done(job['result'], None)

        def started(result, error):
            if error:
                if not self.closed:
                    done(None, error)
                return
            item['job'] = self.job = result['jobId']
            if self.closed and stop:  # closed while its job was asked for
                self.directory.call(self.engine.cancel_job, lambda *args: None, {'id': result['jobId']})
            self.directory.wait_job(result['jobId'], ended)
        self.directory.call(call, started, params)

    def extract(self):
        item = self.current
        self.status(item, 'extracting')
        self.filename.set_text(item['file'].get_basename())
        self.title_entry.set_text('')
        self.editor.get_buffer().set_text('')
        self.show_image(None)
        self.notice.set_text(_('Extracting text…'))
        self.add.set_sensitive(False)
        self.skip_button.set_sensitive(False)
        self.retry_button.set_visible(False)
        item['job'] = self.job = None
        engine, cancel = self.engine, self.cancel

        def extract():
            file = item['file']
            if isinstance(file, Resource):
                raw = file.data
            else:
                info = file.query_info('standard::size', Gio.FileQueryInfoFlags.NONE, cancel)
                if info.get_size() > MAX_FILE:
                    raise ValueError(_('Files must be no larger than 50 MiB.'))
                _ok, raw, _etag = file.load_contents(cancel)
            if len(raw) > MAX_FILE:
                raise ValueError(_('Files must be no larger than 50 MiB.'))
            if cancel.is_cancelled():  # closed while the file was read: nothing is sent
                raise ValueError(_('Operation stopped'))
            made = write_whole(engine, raw, 'application/octet-stream')
            return engine.extract_document({'artifactId': made['artifactId'], 'filename': file.get_basename()})

        def preview(record):
            """The preview as the dialog shows it: its text, and an image document's picture."""
            text = read_text(engine.read_preview, {'previewId': record['previewId']})
            media = view_media(engine.document_media({'previewId': record['previewId']})) \
                if record.get('mediaType') else None
            return dict(record, text=text, media=media)

        def extracted(record, error):
            if error:
                complete(None, error)
            else:
                self.directory.call(preview, read, record)

        def read(found, error):
            if self.closed:  # closed while the preview was read: let go of it
                if found is not None:
                    self._discard_preview(found['previewId'])
                return
            complete(None if error else (found, found['warnings']), error)

        def left(job):
            """Closed before the extraction was shown: the preview it made is let go."""
            if job['state'] == 'completed':
                self._discard_preview(job['result']['previewId'])

        def complete(result, error):
            if self.closed:
                return
            self.skip_button.set_sensitive(True)
            if error:
                self.status(item, 'failed')
                self.notice.set_text(str(error))
                self.retry_button.set_visible(True)
            else:
                item['document'], item['warnings'] = result
                self.status(item, 'ready')
                self.title_entry.set_text(item['document']['title'])
                self.show_image(item['document'].get('media'))
                self.editor.get_buffer().set_text(preview_text(item['document']))
                self.notice.set_text('\n'.join(item['warnings']))
                self.add.set_sensitive(True)
        self._job(item, lambda _params: extract(), None, _('Operation stopped'), extracted, left)

    def save(self, *args):
        item = self.current
        if not item or item['status'] != 'ready':
            return
        document = dict(item['document'], title=self.title_entry.get_text().strip() or item['document']['title'])
        params = {'previewId': document['previewId'], 'collectionId': self.collection_id, 'title': document['title']}
        if isinstance(item['file'], Resource):
            params['origin'] = {'server': item['file'].server, 'address': item['file'].address}
        if document.get('media'):
            buffer = self.editor.get_buffer()
            caption = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), False).strip()
            try:
                check_caption(caption)
            except ValueError as exc:
                self.notice.set_text(str(exc))
                return
            params['caption'] = caption
        def complete(result, error):
            if self.closed:
                return
            if error:
                self.status(item, 'ready')
                self.notice.set_text(str(error))
                self.add.set_sensitive(True)
                self.skip_button.set_sensitive(True)
            else:
                item['saved_id'] = result['id']
                self.status(item, 'saved')
                if result['warning']:
                    item['row'].set_text(document['title'] + ' · ' + _('Added to Collection — Needs Attention') + '\n' + result['warning'])
                item['document'] = None
                self.update_saved()
                self.advance()
        def left(job):
            """Closed while it was added: a preview the engine kept, as it does when adding failed, is let go."""
            if job['state'] != 'completed':
                self._discard_preview(params['previewId'])
        self._job(item, self.engine.import_document, params, _('Operation stopped'), complete, left, stop=False)
        self.status(item, 'saving')
        self.add.set_sensitive(False)
        self.skip_button.set_sensitive(False)

    def show_image(self, media):
        """Show an image document's picture with its editable description, or a text document's content."""
        self.picture.set_paintable(texture(media['data']) if media else None)
        self.picture.set_visible(media is not None)
        self.editor.set_editable(media is not None)
        self.content_label.set_text(_('Description (optional). It is shown with the image in answers and is not embedded.')
                                    if media else _('Extracted content (read-only)'))

    def skip(self, *args):
        if self.current and self.current['status'] in ('ready', 'failed'):
            self.status(self.current, 'skipped')
            self._discard(self.current)
            self.advance()

    def retry(self, *args):
        if self.current and self.current['status'] == 'failed':
            self.extract()

    def _discard(self, item):
        """Let the engine go of the item's preview."""
        document, item['document'] = item['document'], None
        if document:
            self._discard_preview(document['previewId'])

    def _discard_preview(self, preview_id):
        self.directory.call(self.engine.discard_preview, lambda *args: None, {'previewId': preview_id})

    def update_saved(self):
        if self.closed or not hasattr(self, 'collection_id'):
            return
        if any(item['status'] == 'saved' for item in self.items):
            self.directory.call(self.engine.get_collection, self._show_saved, {'id': self.collection_id})

    def _show_saved(self, found, error):
        if self.closed or error:
            return
        members = {m['id']: view_member(m) for m in (found or {}).get('documents', ())}
        for item in self.items:
            if item['status'] != 'saved':
                continue
            member = members.get(item.get('saved_id'))
            ready = member and member['status'] == 'complete' and member['chunks']
            failed = member and member['status'] in ('failed', 'interrupted')
            status = _('Ready to Search') if ready else _('Added to Collection — Needs Attention') if failed else _('Added to Collection — Preparing')
            item['row'].set_text(item['file'].get_basename() + ' · ' + status)

    def stop(self, *args):
        """Closed: the extraction at work is cancelled (one whose job is still being asked for, once it is), and
        every preview held is let go, also those its jobs bring after (`_job`)."""
        self._disconnect()
        for item in self.items:
            if item['status'] == 'extracting' and item.get('job'):
                self.directory.call(self.engine.cancel_job, lambda *args: None, {'id': item['job']})
            elif item['status'] == 'ready':
                self._discard(item)
