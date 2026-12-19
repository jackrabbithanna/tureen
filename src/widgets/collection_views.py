"""Adaptive Knowledge Library, source selection, and retrieval inspection."""
from gettext import gettext as _
from gi.repository import GLib, Gtk



from .knowledge_common import button, clear, dropdown, embedding_params, field, IndexDialog, label, WorkDialog

# How long a destination waits for the collection it made to be told, before it stops waiting.
CREATED_SECONDS = 60

class CollectionDialog(IndexDialog):
    """A collection made, or one copied with new settings: `on_created(id)` once its job has prepared it."""
    def __init__(self, context, on_created, collection=None):
        super().__init__(context, dict(title=_('An embedding model makes documents searchable. It can differ from the model used for chat.')), on_created, collection)
        self.set_title(_('Copy Collection with New Settings') if collection else _('Create Collection'))
        self.name = Gtk.Entry(placeholder_text=_('Collection name'),
                              text=_('{0} (copy)').format(collection['name']) if collection else '')
        self.box.prepend(self.name)
        self.box.prepend(label(_('Collection name'), selectable=False, mnemonic_widget=self.name))
        # A copy holds the documents its collection holds now: read before it can be created.
        self.document_ids = None if collection else []
        self.waiting = None
        self.connect('closed', lambda *args: self.waiting and self.waiting())
        if collection:
            self.start.set_sensitive(False)

            def members(found, error):
                if self.closed:
                    return
                if error:
                    self.show_error(error)
                    return
                self.document_ids = [m['id'] for m in found['documents']] if found else []
                self.start.set_sensitive(True)
            context.directory.call(self.engine.get_collection, members, {'id': collection['id']})

    def _start(self, callback):
        try:
            if not self.name.get_text().strip():
                raise ValueError(_('Enter a collection name.'))
            params = dict(embedding_params(*self.settings(), self.host_models.kind()), name=self.name.get_text(),
                          documentIds=self.document_ids)
        except (ValueError, TypeError) as exc:
            self.show_error(exc)
            return
        self.start.set_sensitive(False)
        directory = self.context.directory

        def ended(job, error):
            self.waiting = None
            if self.closed:
                return
            self.start.set_sensitive(True)
            if error or job is None or job['state'] != 'completed':
                self.show_error(error or (job or {}).get('error') or _('Operation stopped'))
            else:
                callback(job['result']['id'])
                self.close()

        def started(result, error):
            if error:
                if not self.closed:
                    self.start.set_sensitive(True)
                    self.show_error(error)
                return
            if not self.closed:
                self.waiting = directory.wait_job(result['jobId'], ended)
        directory.call(self.engine.create_collection, started, params)


class CollectionDestination(Gtk.Box):
    """Explicit destination shared by all import dialogs, with in-place creation."""
    def __init__(self, context, owner, collection_id=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.context, self.owner = context, owner
        self.directory = context.directory
        self.dropdown = dropdown([])
        field(self, _('Destination collection'), self.dropdown)
        self.create = button(_('New Collection…'), self.new_collection)
        self.create.set_halign(Gtk.Align.START)
        self.append(self.create)
        self.refresh(collection_id)

    def refresh(self, collection_id=None):
        """Offer the collections of the library as the directory has them, `collection_id` chosen."""
        self.collections = list(self.directory.collections)
        self.dropdown.set_model(Gtk.StringList.new([_('Choose a collection')] + [c['name'] for c in self.collections]))
        self.dropdown.set_selected(next((n + 1 for n, c in enumerate(self.collections) if c['id'] == collection_id), 0))

    def selected(self):
        n = self.dropdown.get_selected()
        return self.collections[n - 1] if 0 < n <= len(self.collections) else None

    def require(self):
        collection = self.selected()
        if collection is None or self.directory.collection(collection['id']) is None:
            self.dropdown.grab_focus()
            raise ValueError(_('Choose a destination collection, or create a new one.'))
        return collection

    def new_collection(self, *args):
        dialog = CollectionDialog(self.context, self._created)
        dialog.present(self.owner)

    def _created(self, collection_id):
        """Choose the collection made, once the directory has it."""
        if self.directory.collection(collection_id) is not None:
            self.refresh(collection_id)
            return

        state = {'over': False}

        def finish():
            if not state['over']:
                state['over'] = True
                disconnect()
                self.disconnect(destroyed)
            return False

        def noticed():
            if self.directory.collection(collection_id) is not None:
                finish()
                self.refresh(collection_id)
        disconnect = self.directory.connect('knowledge', noticed)
        destroyed = self.connect('destroy', lambda *args: finish())
        # One that never appears (deleted at once by another client) is not waited for longer.
        GLib.timeout_add_seconds(CREATED_SECONDS, finish)


class DocumentPicker(WorkDialog):
    def __init__(self, context, collection_id, on_added):
        super().__init__(_('Add Existing Documents'))
        self.context, self.collection_id, self.on_added = context, collection_id, on_added
        self.engine = context.engine
        self.selected = set()
        self._adding = False  # the Add asked waits for its round trip
        self.documents = []
        self.cursor = None
        self._load_generation = 0
        self._rendered = set()
        self.search = Gtk.SearchEntry(placeholder_text=_('Search documents'))
        self.search.connect('search-changed', lambda *args: self._load_documents())
        self.box.append(self.search)
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.box.append(self.rows)
        self.add = button(_('Add'), self._add)
        self.add.add_css_class('suggested-action')
        self.header.pack_end(self.add)
        self.more_documents = button(_('Load More'), lambda *args: self._load_documents(append=True))
        self.box.append(self.more_documents)
        self._load_documents()

    def _load_documents(self, append=False):
        self._load_generation += 1
        generation = self._load_generation
        params = {'notIn': self.collection_id, 'limit': 100}
        if self.search.get_text():
            params['query'] = self.search.get_text()
        if append and self.cursor:
            params['cursor'] = self.cursor
        self.more_documents.set_sensitive(False)
        def loaded(page, error):
            if generation != self._load_generation:
                return
            self.more_documents.set_sensitive(True)
            if error:
                self.show_error(error)
                return
            if not append:
                self.documents = []
                self._rendered.clear()
                clear(self.rows)
            self.documents.extend(page['documents'])
            self.cursor = page.get('nextCursor')
            self.more_documents.set_visible(self.cursor is not None)
            self._render()
        self.run(lambda cancel: self.engine.list_documents(params), loaded)

    def _render(self, *args):
        query = self.search.get_text().casefold()
        for doc in self.documents:
            if doc['id'] in self._rendered:
                continue
            self._rendered.add(doc['id'])
            if query not in (doc['title'] + '\n' + doc['filename']).casefold():
                continue
            check = Gtk.CheckButton(child=label(doc['title'], selectable=False), active=doc['id'] in self.selected)
            check.connect('toggled', self._toggle, doc['id'])
            self.rows.append(check)
        if not self.documents:
            self.rows.append(label(_('All library documents are already in this collection.')))
        self.add.set_sensitive(bool(self.selected) and not self._adding)

    def _toggle(self, check, id):
        self.selected.add(id) if check.get_active() else self.selected.discard(id)
        self.add.set_sensitive(bool(self.selected) and not self._adding)

    def _add(self, *args):
        if self._adding:  # its round trip is pending
            return
        self._adding = True
        self.add.set_sensitive(False)

        def built(result, error):
            self._adding = False
            self.add.set_sensitive(bool(self.selected))
            if error:
                self.show_error(error)
            else:
                self.on_added()
                self.close()
        self.run(lambda cancel: self.engine.build_collection({'id': self.collection_id,
                                                              'documentIds': sorted(self.selected)}), built)


