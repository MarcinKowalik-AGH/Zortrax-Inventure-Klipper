"""Exercise the installed OEM/Klipper menu boundary without physical hardware."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from unittest import TestCase

from replay_spool import SpoolReplay
from extras.inventure_menu_core import ALL_ACTIONS
from extras.inventure_menu_partition import OEM_MACROS, PARTITION_RELEASE
from extras.inventure_oem_menu import MENU, OEMMenu, OEM_RECORD_BINDINGS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def item_key(node):
    if node.child:
        return 'page', node.child
    if node.action:
        return 'action', node.action
    return 'caption', node.label


def inspect_catalogue():
    records = json.loads((ROOT/'docs/validation/INVENTURE_OEM_MENU_R0323.json').read_text())
    nav = OEMMenu('en', root_page='launcher', operational=True)
    assert nav.status()['partition_release'] == PARTITION_RELEASE
    checked = 0
    for record in records:
        binding = OEM_RECORD_BINDINGS[record['address']]
        if binding['kind'] != 'page' or not record['children']:
            continue
        nav.open_page(binding['target'])
        actual = [item_key(node) for node in nav.items() if node.action != 'back']
        children = [OEM_RECORD_BINDINGS[address] for address in record['children']]
        expected = [(node['kind'], node['target']) for node in children if node['kind'] != 'spacer']
        assert actual == expected, (record['label_en'], expected, actual)
        checked += 1

    def reachable(root):
        visited, actions, pending = set(), set(), [root]
        while pending:
            page = pending.pop()
            if page in visited:
                continue
            visited.add(page)
            nav.open_page(page)
            for node in nav.items():
                if node.child:
                    pending.append(node.child)
                if node.action:
                    # Dynamic OEM spool rows bind a material ID; the existing
                    # material owner accepts the spool_* action namespace.
                    if node.action == 'spool_load':
                        assert page in ('spool_model', 'spool_support') and type(node.material_id) is int
                    else:
                        assert node.action in ALL_ACTIONS, (page, node.action)
                    actions.add(node.action)
        return visited, actions

    oem_pages, oem_actions = reachable('root')
    klipper_pages, klipper_actions = reachable('klipper_main')
    additions = {'home_x', 'home_y', 'home_z', 'home_xy', 'home_xyz', 'bed_mesh',
                 'current_procedure', 'light', 'led_brightness', 'power_led', 'panel_buttons',
                 'oled_sleep_mode', 'oled_brightness', 'oled_dim', 'oled_sleep',
                 'oled_timers', 'oled_sleep_light', 'oled_icons', 'filament_jam',
                 'klipper_calibration', 'klipper_hotend_t0', 'klipper_hotend_t1',
                 'klipper_heat', 'klipper_fan_test'}
    assert not additions & oem_actions, sorted(additions & oem_actions)
    assert additions <= klipper_actions, sorted(additions - klipper_actions)
    assert not oem_pages & klipper_pages, sorted(oem_pages & klipper_pages)
    assert {'leveling', 'alignment', 'maintenance_t0', 'maintenance_t1', 'heat',
            'move_platform', 'fan_test'} <= oem_actions
    nav.open_page('klipper_heads')
    assert nav.back() and nav.page == 'klipper_main'
    nav.open_page('heads')
    assert nav.back() and nav.page == 'maintenance'
    print('PASS %d original submenu records match exactly; all added actions stay under Klipper' % checked)


def inspect_leveling_result(replay):
    from extras import inventure_menu_service as service
    from extras.inventure_oled_graphics import menu_wire
    from extras.inventure_platform_level import _new_run, final_result, publish_candidate

    menu, board = replay.menu, replay.board
    packets = list(replay.device.packets)
    for surface in ('OLED', 'Fluidd', 'display fault'):
        run = _new_run()
        heights = {0: -31, 1: 14, 4: -8, 3: -60, 2: -30}
        run.update(phase='finishing', measurement_count=5, heights_steps=heights,
                   center_depth_um=137109, center_release_steps=110787,
                   reference_datum_steps=825, reference_steps=14,
                   _pending_result=final_result(heights, 14, 137109))
        board.platform_level_run = run
        publish_candidate(run)
        if surface == 'display fault':
            with patch.object(service, 'leveling_screen', side_effect=ValueError('broken graphic')):
                with TestCase().assertLogs(level='ERROR') as errors:
                    menu._tick(replay.now)
                assert 'Unable to render' in errors.output[0]
        else:
            menu._tick(replay.now)
            assert menu.view_status()['leveling']['icon'] is None
            assert any(menu_wire(menu.view_status()))
        assert run['phase'] == 'candidate' and run['candidate_depth_um'] == 137137
        assert run['center_error_steps'] == -9

        def choose(label):
            rows = [text for text, _ in menu.view.options]
            replay.run('INVENTURE_MENU_CHOOSE TOKEN=%s INDEX=%s' % (menu.view.token, rows.index(label)))

        with patch.object(board, '_write_calibration_file') as write:
            if surface == 'Fluidd':
                replay.run(replay.button('Save result').split('|', 1)[0])
            else:
                if surface == 'OLED':
                    oled = replay.oled
                    oled.oem_display_mode = 'menu'
                    assert menu.view.options[menu.view.selected][0] == 'Review / save result'
                    with patch.object(oled, '_zortrax_acknowledged', return_value=True):
                        for mask in (4, 0):
                            replay.now += .30
                            replay.sequence += 1
                            receipt = oled._input_receipt() + (True,)
                            oled._buttons(replay.now, mask, replay.sequence, replay.now, receipt)
                    assert menu.view.title == 'Save leveling result?'
                else:
                    choose('Review / save result')
                assert not write.called
                choose('Yes / Save')
            write.assert_called_once()
            assert write.call_args.args[1]['depth_um'] == 137137
        assert run['phase'] == 'saved'
        menu._tick(replay.now)
        assert not menu.active
    assert replay.device.packets == packets
    print('PASS five measured points survive OLED rendering and a display fault; explicit OLED/Fluidd saves match')


def inspect_leveling_telemetry(replay):
    board = replay.board
    ctx = dict(factory=dict(operation='PLATFORM_LEVEL'), display_state=(None, None, (), None))
    motion = {'active': 1}
    with (patch.object(board, 'load_test_context', ctx),
          patch.object(board, 'motion_last', motion, create=True),
          patch.object(board, '_control_query', return_value={'mode': 'NATIVE'}) as control,
          patch.object(board, '_motion_query', return_value=motion) as poll,
          patch.object(board, '_load_test_report', return_value=motion),
          patch.object(board.gcode, 'respond_info') as terminal):
        assert board._control_poll(replay.now) == replay.now + .5
        control.assert_called_once()
        poll.assert_called_once()
        assert board._load_test_emit(ctx) == motion
        terminal.assert_not_called()
    print('PASS leveling still polls the MCU without streaming diagnostic JSON to operator consoles')


def inspect_panel_hotend_refusal(replay):
    oled, menu = replay.oled, replay.menu
    nav = oled.oem_menu
    owner = replay.board.hotend_maintenance
    before_packets = list(replay.device.packets)
    reason = 'Close the front door and lid before moving'
    for tool, doors in ((0, 1), (1, 2)):
        replay.doors = doors
        replay.refresh()
        oled.oem_display_mode = 'menu'
        nav.open_page('heads')
        nav.selected = next(i for i, node in enumerate(nav.items())
                            if node.action == 'maintenance_t%d' % tool)
        assert menu.view is None
        # A physical OK on the native menu has no Fluidd view/token.
        replay.now += .25
        replay.sequence += 1
        oled._buttons(replay.now, 4, replay.sequence, replay.now, oled._input_receipt() + (True,))
        assert menu.view.title == 'Operation unavailable' and menu.view.data['reason'] == reason
        assert owner.run is None and owner.worker is None and owner.refit_needed is None
        assert not any(heater.target_temp for heater in owner.heaters)
        replay.sequence += 1
        oled._buttons(replay.now, 0, replay.sequence)
        replay.press('Back')
        assert menu.view is None and nav.page == 'heads'
    assert replay.device.packets == before_packets
    replay.doors = 3
    replay.refresh()
    replay.now += .25
    replay.sequence += 1
    oled._buttons(replay.now, 4, replay.sequence, replay.now, oled._input_receipt() + (True,))
    assert owner.run is not None and owner.run.tool == 1 and owner.run.phase == 'prepare'
    replay.sequence += 1
    oled._buttons(replay.now, 0, replay.sequence)
    replay.run(replay.button('Cancel maintenance'))
    assert owner.run is None and owner.refit_needed is None

    replay.doors = 1
    replay.refresh()
    replay.run('INVENTURE_MAINTENANCE')
    replay.run(replay.button('Hotend maintenance'))
    replay.reject(replay.button('Left hotend maintenance (model)'), reason)
    assert menu.view.title == 'Operation unavailable' and menu.view.data['reason'] == reason
    assert owner.run is None and not any(heater.target_temp for heater in owner.heaters)
    replay.doors = 3
    replay.refresh()
    print('PASS native OLED and Fluidd refuse open covers; Back, closed-cover retry and Cancel work')


def inspect_installed_routes(replay):
    nav, menu = replay.oled.oem_menu, replay.menu
    before_packets = list(replay.device.packets)

    def choose(label):
        options = [name for name, _ in menu.view.options]
        assert label in options, (label, options)
        replay.run('INVENTURE_MENU_CHOOSE TOKEN=%s INDEX=%d' %
                   (menu.view.token, options.index(label)))

    for command, page in (('INVENTURE_MAIN_MENU', 'root'),
                          ('INVENTURE_MAINTENANCE', 'maintenance'),
                          ('INVENTURE_SETTINGS', 'settings'),
                          ('INVENTURE_KLIPPER_MENU', 'klipper_main')):
        replay.run(command)
        assert nav.page == page
        assert [name for name, _ in menu.view.options] == nav.view()['labels']

    choose('Hotend tools')
    assert nav.page == 'klipper_heads'
    for tool in (0, 1):
        replay.run('INVENTURE_DISPLAY_CONTROL PAGE=klipper_heads PROMPT=1')
        choose(('Left' if tool == 0 else 'Right') + ' hotend tools (T%d)' % tool)
        from_menu = menu.view.options
        assert replay.board.hotend_maintenance.run is None
        replay.run('INVENTURE_HOTEND_TOOLS TOOL=T%d' % tool)
        assert menu.view.options == from_menu
        choose('Back')
        choose('Back')
        assert nav.page == 'klipper_heads'
    assert replay.device.packets == before_packets
    print('PASS literal Fluidd menu buttons, OLED rows and custom hotend command share their routes and Back parents')

    # The real reactor refreshes the menu while a platform key waits for Z.
    replay.run('INVENTURE_MAINTENANCE')
    choose('Move the platform')
    def platform_step(*args):
        menu._sync_menu_dialog()
        return 'Raised 1.00 mm'
    with patch('extras.inventure_platform.platform_motion', side_effect=platform_step):
        replay.run(replay.button('Up'))
    replay.run(replay.button('OK / Back'))
    assert menu.view is not None and menu.view.data.get('operator_page') == 'maintenance'
    assert menu.view.options[menu.view.selected][0] == 'Move the platform'
    print('PASS Maintenance returns to Move the platform after a yielding Z move')

    spec = importlib.util.spec_from_file_location('partition_fluidd_setup', ROOT/'setup-fluidd.py')
    groups = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(groups)
    names = groups.configured_names(replay.printer.lookup_object('configfile').get_status(replay.now))
    assert {'INVENTURE_KLIPPER_MENU', 'INVENTURE_PAD_CALIBRATE', 'INVENTURE_NOZZLE_OFFSETS'} <= names
    before = dict(categories=[dict(id='old', name='Zortrax Inventure'),
                              dict(id='z', name='ZORTRAX INVENTURE'),
                              dict(id='k', name='Klipper'), dict(id='u', name='Operator macros')],
                  stored=[dict(name=name, categoryId='old', visible=False, operator='preserve')
                          for name in sorted(names) if name.startswith('INVENTURE_')]
                         + [dict(name='MY_CHECK', categoryId='u', visible=True)])
    saved = copy.deepcopy(before)
    after, assignments = groups.merge_groups(before, names)
    assert before == saved
    assert len([group for group in after['categories'] if group['name'] == 'ZORTRAX INVENTURE']) == 1
    rows = {row['name'].upper(): row for row in after['stored']}
    for name in names:
        if name.startswith('INVENTURE_') and name not in groups.LEGACY_COMMANDS:
            assert assignments[name] == ('ZORTRAX INVENTURE' if name in OEM_MACROS else 'Klipper')
            assert rows[name]['visible'] is False and rows[name]['operator'] == 'preserve'
    assert rows['MY_CHECK'] == before['stored'][-1]
    assert groups.merge_groups(after, names)[0] == after
    print('PASS installed macro inventory migrates to OEM/ Klipper categories without losing operator visibility')


def inspect_information(replay):
    menu, nav = replay.menu, replay.oled.oem_menu
    before_packets = list(replay.device.packets)

    def show(action):
        first = len(replay.messages)
        replay.run('INVENTURE_ZORTRAX OP=OPEN ACTION=%s PROMPT=1' % action)
        assert not any('V9_ZORTRAX' in line for line in replay.messages[first:])
        return [label for label, _ in menu.view.options]

    labels = show('help')
    assert 'www.zortrax.com/support' in labels
    assert 'Errors' not in labels and not any('github' in label.lower() for label in labels)
    assert nav.page == 'information'
    labels = show('version')
    assert 'Firmware version:' in labels
    assert not any('Host ' in label or 'Klipper ' in label or 'OEM reference' in label for label in labels)
    assert nav.page == 'information'
    labels = show('printer_info')
    assert [label.split(':')[0] for label in labels[1:]] == [
        'Model', 'Hardware version', 'Serial number', 'Total printing time']

    labels = show('klipper_version')
    assert any(label.startswith('Host ') for label in labels)
    assert any(label.startswith('Klipper ') for label in labels)
    assert nav.page == 'klipper_information'
    labels = show('klipper_help')
    assert 'Errors' in labels and 'github.com/' in labels
    assert nav.page == 'klipper_information'
    replay.run('INVENTURE_MENU_CHOOSE TOKEN=%s INDEX=%d' %
               (menu.view.token, labels.index('Errors')))
    assert menu.view.title == 'Errors'
    replay.run('INVENTURE_MENU_CHOOSE TOKEN=%s INDEX=0' % menu.view.token)
    assert menu.view.title == 'Project help' and nav.page == 'klipper_information'
    assert replay.device.packets == before_packets
    first = len(replay.messages)
    replay.run('INVENTURE_ZORTRAX OP=STATUS')
    assert any('V9_ZORTRAX' in line for line in replay.messages[first:])
    print('PASS OEM Help/version/printer information retain their roles; project help and technical versions are Klipper only')


if __name__ == '__main__':
    inspect_catalogue()
    with TemporaryDirectory(prefix='inventure-menu-partition-') as name:
        replay = SpoolReplay(Path(name)/'sources.json')
        try:
            # SpoolReplay intentionally omits native-print connect handlers.
            # The installed Hotend owner is created by this real connection
            # method; creating it does not start motion or a heater.
            replay.printer.lookup_object('inventure_tools').connect()
            inspect_panel_hotend_refusal(replay)
            inspect_installed_routes(replay)
            inspect_information(replay)
            inspect_leveling_result(replay)
            inspect_leveling_telemetry(replay)
        finally:
            executor = replay.printer.lookup_object('aio_executor', None)
            if executor is not None:
                executor._handle_disconnect()
            replay.loop.finalize()
