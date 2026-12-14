# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare a checked Orca job before VirtualSD starts the print."""
from array import array
from bisect import bisect_right
from dataclasses import dataclass
from hashlib import sha256
import io
import logging
import math
from pathlib import Path
import re
from shlex import quote

from .inventure_fluidd import require_idle
from .inventure_cartridge_rfid import cassette_reader, load_stock_reserve
from .inventure_factory_core import FactoryProgram
from .inventure_preflight_core import MAX_LINE, _parameters, read_regular, relative_name


@dataclass(frozen=True)
class PrintPlan:
    first: int
    targets: tuple
    auto_load: bool
    mesh: str = 'AUTO'
    prime: bool = True
    chamber_target: float | None = None
    standby: tuple = (None, None)
    preheat_time: float = 8.

    @property
    def tools(self):
        return tuple(tool for tool, target in enumerate(self.targets) if target is not None)

    @classmethod
    def parse(cls, args):
        allowed = {'TOOL', 'T0_TEMP', 'T1_TEMP', 'LOAD', 'MESH', 'PRIME', 'CHAMBER_TEMP',
                   'T0_STANDBY', 'T1_STANDBY', 'PREHEAT_TIME'}
        if args.keys() - allowed or args.get('TOOL') not in ('0', '1'):
            raise ValueError('PRINT_START expects TOOL=0 or TOOL=1, T0_TEMP/T1_TEMP '
                             'and optional CHAMBER_TEMP, LOAD, MESH, PRIME, T0_STANDBY, '
                             'T1_STANDBY and PREHEAT_TIME')
        first = int(args['TOOL'])
        load = args.get('LOAD', '0')
        if load not in ('0', '1'):
            raise ValueError('PRINT_START LOAD must be 0 or 1')
        prime = args.get('PRIME', '1')
        if prime not in ('0', '1'):
            raise ValueError('PRINT_START PRIME must be 0 or 1')
        targets = tuple(float(args['T%d_TEMP' % t]) if 'T%d_TEMP' % t in args else None
                        for t in (0, 1))
        if targets[first] is None or any(v is not None and not math.isfinite(v) for v in targets):
            raise ValueError('Specify a finite first-layer temperature for the initial and each used tool')
        mesh = args.get('MESH', 'AUTO').upper()
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9_.-]{0,47}', mesh):
            raise ValueError('Specify MESH=AUTO, MESH=NONE or a saved profile name')
        chamber = parse_chamber_target(args['CHAMBER_TEMP']) if 'CHAMBER_TEMP' in args else None
        standby = tuple(float(args[key]) if key in args else None for key in ('T0_STANDBY', 'T1_STANDBY'))
        if any(value is not None and (not math.isfinite(value) or value < 0.
               or (targets[t] is not None and value > targets[t])) for t, value in enumerate(standby)):
            raise ValueError('PRINT_START standby temperatures must be between zero and the printing target')
        preheat_time = float(args.get('PREHEAT_TIME', 8.))
        if not math.isfinite(preheat_time) or preheat_time < 0.:
            raise ValueError('PRINT_START PREHEAT_TIME must be a non-negative number of seconds')
        return cls(first, targets, load == '1', mesh, prime == '1', chamber, standby, preheat_time)


# Orca may put redundant heater commands, the initial selection and progress
# before Machine Start G-code. Remove those in the checked snapshot so the
# R30 owner controls their order. Other leading commands belong to legacy files.
PRELUDE = re.compile(r'^(?:M(?:73|104|106|107|109|140|141|190|191)|T[01])(?=\s|[A-Z]|$)', re.I)
SETUP_MODES = {'G21', 'G90', 'M82', 'M83'}
START_COMMANDS = {'PRINT_START', 'START_PRINT'}
TOOLS = re.compile(r'^T([01])(?:\s+P([012]))?$', re.I)
RESET_E = re.compile(r'^G92\s*E\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)$', re.I)
NOZZLE_TEMP = re.compile(r'^M(?:104|109)(?=\b|[ST])')
CHAMBER_COMMAND = re.compile(r'^M(?:141|191)(?=[A-Z\s]|$)')
END_PROGRESS = re.compile(r'^M(?:73|107)(?=\b|[A-Z])')
LINE_NUMBER = re.compile(r'^[ \t]*N[ \t]*[+-]?[0-9]+[ \t]*(?=[A-Z])', re.I)
LINE_CHECKSUM = re.compile(r'[ \t]*\*[0-9]+[ \t]*$')
LINEAR_MOVE = re.compile(r'^G0?[01](?=[A-Z\s]|$)')
CURVED_MOVE = re.compile(r'^G0?[235](?=[A-Z\s]|$)')
# Two alternative positions on the front of the 135 mm Orca profile.
# Keep both tools clear of the pad row and inside the shared travel range.
PRIME_LANES = ((18., 58.), (77., 117.))
PRIME_Y = (6., 9.)
PRIME_MARGIN = 2.
TOOL_PURGE_MM = 20.
SHORT_CHANGE = 1
FULL_CHANGE = 2
CHAMBER_HEAT_TIMEOUT = 1800.
TOOL_HEAT_TIMEOUT = 300.
DEFAULT_STANDBY_DROP = 20.
STOCK_MOVES = re.compile(r'^G[01235](?=\s|[A-Z]|$)')
NUMBERED_COMMAND = re.compile(r'^[GM]\d+')
STOCK_PASSIVE = frozenset('''G4 G21 M18 M25 M73 M84 M104 M105 M106 M107 M109 M114 M117 M118
    M140 M141 M190 M191 M220 M400 M600 PAUSE CANCEL_PRINT TURN_OFF_HEATERS
    SET_VELOCITY_LIMIT SET_PRESSURE_ADVANCE SET_FAN_SPEED SET_PRINT_STATS_INFO EXCLUDE_OBJECT_DEFINE
    EXCLUDE_OBJECT_START EXCLUDE_OBJECT_END'''.split())


@dataclass(frozen=True)
class ToolChangeProfile:
    retract: float
    refill_delta: tuple
    purge: tuple
    final_retract: tuple
    speed: float = 8.
    settle: float = 0.

    def refill(self, tool, parked):
        return max(0., parked + self.refill_delta[tool])


# The short Z-Suite refill values were 21.00 and 22.02 mm after a
# 20 mm park. The full r0323 preload values were 18 and 21 mm after 25 mm.
# Use the actual parked distance when a freshly primed tool or a different
# cycle left the incoming nozzle.
TOOL_CHANGE_PROFILES = (
    ToolChangeProfile(0., (0., 0.), (TOOL_PURGE_MM, TOOL_PURGE_MM), (0., 0.)),
    ToolChangeProfile(20., (1., 2.02), (1., 2.02), (1., 2.), settle=3.),
    ToolChangeProfile(25., (-7., -4.), (50., 50.), (1.5, 4.), speed=200./60.),
)


def gcode_line(line):
    return line.split(';', 1)[0].strip()


def without_line_number(line):
    number = LINE_NUMBER.match(line)
    if number is None:
        return line
    code, separator, comment = line[number.end():].removesuffix('\n').partition(';')
    ending = '\n' if line.endswith('\n') else ''
    return LINE_CHECKSUM.sub('', code) + separator + comment + ending


def parse_chamber_target(value):
    target = float(value)
    if not math.isfinite(target) or target < 0.:
        raise ValueError('CHAMBER_TEMP must be a finite, non-negative temperature')
    return target


def chamber_command_target(code, command, lineno):
    fields = _parameters(code[command.end():], lineno)
    if fields.keys() - {'S'}:
        raise ValueError('Line %d: specify chamber temperature with S' % lineno)
    return parse_chamber_target(fields.get('S', 0.))


def find_marker(stream):
    safe_prefix = True
    dispatchable = False
    for index, line in enumerate(stream):
        if index == 0:
            line = line.removeprefix('\ufeff')
        code = gcode_line(without_line_number(line))
        if not code:
            continue
        if not dispatchable and code.lower().startswith(('<!doctype html', '<html', '404: not found')):
            raise ValueError('The selected file contains a web response. Select the G-code in R30 instead.')
        if code.split(None, 1)[0].upper() in START_COMMANDS:
            if not safe_prefix:
                raise ValueError('Put PRINT_START before the first motion or custom command')
            return index
        dispatchable |= line.endswith('\n')
        if (not PRELUDE.match(code) and not RESET_E.fullmatch(code)
                and code.upper() not in SETUP_MODES) or len(line) > MAX_LINE:
            safe_prefix = False
    if not dispatchable:
        raise ValueError('No complete G-code command in the selected file')
    return None


def prepare_file(raw):
    text = raw.decode('utf-8-sig').replace('\r\n', '\n').replace('\r', '\n')
    # Keep one checked command stream for the preflight, prime lane scan and
    # VirtualSD. The original uploaded file remains available to Moonraker.
    lines = [without_line_number(line) for line in text.splitlines(keepends=True)]
    marker = find_marker(lines)
    if marker is None:
        raise ValueError('Put PRINT_START before the first motion or custom command')
    if len(lines[marker]) > MAX_LINE:
        raise ValueError('PRINT_START exceeds the allowed line length')
    params = {}
    for word in gcode_line(lines[marker]).upper().split()[1:]:
        key, equal, value = word.partition('=')
        if not equal or not value or key in params:
            raise ValueError('Invalid or duplicate PRINT_START parameter '+key)
        params[key] = value
    # Orca can emit M191 before the start macro. Transfer its target to the
    # checked marker without running any slicer heating before preflight.
    chamber = None
    for index in range(marker):
        code = gcode_line(lines[index]).upper()
        command = CHAMBER_COMMAND.match(code)
        if command is not None:
            chamber = chamber_command_target(code, command, index+1)
        if PRELUDE.match(code):
            lines[index] = '; '+lines[index]
    if chamber is not None and 'CHAMBER_TEMP' not in params:
        params['CHAMBER_TEMP'] = str(chamber)
        header, separator, comment = lines[marker].removesuffix('\n').partition(';')
        lines[marker] = (header.rstrip() + ' CHAMBER_TEMP=' + params['CHAMBER_TEMP']
                         + (' ' + separator + comment if separator else '') + '\n')
        if len(lines[marker]) > MAX_LINE:
            raise ValueError('PRINT_START exceeds the allowed line length')
    plan = PrintPlan.parse(params)
    referenced = {plan.first}
    active_tool = plan.first
    finished = False
    layer_markers = []
    explicit_layers = False
    for index in range(marker + 1, len(lines)):
        line = lines[index]
        line_number = index + 1
        code = gcode_line(line).upper()
        if not code:
            if not finished and line.strip() == ';LAYER_CHANGE':
                layer_markers.append(index)
            continue
        command = code.split(None, 1)[0]
        if command == 'SET_PRINT_STATS_INFO':
            explicit_layers = True
        if command in START_COMMANDS:
            raise ValueError('Use one PRINT_START per file')
        if command == 'PRINT_END':
            if code != 'PRINT_END':
                raise ValueError('PRINT_END takes no parameters')
            if finished:
                raise ValueError('Use one PRINT_END per file')
            finished = True
            continue
        if finished:
            if END_PROGRESS.match(code):
                continue
            chamber_command = CHAMBER_COMMAND.match(code)
            if (chamber_command is not None and chamber_command[0] == 'M141'
                    and chamber_command_target(code, chamber_command, line_number) == 0.):
                # Orca adds this after Machine end G-code. PRINT_END has
                # already turned off the same heaters.
                lines[line_number-1] = '; '+line
                continue
            raise ValueError('PRINT_END must follow all print commands')
        match = TOOLS.fullmatch(code)
        if match:
            active_tool = int(match[1])
            referenced.add(active_tool)
        elif re.match(r'^T\s*\d', code):
            raise ValueError('Line %d: use T0 or T1 with optional P1 or P2 for cleaning' % line_number)
        temp = NOZZLE_TEMP.match(code)
        if temp:
            values = _parameters(code[temp.end():], line_number)
            tool = values.get('T', active_tool)
            if tool not in (0, 1) or (values.get('S', 0.) > 0 and tool not in plan.tools):
                raise ValueError('Line %d heats a tool not declared by PRINT_START' % line_number)
        if (re.match(r'^G28(?:\b|[XYZ])', code)
                or (re.match(r'^G92(?:\b|[A-Z])', code) and not RESET_E.fullmatch(code))
                or command in ('SET_GCODE_OFFSET', 'SET_KINEMATIC_POSITION')):
            raise ValueError('Remove homing and coordinate offsets from the sliced file')
        if command in ('BED_MESH', 'BED_MESH_CALIBRATE', 'BED_MESH_PROFILE', 'BED_MESH_CLEAR', 'BED_MESH_OFFSET'):
            raise ValueError('Choose the print mesh via the PRINT_START MESH parameter')
    if set(plan.tools) != referenced:
        raise ValueError('PRINT_START temperatures must match tools selected in the file')
    if not finished:
        raise ValueError('Add PRINT_END to Machine end G-code')
    # Translate slicer layer markers only when the file does not supply its
    # own counters. The prepared VirtualSD copy is shared by Fluidd and OLED.
    if not explicit_layers:
        for layer, index in enumerate(layer_markers, 1):
            total = ' TOTAL_LAYER=%d' % len(layer_markers) if layer == 1 else ''
            lines[index] += 'SET_PRINT_STATS_INFO%s CURRENT_LAYER=%d\n' % (total, layer)
    prepared = ''.join(lines)
    if not prepared.endswith('\n'):
        prepared += '\n'
    return plan, prepared


def schedule_dual_heat(text, plan, limits):
    """Schedule targets in the checked SD stream using nominal move times."""
    if plan.tools != (0, 1) or plan.standby == (0., 0.):
        return text, {}, ()
    lines = text.splitlines(keepends=True)
    begin = find_marker(lines) + 1
    work = list(plan.targets)
    active, absolute = plan.first, True
    xyz = [None] * 3
    elapsed, feed, speed_factor = 0., 0., 1.
    times = array('d', [0.]) * begin
    spans = []
    for i in range(begin, len(lines)):
        times.append(elapsed)
        code = gcode_line(lines[i]).upper()
        if not code:
            continue
        if code == 'PRINT_END':
            break
        if change := TOOLS.fullmatch(code):
            tool = int(change[1])
            if tool != active:
                spans.append((begin, i, tool, work[tool]))
                active, begin = tool, i + 1
        elif temperature := NOZZLE_TEMP.match(code):
            fields = _parameters(code[temperature.end():], i+1)
            tool, target = fields.get('T', active), fields.get('S', 0.)
            _, low, high = limits[active]
            if tool != active or not low <= target <= high:
                # The slicer already owns the inactive nozzle or shutdown.
                return text, {}, ()
            work[active] = target
        elif code.split(None, 1)[0] in ('TURN_OFF_HEATERS', 'SET_HEATER_TEMPERATURE'):
            return text, {}, ()
        elif code in ('G90', 'G91'):
            absolute = code == 'G90'
        elif flow := re.match(r'^M220(?=[\sS]|$)', code):
            speed_factor = _parameters(code[flow.end():], i+1).get('S', 100.) / 100.
        elif move := LINEAR_MOVE.match(code) or CURVED_MOVE.match(code):
            try:
                axes = _parameters(code[move.end():], i+1)
            except ValueError:
                # A nonstandard move keeps its original thermal sequence.
                return text, {}, ()
            feed = axes.get('F', feed)
            delta = [0.] * 3
            for axis, key in enumerate('XYZ'):
                if key not in axes:
                    continue
                old = xyz[axis]
                if absolute:
                    xyz[axis] = axes[key]
                    if old is not None:
                        delta[axis] = xyz[axis] - old
                else:
                    delta[axis] = axes[key]
                    if old is not None:
                        xyz[axis] += delta[axis]
            if feed > 0. and speed_factor > 0.:
                elapsed += 60. * math.hypot(*delta) / (feed * speed_factor)
        elif dwell := re.match(r'^G4(?=[\sP]|$)', code):
            elapsed += max(0., _parameters(code[dwell.end():], i+1).get('P', 0.)) / 1000.

    commands = {}
    wait_at_line = {}
    standby_at_line = []
    # The last inactive nozzle can go to standby until PRINT_END.
    spans.append((begin, None, 1-active, work[1-active]))
    for start, switch, tool, target in spans:
        standby = plan.standby[tool]
        if standby is None:
            standby = max(1., limits[tool][0], target - DEFAULT_STANDBY_DROP)
        if not 0. < standby < target:
            continue
        warm = None
        if switch is not None:
            warm = bisect_right(times, times[switch] - plan.preheat_time, start, switch+1) - 1
            if warm <= start or times[warm] <= times[start]:
                continue
            commands[warm] = 'M104 T%d S%g ; Inventure tool preheat\n' % (tool, target)
            wait_at_line[switch] = (tool, float('%g' % target))
        commands[start] = 'M104 T%d S%g ; Inventure standby\n' % (tool, standby)
        standby_at_line.append((start, warm, tool, float('%g' % standby), target))

    if not commands:
        return text, {}, ()
    output, wait_at_position, command_positions = [], {}, {}
    position = 0
    for i, line in enumerate(lines):
        if i in commands:
            command_positions[i] = position
            output.append(commands[i])
            position += len(commands[i])
        if i in wait_at_line:
            wait_at_position[position] = wait_at_line[i]
        output.append(line)
        position += len(line.encode('utf-8'))
    standby_ranges = tuple((command_positions[start], command_positions.get(warm, position), tool, standby, target)
                           for start, warm, tool, standby, target in standby_at_line)
    return ''.join(output), wait_at_position, standby_ranges


def prime_extrusion(nozzle, length):
    height = min(.30, .75 * nozzle.nozzle_diameter)
    width = 1.35 * nozzle.nozzle_diameter
    area = (width-height) * height + math.pi * height**2 / 4.
    return height, length * area / nozzle.filament_area


def stock_requirements(text, plan, purge, prime, initial_absolute_e, initial_parked=(0., 0.)):
    """Estimate stock from the same normalized bytes the SD worker will dispatch."""
    position = [purge[0][t] + prime[t] + initial_parked[t] for t in (0, 1)]
    peak = position[:]
    parked = [0., 0.]
    absolute_e = initial_absolute_e
    tool, absolute, logical_e, flow, started = plan.first, True, 0., 1., False
    for lineno, line in enumerate(text.splitlines(), 1):
        code = gcode_line(line).upper()
        if not code:
            continue
        numbered = NUMBERED_COMMAND.match(code)
        command = numbered[0] if numbered is not None else code.split(None, 1)[0]
        if code in ('M82', 'M83'):
            absolute_e = code == 'M82'
        if not started:
            started = command in START_COMMANDS
            continue
        if command == 'PRINT_END':
            break
        move = STOCK_MOVES.match(code)
        if move:
            axes = _parameters(code[move.end():], lineno)
            if 'E' in axes:
                target = axes['E'] if absolute and absolute_e else logical_e + axes['E']
                position[tool] += (target - logical_e) * flow
                logical_e = target
        elif change := TOOLS.fullmatch(code):
            selected = int(change[1])
            if selected != tool:
                mode = int(change[2] or 0)
                profile = TOOL_CHANGE_PROFILES[mode]
                position[tool] -= profile.retract
                parked[tool] = profile.retract
                tool = selected
                position[tool] += profile.refill(tool, parked[tool]) + purge[mode][tool]
                peak[tool] = max(peak[tool], position[tool])
                position[tool] -= profile.final_retract[tool]
                parked[tool] = 0.
        elif code in ('G90', 'G91'):
            absolute = code == 'G90'
        elif RESET_E.fullmatch(code):
            logical_e = _parameters(code[3:], lineno)['E']
        elif re.match(r'^M221(?=\s|S|$)', code):
            flow = _parameters(code[4:], lineno).get('S', 100.) / 100.
            if flow <= 0.:
                raise ValueError('Invalid M221 flow at line %d' % lineno)
        elif not (code in ('M82', 'M83') or command in STOCK_PASSIVE
                  or NOZZLE_TEMP.match(code)):
            raise ValueError('Cannot check the filament used by %s on line %d' % (command[:40], lineno))
        peak[tool] = max(peak[tool], position[tool])
    return tuple(math.ceil(amount) for amount in peak)


def starts_with_low_z(lines, start, first):
    """Can the slicer take Z from 3 mm without observing the old height?"""
    relative_e = False
    for index in range(start, len(lines)):
        code = gcode_line(lines[index]).upper()
        if not code or code in ('G21', 'G90', 'T%d' % first):
            continue
        if code in ('M82', 'M83'):
            relative_e = code == 'M83'
            continue
        if code.split()[0] in ('M106', 'M107', 'M73', 'SET_PRINT_STATS_INFO', 'SET_VELOCITY_LIMIT'):
            continue
        move = LINEAR_MOVE.match(code)
        if move is None:
            return False
        try:
            axes = _parameters(code[move.end():], index + 1)
        except ValueError:
            return False
        axes.pop('F', None)
        if not axes or (relative_e and set(axes) == {'E'} and axes['E'] < 0.):
            continue
        return set(axes) == {'Z'} and 0. <= axes['Z'] <= 3.
    return False


def prime_route(stream, plan, entry):
    """Choose a lane outside the low model, skirt and travel moves."""
    candidates = list(PRIME_LANES)
    if not plan.prime:
        return None, False
    if isinstance(stream, bytes):
        stream = stream.decode('utf-8')
    position = tuple(entry)
    absolute = True
    in_body = False
    lines = stream.splitlines()
    body_start = None
    for line_number, line in enumerate(lines, 1):
        code = gcode_line(line).upper()
        if not in_body:
            in_body = code.split(None, 1)[0] in START_COMMANDS if code else False
            if in_body:
                body_start = line_number
            continue
        if code in ('G90', 'G91'):
            absolute = code == 'G90'
            continue
        if CURVED_MOVE.match(code):
            return None, False
        move = LINEAR_MOVE.match(code)
        if not move:
            continue
        try:
            axes = _parameters(code[move.end():], line_number)
        except ValueError:
            return None, False
        previous, position = position, tuple(
            old if axis not in axes else axes[axis] if absolute else old+axes[axis]
            for axis, old in zip('XYZ', position))
        if min(previous[2], position[2]) > 1.:
            continue
        xlo, xhi = sorted((previous[0], position[0]))
        ylo, yhi = sorted((previous[1], position[1]))
        if any(ylo - PRIME_MARGIN <= PRIME_Y[t] <= yhi + PRIME_MARGIN for t in plan.tools):
            candidates = [(left, right) for left, right in candidates
                          if xhi + PRIME_MARGIN < left or xlo - PRIME_MARGIN > right]
            if not candidates:
                return None, False
    direct_z = (entry[2] > 3. and body_start is not None
                and starts_with_low_z(lines, body_start, plan.first))
    return candidates[0], direct_z


class PrintStart:
    def __init__(self, tools):
        self.tools = tools
        self.printer, self.gcode = tools.printer, tools.gcode
        self.reactor = self.printer.get_reactor()
        self.file = self.plan = None
        self.mesh_profile = None
        self.prime_lane = None
        self.direct_start_z = False
        self.reviewed_file = None
        self.active_load = None
        self.pending = False
        self.started = False
        self.inventory = False
        self.nozzle_handoffs = {}
        self.nozzle_wait_since = None
        self.standby_ranges = ()
        self.gcode.register_command('INVENTURE_PRINT_START', self.marker,
                                    desc='Heat and prime the tools from the prepared Orca file')
        self.printer.register_event_handler('virtual_sdcard:reset_file', self.reset)
        self.printer.register_event_handler('virtual_sdcard:r30_error', self.sd_error)

    @property
    def chamber_heating(self):
        return self.pending and self.tools.phase == 'heating_chamber'

    def connect(self):
        self.sd = self.tools.sd
        self.board = self.tools.board
        self.chamber = self.printer.lookup_object('inventure_chamber chamber', None)
        resume = self.sd.do_resume
        cancel = self.sd.do_cancel

        def cancel_print():
            try:
                reader = cassette_reader(self.printer)
                if reader is not None and reader.segment is not None:
                    self.sd.do_pause()
                    self._drain_inventory(reader)
            finally:
                result = cancel()
                self.reset()
            return result

        def prepare_and_resume():
            if self.pending:
                raise self.gcode.error('PRINT_START is already preparing a file')
            if self.sd.current_file is None or self.sd.is_active():
                return resume()
            current = self.sd.current_file
            if self.file is current:
                self.tools.check(self.started and self.sd.print_stats.state == 'paused',
                                 'Select the file again to repeat PRINT_START')
                self.tools.require_binding()
                return resume()
            reviewed = self.reviewed_file
            try:
                filename = Path(current.name)
                size = self.sd.file_size
                logging.info('Inventure SD selection %r (%d bytes, position %d)',
                             current.name, size, self.sd.file_position)
                cube = re.fullmatch(r'Inventure_R30_Kostka20_PLA_T([01])\.gcode', filename.name, re.I)
                if reviewed is None:
                    current.seek(0)
                    try:
                        marker = find_marker(current)
                    finally:
                        current.seek(self.sd.file_position)
                    if marker is None:
                        if cube:
                            raise ValueError('Cube is missing PRINT_START. Select the installed copy in R30.')
                        return resume()
                self.tools.check(self.sd.file_position == 0, 'PRINT_START requires the beginning of the file')
                require_idle(self.board)
                root = Path(self.sd.sdcard_dirname).absolute()
                name = Path(current.name).relative_to(root).as_posix()
                raw = self.sd.executor.submit(read_regular, root, name)
                self.tools.check(current is self.sd.current_file, 'Print selection changed')
                if reviewed is not None and (name != reviewed['name']
                                             or sha256(raw).hexdigest() != reviewed['sha256']):
                    raise ValueError('Model changed after preview. Select the file again.')
                plan, text = self.sd.executor.submit(prepare_file, raw)
                self.tools.check(current is self.sd.current_file, 'Print selection changed')
                mesh = self.tools.mesh
                self.mesh_profile = mesh.resolve(plan.mesh) if mesh is not None else None
                if cube and plan.tools != (int(cube[1]),):
                    raise ValueError('PRINT_START selects a different nozzle than the cube filename')
                heaters = [tool.get_heater() for tool in self.tools.tools]
                limits = [(h.min_temp, h.min_extrude_temp, h.max_temp) for h in heaters]
                for tool in plan.tools:
                    minimum, low, high = limits[tool]
                    self.tools.check(low <= plan.targets[tool] <= high,
                                     'PRINT_START temperature is outside the T%d extrusion limits' % tool)
                    standby = plan.standby[tool]
                    self.tools.check(not standby or minimum <= standby <= high,
                                     'PRINT_START standby is outside the T%d heater limits' % tool)
                if plan.chamber_target is not None:
                    if self.chamber is None:
                        raise ValueError('PRINT_START chamber control is not configured')
                    self.chamber.validate_target(plan.chamber_target)
                scheduled, handoffs, standby_ranges = self.sd.executor.submit(
                    schedule_dual_heat, text, plan, limits)
                self.tools.check(current is self.sd.current_file, 'Print selection changed')
                self.tools.print_thermal.cancel_end('new_print')
                if text != scheduled:
                    self.gcode.respond_info('PRINT_START | Dual nozzle standby, %g s preheat' % plan.preheat_time)
                data = scheduled.encode('utf-8')
                buffer = io.BytesIO(data)
                buffer.name = current.name
                job = io.TextIOWrapper(buffer, encoding='utf-8', newline='')
                current.close()
                self.sd.current_file = self.file = job
                self.sd.file_size = len(data)
                self.plan = plan
                self.nozzle_handoffs = handoffs
                self.standby_ranges = standby_ranges
                self.pending = True
                self.started = False
                self.reactor.register_callback(lambda _: self.prepare(job, plan, resume))
            except (OSError, ValueError) as exc:
                message = '%s (%d bytes): %s' % (filename.name, size, exc)
                if self.sd.current_file is current and not self.sd.is_active():
                    self.sd.print_stats.state = 'error'
                    self.sd.print_stats.error_message = message
                raise self.gcode.error(message) from exc

        self.sd.do_resume = prepare_and_resume
        self.sd.do_cancel = cancel_print

    def start_reviewed(self, identity):
        # The menu holds the G-code mutex. Bind this one dispatch to the
        # reviewed bytes, then let the same SD owner prepare them for printing.
        name = relative_name(identity['name'])
        require_idle(self.board)
        previous = self.sd.current_file
        self.reviewed_file = identity
        try:
            self.gcode.run_script_from_command('SDCARD_PRINT_FILE FILENAME=' + quote(name))
        except self.printer.command_error as exc:
            loaded = self.sd.current_file
            if loaded is not None and loaded is not previous and not self.sd.is_active() and not self.pending:
                self.sd.do_cancel()
                self.sd.print_stats.state = 'error'
                self.sd.print_stats.error_message = str(exc)
            raise
        finally:
            self.reviewed_file = None

    def reset(self):
        reader = cassette_reader(self.printer)
        if reader is not None and reader.segment is not None:
            self._drain_inventory(reader)
        mesh = getattr(self.tools, 'mesh', None)
        if mesh is not None:
            mesh.release()
        self.file = self.plan = None
        self.mesh_profile = None
        self.prime_lane = None
        self.direct_start_z = False
        self.started = False
        self.inventory = False
        self.nozzle_handoffs = {}
        self.nozzle_wait_since = None
        self.standby_ranges = ()

    def service_target(self, tool, current):
        cursor = self.sd.file_position
        for start, end, index, standby, working in self.standby_ranges:
            if index == tool and start < cursor <= end and current == standby:
                return working
        return current

    def wait_for_nozzle(self, now, selection=None):
        if not self.started:
            return False
        handoff = self.nozzle_handoffs.get(self.sd.file_position)
        if handoff is None and selection is not None and selection[2] in ('1', '2'):
            tool = int(selection[1])
            if tool != self.tools.bound_tool:
                heater = self.tools.tools[tool].get_heater()
                _, target = heater.get_temp(now)
                self.tools.check(heater.min_extrude_temp <= target <= heater.max_temp,
                                 'Set a printing temperature for T%d before the tool change' % tool)
                handoff = tool, target
        if handoff is None:
            return False
        tool, target = handoff
        self.tools.live()
        heater = self.tools.tools[tool].get_heater()
        actual, commanded = heater.get_temp(now)
        self.tools.check(commanded == target, 'T%d preheat target changed during printing' % tool)
        minimum = max(heater.min_extrude_temp, target - 1.)
        if heater.can_extrude and math.isfinite(actual) and actual >= minimum:
            self.nozzle_wait_since = None
            return False
        if self.nozzle_wait_since is None:
            self.nozzle_wait_since = now
            self.gcode.respond_info('Tool change | Waiting for T%d at %g C' % (tool, target))
        self.tools.check(now < self.nozzle_wait_since + TOOL_HEAT_TIMEOUT,
                         'T%d did not reach its print temperature' % tool)
        return True

    def sd_error(self):
        job = self.file
        if self.plan is not None and self.plan.chamber_target:
            self.chamber.off()
        self.reset()
        # An I/O error can happen before PRINT_START executes its marker and
        # binds ModelTools.file. Keep ownership of that failed selection so
        # Cancel closes it, and M24 cannot silently retry the partial job.
        if job is not None and self.sd.current_file is job:
            self.file = job

    def _drain_inventory(self, reader):
        drained = False
        try:
            if not self.printer.is_shutdown():
                self.tools.head.wait_moves()
                drained = not self.printer.is_shutdown()
        finally:
            reader.end_print_segment(final=drained)

    def check_job(self, job):
        self.tools.check(self.file is job and self.sd.current_file is job and not self.printer.is_shutdown(),
                         'PRINT_START was interrupted')

    def check_inputs(self, plan, before_load=False):
        raw = self.board._fresh_inputs()['raw']
        self.tools.check(raw.get('tray') == raw.get('bin') == 0, 'Seat the platform tray and waste bin')
        sources = self.tools.input_sources()
        for tool in plan.tools:
            name = 'T%d' % tool
            self.tools.check(sources[name] in ('CASSETTE', 'EXTERNAL'),
                             'Set INVENTURE_JAM_SOURCE for '+name)
            if not (before_load and plan.auto_load and sources[name] == 'CASSETTE'):
                self.tools.check(self.tools.print_inlet_allowed(raw, tool, confirm_cassette=True),
                                 'Insert filament into '+name)
        return sources

    def load_cassette(self, job, tool, temp, tag=None):
        name = 'T%d' % tool
        self.tools.phase = name+' loading'
        self.gcode.respond_info('PRINT_START | '+name+' cassette load')
        with self.gcode.get_mutex():
            self.check_job(job)
            require_idle(self.board)
            # Use the same kept settings and AUTO start as the accepted
            # operator control. The ejected/finished prompt is not needed.
            command = 'INVENTURE_MATERIAL ACTION=LOAD TOOL=%s INTERACTIVE=0' % name
            if tag is not None:
                command += ' RFID_IDENTITY=' + tag.identity()
            else:
                saved = self.board.material_service.profiles[name]
                command += ' TEMP=%g' % saved.get('load_temp', temp)
            self.gcode.run_script_from_command(command)
            context = self.board.load_test_context
            self.tools.check(context is not None and context['tool'] == tool
                             and context['factory']['operation'] == 'AUTO', 'Cassette loader did not start')
        factory = context['factory']
        self.active_load = context
        try:
            while self.board.load_test_context is context:
                self.check_job(job)
                now = self.reactor.monotonic()
                self.tools.check(now < factory['total_deadline'], name+' cassette load timed out')
                self.reactor.pause(now + .10)
        finally:
            try:
                self.stop_loading()
            finally:
                self.active_load = None
        self.check_job(job)
        result = factory.get('result') or {}
        reported = getattr(self.board, 'load_test_last', {})
        self.tools.check(result.get('success') and result.get('terminal') in ('L1', 'L4')
                         and factory['selection_commanded'] and reported.get('phase') == 'done',
                         '%s cassette load failed: %s' % (name, reported.get('reason') or 'no terminal result'))
        self.tools.check(self.board._fresh_inputs()['raw'].get(name.lower()+'_a') == 1,
                         'Filament missing after '+name+' cassette load')
        return factory

    def check_stock(self, job, plan, sources, reader):
        cassette_tools = tuple(t for t in plan.tools if sources['T%d' % t] == 'CASSETTE')
        if reader is None or not cassette_tools:
            return {}, (), cassette_tools if plan.auto_load else ()
        tags, reserves = {}, {}
        for tool in cassette_tools:
            name = 'T%d' % tool
            options, tag = reader.material_options({'TOOL': name}, 'AUTO', preview=True)
            self.check_job(job)
            self.board._fresh_inputs()
            self.tools.check(reader.inlet_present(tool) is not None,
                             name+' filament inlet status is unavailable')
            loaded = reader.loaded_tag(tool)
            if loaded is None:
                self.tools.check(plan.auto_load,
                                 name+' cassette is not confirmed loaded. Use Load before printing.')
                params = self.board.material_service.parameters(options, 'AUTO')
                reserves[tool] = load_stock_reserve(params)
            else:
                self.tools.check(loaded.identity() == tag.identity(),
                                 name+' cassette changed while filament is still loaded. Unload first.')
            tags[tool] = tag

        purge = [[0., 0.] for _ in TOOL_CHANGE_PROFILES]
        prime = [0., 0.]
        for tool in plan.tools:
            geometry = self.tools.geometry(tool)
            for mode, profile in enumerate(TOOL_CHANGE_PROFILES):
                length = profile.purge[tool]
                if mode != SHORT_CHANGE:
                    program = FactoryProgram(geometry, 'CLEAN')
                    length = sum(leg['e'] for leg in self.tools.route(program.purge(length, clean=True)))
                purge[mode][tool] = length
            if plan.prime:
                length = max(right-left for left, right in PRIME_LANES)
                prime[tool] = prime_extrusion(self.tools.tools[tool], length)[1]
        initial_parked = tuple(0. if tool in reserves else self.tools.parked_retraction[tool] for tool in (0, 1))
        need = self.sd.executor.submit(stock_requirements, job.buffer.getvalue().decode('utf-8'), plan, purge, prime,
                                       self.tools.gm.allow_absolute_extrude, initial_parked)
        self.check_job(job)
        for tool, tag in tags.items():
            required = need[tool] + reserves.get(tool, 0.)
            available = reader.require_stock(tool, tag, required)
            self.gcode.respond_info('PRINT_START | T%d has %.1f mm and needs %.1f mm' % (tool, available, required))
        return tags, need, tuple(reserves)

    def begin_inventory(self, tool, row):
        if self.inventory and self.tools.input_sources()['T%d' % tool] == 'CASSETTE':
            cassette_reader(self.printer).begin_print_segment(tool, row)

    def end_inventory(self):
        reader = cassette_reader(self.printer)
        if reader is not None:
            reader.end_print_segment()

    def stop_loading(self):
        if self.active_load is not None and self.board.load_test_context is self.active_load:
            self.board._control_abort()

    def chamber_ready(self, target, now):
        chamber = self.chamber
        self.tools.check(all(zone.target_temp == target for zone in chamber.zones),
                         'Chamber target changed during PRINT_START')
        self.tools.check(None not in chamber.readings(now),
                         'Chamber sensor missing, stale, or out of range')
        return not chamber.check_busy(now)

    def wait_chamber(self, job, target):
        deadline = self.reactor.monotonic() + CHAMBER_HEAT_TIMEOUT
        self.gcode.respond_info('PRINT_START | Heating both chamber zones to %g C' % target)
        while True:
            with self.gcode.get_mutex():
                self.check_job(job)
                self.tools.check(self.tools.reference_valid(), 'Home reference lost while heating the chamber')
                self.tools.inputs()
                now = self.reactor.monotonic()
                if self.chamber_ready(target, now):
                    break
                self.tools.check(now < deadline, 'Both chamber zones did not reach %g C within %g s'
                                 % (target-1., CHAMBER_HEAT_TIMEOUT))
                # Refresh Klipper's print clock as its native heater wait
                # does. Leave the mutex free for Cancel/Stop between checks.
                self.tools.head.get_last_move_time()
            self.reactor.pause(now + .5)
        self.gcode.respond_info('PRINT_START | Both chamber zones ready at %g C target' % target)

    def prepare(self, job, plan, resume):
        try:
            self.check_job(job)
            require_idle(self.board)
            self.tools.print_thermal.require_sensor()
            with self.gcode.get_mutex():
                self.check_job(job)
                self.tools.validate_sources(plan.tools)
            if 1 in plan.tools:
                offsets = self.tools.offset_snapshot
                logging.info('Inventure PRINT_START MCU nozzle offsets %s', offsets)
                self.gcode.respond_info('PRINT_START | T1 offsets from MCU %s revision %d'
                                        % (offsets['source'], offsets['revision']))
            sources = self.check_inputs(plan, before_load=True)
            reader = cassette_reader(self.printer)
            with self.gcode.get_mutex():
                tags, need, load_tools = self.check_stock(job, plan, sources, reader)
            for tool in load_tools:
                tag = tags.get(tool)
                factory = self.load_cassette(job, tool, plan.targets[tool], tag)
                self.tools.parked_retraction[tool] = 0.
                if tag is not None:
                    phases = factory['e_steps_by_phase']
                    steps = sum(max(0, phases.get(p, 0)) for p in ('L1', 'L4'))
                    reader.account_load_purge(tag, steps)
            with self.gcode.get_mutex():
                self.check_job(job)
                current_sources = self.check_inputs(plan)
                self.tools.check(all(current_sources['T%d' % tool] == sources['T%d' % tool] for tool in plan.tools),
                                 'Filament source changed during PRINT_START')
                for tool, tag in tags.items():
                    if load_tools and tool not in load_tools:
                        # The other nozzle's load may have taken minutes. Check the
                        # cassette we kept again before taking the print reference.
                        current = reader.read_current(tool)
                        self.check_job(job)
                        self.tools.check(current.identity() == tag.identity(),
                                         'T%d cassette changed while filament is still loaded. Unload first.' % tool)
                        self.board._fresh_inputs()
                    loaded = reader.loaded_tag(tool)
                    self.tools.check(loaded is not None and loaded.identity() == tag.identity(),
                                     'T%d cassette load identity could not be confirmed' % tool)
                    reader.require_stock(tool, loaded, need[tool])
                    if plan.auto_load and tool not in load_tools:
                        self.gcode.respond_info('PRINT_START | T%d cassette already loaded' % tool)
                self.inventory = reader is not None
                self.tools.print_thermal.select_materials(plan.tools)
                self.tools.phase = 'home_xyz'
                self.gcode.respond_info('PRINT_START | Home XYZ')
                # Full cassette load has its own SERVICE home and releases
                # native axes. Obtain the final PC14 print datum afterwards.
                self.tools.home_for_print()
                self.check_job(job)
                self.check_inputs(plan)
                if plan.chamber_target is not None:
                    fan = self.printer.lookup_object('inventure_print_fan', None)
                    if plan.chamber_target and fan is not None:
                        fan.stop()
                    self.chamber.set_target(self.gcode, plan.chamber_target)
                    if plan.chamber_target:
                        self.tools.phase = 'heating_chamber'
                        # PrintStats reports a cancellable job while the
                        # file is still held ahead of its first command.
                        self.sd.print_stats.note_start()
            if plan.chamber_target:
                self.wait_chamber(job, plan.chamber_target)
            with self.gcode.get_mutex():
                self.check_job(job)
                self.tools.print_thermal.require_sensor()
                if plan.chamber_target:
                    self.check_inputs(plan)
                # The full file may take seconds to scan on the printer host.
                # Keep the reactor available for the native heater PWM updates.
                route = self.sd.executor.submit(prime_route, job.buffer.getvalue(), plan,
                                                tuple(self.tools.head.get_position()[:3]))
                self.check_job(job)
                self.prime_lane, self.direct_start_z = route
                resume()
        except Exception as exc:
            logging.warning('Inventure PRINT_START failed: %s', exc, exc_info=True)
            if self.sd.current_file is job:
                self.sd.do_cancel()
                if not self.printer.is_shutdown():
                    self.tools.outputs_off()
                # VirtualSD has not called note_start() yet. Publish a
                # preparation error as the M300 launcher does.
                self.sd.print_stats.state = 'error'
                self.sd.print_stats.error_message = str(exc)
                self.tools.close_job('preparation_failed')
                self.gcode.respond_info('PRINT_START | '+str(exc))
        finally:
            self.pending = False

    def lay_prime(self, tool, *, last):
        left, right = self.prime_lane
        y = PRIME_Y[tool]
        nozzle = self.tools.tools[tool]
        height, amount = prime_extrusion(nozzle, right-left)
        gm = self.tools.gm
        return_z = max(3., self.tools.entry[2]) if last and not self.direct_start_z else 3.
        name = '_INVENTURE_PRIME_STATE'
        run = self.gcode.run_script_from_command
        self.tools.phase = 'T%d prime line' % tool
        run('SAVE_GCODE_STATE NAME='+name)
        try:
            # The selector has already placed this nozzle above the lane.
            # Only the last nozzle returns to the slicer's original XYZ.
            for command in ('G90', 'M83', 'M220 S100', 'M221 S100',
                            'G1 Z%g F180' % height,
                            'G1 X%g E%.8f F720' % (right, amount),
                            'G1 Z%.8f F240' % return_z):
                self.tools.live()
                run(command)
            self.tools.head.wait_moves()
            self.tools.live()
            if last:
                x, y, z = self.tools.entry
                run('G1 X%.8f Y%.8f F1200' % (x, y))
                self.tools.head.wait_moves()
                self.tools.live()
                if not self.direct_start_z:
                    self.tools.move((None, None, z + self.tools.origin[2]), 4.)
        finally:
            try:
                if not self.printer.is_shutdown():
                    run('RESTORE_GCODE_STATE NAME='+name+' MOVE=0')
            finally:
                gm.saved_states.pop(name, None)
        self.tools.phase = 'T%d printing' % tool
        self.gcode.respond_info('PRINT_START | T%d prime line X%g to %g at Y%g' % (tool, left, right, y))

    def marker(self, gcmd):
        self.tools.check(self.file is not None and self.file is self.sd.current_file
                         and self.sd.is_cmd_from_sd() and not self.started,
                         'Start the Orca G-code file from Fluidd')
        plan = self.plan
        try:
            self.tools.check(PrintPlan.parse(gcmd.get_command_parameters()) == plan,
                             'PRINT_START arguments changed after preflight')
            fan = self.printer.lookup_object('inventure_print_fan', None)
            if fan is not None:
                fan.stop()
            self.tools.begin_at_bin(self.file)
            self.tools.phase = 'heating'
            self.gcode.respond_info('PRINT_START | Heat and prime '+', '.join('T%d' % t for t in plan.tools))
            for tool, target in enumerate(plan.targets):
                self.gcode.run_script_from_command('M104 T%d S%g' % (tool, target or 0))
            for tool in plan.tools:
                self.gcode.run_script_from_command('M109 T%d S%g' % (tool, plan.targets[tool]))
                self.tools.live()
            if plan.chamber_target:
                self.tools.check(self.chamber_ready(plan.chamber_target, self.reactor.monotonic()),
                                 'A chamber zone cooled below the print threshold before priming')
            # Prime the other nozzle first so the file starts with the
            # intended nozzle physically selected and its E queue attached.
            order = tuple(t for t in plan.tools if t != plan.first) + (plan.first,)
            mesh = self.tools.mesh
            for tool in order:
                prime_xy = (self.prime_lane[0], PRIME_Y[tool]) if self.prime_lane is not None else None
                self.tools.change(gcmd, tool, prime_xy=prime_xy)
                if self.prime_lane is not None:
                    if mesh is not None and tool == order[0]:
                        mesh.apply(self.mesh_profile, self.tools)
                    self.lay_prime(tool, last=tool == plan.first)
            self.tools.require_binding()
            self.gcode.run_script_from_command('G90\nM220 S100\nM221 S100\nG92 E0')
            if mesh is not None and self.prime_lane is None:
                mesh.apply(self.mesh_profile, self.tools)
            if plan.prime and self.prime_lane is None:
                gcmd.respond_info('PRINT_START | Prime lines skipped because the front lanes could not be verified clear')
            self.started = True
            result = self.tools.reference
            logging.info('Inventure PRINT_START ready: tools=%s first=T%d T0 contact Z from PE12=%s mm',
                         plan.tools, plan.first, result.get('release_mm_from_bottom'))
            gcmd.respond_info('PRINT_START | Ready T%d | Mesh %s' % (plan.first, self.mesh_profile or 'NONE'))
        except Exception as exc:
            self.tools.abort(str(exc))
            raise gcmd.error(str(exc)) from exc
