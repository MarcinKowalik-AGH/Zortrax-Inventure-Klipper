# SPDX-License-Identifier: GPL-3.0-or-later
"""Bind the four V9 key reports to the existing panel actions."""
import json

from .inventure_power import INPUT_MAX_AGE


KEY_PINS = {'Up': 'PD7', 'Down': 'PD6', 'OK': 'PD5', 'Power': 'PA15'}


class InventurePanelButtons:
    def __init__(self, config):
        printer = config.get_printer()
        self.reactor = printer.get_reactor()
        self.panel = panel = printer.load_object(config, 'inventure_oled')
        panel.power.hold_time = config.getint('power_hold_ms', 300, minval=1) / 1000.
        panel.key_repeat_delay = config.getint('repeat_delay_ms', 300, minval=1) / 1000.
        panel.key_repeat_interval = config.getint('repeat_interval_ms', 101, minval=1) / 1000.
        printer.register_event_handler('inventure:menu_buttons', panel._buttons)
        panel.gcode.register_command('INVENTURE_PANEL_BUTTONS_STATUS', self.cmd_status,
                                    when_not_ready=True, desc='Read the four front panel keys')

    def get_status(self, eventtime):
        sample = self.panel.power.sample
        fresh = sample is not None and 0. <= eventtime - sample[1] <= INPUT_MAX_AGE
        return dict(pins=dict(KEY_PINS),
                    pressed=[key for bit, key in enumerate(KEY_PINS) if sample[2] & (1 << bit)] if fresh else None,
                    sequence=sample[0] if fresh else None, power=self.panel.power.get_status(),
                    repeat_delay_ms=round(self.panel.key_repeat_delay * 1000),
                    repeat_interval_ms=round(self.panel.key_repeat_interval * 1000))

    def cmd_status(self, gcmd):
        gcmd.respond_info('INVENTURE_PANEL_BUTTONS ' + json.dumps(
            self.get_status(self.reactor.monotonic()), sort_keys=True))


def load_config(config):
    return InventurePanelButtons(config)
