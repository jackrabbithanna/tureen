"""Adaptive Knowledge Library, source selection, and retrieval inspection. The collections offered are the
directory's copy; searches, chunks and vectors are the engine's calls, made on workers."""
import copy
import json
import time
from gettext import gettext as _
from gi.repository import GLib, Gtk

from ..directory import view_media
from ..image_files import texture as decoded
from ..knowledge import (DEFAULT_RAG, validate_rag)
from ..notifications import plain
from ..run_words import origin_words
from ..vectors import SEARCH_METRICS
from .json_view import TextEditor


from .knowledge_common import (
    actions, button, clear, collection_options, config_label, dropdown, field, HostModels, label, section, unready_words, WorkDialog,
)
from .timeline import visible_line

def hit_picture(context, hit):
    """A thumbnail of an image hit, read on a worker; it says so if the image has left the library."""
    picture = Gtk.Picture(can_shrink=True, height_request=120, halign=Gtk.Align.START,
                          alternative_text=hit['title'], visible=False)
    missing = label(_('This image is no longer in the library.'), visible=False)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    box.append(picture)
    box.append(missing)

    def read():
        try:
            media = view_media(context.engine.document_media({'documentId': hit['media']['document_id']}))
        except Exception:
            media = None

        def show():
            texture = None
            if media:
                try:
                    texture = decoded(media['data'])
                except GLib.Error:
                    texture = None
            picture.set_paintable(texture)
            picture.set_visible(texture is not None)
            missing.set_visible(texture is None)
            return False
        GLib.idle_add(show)
    context.services.control.submit(read)
    return box


class SourcesView(Gtk.Expander):
    def __init__(self, snapshot, context=None):
        super().__init__(label=_('Sources used ({0})').format(len(snapshot['hits'])))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_child(box)
        self._cited = {}  # the word on each passage's row that it was cited, by its number
        box.append(label(_('Search query: {0}').format(snapshot['query'])))
        box.append(label(config_label(snapshot['config']) + '\n' + snapshot['host']))
        metric = snapshot.get('metric', 'cosine')
        box.append(label({
            'cosine': _('Cosine similarity · Higher is closer'),
            'euclidean': _('Euclidean distance (L2) · Lower is closer'),
            'manhattan': _('Manhattan distance (L1) · Lower is closer'),
        }.get(metric, _('Unknown similarity measure'))))
        if snapshot.get('collections'):
            box.append(label(_('Collections: {0}').format(', '.join(c['name'] for c in snapshot['collections']))))
        for i, hit in enumerate(snapshot['hits'], 1):
            pages = ', '.join(map(str, hit['pages']))
            value = (_('Similarity: {0:.4f}') if metric == 'cosine' else _('Distance: {0:.4f}')).format(hit['score'])
            title = '[S{0}] {1} · {2}'.format(i, hit['title'], value)
            if pages:
                title += ' · ' + _('Pages: {0}').format(pages)
            heading = Gtk.Box(spacing=6)
            heading.append(label(title, selectable=False))
            self._cited[i] = label(_('Cited'), selectable=False, visible=False, css_classes=['caption', 'accent'], valign=Gtk.Align.START)
            heading.append(self._cited[i])
            item = Gtk.Expander(label_widget=heading)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            source = hit.get('web_source')
            if source:
                content.append(Gtk.LinkButton(uri=source['final_url'], label=_('Open Source URL'), halign=Gtk.Align.START))
                content.append(label(source['final_url']))
                content.append(label(_('Fetched: {0}').format(time.strftime('%Y-%m-%d %H:%M', time.localtime(source['fetched_at'])))))
            elif origin_words(hit.get('origin')):
                content.append(label(plain(origin_words(hit['origin']))))
            if hit.get('media') and context is not None:
                content.append(hit_picture(context, hit))
            text = hit['text'] or (_('Image without a description.') if hit.get('media') else '')
            content.append(label(text + ('\n' + _('Shortened to fit the source budget.') if hit.get('truncated') else '')))
            item.set_child(content)
            box.append(item)
        box.append(label(_('Scores compare embeddings; they are not confidence estimates.')))

    def show_cited(self, numbers):
        """Say on their rows which passages, by number, the reply cites."""
        for number, word in self._cited.items():
            word.set_visible(number in numbers)


class CollectionSearch(Gtk.Box):
    """A test search of one collection, kept across rebuilds of the collection page so its results stay."""
    # The options a search of one collection may change; the rest come from the collection.
    SETTINGS = ('count', 'budget', 'metric', 'minimum', 'maximum', 'host', 'host_kind', 'model')

    def __init__(self, context, collection, settings=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.context, self.collection = context, collection
        # Shared with the page, which keeps them for this collection while the app runs.
        self.settings = {} if settings is None else settings
        self.cancel = None
        self.generation = 0
        self.append(label(_('Test Search'), selectable=False, css_classes=['heading']))
        self.append(label(_('Search this collection the way a chat would, with its embedding model and default settings.')))
        row = Gtk.Box(spacing=6)
        self.query = Gtk.SearchEntry(placeholder_text=_('Enter a search query'), hexpand=True)
        self.query.connect('activate', self.search)
        self.search_button = button(_('Search'), self.search)
        self.search_button.add_css_class('suggested-action')
        row.append(self.query)
        row.append(self.search_button)
        row.append(button(_('More Options…'), self.more_options))
        self.append(row)
        self.summary = label()
        self.summary.add_css_class('dim-label')
        self.append(self.summary)
        self.show_summary()
        self.error = label(visible=False)
        self.error.add_css_class('error')
        self.append(self.error)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.append(self.results)
        self.connect('destroy', lambda *args: self.stop())

    def options(self):
        options = collection_options(self.collection)
        options.update(self.settings)
        return options

    def show_summary(self):
        options = self.options()
        metric = {'cosine': _('Cosine similarity'), 'euclidean': _('Euclidean distance (L2)'),
                  'manhattan': _('Manhattan distance (L1)')}.get(options['metric'], options['metric'])
        parts = [metric, _('Maximum passages') + ': {0}'.format(options['count']),
                 _('Source budget (characters)') + ': {0}'.format(options['budget'])]
        if options['minimum'] is not None:
            parts.append(_('Minimum cosine similarity') + ': {0}'.format(options['minimum']))
        if options['maximum'] is not None:
            parts.append(_('Maximum distance') + ': {0}'.format(options['maximum']))
        self.summary.set_text(' · '.join(parts))

    def more_options(self, *args):
        dialog = SourcePicker(self.context, self.options(), self.apply, title=_('Search Settings'),
                              fixed_collections=True)
        dialog.query.set_text(self.query.get_text())
        dialog.present(self)
        return dialog

    def apply(self, options):
        """Keep the search settings a settings dialog applied, then search again if there is a query."""
        self.settings.clear()
        self.settings.update({key: options[key] for key in self.SETTINGS if key in options})
        self.show_summary()
        if self.query.get_text().strip():
            self.search()

    def stop(self):
        """Stop the search at work: the engine lets go of the host and the model."""
        self.generation += 1
        if self.cancel:
            self.cancel()
            self.cancel = None
        self.search_button.set_sensitive(True)

    def search(self, *args):
        query = self.query.get_text().strip()
        self.error.set_visible(False)
        if not query:
            self.error.set_text(_('Enter a search query.'))
            self.error.set_visible(True)
            return
        self.stop()
        generation = self.generation
        options = self.options()
        self.search_button.set_sensitive(False)

        def deliver(found, error):
            if generation != self.generation:
                return
            self.cancel = None
            self.search_button.set_sensitive(True)
            clear(self.results)
            if error:
                self.error.set_text(str(error))
                self.error.set_visible(True)
            else:
                view = SourcesView(found['snapshot'], self.context)
                view.set_expanded(True)
                self.results.append(view)
        self.cancel = self.context.directory.search(options.get('host', ''), options.get('host_kind'),
                                                    self.context.engine.search_collections,
                                                    {'options': options, 'query': query}, deliver)


class SourcePicker(WorkDialog):
    """The sources of a chat, or of a test search. `project_collections`: the ids of the collections of the project the chat is in,
    which have a heading of their own (`show_project`); none of them is switched on by it."""

    def __init__(self, context, options, on_apply=None, title=None, fixed_collections=False, project_collections=()):
        super().__init__(title or (_('Knowledge Sources') if on_apply else _('Test Search')))
        self.context, self.on_apply = context, on_apply
        self.directory = context.directory
        self.options = dict(copy.deepcopy(DEFAULT_RAG), **copy.deepcopy(options))
        self.collection_ids = set(self.options['collection_ids'])
        self.project_collections = frozenset(project_collections)
        self._searching = None  # what stops the test search at work
        self._read_sources()
        self._refreshing = False
        self.collection_search = Gtk.SearchEntry(placeholder_text=_('Search collections'))
        self.collection_search.connect('search-changed', lambda *args: self._render_sources())
        self.box.append(self.collection_search)
        self.collection_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.box.append(self.collection_box)
        self.search_settings, self.settings_expander = section(self.box, _('Search Settings'))
        self.config_dropdown = dropdown([config_label(c) for c in self.configs])
        self.config_dropdown.set_sensitive(False)
        field(self.search_settings, _('Embedding configuration (from selected collections)'), self.config_dropdown)
        for i, config in enumerate(self.configs):
            if config['id'] == self.options['config_id']:
                self.config_dropdown.set_selected(i)
                break
        if self.options['config_id'] and not any(c['id'] == self.options['config_id'] for c in self.configs):
            self.config_dropdown.set_selected(Gtk.INVALID_LIST_POSITION)
        self.host_models = HostModels(context, self.options['host'], self.options['model'],
                                      kind=self.options['host_kind'])
        self.search_settings.append(self.host_models)
        self.connect('closed', lambda *args: self.host_models.stop())
        self.search_settings.append(label(_('The query must use the same embedding configuration as the selected collections. A compatible server can be chosen here.')))
        if self.options['selection']:
            self.box.append(label(_('This chat has older individual sources. Applying a collection selection replaces them. Closing this dialog keeps them unchanged.')))
        self.count = Gtk.SpinButton.new_with_range(1, 20, 1)
        self.count.set_value(self.options['count'])
        self.budget = Gtk.SpinButton.new_with_range(256, 64000, 256)
        self.budget.set_value(self.options['budget'])
        for title, widget in [(_('Maximum passages'), self.count), (_('Source budget (characters)'), self.budget)]:
            self.search_settings.append(label(title))
            self.search_settings.append(widget)
        self.search_settings.append(label(_('Similarity measure')))
        self.metric_dropdown = dropdown([_('Cosine similarity'), _('Euclidean distance (L2)'), _('Manhattan distance (L1)')])
        metric = self.options['metric']
        self.metric_dropdown.set_selected(SEARCH_METRICS.index(metric) if metric in SEARCH_METRICS else Gtk.INVALID_LIST_POSITION)
        self.search_settings.append(self.metric_dropdown)
        self.metric_notice = label()
        self.search_settings.append(self.metric_notice)
        self.threshold_label = label()
        self.search_settings.append(self.threshold_label)
        self.threshold = Gtk.Entry()
        self.search_settings.append(self.threshold)
        self._metric_changed(clear_threshold=False)
        threshold = self.options['minimum'] if metric == 'cosine' else self.options['maximum']
        self.threshold.set_text('' if threshold is None else str(threshold))
        self.metric_dropdown.connect('notify::selected', self._metric_changed)
        self.test_box, self.test_expander = section(self.box, _('Test Search'), expanded=on_apply is None)
        self.query = Gtk.Entry(placeholder_text=_('Enter a search query'))
        self.test_box.append(self.query)
        self.search_button = button(_('Test Search'), self._search)
        self.test_box.append(self.search_button)
        self.results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.test_box.append(self.results)
        if on_apply:
            apply = button(_('Apply'), self._apply)
            apply.add_css_class('suggested-action')
            self.header.pack_end(apply)
        self.config_dropdown.connect('notify::selected', self._config_changed)
        self._render_sources()
        if fixed_collections:
            # Settings for a search of the collections given; only how they are searched changes.
            self.collection_search.set_visible(False)
            self.collection_box.set_sensitive(False)
            self.settings_expander.set_expanded(True)
        self._disconnect_sources = self.directory.connect('knowledge', self._refresh_sources)
        self.connect('closed', lambda *args: self._disconnect_sources())

    def _closed(self, *args):
        super()._closed(*args)
        self._stop_search()

    def _read_sources(self):
        """The collections and the configurations they use, as the directory has them."""
        self.collections = list(self.directory.collections)
        self.configs = [c for c in self.directory.configs.values()
                        if any(group['config_id'] == c['id'] for group in self.collections)]

    def _refresh_sources(self):
        if self.closed:
            return
        config = self.config()
        id = config['id'] if config else None
        self._read_sources()
        self._refreshing = True
        self.config_dropdown.set_model(Gtk.StringList.new([config_label(c) for c in self.configs]))
        self.config_dropdown.set_selected(next((i for i, c in enumerate(self.configs) if c['id'] == id),
                                               Gtk.INVALID_LIST_POSITION if id else 0))
        self._refreshing = False
        self._render_sources()

    def config(self):
        i = self.config_dropdown.get_selected()
        return self.configs[i] if i < len(self.configs) else None

    def _config_changed(self, *args):
        if self._refreshing:
            return
        self.collection_ids.clear()
        config = self.config()
        if config:
            self.host_models.desired_model = config['model']
            self.host_models.refresh()
        self._render_sources()

    def metric(self):
        n = self.metric_dropdown.get_selected()
        return SEARCH_METRICS[n] if n < len(SEARCH_METRICS) else None

    def _metric_changed(self, *args, clear_threshold=True):
        metric = self.metric()
        cosine = metric == 'cosine'
        self.threshold_label.set_text(_('Minimum cosine similarity') if cosine else _('Maximum distance'))
        self.threshold.set_placeholder_text(_('No minimum') if cosine else _('No maximum'))
        if clear_threshold:
            self.threshold.set_text('')
            clear(self.results)
        self.metric_notice.set_text({
            'cosine': _('Higher is closer (−1 to 1). This is the default for semantic search.'),
            'euclidean': _('Lower is closer. With normalized embeddings, Euclidean and cosine usually rank results alike.'),
            'manhattan': _('Lower is closer. Adds absolute differences between vector components and can rank results differently from cosine.'),
        }.get(metric, _('Choose a supported similarity measure.')))

    def show_project(self, project_collections):
        """The project's collections, or the project, are others now: what is switched on stays on."""
        self.project_collections = frozenset(project_collections)
        if not self.closed:
            self._render_sources()

    def _render_sources(self):
        self._render_collections(self.config())

    def _render_collections(self, config):
        clear(self.collection_box)
        self.collection_box.append(label(_('Collections')))
        self.collection_box.append(label(_('Choose collections to search. New documents added to them are included automatically. All documents must be ready.')))
        self.collection_checks = {}
        missing = self.collection_ids - {c['id'] for c in self.collections}
        if missing:
            self.collection_box.append(label(_('Some selected collections were deleted. Choose sources again.')))
            self.collection_box.append(button(_('Clear missing collections'), lambda *args: self._clear_collections(missing)))
        wanted = self.collection_search.get_text().casefold()
        shown = [collection for collection in self.collections if wanted in collection['name'].casefold()]
        groups = [(None, shown)]
        if any(collection['id'] in self.project_collections for collection in self.collections):
            groups = [(title, [each for each in shown if (each['id'] in self.project_collections) is ours])
                      for title, ours in ((_('Project Collections'), True), (_('Other Collections'), False))]
        for title, collections in groups:
            if title and collections:
                self.collection_box.append(label(title, selectable=False, css_classes=['heading'],
                                                 accessible_role=Gtk.AccessibleRole.HEADING))
            for collection in collections:
                check = Gtk.CheckButton(child=label(self._words(collection, config), selectable=False),
                                        sensitive=self._fits(collection, config),
                                        active=collection['id'] in self.collection_ids)
                check.connect('toggled', self._select_collection, collection)
                self.collection_checks[collection['id']] = (check, collection)
                self.collection_box.append(check)
        if self.collections and not self.collection_checks:
            self.collection_box.append(label(_('No matching collections')))
        if not self.collections:
            self.collection_box.append(label(_('Create a collection and add text, files, or URLs in the Knowledge Library.')))
            self.collection_box.append(button(_('Open Knowledge Library'), self.open_library))

    def _fits(self, collection, config):
        """Whether the collection can be searched with those chosen, the first of which decided the embedding settings, `config`."""
        return not self.collection_ids or (config is not None and collection['config_id'] == config['id'])

    def _words(self, collection, config):
        """What a collection's row says: its name, its documents and, in words, each reason it cannot be searched as it is."""
        return '\n'.join(filter(None, (
            _('{0} · {1}/{2} documents ready').format(visible_line(collection['name']), collection['ready'], collection['documents']),
            unready_words(collection),
            '' if self._fits(collection, config) else
            _('Uses different embedding settings. Clear the current selection to choose this collection.'))))

    def _clear_collections(self, ids):
        self.collection_ids.difference_update(ids)
        self._render_sources()

    def open_library(self, *args):
        root = self.get_root()
        if hasattr(root, 'section_stack'):
            self.close()
            root.section_stack.set_visible_child_name('knowledge')

    def _select_collection(self, check, collection):
        if check.get_active():
            first = not self.collection_ids
            self.collection_ids.add(collection['id'])
            if first:
                self._refreshing = True
                self.config_dropdown.set_selected(next(n for n, c in enumerate(self.configs) if c['id'] == collection['config_id']))
                self._refreshing = False
                self.host_models.desired_model = collection['model']
                self.host_models.select_host(collection['host'], collection['host_kind'])
                self.host_models.refresh()
        else:
            self.collection_ids.discard(collection['id'])
        config = self.config()
        # Keep the focused row alive while changing compatibility.
        for widget, value in self.collection_checks.values():
            widget.set_sensitive(self._fits(value, config))
            widget.get_child().set_text(self._words(value, config))

    def current_options(self):
        config, model = self.config(), self.host_models.model()
        options = dict(enabled=True, config_id=config['id'] if config else None,
                       host=self.host_models.host(), host_kind=self.host_models.kind(),
                       model=model['name'] if model else '', selection={},
                       collection_ids=sorted(self.collection_ids),
                       count=self.count.get_value_as_int(), budget=self.budget.get_value_as_int(),
                       metric=self.metric(), minimum=None, maximum=None)
        if not options['collection_ids']:
            raise ValueError(_('Select at least one collection. Create collections in Knowledge first if needed.'))
        if self.threshold.get_text().strip():
            options['minimum' if self.metric() == 'cosine' else 'maximum'] = float(self.threshold.get_text())
        validate_rag(options)
        if model is None or config is None or model.get('digest') != config['digest']:
            raise ValueError(_('This model digest does not match the selected embedding configuration.'))
        return options

    def _apply(self, *args):
        try:
            self.on_apply(self.current_options())
            self.close()
        except (ValueError, TypeError) as exc:
            self.show_error(exc)

    def _search(self, *args):
        try:
            options = self.current_options()
            query = self.query.get_text().strip()
            if not query:
                raise ValueError(_('Enter a search query.'))
        except (ValueError, TypeError) as exc:
            self.show_error(exc)
            return
        self.search_button.set_sensitive(False)
        self.error.set_visible(False)
        self._stop_search()

        def completed(found, error):
            self._searching = None
            if self.closed:
                return
            self.search_button.set_sensitive(True)
            clear(self.results)
            if error:
                self.show_error(error)
            else:
                view = SourcesView(found['snapshot'], self.context)
                view.set_expanded(True)
                self.results.append(view)
        self._searching = self.directory.search(options.get('host', ''), options.get('host_kind'),
                                                self.context.engine.search_collections,
                                                {'options': options, 'query': query}, completed)

    def _stop_search(self):
        """Stop the test search at work, as a new one, a change of its options or closing does."""
        if self._searching is not None:
            self._searching()
            self._searching = None


class ChunkPicker(WorkDialog):
    def __init__(self, context, index, selected=None, on_apply=None):
        super().__init__(_('Document Chunks'))
        self.context, self.index = context, index
        self.engine = context.engine
        self._reading_vector = False  # a vector is being read: another Inspect waits for it
        self.selected = None if selected is None else set(selected)
        self.on_apply = on_apply
        self.all_ids = None
        self.checks = []
        self.cursor = None
        self.box.append(label(index['title']))
        if on_apply:
            self.box.append(actions(button(_('Select all'), lambda *args: self._all(True)),
                                    button(_('Select none'), lambda *args: self._all(False))))
            self.header.pack_end(button(_('Apply'), self._apply))
        self.rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.box.append(self.rows)
        self.more = button(_('Load more chunks'), self._load)
        self.box.append(self.more)
        self._load()
        if on_apply:
            def loaded(ids, error):
                if error:
                    self.show_error(error)
                else:
                    self.all_ids = ids
                    for check in self.checks:
                        check.set_sensitive(True)
            self.run(lambda cancel: set(self.engine.chunk_ids({'indexId': self.index['id']})['ids']), loaded)

    def _all(self, all):
        self.selected = None if all else set()
        clear(self.rows)
        self.checks = []
        self.cursor = None
        self._load()

    def _apply(self, *args):
        self.on_apply(None if self.selected is None else sorted(self.selected))
        self.close()

    def _toggle(self, check, id):
        if self.selected is None:
            self.selected = set(self.all_ids or ())
        if check.get_active():
            self.selected.add(id)
        else:
            self.selected.discard(id)

    def _load(self, *args):
        self._load_generation = getattr(self, '_load_generation', 0) + 1
        generation = self._load_generation
        params = {'indexId': self.index['id']}
        if self.cursor:
            params['cursor'] = self.cursor
        self.more.set_sensitive(False)
        def loaded(page, error):
            if generation != self._load_generation:
                return
            self.more.set_sensitive(True)
            if error:
                self.show_error(error)
                return
            for chunk in page['chunks']:
                group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
                if self.on_apply:
                    check = Gtk.CheckButton(label=_('Chunk {0}').format(chunk['ordinal'] + 1))
                    check.set_active(self.selected is None or chunk['id'] in self.selected)
                    check.connect('toggled', self._toggle, chunk['id'])
                    check.set_sensitive(self.all_ids is not None)
                    self.checks.append(check)
                    group.append(check)
                expander = Gtk.Expander(label=_('Characters {0}–{1}').format(chunk['start'], chunk['end']))
                expander.set_child(label(chunk['text']))
                group.append(expander)
                group.append(button(_('Inspect vector'), lambda *args, chunk=chunk: self._vector(chunk)))
                self.rows.append(group)
            self.cursor = page.get('nextCursor')
            self.more.set_visible(self.cursor is not None)

        self.run(lambda cancel: self.engine.list_chunks(params), loaded)

    def _vector(self, chunk):
        if self._reading_vector:
            return
        self._reading_vector = True

        def read(found, error):
            self._reading_vector = False
            if error:
                self.show_error(error)
                return
            if found is None:
                self.show_error(_('This vector was deleted.'))
                return
            dialog = TextEditor(json.dumps(found['values'], indent=2), lambda text: None,
                                title=_('Embedding Vector'), hint=_('Stored normalized vector. Changes are not saved.'), apply_label=_('Close'))
            dialog.editor.set_editable(False)
            self.connect('closed', lambda *args: dialog.close())
            dialog.present(self)
        self.run(lambda cancel: self.engine.read_vector({'chunkId': chunk['id']}), read)


class KnowledgeControl(Gtk.Box):
    def __init__(self, context, on_change):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, margin_start=12, margin_end=12)
        self.context, self.on_change = context, on_change
        self.directory = context.directory
        self.options = copy.deepcopy(DEFAULT_RAG)
        self.dialog = None
        self.project_collections = ()  # of the project the chat is in (`show_project`)
        self.restoring = False
        self.toggle = Gtk.CheckButton(label=_('Use Knowledge'))
        self.choose = button(_('Choose sources…'), self.open_picker)
        self.append(actions(self.toggle, self.choose))
        self.notice = label()
        self.append(self.notice)
        self.query = Gtk.Entry(placeholder_text=_('Search query override for the next turn (optional)'), visible=False)
        self.query.set_placeholder_text(_('Use a different search query for the next message'))
        self.query_options = Gtk.Expander(label=_('Search Query Override'), child=self.query, visible=False)
        self.append(self.query_options)
        self.toggle.connect('toggled', self._changed)
        self._disconnect = self.directory.connect('knowledge', self._notice)
        self.load({})

    def load(self, options):
        self.restoring = True
        self.options = dict(copy.deepcopy(DEFAULT_RAG), **copy.deepcopy(options))
        self.toggle.set_active(self.options['enabled'])
        self.restoring = False
        self._notice()

    def _notice(self):
        count = len(self.options['selection'])
        ids = set(self.options['collection_ids'])
        groups = [c for c in self.directory.collections if c['id'] in ids] if ids else []
        text = _('Choose collections to search.') if not ids else ''
        if count:
            text += '\n' + _('Older individual sources: {0}. Choose collections to replace them.').format(count)
        if groups:
            text += ', '.join(_('{0}: {1}/{2} ready').format(visible_line(c['name']), c['ready'], c['documents']) for c in groups)
        if ids - {c['id'] for c in groups}:
            text += '\n' + _('A selected collection was deleted. Choose sources again.')
        self.notice.set_text(text)
        self.notice.set_visible(self.toggle.get_active())
        self.query.set_visible(True)
        self.query_options.set_visible(self.toggle.get_active())

    def _changed(self, *args):
        self.options['enabled'] = self.toggle.get_active()
        self._notice()
        if not self.restoring:
            self.on_change()
            if self.options['enabled'] and not (self.options['selection'] or self.options['collection_ids']) and self.get_mapped():
                self.open_picker()

    def show_project(self, project):
        """The project the chat is in, a row of `projects/list`, or None: its collections have a heading of their own in the list of
        sources. Nothing is switched on or off."""
        held = tuple(project['collectionIds']) if project is not None else ()
        if held != self.project_collections:
            self.project_collections = held
            if self.dialog:
                self.dialog.show_project(held)

    def open_picker(self, *args):
        if self.dialog or not self.get_root():
            return
        def apply(options):
            self.load(options)
            self.on_change()
        self.dialog = SourcePicker(self.context, self.options, apply, project_collections=self.project_collections)
        self.dialog.connect('closed', lambda *args: setattr(self, 'dialog', None))
        self.dialog.present(self.get_root())

    def close_dialog(self, dispose=False):
        if dispose:
            self._disconnect()
        if self.dialog:
            self.dialog.close()


