#!/usr/bin/env python3
"""Enable Zero 3W A733 UART2 on header pins 11/13; keep UART0 console intact."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import stat
import tempfile


def plan(text):
    result = text
    for key, token in (('overlay_prefix', 'sun60i-a733'), ('overlays', 'uart2')):
        expression = r'^' + key + r'=(.*)$'
        matches = list(re.finditer(expression, result, re.M))
        if len(matches) > 1:
            raise ValueError('Duplicate boot option: ' + key)
        if matches:
            match = matches[0]
            words = match[1].strip().split()
            if key == 'overlay_prefix' and words and words != [token]:
                raise ValueError('Expected overlay_prefix=' + token)
            if token in words:
                continue
            words.append(token)
            result = result[:match.start()] + key + '=' + ' '.join(words) + result[match.end():]
        else:
            result = result.rstrip('\n') + '\n' + key + '=' + token + '\n'
    return result


def apply(path, original, proposed):
    if path.is_symlink() or not path.is_file() or path.read_text() != original:
        raise ValueError('Boot configuration changed or is not a regular file')
    if original == proposed:
        return None
    info = path.stat()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')
    backup = path.with_name(path.name + '.before-inventure-uart2-' + stamp)
    with backup.open('x') as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())
    backup.chmod(stat.S_IMODE(info.st_mode))
    fd, name = tempfile.mkstemp(prefix='.inventure-uart2-', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, 'w') as stream:
            stream.write(proposed)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(stat.S_IMODE(info.st_mode))
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    if path.read_text() != proposed:
        raise ValueError('Boot configuration readback failed; backup: ' + str(backup))
    return backup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Save the overlay; reboot separately')
    args = parser.parse_args()
    try:
        release = Path('/etc/armbian-release').read_text()
        if not re.search(r'^BOARD=["\']?orangepizero3w["\']?\s*$', release, re.M):
            raise ValueError('Expected Armbian for Orange Pi Zero 3W A733')
        overlay = Path('/boot/dtb/allwinner/overlay/sun60i-a733-uart2.dtbo')
        if not overlay.is_file():
            raise ValueError('Missing UART2 overlay: ' + str(overlay))
        path = Path('/boot/armbianEnv.txt')
        original = path.read_text()
        proposed = plan(original)
        print('UART2: TX pin 11 (PB0), RX pin 13 (PB1), GND pin 14; /dev/ttyS2')
        if args.apply:
            if os.geteuid() != 0:
                raise ValueError('Run the --apply command through sudo')
            backup = apply(path, original, proposed)
            print('Backup: ' + str(backup) if backup else 'UART2 overlay is already enabled')
            print('Reboot before connecting Klipper. UART0 console settings are preserved.')
        else:
            print('Add --apply to save the UART2 overlay. UART0 console settings are preserved.')
    except (OSError, ValueError) as error:
        raise SystemExit('UART2 setup failed: ' + str(error))


if __name__ == '__main__':
    main()
