"""Identify the printer on P4 before passing the UART to the new host."""
import argparse
import json
from pathlib import Path
from secrets import randbits
import sys


def read_board(reader, expected_versions, read_pad):
    parser = reader.get_msgparser()
    version, _ = parser.get_version_info()
    constants = parser.get_constants()
    result = dict(mcu_version=version, mcu_constants=constants)
    if version not in expected_versions:
        return result
    result['config'] = reader.send_with_response('get_config', 'config')
    if result['config'].get('is_shutdown') != 0:
        return result
    result['board'] = reader.send_with_response('inventure_query', 'inventure_status')
    # Action 0 is the same read-only query used by INVENTURE_CONTROL_STATUS.
    result['control'] = reader.send_with_response(
        'inventure_control action=0 mode=0', 'inventure_control_state')
    if read_pad:
        token = randbits(31)
        pad = reader.send_with_response('inventure_nozzle_offsets_query token=%d' % token,
                                        'inventure_nozzle_offsets_state')
        if pad.get('token') != token:
            raise ValueError('The nozzle offset response did not match the query')
        result['pad'] = pad
    return result


def observe(runtime, serial_path, baud, expected_versions, read_pad):
    sys.path.insert(0, str(runtime/'klippy'))
    import reactor
    import serial
    import serialhdl

    loop = reactor.Reactor()
    link = serial.Serial(port=None, baudrate=baud, timeout=0, exclusive=True)
    link.port = serial_path
    link.dtr = link.rts = False
    reader = serialhdl.SerialReader(loop, 'inventure-p4')
    result = {}

    def run(_):
        try:
            link.open()
            # Use Klipper's identify handshake without its bootloader escape
            # sequence (which normally changes the baud and sends a frame).
            if not reader._start_session(link):
                raise TimeoutError('No Klipper response on %s at %s baud' % (serial_path, baud))
            result.update(read_board(reader, expected_versions, read_pad))
        except Exception as exc:
            result['error'] = str(exc)
        finally:
            try:
                reader.disconnect()
                link.close()
            finally:
                loop.end()

    loop.register_callback(run)
    try:
        loop.run()
    finally:
        loop.finalize()
    if 'error' in result:
        raise ValueError(result['error'])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('serial')
    parser.add_argument('baud', type=int)
    parser.add_argument('mcu_version', nargs='+')
    parser.add_argument('--read-pad', action='store_true')
    args = parser.parse_args()
    try:
        print(json.dumps(observe(args.runtime, args.serial, args.baud, args.mcu_version, args.read_pad)))
    except (OSError, ValueError) as exc:
        raise SystemExit('P4 identity check failed: ' + str(exc))
