"""Plan controls for the initiating window. Only button presses can start discovery or spend a plan."""
import time
from gettext import gettext as _

from gi.repository import Adw, GLib, Gtk

USAGE = 'https://chatgpt.com/settings/usage'


def use():
    return _('Using ChatGPT plan')


def usage():
    return Gtk.LinkButton(label=_('Manage usage'), uri=USAGE)


def account(host):
    return ' · '.join(filter(None, (host['name'], host.get('plan_state', {}).get('label'))))


def warning():
    return _('Plan limits apply. OpenAI may use credits. Tureen’s dollar budget cannot limit this use.')


def remedy():
    return _('Check your ChatGPT sign-in and permission to use the plan.') + ' — ' + _('Manage Hosts')


def registration(host):
    """A host as a question about it was shown. Its two switches count from the next run: a change leaves the question."""
    state = (host or {}).get('plan_state')
    return dict(host, plan_state={key: value for key, value in state.items() if key not in ('ask', 'afterClose')}) \
        if state else host


def show(parent, body, title=None, *, welcome=False):
    if parent.get_root() is not None:
        dialog = Adw.AlertDialog(heading=title or _('ChatGPT'), body=body)
        if welcome:
            dialog.set_extra_child(usage())
        dialog.add_response('close', _('Close'))
        dialog.present(parent)


def worker(directory, call, done):
    def work():
        try:
            result = call()
        except Exception as error:
            GLib.idle_add(done, None, str(error) or _('Error occurred.'))
        else:
            GLib.idle_add(done, result, None)
    directory.services.control.submit(work)


def confirm(parent, title, body, run, done):
    dialog = Adw.AlertDialog(heading=title, body=body)
    extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    after = Gtk.CheckButton(label=_('Let this run use the plan after I close the window'))
    if run:
        extra.append(after)
    extra.append(usage())
    dialog.set_extra_child(extra)
    dialog.add_response('cancel', _('Cancel'))
    dialog.add_response('allow', _('Allow for This Run') if run else _('Allow Once'))
    dialog.set_close_response('cancel')
    dialog.connect('response', lambda _d, answer: done(answer == 'allow', after.get_active()))
    dialog.present(parent)
    return dialog


def review(parent, directory, host):
    """Remove a pause only after explicit review. No operation is repeated."""
    heading = _('ChatGPT plan limit reached. Manage usage at {0} before retrying.').format(USAGE)
    dialog = Adw.AlertDialog(heading=_('ChatGPT'), body=heading)
    link = usage()
    dialog.set_extra_child(link)
    dialog.add_response('cancel', _('Cancel'))
    dialog.add_response('reviewed', _('I reviewed usage. Allow new requests.'))
    dialog.set_response_enabled('reviewed', False)
    link.add_css_class('suggested-action')

    def opened(_button):
        dialog.set_response_enabled('reviewed', True)
        return False
    link.connect('activate-link', opened)

    def answer(_dialog, response):
        if response == 'reviewed' and directory.host(host['id']) == host:
            given = dict(id=host['id'], generation=host['session_generation'])
            worker(directory, lambda: directory.engine.review_host_usage(given),
                   lambda _result, error: show(parent, error) if error else None)
    dialog.connect('response', answer)
    dialog.present(parent)


def discover(parent, directory, host, action, done, current, model=None):
    """A person's explicit request, independent of all other views and of automatic refreshes."""
    state = host.get('plan_state', {})
    engine = directory.engine
    if state.get('limited'):
        review(parent, directory, host)
        return
    if not state.get('plan') and state.get('status') != 'unchecked':
        show(parent, remedy())
        return
    params = dict(hostId=host['id'], action=action)
    if action == 'list':
        params['refresh'] = True
    if model:
        params['model'] = model
    title = {'list': _('Refresh models list'), 'get': _('Model Details'), 'test': _('Test Connection')}[action]
    body = '\n'.join(filter(None, (account(host), model, warning())))

    def explicit(allowed, _after):
        if not allowed or not current() or directory.host(host['id']) != host:
            return

        def ask():
            status = engine.host_status(dict(id=host['id'], check=True))
            if not status['plan'] or status['generation'] != state['generation']:
                raise ValueError(remedy())
            item = engine.prepare_plan(params)
            valid = item['generation'] == state['generation'] and item['hostId'] == host['id']
            if not valid:
                engine.answer_plan(dict(operationId=item['operationId'], decision='decline'))
                raise ValueError(remedy())
            return engine.answer_plan(dict(operationId=item['operationId'], decision='allow'))

        def read(found, error):
            latest = directory.host(host['id'])
            if not current() or not latest or latest.get('session_generation') != state['generation']:
                return
            if error:
                show(parent, error)
                return
            if action == 'list':
                directory.plan_lists[host['id']] = state['generation'], time.monotonic(), found
            done(found)
        worker(directory, ask, read)
    confirm(parent, title, body, False, explicit)


class PlanBar(Gtk.Box):
    """A line that stays with the model when the form folds."""

    def __init__(self, directory, refresh=None):
        super().__init__(visible=False, spacing=6, margin_start=6, margin_end=6)
        self.directory, self.host, self.model = directory, None, None
        self.words = Gtk.Label(wrap=True, xalign=0, hexpand=True)
        self.append(self.words)
        self.link = usage()
        self.append(self.link)
        self.button = Gtk.Button(label=_('Refresh models list'))
        self.append(self.button)
        self.refresh = refresh
        self.button.connect('clicked', self._clicked)

    def select(self, host, model=None):
        self.host, self.model = host, model
        self.set_visible(bool(host and host.get('provider') == 'chatgpt'))
        if not self.get_visible():
            return
        state = host.get('plan_state', {})
        active = state.get('plan')
        unchecked = state.get('status') == 'unchecked'
        status = use() if active else _('Check sign-in') if unchecked else remedy()
        self.words.set_text(' · '.join(filter(None, (status, account(host), model))))
        limited = state.get('limited')
        self.button.set_label(_('Retry') if limited else _('Refresh models list'))
        self.button.set_visible(bool(limited or (active or unchecked) and self.refresh))
        (self.link.add_css_class if limited else self.link.remove_css_class)('suggested-action')

    def _clicked(self, _button):
        host = self.host
        if host.get('plan_state', {}).get('limited'):
            review(self, self.directory, host)
        elif self.refresh:
            discover(self, self.directory, host, 'list', lambda _found: self.refresh(),
                     lambda: self.get_root() is not None and self.host and self.host['id'] == host['id'])


def command_question(window, item):
    directory = window.context.directory
    engine, host = directory.engine, directory.host(item['hostId'])
    until = time.monotonic() + 120

    def valid():
        return (not window._shutting_down and window.get_visible() and directory.engine is engine
                and host and registration(host) == registration(directory.host(item['hostId'])) and host.get('plan_state')
                and host.get('session_generation') == item['generation'] and time.monotonic() < until)

    def answer(yes, _after):
        decision = 'allow' if yes and valid() else 'decline'
        worker(directory, lambda: engine.answer_plan(dict(operationId=item['operationId'], decision=decision)),
               lambda _result, _error: None)

    if not valid():
        answer(False, False)
        return
    body = '\n'.join((str(item['taskId']), account(host), item['model'], warning()))
    dialog = confirm(window, _('Use the ChatGPT plan for this command?'), body, False, answer)

    def expire():
        nonlocal timer
        timer = 0
        dialog.close()
        return False
    timer = GLib.timeout_add_seconds(120, expire)
    dialog.connect('closed', lambda *_args: GLib.source_remove(timer) if timer else None)


class Questions:
    """Claim private questions by the task returned by Send or Compact, including a notice arriving first."""

    def __init__(self, tab, directory, *, quick=False):
        self.quick = quick
        self.tab, self.directory = tab, directory
        self.task = self.expected = None
        self.closed = False
        self.dialogs: dict = {}
        self.disconnect = directory.connect('plan', self.ask)
        self.changed = directory.connect('hosts', self.check)
        self.using = PlanBar(directory)

    def follow(self, task, expected=None):
        if self.closed:
            return
        if self.task != task:
            self.task, self.expected = task, expected
            if not self.quick:
                self.using.select(None)
        self.check()
        self.ask()

    def check(self):
        for dialog, valid in list(self.dialogs.values()):
            if not valid():
                dialog.close()
        host = self.using.host
        if not self.quick and host and self.directory.host(host['id']) != host:
            self.using.select(self.directory.host(host['id']), self.using.model)

    def close(self):
        self.closed = True
        self.task = None
        self.disconnect()
        self.changed()
        self.check()

    def ask(self):
        _until, used = self.directory.plan_uses.pop(self.task, (0, None))
        if used and not self.quick:  # Quick Ask shows its line all the while
            self.using.select(self.directory.host(used['hostId']), used['model'])
        for key, (until, item) in list(self.directory.plan_questions.items()):
            if item['taskId'] == self.task and (item['action'] == 'quick') == self.quick:
                del self.directory.plan_questions[key]
                self._present(item, until)

    def _present(self, item, until):
        tab, directory = self.tab, self.directory
        host = directory.host(item['hostId'])
        operation, model, action = item['operationId'], item.get('model'), item['action']
        expected = None
        if action in ('agent', 'chat', 'recipe', 'quick'):
            expected, self.expected = self.expected, None

        def valid():
            def matches(old):
                if registration(old) == registration(host):
                    return True
                # A cold status may have arrived between submission and this question.
                return (old and host and old.get('plan_state', {}).get('status') == 'unchecked'
                        and host.get('plan_state', {}).get('plan') and dict(old, plan_state=host['plan_state']) == host)
            ready = (expected and tab.confirming(expected)) if self.quick else not tab._shutting_down and not tab._stopping
            return (self.task == item['taskId'] and not tab.closing and ready
                    and tab.get_root() is not None and time.monotonic() < until
                    and host and host.get('plan_state') and host.get('session_generation') == item['generation']
                    and registration(host) == registration(directory.host(item['hostId']))
                    and (expected is None or matches(expected[0]) and expected[1] == model))

        def answer(allow, after):
            self.dialogs.pop(operation, None)
            given = dict(operationId=operation, decision='decline')
            if allow and valid():
                given['decision'] = 'allow'
                if not self.quick:
                    given['afterClose'] = after
                    self.using.select(host, model)

            def reported(_result, error):
                if error and given['decision'] == 'allow' and self.task == item['taskId']:
                    show(tab, error)
            def respond():
                if self.quick and (self.task != item['taskId'] or tab.closing):
                    given['decision'] = 'decline'
                return directory.engine.answer_plan(given)
            worker(directory, respond, reported)

        if not valid():
            answer(False, False)
            return
        purpose = {'quick': _('Quick Ask'), 'planner': _('Plan first'), 'chat': _('Chat'), 'agent': _('Agent Run'), 'recipe': _('Recipe'),
                   'compact': _('Compacting earlier work'), 'summary': _('Compacting earlier work'),
                   'tool': _('Tool Run'), 'subagent': _('Start a Sub-agent')}[action]
        body = '\n'.join(filter(None, (purpose, None if self.quick else tab.title, account(host), model, warning())))
        dialog = confirm(tab, use(), body, not self.quick, answer)
        self.dialogs[operation] = dialog, valid

        def expire():
            nonlocal timer
            timer = 0
            if operation in self.dialogs:
                dialog.close()
            return False
        timer = GLib.timeout_add_seconds(120, expire)
        dialog.connect('closed', lambda *_args: GLib.source_remove(timer) if timer else None)


def ask_title():
    return _('Ask before each use')


def privacy():
    return '\n\n'.join((
        _('Only for your own work, age 13 or older and at least the local age of digital consent. '
          'OpenAI receives an installation ID at sign-in. You may decline plan use.'),
        _('When you use the plan, OpenAI processes requests including history, files, instructions and tool results. '
          'Tureen keeps history locally and credentials in the desktop keyring.'),
        _('Once plan use is allowed, Tureen uses it for what you start in its window without asking each time, unless '
          '“{0}” is on. You find that switch here in Manage Hosts.').format(ask_title()),
        warning(),
        _('Sign Out stops local use. To revoke access in ChatGPT, open Settings → Security and login → '
          'Sign in with ChatGPT → Disconnect.')))


class SignIn(Gtk.Box):
    """The saved host's connection. Closing its editor gives up this attempt alone."""

    def __init__(self, directory, dialog, host):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.directory, self.dialog, self.host = directory, dialog, host
        self.engine = directory.engine
        self.opening = self.closed = self.cancelling = False
        self.attempt = None
        self.status = Gtk.Label(wrap=True, xalign=0)
        self.sign = Gtk.Button(css_classes=['suggested-action'])
        self.sign.connect('clicked', self._start)
        self.end = Gtk.Button(label=_('Sign Out'))
        self.end.connect('clicked', self._end)
        self.stop = Gtk.Button(label=_('Cancel'))
        self.stop.connect('clicked', self._cancel)
        self.link = usage()
        self.saving = self.showing = False
        self.ask_row = Adw.SwitchRow(
            title=ask_title(), title_lines=0, subtitle_lines=0,
            subtitle=_('When off, your chats, agents and Quick Ask use the plan without a question, and so do their roles, '
                       'tools and sub-agents. Commands in a terminal always ask.'))
        self.after_row = Adw.SwitchRow(
            title=_('Let runs use the plan after I close the window'), title_lines=0, subtitle_lines=0,
            subtitle=_('Counts where Tureen does not ask. Where it asks, the check box in each question decides.'))
        self.choices = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=['boxed-list'])
        for row in (self.ask_row, self.after_row):
            row.connect('notify::active', self._choose)
            self.choices.append(row)
        for part in (self.status, self.choices, Gtk.Label(wrap=True, xalign=0, label=privacy()), self.sign, self.stop,
                     self.link, self.end):
            self.append(part)
        self.disconnect = directory.connect('hosts', self.refresh)
        dialog.connect('closed', self._close)
        dialog.connect('destroy', self._close)
        self.refresh()

    def _close(self, *_args):
        if self.closed:
            return
        self.closed = True
        self.disconnect()
        self._cancel()

    def refresh(self):
        host = self.directory.host(self.host['id'])
        if not host:
            self.dialog.close()
            return
        self.host = host
        state = host.get('plan_state', {})
        status = state.get('status')
        waiting = self.opening or self.cancelling or self.attempt is not None or status == 'waiting'
        self.consent = status == 'signedIn' and not state['plan']
        self.sign.set_label(_('Enable plan use') if self.consent else
                            _('Check sign-in') if status == 'unchecked' else _('Continue with ChatGPT'))
        self.sign.set_visible(not waiting and not state.get('plan') and status not in ('cleanup', 'invalidClient'))
        self.end.set_visible(not waiting and status in ('cleanup', 'signedIn', 'unchecked', 'reconnect'))
        self.stop.set_visible(self.attempt is not None)
        self.link.set_visible(bool(state.get('plan')))
        self.choices.set_visible(bool(state.get('plan')) and not waiting)
        if not self.saving:
            self._show_choices(state)
        text = _('Signed out')
        if waiting:
            text = _('Finish in your browser, or give it up.')
        elif status == 'cleanup':
            text = _('The keyring did not take the change. Unlock it and try again.')
        elif status == 'invalidClient' or not status:
            text = _('Invalid ChatGPT registration. Add a separate host.')
        elif status == 'unchecked':
            text = _('Check sign-in')
        elif status == 'reconnect':
            text = _('Sign in again')
        elif status == 'signedIn':
            text = _('Connected') if state['plan'] else _('Signed in. Plan use is off.')
        self.status.set_text(account(host) + '\n' + text)

    def _show_choices(self, state):
        self.shown = dict(ask=state.get('ask', True), afterClose=state.get('afterClose', False))
        self.showing = True
        self.ask_row.set_active(self.shown['ask'])
        self.after_row.set_active(self.shown['afterClose'])
        self.showing = False

    def _choose(self, *_args):
        """Tell the daemon what was pressed, one call at a time. A refusal puts the switch back."""
        if self.showing or self.saving or self.closed:
            return
        pressed = dict(ask=self.ask_row.get_active(), afterClose=self.after_row.get_active())
        changed = {key: value for key, value in pressed.items() if value != self.shown[key]}
        if not changed:
            return
        self.saving = True
        given = dict(id=self.host['id'], generation=self.host.get('session_generation', 0), **changed)

        def chosen(state, error):
            self.saving = False
            if self.closed:
                return
            if error:
                self.refresh()
                show(self, error)
                return
            if pressed == dict(ask=self.ask_row.get_active(), afterClose=self.after_row.get_active()):
                self._show_choices(state)
            else:
                self.shown = {key: state[key] for key in self.shown}
                self._choose()  # pressed again meanwhile
        worker(self.directory, lambda: self.engine.set_plan_use(given), chosen)

    def _start(self, *_args):
        if self.closed or self.opening or self.cancelling or self.attempt or not self.host.get('plan_state'):
            return
        host = self.host
        if host['plan_state']['status'] == 'unchecked':
            def checked(state, error):
                if self.closed:
                    return
                if error:
                    show(self, error)
                elif state['generation'] == self.host.get('session_generation'):
                    self.directory.reload()
            worker(self.directory, lambda: self.engine.host_status(dict(id=host['id'], check=True)), checked)
            return
        self.opening = True
        params = dict(id=host['id'], generation=host['session_generation'], consent=self.consent)
        self.refresh()

        def begun(result, error):
            self.opening = False
            if error:
                if not self.closed:
                    self.refresh()
                    show(self, error)
                return
            self.attempt = dict(id=host['id'], attemptId=result['attemptId'])
            if self.closed or not self.get_root() or host['session_generation'] != self.host.get('session_generation'):
                self._cancel()
                return
            self.refresh()
            attempt = self.attempt

            def opened(ok):
                if self.attempt is not attempt:
                    return
                if not ok:
                    self._cancel()
                    show(self, _('The Browser Did Not Open'))
                    return
                worker(self.directory, lambda: self.engine.finish_host_sign_in(attempt),
                       lambda found, message: self._finished(attempt, found, message))
            from .mcp_servers import open_address
            try:
                open_address(self.get_root(), result['opens'], opened)
            except Exception:
                opened(False)
        worker(self.directory, lambda: self.engine.sign_in_host(params), begun)

    def _finished(self, attempt, state, error):
        if self.closed or self.attempt is not attempt:
            return
        self.attempt = None
        self.refresh()
        if error:
            show(self, error)
        elif state['welcome'] and self.host.get('session_generation', 0) <= state['generation']:
            show(self, account(self.host) + '\n' + _('Eligible requests now use your ChatGPT plan.') + '\n' + warning(),
                 _('Welcome to ChatGPT plan use'), welcome=True)

    def _cancel(self, *_args):
        attempt, self.attempt = self.attempt, None
        if attempt:
            self.cancelling = True

            def cancelled(*_args):
                self.cancelling = False
                if not self.closed:
                    self.refresh()
            worker(self.directory, lambda: self.engine.give_up_host_sign_in(attempt), cancelled)
        if not self.closed:
            self.refresh()

    def _end(self, *_args):
        given = dict(id=self.host['id'], generation=self.host['session_generation'])
        self.end.set_sensitive(False)

        def ended(found, error):
            if self.closed:
                return
            self.end.set_sensitive(True)
            if error:
                show(self, error)
            else:
                words = (_('Signed out. {site} confirmed that it took the sign-in back.') if found['revoked'] else
                         _('Signed out here. {site} did not confirm that it took the sign-in back: it may still count '
                           'there until it ends.'))
                show(self, words.format(site='OpenAI'))
        worker(self.directory, lambda: self.engine.sign_out_host(given), ended)
