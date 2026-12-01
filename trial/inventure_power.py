# SPDX-License-Identifier: GPL-3.0-or-later
"""Front PA15 gestures on the existing debounced Inventure input reports."""
import logging


POWER = 8
HOLD_TIME = .300
INPUT_MAX_AGE = .750
CANCELLABLE = frozenset(('filament', 'level', 'align',
                        'platform_level', 'nozzle_xy', 'jam'))


class InventurePower:
    def __init__(self, panel):
        self.panel = panel
        self.board = panel.board
        self.printer = panel.printer
        self.reactor = panel.reactor
        self.gcode = panel.gcode
        self.hold_time = HOLD_TIME
        self.sample = self.press = None
        self.probe_at = self.reactor.NEVER
        self.released_at = -self.reactor.NEVER
        self.pending = False
        self.standby = self.woke = False
        self.last_action = None
        self.gcode.register_command('INVENTURE_OLED_SLEEP', self.cmd_sleep,
                                    desc='Put the idle front panel and chamber light in standby')

    def _clear_press(self):
        self.press = None
        self.probe_at = self.reactor.NEVER

    def stop(self):
        self.sample = None
        self._clear_press()

    def _guarded(self):
        return (self.panel.sleep_phase in ('notice', 'off')
                or self.panel.wake_wait or self.panel.wake_gesture)

    def _target(self):
        menu = self.board.zortrax
        pause = menu._print_pause()
        ctx = pause.context if pause is not None else None
        if ctx is not None and ctx.material is not None:
            return 'paused_material', ctx.material
        sd = self.printer.lookup_object('virtual_sdcard', None)
        job = getattr(sd, 'current_file', None)
        stats = self.printer.lookup_object('print_stats', None)
        state = getattr(stats, 'state', None)
        tools = self.printer.lookup_object('inventure_tools', None)
        start = getattr(tools, 'print_start', None)
        if getattr(start, 'pending', False) or state == 'error':
            return None, None
        if state == 'printing' and job is not None and sd.is_active():
            return 'pause', job
        if (ctx is not None or state in ('printing', 'paused')
                or (sd is not None and sd.is_active())):
            return None, None
        context = self.board.load_test_context
        if context is not None:
            factory = context.get('factory') or {}
            if (factory.get('spool_run') or factory.get('interactive_material')
                    or factory.get('operation') in ('AUTO', 'UNLOAD', 'MANUAL')
                    or context.get('cassette_load') is not None):
                return 'material', context
        active = menu.active
        if active is not None and active['backend'] in CANCELLABLE:
            return 'procedure', active
        return 'standby', None

    def input(self, now, mask, sequence, received, fresh, receipt):
        if not fresh or not self.panel.connected or self.panel.shutdown_latched:
            return
        previous = self.sample
        if previous is None:
            self.sample = sequence, received, mask
            return
        old_sequence, old_time, old_mask = previous
        delta = (sequence - old_sequence) & 0xffffffff
        if delta >= 0x80000000 or received < old_time or (not delta and mask != old_mask):
            return
        self.sample = sequence, received, mask
        if delta > 1 or received > old_time + INPUT_MAX_AGE or mask not in (0, POWER):
            self._clear_press()
            return
        previous_release = self.released_at
        if not mask and old_mask == POWER:
            self.released_at = received
        if mask == POWER and old_mask == 0:
            guarded = self._guarded()
            action, owner = ('wake', None) if guarded else self._target()
            scope = self.panel._input_receipt()[:2]
            self.press = received, action, owner, scope if not guarded else None
            self.probe_at = received + self.hold_time
            if not guarded:
                self.panel._display_activity(now)
            self.panel._wake()
            return
        if self.press is None:
            return
        began, action, owner, scope = self.press
        if received >= began + self.hold_time:
            self._clear_press()
            self._hold(now, action, owner, bool(mask))
        elif not mask and received > previous_release + self.hold_time:
            current = self.panel._input_receipt()[:2]
            if (scope == current and (receipt is None or receipt[:2] == current)
                    and not self._guarded() and self.panel._base_live(now)):
                try:
                    self.panel._panel_back()
                    self.last_action = 'back'
                except (ValueError, self.printer.command_error) as exc:
                    logging.info('Inventure Power Back: %s', exc)
        if not mask and old_mask == POWER:
            self._clear_press()

    def probe(self, now):
        # A single query at the threshold confirms the key is still held
        # without waiting for the next 250 ms poll or guessing from an old edge.
        if now >= self.probe_at:
            self.probe_at = self.reactor.NEVER
            command = self.board.commands.get('inputs')
            if (command is not None and self.panel._base_live(now)
                    and not self.panel._home_pixels_paused()):
                try:
                    command.send([])
                except Exception as exc:
                    logging.info('Inventure Power input confirmation unavailable: %s', exc)

    def _hold(self, now, action, owner, held):
        if action == 'wake':
            if self._guarded() and self.panel._base_live(now):
                self.panel.wake_gesture = held
                self.panel._display_activity(now)
                self.last_action = 'wake'
            return
        if action is None or self.pending:
            return
        self.pending = True

        def dispatch(eventtime):
            try:
                with self.gcode.get_mutex():
                    if not self.panel._base_live(self.reactor.monotonic()) or self._guarded():
                        return
                    current, current_owner = self._target()
                    if current == action and current_owner is owner:
                        self._dispatch(action, owner)
                        self.last_action = action
            except (ValueError, self.printer.command_error) as exc:
                logging.info('Inventure Power: %s', exc)
                self.panel.message = ('Power', str(exc)[:40])
            finally:
                self.pending = False
                self.panel.render_at = 0.
                self.panel._wake()

        self.reactor.register_callback(dispatch)

    def _dispatch(self, action, owner):
        menu = self.board.zortrax
        run = self.gcode.run_script_from_command
        if action == 'pause':
            run('PAUSE')
            if menu._native_job()[2] == 'paused':
                self.panel.message = None
                menu.open('job_info')
        elif action == 'paused_material':
            pause = menu._print_pause()
            pause.menu_choice(menu, 'CANCEL', pause.context.token)
        elif action == 'material':
            if menu.active is not None and menu.active['object'] is owner:
                menu._cancel_active()
            else:
                spool = (owner.get('factory') or {}).get('spool_run')
                run('INVENTURE_SPOOL_LOAD ACTION=CANCEL RUN=' + spool['id'] if spool else
                    'INVENTURE_LOAD_TEST ACTION=STOP')
        elif action == 'procedure':
            menu._cancel_active()
        else:
            run('INVENTURE_OLED_SLEEP')

    def cmd_sleep(self, gcmd):
        now = self.reactor.monotonic()
        if (not self.panel._base_live(now) or self._target()[0] != 'standby'
                or self.panel._display_working(now)):
            raise gcmd.error('Standby requires an idle printer with heater targets off')
        self.standby = True
        self.woke = False
        self.panel._display_phase('off')
        self.panel.lighting.wake()
        self.panel._wake()
        gcmd.respond_info('Inventure front panel in standby')

    def get_status(self):
        return dict(hold_ms=round(self.hold_time * 1000), standby=self.standby,
                    pressed=self.sample is not None and bool(self.sample[2] & POWER),
                    last_action=self.last_action)
