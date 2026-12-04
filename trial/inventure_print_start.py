# SPDX-License-Identifier: GPL-3.0-or-later
"""Prepare a checked Orca job before VirtualSD starts the print."""
from dataclasses import dataclass
from hashlib import sha256
import io
import logging
import math
from pathlib import Path
import re
from shlex import quote

from .inventure_fluidd import require_idle
from .inventure_cartridge_rfid import cassette_reader
from .inventure_preflight_core import MAX_LINE, _parameters, read_regular, relative_name


@dataclass(frozen=True)
class PrintPlan:
    first: int
    targets: tuple
    auto_load: bool
    mesh: str = 'AUTO'
    prime: bool = True

    @property
    def tools(self):
        return tuple(tool for tool, target in enumerate(self.targets) if target is not None)

    @classmethod
    def parse(cls, args):
        allowed = {'TOOL', 'T0_TEMP', 'T1_TEMP', 'LOAD', 'MESH', 'PRIME'}
        if args.keys() - allowed or args.get('TOOL') not in ('0', '1'):
            raise ValueError('PRINT_START expects TOOL=0 or TOOL=1, T0_TEMP/T1_TEMP and optional LOAD, MESH and PRIME')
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
        return cls(first, targets, load == '1', mesh, prime == '1')


# Orca may put redundant heater commands, the initial selection and progress
# before Machine Start G-code. Remove those in the checked snapshot so the
# R30 owner controls their order. Other leading commands belong to legacy files.
PRELUDE = re.compile(r'^(?:M(?:73|104|106|107|109|140|141|190|191)|T[01])(?=\s|[A-Z]|$)', re.I)
SETUP_MODES = {'G21', 'G90', 'M82', 'M83'}
START_COMMANDS = {'PRINT_START', 'START_PRINT'}
TOOLS = re.compile(r'^T(\d+)\s*$', re.I)
RESET_E = re.compile(r'^G92\s*E\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)$', re.I)
NOZZLE_TEMP = re.compile(r'^M(?:104|109)(?=\b|[ST])')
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


def gcode_line(line):
    return line.split(';', 1)[0].strip()


def without_line_number(line):
    number = LINE_NUMBER.match(line)
    if number is None:
        return line
    code, separator, comment = line[number.end():].removesuffix('\n').partition(';')
    ending = '\n' if line.endswith('\n') else ''
    return LINE_CHECKSUM.sub('', code) + separator + comment + ending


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
    plan = PrintPlan.parse(params)
    referenced = {plan.first}
    active_tool = plan.first
    finished = False
    for line_number, line in enumerate(lines[marker+1:], marker+2):
        code = gcode_line(line).upper()
        if not code:
            continue
        command = code.split(None, 1)[0]
        if command in START_COMMANDS:
            raise ValueError('Use one PRINT_START per file')
        if command == 'PRINT_END':
            if code != 'PRINT_END':
                raise ValueError('PRINT_END takes no parameters')
            if finished:
                raise ValueError('Use one PRINT_END per file')
            finished = True
            continue
        if finished and not END_PROGRESS.match(code):
            raise ValueError('PRINT_END must follow all print commands')
        match = TOOLS.fullmatch(code)
        if match:
            active_tool = int(match[1])
            referenced.add(active_tool)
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
    # Replace automatic preheating and initial T commands with comments.
    for index in range(marker):
        if PRELUDE.match(gcode_line(lines[index])):
            lines[index] = '; '+lines[index]
    prepared = ''.join(lines)
    if not prepared.endswith('\n'):
        prepared += '\n'
    return plan, prepared


def clear_prime_lane(stream, plan, entry):
    """Choose a lane outside the low model, skirt and travel moves."""
    candidates = list(PRIME_LANES)
    if not plan.prime:
        return None
    position = tuple(entry)
    absolute = True
    in_body = False
    for line_number, line in enumerate(stream.splitlines(), 1):
        code = gcode_line(line).upper()
        if not in_body:
            in_body = code.split(None, 1)[0] in START_COMMANDS if code else False
            continue
        if code in ('G90', 'G91'):
            absolute = code == 'G90'
            continue
        if CURVED_MOVE.match(code):
            return None
        move = LINEAR_MOVE.match(code)
        if not move:
            continue
        try:
            axes = _parameters(code[move.end():], line_number)
        except ValueError:
            return None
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
                return None
    return candidates[0]


class PrintStart:
    def __init__(self, tools):
        self.tools = tools
        self.printer, self.gcode = tools.printer, tools.gcode
        self.reactor = self.printer.get_reactor()
        self.file = self.plan = None
        self.mesh_profile = None
        self.prime_lane = None
        self.reviewed_file = None
        self.active_load = None
        self.pending = False
        self.started = False
        self.gcode.register_command('INVENTURE_PRINT_START', self.marker,
                                    desc='Heat and prime the tools from the prepared Orca file')
        self.printer.register_event_handler('virtual_sdcard:reset_file', self.reset)
        self.printer.register_event_handler('virtual_sdcard:r30_error', self.reset)

    def connect(self):
        self.sd = self.tools.sd
        self.board = self.tools.board
        resume = self.sd.do_resume
        cancel = self.sd.do_cancel

        def cancel_print():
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
                plan, text = prepare_file(raw)
                mesh = self.tools.mesh
                self.mesh_profile = mesh.resolve(plan.mesh) if mesh is not None else None
                if cube and plan.tools != (int(cube[1]),):
                    raise ValueError('PRINT_START selects a different nozzle than the cube filename')
                for tool in plan.tools:
                    heater = self.tools.tools[tool].get_heater()
                    self.tools.check(heater.min_extrude_temp <= plan.targets[tool] <= heater.max_temp,
                                     'PRINT_START temperature is outside the T%d extrusion limits' % tool)
                job = io.StringIO(text, newline='')
                job.name = current.name
                current.close()
                self.sd.current_file = self.file = job
                self.sd.file_size = len(text.encode('utf-8'))
                self.plan = plan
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
        mesh = getattr(self.tools, 'mesh', None)
        if mesh is not None:
            mesh.release()
        self.file = self.plan = None
        self.mesh_profile = None
        self.prime_lane = None
        self.started = False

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
                self.tools.check(raw.get(name.lower()+'_a') == 1, 'Insert filament into '+name)
        return sources

    def load_cassette(self, job, tool, temp):
        name = 'T%d' % tool
        self.tools.phase = name+' loading'
        self.gcode.respond_info('PRINT_START | '+name+' cassette load')
        with self.gcode.get_mutex():
            self.check_job(job)
            require_idle(self.board)
            # Use the same kept settings and AUTO start as the accepted
            # operator control. The ejected/finished prompt is not needed.
            command = 'INVENTURE_LOAD TOOL=%s INTERACTIVE=0' % name
            if cassette_reader(self.printer) is None:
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

    def stop_loading(self):
        if self.active_load is not None and self.board.load_test_context is self.active_load:
            self.board._control_abort()

    def prepare(self, job, plan, resume):
        try:
            self.check_job(job)
            require_idle(self.board)
            with self.gcode.get_mutex():
                self.check_job(job)
                self.tools.validate_sources(plan.tools)
            if 1 in plan.tools:
                offsets = self.tools.offset_snapshot
                logging.info('Inventure PRINT_START MCU nozzle offsets %s', offsets)
                self.gcode.respond_info('PRINT_START | T1 offsets from MCU %s revision %d'
                                        % (offsets['source'], offsets['revision']))
            sources = self.check_inputs(plan, before_load=True)
            if plan.auto_load:
                for tool in plan.tools:
                    if sources['T%d' % tool] == 'CASSETTE':
                        self.load_cassette(job, tool, plan.targets[tool])
            with self.gcode.get_mutex():
                self.check_job(job)
                if not plan.auto_load:
                    reader = cassette_reader(self.printer)
                    if reader is not None:
                        for tool in plan.tools:
                            name = 'T%d' % tool
                            if sources[name] == 'CASSETTE':
                                reader.material_options({'TOOL': name}, 'AUTO')
                                self.check_job(job)
                self.tools.phase = 'home_xyz'
                self.gcode.respond_info('PRINT_START | Home XYZ')
                # Full cassette load has its own SERVICE home and releases
                # native axes. Obtain the final PC14 print datum afterwards.
                self.tools.home_for_print()
                self.check_job(job)
                self.check_inputs(plan)
                self.prime_lane = clear_prime_lane(job.getvalue(), plan, self.tools.head.get_position()[:3])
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

    def lay_prime(self, tool):
        left, right = self.prime_lane
        y = PRIME_Y[tool]
        nozzle = self.tools.tools[tool]
        height = min(.30, .75 * nozzle.nozzle_diameter)
        width = 1.35 * nozzle.nozzle_diameter
        bead_area = (width-height) * height + math.pi * height**2 / 4.
        amount = (right-left) * bead_area / nozzle.filament_area
        gm = self.tools.gm
        x0, y0, z0 = gm.get_status(self.reactor.monotonic())['gcode_position'][:3]
        lift = max(3., z0)
        name = '_INVENTURE_PRIME_STATE'
        run = self.gcode.run_script_from_command
        self.tools.phase = 'T%d prime line' % tool
        run('SAVE_GCODE_STATE NAME='+name)
        try:
            # Use the same move transform and material supervision as the
            # sliced first layer. Return to the accepted tool-change entry.
            for command in ('G90', 'M83', 'M220 S100', 'M221 S100',
                            'G1 Z%.8f F240' % lift,
                            'G1 X%g Y%g F1200' % (left, y),
                            'G1 Z%g F180' % height,
                            'G1 X%g E%.8f F720' % (right, amount),
                            'G1 Z%.8f F240' % lift,
                            'G1 X%.8f Y%.8f F1200' % (x0, y0),
                            'G1 Z%.8f F240' % z0):
                self.tools.live()
                run(command)
            self.tools.head.wait_moves()
            self.tools.live()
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
            self.tools.begin_at_bin(self.file)
            self.tools.phase = 'heating'
            self.gcode.respond_info('PRINT_START | Heat and prime '+', '.join('T%d' % t for t in plan.tools))
            for tool, target in enumerate(plan.targets):
                self.gcode.run_script_from_command('M104 T%d S%g' % (tool, target or 0))
            for tool in plan.tools:
                self.gcode.run_script_from_command('M109 T%d S%g' % (tool, plan.targets[tool]))
                self.tools.live()
            # Prime the other nozzle first so the file starts with the
            # intended nozzle physically selected and its E queue attached.
            order = tuple(t for t in plan.tools if t != plan.first) + (plan.first,)
            mesh = self.tools.mesh
            for tool in order:
                self.tools.change(gcmd, tool)
                if self.prime_lane is not None:
                    if mesh is not None and tool == order[0]:
                        mesh.apply(self.mesh_profile, self.tools)
                    self.lay_prime(tool)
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
