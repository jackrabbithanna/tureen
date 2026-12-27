"""Whether a model is loaded, on its page in the model manager, for a host that loads one when asked (step 16, WP-355,
`Capabilities.loads_models`): loaded and with what context, loaded with another than the size the person gave it, or not
loaded; and **Load** or **Reload**, the engine's `models/load`, a job. The page follows the job and does not end it: closed
and opened again, it finds the job among the engine's and shows it. The host is asked as the page opens, when the engine
says that its models changed, and when a load ends; one that cannot say, as an older LM Studio, has no button. Nothing
here is asked by a request to the model."""
from gettext import gettext as _

from gi.repository import Adw, Gtk

from ..agent import context as contexts

WORKING = ('queued', 'working')


class LoadRow(Adw.PreferencesGroup):
    """The row for `model` of the host record `host`, on the page whose `ViewRequests` are `requests`; hidden until `begin`.
    `changed()` is called when a load has ended."""

    def __init__(self, engine, directory, requests, host, model, changed, **kwargs):
        super().__init__(title=_('In Memory'), visible=False, **kwargs)
        self.engine, self.directory, self.requests = engine, directory, requests
        self.host, self.model, self._changed = host, model, changed
        self.most = None    # the most context the model takes, where the host says
        self.given = None   # the size the person gave it
        self.loaded = None  # its loaded copies' contexts, None for one the host does not say; None until read
        self.unread = ''    # why the host could not say
        self.failure = ''   # why the last load failed
        self.loading = False
        self._following = None
        self._reads = 0
        self.row = Adw.ActionRow(use_markup=False, subtitle_selectable=True)
        self.spinner = Gtk.Spinner(valign=Gtk.Align.CENTER)
        self.button = Gtk.Button(valign=Gtk.Align.CENTER, visible=False)
        self.button.connect('clicked', self._load)
        self.row.add_suffix(self.spinner)
        self.row.add_suffix(self.button)
        self.add(self.row)
        self._unfollow = None

    def begin(self, most):
        """Show the row and read what it says; `most` is the most context the model takes, None where not known."""
        self.most = most if type(most) is int and most > 0 else None
        self._unfollow = self.directory.connect('models', self._models_changed)
        self.set_visible(True)
        self.draw()
        self.read()

    def stop(self, *_args):
        """The page closes: a load goes on, and is no longer followed."""
        for stop in (self._unfollow, self._following):
            if stop is not None:
                stop()
        self._unfollow = self._following = None

    def give(self, size):
        """The person gave the model `size` on the page, or took it away (None)."""
        self.given, self.failure = size, ''
        self.draw()

    def _models_changed(self, host_id):
        if host_id == self.host['id']:
            self.read()

    def read(self):
        """Ask the engine for a load at work, the size given, and the host for the model's copies."""
        self._reads += 1
        turn, host_id = self._reads, self.host['id']

        def work():
            job, given, copies, unread = None, None, None, ''
            try:
                job = next((each['id'] for each in self.engine.list_jobs()['jobs'] if each['kind'] == 'load'
                            and (each.get('hostId'), each.get('model')) == (host_id, self.model)
                            and each['state'] in WORKING), None)
                given = self.engine.get_model_settings({'hostId': host_id, 'model': self.model})['contextSize']
                copies = [each.get('context_length') for each in self.engine.running_models({'hostId': host_id})['models']
                          if each['name'] == self.model]
            except Exception as exc:  # the host's words, or the connection's: shown, never silent
                unread = str(exc) or _('Error occurred.')
            self.requests.deliver(self._read, turn, job, given, copies, unread)
        self.directory.submit_for(self.host, work)

    def _read(self, turn, job, given, copies, unread):
        if turn != self._reads:
            return  # asked again since
        self.given, self.loaded, self.unread = given, copies, unread
        if job is not None:
            self._follow(job)
        self.draw()

    def _follow(self, job_id):
        self.loading = True
        if self._following is None and not self.requests.closed:
            self._following = self.directory.wait_job(job_id, self._ended)

    def _load(self, _button):
        params = {'hostId': self.host['id'], 'model': self.model, 'reload': bool(self.loaded)}
        self.loading, self.failure = True, ''
        self.draw()

        def begun(answer, error):
            if self.requests.closed:
                return
            if error is not None:
                self._over(str(error) or _('Error occurred.'))
            else:
                self._follow(answer['jobId'])
        self.directory.call(self.engine.load_model, begun, params)

    def _ended(self, job, error):
        self._following = None
        if self.requests.closed:
            return
        if error is not None or job is None:
            self._over(str(error or '') or _('Error occurred.'))
        elif job['state'] == 'completed':
            self._over('')
        else:
            self._over(job.get('error') or _('The load was stopped.'))
        self._changed()

    def _over(self, failure):
        self.loading, self.failure = False, failure
        self.loaded = None  # not said again until it is read
        self.draw()
        self.read()

    def draw(self):
        """Say what is known, and offer what can be done about it."""
        title, said, offer = self._words()
        lines = [_('Could not load the model: {0}').format(self.failure)] if self.failure and not self.loading else []
        self.row.set_title(title)
        self.row.set_subtitle('\n'.join([*lines, *([said] if said else [])]))
        self.button.set_visible(bool(offer))
        if offer:
            self.button.set_label(offer)
        waiting = self.loading or (self.loaded is None and not self.unread)
        self.spinner.set_visible(waiting)
        self.spinner.set_spinning(waiting)

    def _words(self):
        """(the row's title, what it says under it, its button's label, '' for none)."""
        if self.loading:
            return _('Loading…'), _('This can take minutes. The load goes on if you close this page.'), ''
        if self.unread:
            return _('Not known'), self.unread, ''
        if self.loaded is None:
            return _('Asking the host…'), '', ''
        over = contexts.over_most(self.given, self.most) if self.given and self.most and self.given > self.most else ''
        if not self.loaded:
            return (_('Not loaded'), over or (_('Load uses the context size you gave this model: {0}.').format(self.given)
                                              if self.given else _('Load uses the host’s own context size.')),
                    '' if over else _('Load'))
        size = self.loaded[0]  # the copy that answers a request to the model
        if not contexts.loaded_as_given(size, self.given):
            return (_('Loaded with another context size'), over or _(
                'It is loaded with {0}, and you gave it {1}. Reload unloads it, for whoever else uses it on this server '
                'too, and loads it with {1}.').format(size, self.given), '' if over else _('Reload'))
        return _('Loaded'), _('Context: {0}').format(size) if size else '', ''
