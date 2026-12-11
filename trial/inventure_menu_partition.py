# SPDX-License-Identifier: GPL-3.0-or-later
"""Presentation ownership for the OEM and Klipper operator menus.

The immutable r0323 menu records are documented in
docs/validation/INVENTURE_OEM_MENU_R0323.json. An Inventure command prefix
identifies the printer; it does not make an added function part of its OEM UI.
This module contains no motion, temperature, calibration or persistence logic.
"""

# Only original entry points belong in the OEM Fluidd category. Helper steps
# remain available through their wizard and in Klipper. New macros default there.
PARTITION_RELEASE = 'OEM-R0323-KLIPPER-20261211'
OEM_MACRO_RECORDS = {
    'INVENTURE_MAIN_MENU': '0x2000028c',
    'INVENTURE_MODELS': '0x20000448',
    'INVENTURE_MAINTENANCE': '0x20000a8c',
    'INVENTURE_MATERIAL_MENU': '0x200002c0',
    'INVENTURE_SETTINGS': '0x200008e0',
    'INVENTURE_INFORMATION': '0x200001f8',
    'INVENTURE_LEVEL': '0x20000ae4',
    'INVENTURE_NOZZLE_ALIGNMENT': '0x200009e4',
    'INVENTURE_HOTEND_MAINTENANCE': '0x20000a24',
    'INVENTURE_MOVE_PLATFORM': '0x20000ac4',
    'INVENTURE_FAN_TEST_START': '0x200009c4',
    'INVENTURE_LOAD': '0x200002e0',
    'INVENTURE_UNLOAD': '0x200003f0',
    'INVENTURE_LOAD_SPOOL': '0x20000320',
    'INVENTURE_LANGUAGE': '0x20000224',
    'INVENTURE_MODELS_SORT': '0x20000468',
    'INVENTURE_DOOR_LOCK': '0x200000a8',
    'INVENTURE_FIRMWARE_VERSION': '0x20000178',
    'INVENTURE_PRINTER_INFORMATION': '0x2000087c',
    'INVENTURE_HELP': '0x200001b8',
}
OEM_MACROS = frozenset(OEM_MACRO_RECORDS)


def partition_menu(menu, operator_rows, item):
    """Keep the recorded OEM tree intact and retain additions under Klipper."""
    from dataclasses import replace

    def key(node):
        return node.child, node.action

    def append_unique(page, additions):
        title, icon, rows = menu[page]
        rows = list(rows)
        present = {key(node) for node in rows}
        for node in additions:
            if key(node) not in present:
                rows.append(node)
                present.add(key(node))
        menu[page] = title, icon, rows

    # Earlier presentation layers injected Home and panel settings here. Keep
    # their existing actions, but restore the exact original rows and order.
    for source, destination in (('maintenance', 'klipper_control'),
                                ('settings', 'klipper_settings')):
        original = list(menu[source][2])
        original_keys = {key(node) for node in original}
        additions = [node for node in operator_rows.get(source, original)
                     if key(node) not in original_keys]
        operator_rows[source] = original
        append_unique(destination, additions)

    # Earlier Klipper pages reused OEM identifiers for extended manual tools.
    aliases = {'heat': 'klipper_heat', 'fan_test': 'klipper_fan_test'}
    for page in ('klipper_main', 'klipper_control'):
        title, icon, rows = menu[page]
        menu[page] = title, icon, [replace(node, action=aliases[node.action])
                                 if node.action in aliases else node for node in rows]

    append_unique('klipper_control', [item('Nozzle offsets / PAD', action='klipper_calibration',
                                         icon='maintenance')])
    append_unique('klipper_main', [item('Hotend tools', 'klipper_heads', icon='maintenance')])
    menu['klipper_heads'] = ('Hotend tools', 'maintenance', [
        item('Left hotend tools (T0)', action='klipper_hotend_t0', icon='maintenance'),
        item('Right hotend tools (T1)', action='klipper_hotend_t1', icon='maintenance'),
    ])
    # OEM Firmware version/Help keep their original screen roles. The port's
    # host revisions, error catalogue and project links belong under Klipper.
    title, icon, rows = menu['klipper_information']
    menu['klipper_information'] = title, icon, [
        replace(node, action='klipper_version') if node.action == 'version' else node
        for node in rows]
    append_unique('klipper_information', [item('Project help', action='klipper_help', icon='information')])
