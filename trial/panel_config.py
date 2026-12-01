"""Migrate and audit the installed R30 Klipper include tree."""
from collections import Counter, defaultdict
from glob import glob
from pathlib import Path

from inventure_config_layout import HEADER, OPTION, active_klipper, blocks


HERE = Path(__file__).resolve().parent
PANEL = 'inventure_panel.cfg'
BASE = 'inventure_base.cfg'
MODEL_BASE = 'inventure_model_base.cfg'
DISPLAY = 'inventure_display.cfg'
OLED = 'inventure_oled.cfg'
ROLES = {
    OLED: 'inventure_oled',
    'inventure_chamber_rgb.cfg': 'inventure_lighting',
    'inventure_power_led.cfg': 'gcode_macro INVENTURE_POWER_LED',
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
    if (parsed.has_section('output_pin inventure_power_led')
            and sections['output_pin inventure_power_led'] != ['inventure_power_led.cfg']):
        raise ValueError('Place the Power button LED output in inventure_power_led.cfg')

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
                power_led_output_configured=parsed.has_section('output_pin inventure_power_led'),
                saved_sections=saved)
