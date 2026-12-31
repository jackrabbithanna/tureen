"""Adaptive Knowledge Library, source selection, and retrieval inspection. Everything it reads and changes is the
engine's calls on the library (`engine.library`), made on workers; it reads again when the library changes
(the directory's `knowledge` signal) and shows the library's jobs as they move (its `jobs` signal)."""
import json
import time
from gettext import gettext as _, ngettext
from gi.repository import Adw, Gtk, Gio, GLib

from ..directory import ENDED, read_document, view_collection, view_index, view_member
from ..image_files import texture
from ..knowledge import LIMITS, check_caption
from ..notifications import plain
from ..run_words import origin_words
from .json_view import TextEditor


from .knowledge_common import (
    actions, button, clear, collection_options, collection_ready, config_label, document_status, dropdown, HostModels, IndexDialog, label,
    plain_editor, preview_text, section, verification_notice, WorkDialog,
)
from .collection_views import CollectionDialog, CollectionDestination, DocumentPicker
from .source_views import CollectionSearch, ChunkPicker
from .timeline import visible_line

# How many of the projects a collection is in are named; of others their number is said.
NAMED = 3


def projects_words(collection_id, projects):
    """Which of the `projects` (rows of `projects/list`, the active ones first) the collection is in, in words; '' for none."""
    held = [project for project in projects if collection_id in project['collectionIds']]
    names = [visible_line(project['name']) if project['archivedAt'] is None
             else _('{project} (archived)').format(project=visible_line(project['name'])) for project in held[:NAMED]]
    if not names:
        return ''
    if len(held) > NAMED:
        count = len(held) - NAMED
        return ngettext('In {first}, {second}, {third} and {n} more', 'In {first}, {second}, {third} and {n} more', count).format(
            first=names[0], second=names[1], third=names[2], n=count)
    return (_('In {project}'), _('In {first} and {second}'), _('In {first}, {second} and {third}'))[len(names) - 1].format(
        **({'project': names[0]} if len(names) == 1 else dict(zip(('first', 'second', 'third'), names))))


class KnowledgeView(Gtk.Box):
    def __init__(self, context):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.context = context
        self.engine, self.directory = context.engine, context.directory
        self.document_id = None
        self.collection_id = None
        self.collection_search = None  # Kept while one collection is shown, so a rebuild keeps its results.
        self.search_settings = {}  # Applied search settings by collection, kept while the app runs.
        self.library_scope = 'collections'
        self._library_choices = ['collections', 'all', 'ungrouped']
        self._refreshing_collections = False
        self.dialogs = []
        self.closed = False
        self._refresh_pending = False
        self._refresh_again = False
        self._render_key = None
        self.availability = {}
        self._availability_loading = set()
        self._file_cancels = []
        self._availability_cancels = []
        self._asking = set()  # what waits for a round trip before its dialog: asked again, it is ignored
        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.add_css_class('knowledge-sidebar')
        create = button(_('New Collection…'), self.new_collection)
        create.add_css_class('suggested-action')
        sidebar.append(create)
        self.collection_dropdown = dropdown([_('Collections'), _('All Documents'), _('Ungrouped Documents')])
        self.collection_dropdown.connect('notify::selected', self._library_changed)
        sidebar.append(label(_('Library')))
        sidebar.append(self.collection_dropdown)
        self.search = Gtk.SearchEntry(placeholder_text=_('Search documents'))
        self.search.connect('search-changed', self.refresh)
        sidebar.append(self.search)
        self._document_cache = []
        self._document_cursor = None
        self._append_documents = False
        self._job_records = []
        self._document_rows = {}
        self.more_documents = button(_('Load More'), self.load_more_documents)
        sidebar.append(self.more_documents)
        self.documents = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        sidebar.append(Gtk.ScrolledWindow(child=self.documents, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        sidebar_page = Adw.NavigationPage.new(sidebar, _('Knowledge Library'))
        detail_toolbar = Adw.ToolbarView()
        detail_toolbar.add_top_bar(Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False))
        self.detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                              margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
        detail_toolbar.set_content(Gtk.ScrolledWindow(child=self.detail, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.detail_page = Adw.NavigationPage.new(detail_toolbar, _('Document'))
        self.split = Adw.NavigationSplitView(sidebar=sidebar_page, content=self.detail_page,
                                             min_sidebar_width=220, max_sidebar_width=300)
        bin = Adw.BreakpointBin(child=self.split, vexpand=True, width_request=320, height_request=200)
        breakpoint = Adw.Breakpoint.new(Adw.BreakpointCondition.parse('max-width: 700sp'))
        breakpoint.add_setter(self.split, 'collapsed', True)
        bin.add_breakpoint(breakpoint)
        self.append(bin)
        self.jobs_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=12, margin_end=12)
        self.jobs_expander = Gtk.Expander(label=_('Background Tasks'), margin_start=12, margin_end=12, margin_bottom=12)
        self.jobs_expander.set_child(Gtk.ScrolledWindow(child=self.jobs_box, max_content_height=160, propagate_natural_height=True,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.append(self.jobs_expander)
        self._disconnect = [self.directory.connect('knowledge', self.refresh),
                            self.directory.connect('projects', self._projects_read),
                            self.directory.connect('jobs', self._job_moved)]
        self._in_projects = self._projects_key()
        self.connect('destroy', self._destroyed)
        self.refresh()

    def _projects_key(self):
        """What a collection's words say of the projects: they are read again at each move of a run, and most reads change none of it."""
        return [(each['id'], each['name'], each['archivedAt'] is None, each['collectionIds']) for each in self.directory.projects]

    def _projects_read(self):
        found = self._projects_key()
        if found != self._in_projects:
            self._in_projects = found
            self.refresh()

    def _destroyed(self, *args):
        self.closed = True
        for disconnect in self._disconnect:
            disconnect()
        self.close_dialogs()

    def close_dialogs(self):
        for cancel in self._file_cancels:
            cancel.cancel()
        for stop in self._availability_cancels:  # the engine lets go of the host
            stop()
        self._file_cancels.clear()
        self._availability_cancels.clear()
        self._availability_loading.clear()
        for dialog in list(self.dialogs):
            dialog.close()

    def present_dialog(self, dialog):
        self.dialogs.append(dialog)
        dialog.connect('closed', lambda *args: self.dialogs.remove(dialog) if dialog in self.dialogs else None)
        dialog.present(self.get_root())

    def error(self, message):
        dialog = Adw.AlertDialog(heading=_('Knowledge Library'), body=str(message))
        dialog.add_response('close', _('Close'))
        self.present_dialog(dialog)

    def _change(self, call, params):
        """Make a change on a worker; the library's notice shows it, and a refusal is shown."""
        self.directory.call(call, lambda result, error: self.error(error) if error and not self.closed else None,
                            params)

    def load_more_documents(self, *args):
        self._append_documents = True
        self.refresh()

    def refresh(self, *args):
        if self.closed:
            return
        if self._refresh_pending:
            self._refresh_again = True
            return
        self._refresh_pending = True
        previous_docs = list(self._document_cache) if self._append_documents else []
        cursor = self._document_cursor if self._append_documents else None
        self._append_documents = False
        query, document_id, scope = self.search.get_text().casefold(), self.document_id, self.library_scope
        engine = self.engine
        def fetch():
            following = None
            try:
                docs = []
                if scope != 'collections':
                    params = {'limit': 100}
                    if scope == 'ungrouped':
                        params['ungrouped'] = True
                    elif scope != 'all':
                        params['collectionId'] = scope
                    if query:
                        params['query'] = query
                    if cursor:
                        params['cursor'] = cursor
                    page = engine.list_documents(params)
                    docs, following = page['documents'], page.get('nextCursor')
                collections = [view_collection(c) for c in engine.list_collections()['collections']]
                collection = next((c for c in collections if c['id'] == scope), None)
                found = engine.get_collection({'id': scope}) if collection else None
                members = [view_member(m) for m in found['documents']] if found else []
                indexes = [view_index(i) for i in engine.list_indexes({'documentId': document_id})['indexes']] \
                    if document_id else []
                read = read_document(engine, document_id) if document_id else None
                document, memberships = read if read else (None, [])
                jobs = [job for job in engine.list_jobs()['jobs'] if job['kind'] in LIMITS]
                error = None
            except Exception as exc:
                docs, indexes, document, error = [], [], None, exc
                collections, collection, members, memberships, jobs = [], None, [], [], self._job_records
            def deliver():
                nonlocal docs
                self._refresh_pending = False
                if self.closed:
                    return False
                if query != self.search.get_text().casefold() or document_id != self.document_id or scope != self.library_scope:
                    self.refresh()
                    return False
                self._refreshing_collections = True
                self._library_choices = ['collections', 'all', 'ungrouped'] + [c['id'] for c in collections]
                self.collection_dropdown.set_model(Gtk.StringList.new(
                    [_('Collections'), _('All Documents'), _('Ungrouped Documents')] + [visible_line(c['name']) for c in collections]))
                self.collection_dropdown.set_selected(self._library_choices.index(scope) if scope in self._library_choices else 0)
                self._refreshing_collections = False
                if scope not in self._library_choices:
                    self.open_collection(None)
                    return False
                desired = set()
                for key, row in list(self._document_rows.items()):
                    if key == 'empty':
                        self.documents.remove(row)
                        del self._document_rows[key]
                self.more_documents.set_visible(scope != 'collections' and following is not None)
                self._document_cache = previous_docs + docs
                self._document_cursor = following
                docs = self._document_cache
                self.search.set_placeholder_text(_('Search collections') if scope == 'collections' else _('Search documents'))
                shown = 0
                if scope == 'collections':
                    for group in collections:
                        if query not in group['name'].casefold():
                            continue
                        desired.add(group['id'])
                        row = self._document_rows.get(group['id'])
                        words = '\n'.join(filter(None, (
                            _('{0}/{1} documents ready').format(group['ready'], group['documents']),
                            projects_words(group['id'], self.directory.projects))))
                        if row is not None:
                            row.set_title(visible_line(group['name']))
                            row.set_subtitle(words)
                            shown += 1
                            continue
                        row = Adw.ActionRow(title=visible_line(group['name']), subtitle=words, activatable=True, use_markup=False)
                        row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
                        row.connect('activated', lambda row, id=group['id']: self.open_collection(id))
                        self.documents.append(row)
                        self._document_rows[group['id']] = row
                        shown += 1
                else:
                    for doc in docs:
                        if query in (doc['title'] + '\n' + doc['filename']).casefold():
                            desired.add(doc['id'])
                            if doc['id'] in self._document_rows:
                                self._document_rows[doc['id']].set_title(doc['title'])
                                shown += 1
                                continue
                            count = doc['characters']
                            row = Adw.ActionRow(title=doc['title'], subtitle=ngettext('{0} character', '{0} characters', count).format(count), activatable=True, use_markup=False)
                            row.add_suffix(Gtk.Image(icon_name='go-next-symbolic'))
                            row.connect('activated', lambda row, id=doc['id']: self.open_document(id))
                            self.documents.append(row)
                            self._document_rows[doc['id']] = row
                            shown += 1
                for key in list(self._document_rows):
                    if key not in desired:
                        self.documents.remove(self._document_rows.pop(key))
                if not shown:
                    empty = label(_('No matches') if query else
                        _('Create a collection to organize text, files, and URLs.') if scope == 'collections' else
                        _('Add text, files, or URLs to a collection.'))
                    self.documents.append(empty)
                    self._document_rows['empty'] = empty.get_parent()
                key = (document_id, document['title'] if document else '',
                       document['content_hash'] if document else '',
                       json.dumps(document.get('web_source'), sort_keys=True) if document else '',
                       scope, tuple((c['id'], c['name']) for c in memberships),
                       tuple(collection.items()) if collection else (),
                       projects_words(collection['id'], self.directory.projects) if collection else '',
                       tuple(tuple(m.items()) for m in members),
                       tuple((i['id'], i['status'], i['chunks'], i['error'], self.availability.get(i['id'])) for i in indexes))
                if key != self._render_key:
                    self._render_key = key
                    if document:
                        self._show_document(document, indexes, memberships)
                    else:
                        self._show_collection(collection, members)
                self._check_availability(indexes)
                self._job_records = jobs
                self._jobs()
                if error:
                    self.error(error)
                if self._refresh_again:
                    self._refresh_again = False
                    self.refresh()
                return False
            GLib.idle_add(deliver)
        self.context.services.control.submit(fetch)

    def refresh_models(self, *args):
        self.availability.clear()
        self.refresh()

    def _library_changed(self, *args):
        if self._refreshing_collections:
            return
        n = self.collection_dropdown.get_selected()
        if n < len(self._library_choices):
            self.open_collection(self._library_choices[n])

    def open_collection(self, id):
        self.library_scope = id or 'collections'
        self.collection_id = id if id and id not in ('collections', 'all', 'ungrouped') else None
        self.document_id = None
        self.search.set_text('')
        self.split.set_show_content(bool(self.collection_id))
        self.refresh()

    def new_collection(self, *args, collection=None):
        self.present_dialog(CollectionDialog(self.context, self.open_collection, collection))

    def _show_collection(self, collection, members):
        clear(self.detail)
        if not collection:
            self.detail_page.set_title(_('Knowledge Library'))
            if self.library_scope == 'collections':
                page = Adw.StatusPage(title=_('Knowledge Collections'), icon_name='folder-symbolic',
                    description=_('Group documents into collections, then select a collection in chat to ask questions about its content.'))
                page.set_child(button(_('Create Collection…'), self.new_collection))
                self.detail.append(page)
            else:
                self.detail.append(label(_('Select a document to inspect it. New imports always ask for a destination collection.')))
                self.detail.append(self.import_actions())
            return
        self.detail_page.set_title(visible_line(collection['name']))
        self.detail.append(label(_('{0}/{1} documents ready').format(collection['ready'], collection['documents'])))
        projects = projects_words(collection['id'], self.directory.projects)
        if projects:
            self.detail.append(label(projects))
        self.detail.append(label(_('Add text, files, or URLs to this collection. Tureen prepares the documents automatically so chats can search them.')))
        self.detail.append(self.import_actions())
        self.detail.append(button(_('Add Existing Documents…'), lambda *args: self.present_dialog(DocumentPicker(self.context, collection['id'], self.refresh))))
        if collection_ready(collection):
            use = button(_('Use in New Chat'), lambda *args: self.use_collection(collection))
            use.add_css_class('suggested-action')
            self.detail.append(use)
        elif collection['documents']:
            self.detail.append(button(_('Prepare Documents'), lambda *args: self._build_collection(collection)))
        settings, _expander = section(self.detail, _('Embedding Details'))
        settings.append(label(config_label(collection)))
        settings.append(label(_('Chunk size: {0} characters · Overlap: {1} characters').format(collection['chunk_size'], collection['overlap'])))
        settings.append(label(collection['host']))
        unverified = verification_notice(self.context, collection['host_kind'])
        if unverified:
            settings.append(label(unverified))
        menu = Gio.Menu()
        menu_actions = Gio.SimpleActionGroup()
        for name, title, callback in (
                ('rename', _('Rename'), lambda: self._rename_collection(collection)),
                ('copy', _('Copy with New Settings'), lambda: self.new_collection(collection=collection)),
                ('host', _('Change Embedding Model'), lambda: self._collection_host(collection)),
                ('delete', _('Delete Collection'), lambda: self._delete_collection(collection))):
            action = Gio.SimpleAction.new(name, None)
            action.connect('activate', lambda a, p, callback=callback: callback())
            menu_actions.add_action(action)
            menu.append(title, 'collection.' + name)
        options = Gtk.MenuButton(label=_('Collection Options'), menu_model=menu)
        options.insert_action_group('collection', menu_actions)
        options.set_halign(Gtk.Align.START)
        self.detail.append(options)
        self.detail.append(self._search_for(collection))
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        rows.add_css_class('boxed-list')
        self.detail.append(rows)
        for member in members:
            status = document_status(member)
            if member['error']:
                status += '\n' + member['error']
            row = Adw.ActionRow(title=member['title'], subtitle=status, activatable=True, use_markup=False)
            row.connect('activated', lambda row, id=member['id']: self.open_document(id))
            remove = Gtk.Button(icon_name='list-remove-symbolic', tooltip_text=_('Remove from Collection'), valign=Gtk.Align.CENTER)
            remove.add_css_class('flat')
            remove.connect('clicked', lambda b, id=member['id']: self._change(
                self.engine.remove_from_collection, {'id': collection['id'], 'documentId': id}))
            row.add_suffix(remove)
            rows.append(row)

    def _search_for(self, collection):
        search = self.collection_search
        if search is None or search.collection['id'] != collection['id']:
            if search is not None:
                search.stop()
            search = self.collection_search = CollectionSearch(
                self.context, collection, self.search_settings.setdefault(collection['id'], {}))
        search.collection = collection
        search.show_summary()
        return search

    def import_actions(self):
        return actions(button(_('Add Text…'), self.add_text), button(_('Add Files…'), self.import_files),
                       button(_('Add URLs…'), self.add_urls))

    def use_collection(self, collection):
        root = self.get_root()
        if hasattr(root, 'new_chat_tab'):
            tab = root.new_chat_tab()
            tab.knowledge_control.load(collection_options(collection))
            tab.knowledge_control.on_change()
            tab.chat_input.entry.grab_focus()

    def _build_collection(self, collection):
        self._change(self.engine.build_collection, {'id': collection['id']})

    def _rename_collection(self, collection):
        dialog = Adw.AlertDialog(heading=_('Rename Collection'))
        entry = Gtk.Entry(text=collection['name'])
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_response_enabled('save', bool(entry.get_text().strip()))
        entry.connect('changed', lambda *args: dialog.set_response_enabled('save', bool(entry.get_text().strip())))
        dialog.connect('response', lambda d, r: self._change(self.engine.update_collection, {
            'id': collection['id'], 'name': entry.get_text().strip()}) if r == 'save' else None)
        self.present_dialog(dialog)

    def _delete_collection(self, collection):
        dialog = Adw.AlertDialog(heading=_('Delete Collection?'), body=_('Delete “{0}”? Its documents and embeddings stay in the library. Chats selecting this collection will need new sources; saved answers keep their original passages.').format(collection['name']))
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete Collection'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        def response(d, choice):
            if choice == 'delete':
                self._change(self.engine.delete_collection, {'id': collection['id']})
        dialog.connect('response', response)
        self.present_dialog(dialog)

    def _collection_host(self, collection):
        dialog = WorkDialog(_('Change Embedding Model'))
        hosts = HostModels(self.context, collection['host'], collection['model'], kind=collection['host_kind'])
        dialog.box.append(hosts)
        dialog.box.append(label(_('Choose a host and embedding model matching the collection’s original model digest. Embedding settings stay the same.')))
        dialog.connect('closed', lambda *args: hosts.stop())
        def save(*args):
            model = hosts.model()
            if not model or model.get('digest') != collection['digest']:
                dialog.show_error(_('Choose a model with the collection’s original digest.'))
                return
            self._change(self.engine.update_collection, {'id': collection['id'], 'host': hosts.host(),
                                                         'model': model['name'], 'digest': model['digest'],
                                                         'hostKind': hosts.kind()})
            dialog.close()
        dialog.header.pack_end(button(_('Save'), save))
        self.present_dialog(dialog)

    def _check_availability(self, indexes):
        if not self.get_sensitive():  # the window is closing
            return
        hosts = {(i['host'], i['host_kind']) for i in indexes if i['id'] not in self.availability}
        for host in hosts - self._availability_loading:
            self._availability_loading.add(host)
            selected = [i for i in indexes if (i['host'], i['host_kind']) == host]
            stopper = []

            def deliver(result, error, host=host, selected=selected, stopper=stopper):
                self._availability_loading.discard(host)
                if stopper and stopper[0] in self._availability_cancels:
                    self._availability_cancels.remove(stopper[0])
                if error is not None:
                    states = {i['id']: _('Unavailable: {0}').format(str(error)) for i in selected}
                else:
                    states = {}
                    for state in result['indexes']:
                        states[state['id']] = (
                            _('Original model available') if state['state'] == 'available' else
                            _('Unavailable: {0}').format(state['message']) if state['state'] == 'error' else
                            _('Unavailable — the original model changed or was removed. Choose a compatible server for searches.'))
                if not self.closed:
                    self.availability.update(states)
                    self.refresh()
            # Not every server lists its embedding models with the others, so each is asked for by name.
            stop = self.directory.search(host[0], host[1], self.engine.check_indexes,
                                         {'ids': [i['id'] for i in selected]}, deliver)
            stopper.append(stop)
            self._availability_cancels.append(stop)

    def open_document(self, id):
        self.document_id = id
        self.split.set_show_content(True)
        self.availability.clear()
        self.refresh()

    def _show_document(self, document, indexes, memberships=()):
        clear(self.detail)
        if not document:
            self.detail.append(label(_('Select a document to inspect its text and embeddings.')))
            return
        self.detail_page.set_title(document['title'])
        self.detail.append(label(document['title']))
        source = document.get('web_source')
        if source:
            self.detail.append(Gtk.LinkButton(uri=source['final_url'], label=_('Open Source URL'), halign=Gtk.Align.START))
            self.detail.append(label(source['final_url']))
            self.detail.append(label(_('Fetched: {0}').format(time.strftime('%Y-%m-%d %H:%M', time.localtime(source['fetched_at'])))))
            self.detail.append(button(_('Fetch Again…'), lambda *args: self.add_urls(
                url=source['source_url'], collections=memberships)))
        origin = document.get('origin')
        if origin_words(origin):  # plain text: Tureen opens no such address, and does not ask the server again
            self.detail.append(label(plain(origin_words(origin))))
            self.detail.append(label(_('Saved: {0}').format(time.strftime('%Y-%m-%d %H:%M', time.localtime(origin['saved_at'])))))
            if origin['kind'] == 'agent':  # the session whose agent saved it, where it is still there
                opens = button(_('Open Session'), lambda *args: self._open_session(origin['session_id']))
                opens.set_sensitive(bool(origin.get('is_open')))
                self.detail.append(actions(opens))
                if not origin.get('is_open'):
                    self.detail.append(label(_('The session was deleted.')))
        if memberships:
            self.detail.append(label(_('Collections: {0}').format(', '.join(c['name'] for c in memberships))))
        if self.collection_id:
            self.detail.append(button(_('Back to Collection'), lambda *args: self.open_collection(self.collection_id)))
        if document.get('media_type'):
            self._show_image(document)
            first = button(_('Edit Description'), lambda *args: self._caption(document))
        else:
            first = button(_('Preview Text'), lambda *args: self._preview(document))
        self.detail.append(actions(first,
                                   button(_('Create Embeddings'), lambda *args: self.present_dialog(IndexDialog(self.context, document, lambda: None))),
                                   button(_('Rename'), lambda *args: self._rename(document)),
                                   button(_('Delete Document'), lambda *args: self._delete(document=document))))
        self.detail.append(button(_('Add to Collection…'), lambda *args: self.assign_document(document)))
        for index in indexes:
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                            margin_start=12, margin_end=12, margin_top=12, margin_bottom=12)
            group.append(label(config_label(index)))
            group.append(label(self.availability.get(index['id'], _('Checking model availability…'))))
            group.append(label('{0}\n{1} · {2} · {3}'.format(index['host'],
                               time.strftime('%Y-%m-%d %H:%M', time.localtime(index['created_at'])), document_status(index),
                               _('Chunks: {0}').format(index['chunks']))))
            if index['error']:
                group.append(label(index['error']))
            unverified = verification_notice(self.context, index['host_kind'])
            if unverified:
                group.append(label(unverified))
            row_actions = [button(_('Inspect Chunks'), lambda *args, i=index: self.present_dialog(ChunkPicker(self.context, i))),
                           button(_('Check Model'), lambda *args, i=index: self._check_model(i)),
                           button(_('Delete Index'), lambda *args, i=index: self._delete(index=i))]
            if index['status'] in ('failed', 'interrupted'):
                row_actions.append(button(_('Retry'), lambda *args, i=index: self._retry(i)))
            group.append(actions(*row_actions))
            self.detail.append(Gtk.Frame(child=group))

    def _open_session(self, session_id):
        """Show the session whose agent saved the document, as a notification's Open does."""
        app = Gio.Application.get_default()
        if app is not None:
            app.activate_action('open-session', GLib.Variant('s', session_id))

    def assign_document(self, document):
        dialog = WorkDialog(_('Add to Collection'), height=320)
        destination = CollectionDestination(self.context, dialog, self.collection_id)
        dialog.box.append(label(document['title']))
        dialog.box.append(destination)
        adding = []  # the round trip of the Add asked: another waits for it

        def add(*args):
            if adding:
                return
            try:
                target = destination.require()
            except ValueError as exc:
                dialog.show_error(exc)
                return
            adding.append(True)

            def built(result, error):
                adding.clear()
                if error:
                    if not dialog.closed:
                        dialog.show_error(error)
                    return
                if not self.closed:
                    self.open_collection(target['id'])
                dialog.close()
            self.directory.call(self.engine.build_collection, built,
                                {'id': target['id'], 'documentIds': [document['id']]})
        dialog.header.pack_end(button(_('Add'), add))
        self.present_dialog(dialog)

    def _job_moved(self, notice):
        """A job's progress is shown as it comes; a job begun or ended reads the library again."""
        job = next((j for j in self._job_records if j['id'] == notice.get('id')), None)
        if 'state' not in notice:
            self.refresh()
        elif job is not None and not self.closed:
            job.update(state=notice['state'], status=notice['status'])
            if 'error' in notice:
                job['error'] = notice['error']
            self._jobs()

    @staticmethod
    def _progress(job):
        """What HEAD's library said of a job: its status as it works, how it ended once it has."""
        return {'queued': _('Queued'), 'canceled': _('Stopped'), 'failed': _('Failed'),
                'completed': _('Complete')}.get(job['state']) or job.get('status') or _('Queued')

    def _jobs(self):
        clear(self.jobs_box)
        jobs = sorted(self._job_records, key=lambda j: j['createdAt'])
        working = [j for j in jobs if j['state'] not in ENDED]
        active = len(working)
        self.jobs_expander.set_visible(bool(jobs))
        self.jobs_expander.set_label(_('Background Tasks · {0} running').format(active) if active else _('Recent Background Tasks'))
        for job in working + [j for j in jobs if j['state'] in ENDED][-3:]:
            row = Gtk.Box(spacing=6)
            row.append(label(job['title'] + ': ' + self._progress(job), hexpand=True))
            if job['state'] not in ENDED:
                row.append(button(_('Cancel'), lambda *args, j=job: self._cancel_job(j)))
            elif job.get('error'):
                row.append(button(_('Details'), lambda *args, j=job: self.error(j['error'])))
            self.jobs_box.append(row)

    def _cancel_job(self, job):
        def cancel():
            self._change(self.engine.cancel_job, {'id': job['id']})
        index_id = job.get('about', {}).get('indexId')
        if not index_id:
            cancel()
            return

        def found(result, error):
            if self.closed:
                return
            collections = result['collections'] if result else []
            if len(collections) < 2:
                cancel()
                return
            dialog = Adw.AlertDialog(heading=_('Stop Shared Embedding Build?'),
                                     body=_('These collections use this build: {0}. They will need a retry before chat search can use them.').format(
                                         ', '.join(c['name'] for c in collections)))
            dialog.add_response('keep', _('Keep Building'))
            dialog.add_response('stop', _('Stop Build'))
            dialog.set_default_response('keep')
            dialog.connect('response', lambda d, choice: cancel() if choice == 'stop' else None)
            self.present_dialog(dialog)
        self.directory.call(self.engine.list_collections, found, {'indexId': index_id})

    def _preview(self, document):
        dialog = TextEditor(preview_text(document), lambda text: None, title=document['title'],
                            hint=_('Saved source text. Use Fetch Again to update this URL document.') if document.get('web_source') else _('Saved source text. Import revised content as a new document.'), apply_label=_('Close'))
        dialog.editor.set_editable(False)
        plain_editor(dialog)
        self.present_dialog(dialog)

    def add_text(self, *args):
        from .knowledge_import import TextImportDialog
        self.present_dialog(TextImportDialog(self.context, self.collection_id))

    def add_urls(self, *args, url='', collections=()):
        """Add URLs to the collection shown, or to the first that holds the document fetched again."""
        from .url_import import URLImportDialog
        collection_id = self.collection_id
        if not collection_id and collections:
            collection_id = collections[0]['id']
        self.present_dialog(URLImportDialog(self.context, collection_id, url))

    def import_files(self, *args):
        from .knowledge_import import FileImportDialog
        self.present_dialog(FileImportDialog(self.context, self.collection_id))

    def _show_image(self, document):
        media = document.get('media')
        if media is None:
            self.detail.append(label(_('The stored image is missing. Import the image again.')))
            return
        picture = Gtk.Picture(can_shrink=True, height_request=280, halign=Gtk.Align.START,
                              alternative_text=document['title'])
        try:
            picture.set_paintable(texture(media['data']))
        except GLib.Error:
            picture.set_visible(False)
        self.detail.append(picture)
        self.detail.append(label('{0} × {1}'.format(media['width'], media['height'])))
        self.detail.append(label(document['text'] or _('No description. Answers name this image by its title only.')))

    def _caption(self, document):
        dialog = TextEditor(document['text'], lambda text: self._save_caption(document, text),
                            title=_('Edit Description'), apply_label=_('Save'), validate=check_caption,
                            hint=_('Shown with the image in answers. It is not embedded, so the image’s embeddings stay valid.'))
        plain_editor(dialog)
        self.present_dialog(dialog)

    def _save_caption(self, document, text):
        self._change(self.engine.update_document, {'id': document['id'], 'caption': text.strip()})
        return True

    def _rename(self, document):
        dialog = Adw.AlertDialog(heading=_('Rename Document'))
        entry = Gtk.Entry(text=document['title'])
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        def response(d, r):
            if r == 'save' and entry.get_text().strip():
                self._change(self.engine.update_document, {'id': document['id'], 'title': entry.get_text().strip()})
        dialog.connect('response', response)
        self.present_dialog(dialog)

    def _working(self, document=None, index=None):
        """Whether a job of the library this view has seen works on the document or the index."""
        key, value = ('documentId', document['id']) if document else ('indexId', index['id'])
        return any(j['state'] not in ENDED and j.get('about', {}).get(key) == value for j in self._job_records)

    def _delete(self, document=None, index=None):
        if self._working(document, index):
            self.error(_('Cancel this document’s indexing job before deleting it.'))
            return
        asked = ('delete', (document or index)['id'])
        if asked in self._asking:
            return
        self._asking.add(asked)

        def found(result, error):
            self._asking.discard(asked)
            if self.closed:
                return
            collections = result['collections'] if result else []
            dialog = Adw.AlertDialog(heading=_('Delete Document?') if document else _('Delete Embedding Index?'),
                                     body=_('Chats selecting this data will need new sources. Passages already saved with answers remain in chat history.') +
                                     ('\n' + _('The saved source text and all its indexes will be deleted.') if document else '\n' + _('The saved source text will be kept.')))
            if collections:
                dialog.set_body(dialog.get_body() + '\n\n' + _('Affected collections: {0}.').format(', '.join(c['name'] for c in collections)) +
                                ' ' + (_('This document will be removed from their membership.') if document else
                                       _('Their documents will need embeddings rebuilt.')))
            dialog.add_response('cancel', _('Cancel'))
            dialog.add_response('delete', _('Delete'))
            dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
            def response(d, r):
                if r == 'delete':
                    self._change(self.engine.delete_document if document else self.engine.delete_index,
                                 {'id': (document or index)['id']})
            dialog.connect('response', response)
            self.present_dialog(dialog)
        self.directory.call(self.engine.list_collections, found,
                            {'documentId': document['id']} if document else {'indexId': index['id']})

    def _retry(self, index):
        if self._working(index=index):
            return
        self._change(self.engine.build_index, {'id': index['id']})

    def _check_model(self, index):
        dialog = WorkDialog(_('Embedding Model Availability'), height=280)
        status = label(_('Checking…'))
        dialog.box.append(status)

        def checked(result, error):
            found = (result or {}).get('indexes')
            if error is None and not found:
                error = _('The reserved embedding index was deleted.')
            elif error is None and found[0]['state'] != 'available':
                error = found[0]['message']
            if not dialog.closed:
                status.set_text(str(error) if error else _('The original model is available on this host.'))
        stop = self.directory.search(index['host'], index.get('host_kind'), self.engine.check_indexes,
                                     {'ids': [index['id']]}, checked)
        dialog.connect('closed', lambda *args: stop())  # the engine lets go of the host
        self.present_dialog(dialog)
