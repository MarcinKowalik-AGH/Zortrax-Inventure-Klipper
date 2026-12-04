"""Migrate and audit the installed R30 Klipper include tree."""
from collections import Counter, defaultdict
from glob import glob
from hashlib import sha256
from pathlib import Path

from inventure_config_layout import HEADER, OPTION, active_klipper, blocks


HERE = Path(__file__).resolve().parent
PANEL = 'inventure_panel.cfg'
BASE = 'inventure_base.cfg'
MODEL_BASE = 'inventure_model_base.cfg'
DISPLAY = 'inventure_display.cfg'
OLED = 'inventure_oled.cfg'
POWER_LED = 'inventure_power_led.cfg'
LED_OUTPUT = 'output_pin inventure_power_led'
LED_PROBE = 'static_digital_output inventure_power_led_probe'
LED_PROBE_CONFIG = '\n[' + LED_PROBE + ']\npins: PG13\n'
LED_CONTROL = 'inventure_power_led'
LED_CONTROL_CONFIG = '\n[' + LED_CONTROL + ']\n'
LED_DISABLED = '# OEM PG13 HIGH disabled by operator\n'
# Update the shipped macros and preserve operator edits.
LEGACY_LED_MACRO_SHAS = {
    '74c8eb8a8813dcc3e1d98338deb396e1029a69b49fe6fcb896a21f4fe2969355',
    '82fa6cf57c4727820519aab9b777a379c5f434633a2426942bad2d2e9f53f6db',
    '05a1a0539c659a3914f6088bbeb5935eb9cd9410c83e83e84c708a2c9517ba09',
}
ROLES = {
    OLED: 'inventure_oled',
    'inventure_chamber_rgb.cfg': 'inventure_lighting',
    POWER_LED: 'gcode_macro INVENTURE_POWER_LED',
    'inventure_panel_buttons.cfg': 'inventure_panel_buttons',
}


def replace_include(body, old, new):
    headers = [HEADER.match(body, start) for name, start, _, _ in blocks(body)
               if name.startswith('include ') and Path(name[8:].strip()) == Path(old)]
    if len(headers) != 1:
        raise ValueError('Expected one active include of '+old)
    header = headers[0]
    return body[:header.start(1)] + 'include ' + new + body[header.end(1):]


def remove_old_extrusion_limits(body):
    # R30 sets both effective limits in inventure_model_start.cfg. Remove
    # only the earlier stock zero values from the new R30 layout.
    for name, start, end, section in reversed(list(blocks(body))):
        if name not in ('extruder', 'extruder1'):
            continue
        lines = []
        for line in section.splitlines(keepends=True):
            option = OPTION.match(line)
            if option and option[1].lower() == 'max_extrude_only_distance' and option[2].strip() == '0':
                continue
            lines.append(line)
        body = body[:start] + ''.join(lines) + body[end:]
    return body


def migrate(main, files, originals):
    if main.with_name(PANEL) in originals:
        return
    # The original base stays usable with printer.cfg and the previous host.
    # Only the trial root and its own copy move the hardware OLED section.
    base = originals.get(main.with_name(BASE))
    if base is None:
        raise ValueError('Unable to locate the active R30 base configuration: '+BASE)
    base = base.decode('utf-8')
    root = files[main.name]
    locations = [(source, start, end, section)
                 for source, body in ((BASE, base), (main.name, root))
                 for name, start, end, section in blocks(body) if name == 'inventure_oled']
    if len(locations) != 1:
        raise ValueError('Expected one hardware OLED section in the R30 base or root')
    source, start, end, oled = locations[0]
    if source == BASE:
        base = base[:start] + base[end:]
    else:
        root = root[:start] + root[end:]
    root = replace_include(root, BASE, MODEL_BASE)
    root = replace_include(root, DISPLAY, PANEL)
    files[main.name] = remove_old_extrusion_limits(root)
    files[MODEL_BASE] = remove_old_extrusion_limits(base)
    files[OLED] = oled.rstrip() + '\n\n[include ' + DISPLAY + ']\n'
    for name in (PANEL, *(name for name in ROLES if name != OLED)):
        files[name] = (HERE / name).read_text()


def update_power_led(main, files, originals, probe=None, *, mcu_power_led=False):
    previous = originals.get(main.with_name(POWER_LED))
    if POWER_LED not in files and previous is None:
        raise ValueError('Missing active ' + POWER_LED)
    body = files[POWER_LED] if POWER_LED in files else previous.decode('utf-8')
    if mcu_power_led:
        # Migrate only the Power LED GPIO on this MCU. Keep other outputs and
        # multi-pin probes under operator control.
        led_gpio = {LED_OUTPUT: 'pin', LED_PROBE: 'pins'}
        for name, start, end, section in reversed(list(blocks(body))):
            if name in led_gpio:
                pins = [option[2].strip().removeprefix('!').strip().removeprefix('mcu:').strip()
                        for line in section.splitlines() if (option := OPTION.match(line))
                        and option[1].lower() == led_gpio[name]]
                if pins == ['PG13']:
                    body = body[:start] + body[end:]
    sections = {name: (start, end, section) for name, start, end, section in blocks(body)}
    macro = ROLES[POWER_LED]
    if macro in sections:
        start, end, section = sections[macro]
        old = section.rstrip()
        if sha256(old.encode()).hexdigest() in LEGACY_LED_MACRO_SHAS:
            template = (HERE / POWER_LED).read_text()
            new = next(text for name, _, _, text in blocks(template) if name == macro)
            body = body[:start] + new.rstrip() + section[len(old):] + body[end:]
    control = sections.get(LED_CONTROL)
    static = sections.get(LED_PROBE)
    if LED_OUTPUT in sections:
        if probe == 'on':
            raise ValueError('A Power button LED output is already configured')
    elif static is not None and static[2].strip() != LED_PROBE_CONFIG.strip():
        if probe is not None:
            raise ValueError('Remove the edited PG13 section from ' + POWER_LED)
    else:
        if static is not None:
            body = body.replace(static[2], '', 1)
        if probe == 'off':
            if control is not None:
                body = body.replace(control[2], '', 1)
            if not body.startswith(LED_DISABLED):
                body = LED_DISABLED + body
        elif probe == 'on' or not body.startswith(LED_DISABLED):
            body = body.removeprefix(LED_DISABLED)
            if control is None:
                body = body.rstrip() + '\n' + LED_CONTROL_CONFIG
    if body.encode() != previous:
        files[POWER_LED] = body


def audit(module, main):
    parsed, paths = active_klipper(module, main, {})
    counts = Counter(paths)
    tree, sections, options = {}, defaultdict(list), defaultdict(list)
    reader = module.ConfigFileReader()
    for path in counts:
        name = path.relative_to(main.parent).as_posix()
        tree[name] = []
        for section, _, _, body in blocks(path.read_text()):
            if section.startswith('include '):
                matches = sorted(glob(str(path.parent / section[8:].strip())))
                tree[name].extend(Path(p).resolve().relative_to(main.parent).as_posix() for p in matches)
                continue
            sections[section].append(name)
            for option in reader.build_fileconfig(body, str(path)).options(section):
                options[section, option].append(name)

    panel_roles = {**ROLES, DISPLAY: 'inventure_display'}
    for filename, section in panel_roles.items():
        if counts[main.with_name(filename)] != 1 or sections[section] != [filename]:
            raise ValueError('Expected a single '+section+' owner in '+filename)
    if (counts[main.with_name(PANEL)] != 1 or PANEL not in tree[main.name]
            or not set(ROLES) <= set(tree[PANEL]) or DISPLAY not in tree[OLED]):
        raise ValueError('The R30 root must include each panel role through '+PANEL)
    led_output = parsed.has_section(LED_OUTPUT)
    led_probe = parsed.has_section(LED_PROBE)
    led_control = parsed.has_section(LED_CONTROL)
    owners = [name for name in (LED_OUTPUT, LED_PROBE, LED_CONTROL) if parsed.has_section(name)]
    if len(owners) > 1 or any(sections[name] != [POWER_LED] for name in owners):
        raise ValueError('Use one Power button LED output in ' + POWER_LED)
    if led_probe and parsed.get(LED_PROBE, 'pins', fallback='').strip() != 'PG13':
        raise ValueError('The V9 Power LED probe requires PG13 HIGH')
    led_mode = 'pg13_high' if led_probe else 'disabled'
    if led_output:
        led_mode = 'output'
    if led_control:
        led_mode = 'managed'

    saved = [line[5:-1] for line in main.read_text().splitlines()
             if line.startswith('#*# [') and line.endswith(']')]
    return dict(root=main.name, include_tree=tree, active_files=len(counts),
                active_sections=len(parsed.sections()),
                repeated_includes=[path.relative_to(main.parent).as_posix()
                                   for path, count in counts.items() if count > 1],
                repeated_options=[dict(section=section, option=option, files=owners)
                                  for (section, option), owners in sorted(options.items())
                                  if len(owners) > 1],
                panel_section_owners={section: filename for filename, section in panel_roles.items()},
                power_led_output_configured=led_output or led_control, power_led_probe_pin='PG13' if led_probe else None,
                power_led_mode=led_mode,
                saved_sections=saved)
