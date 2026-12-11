#!/usr/bin/env python3
"""Check real official CLI argument parsing without login or model requests."""
from pathlib import Path
import subprocess
import sys

import setup


def main():
    binary = Path(sys.argv[1]).resolve()
    version = subprocess.check_output([str(binary), '--version'], text=True).strip()
    if version.split()[-1] != setup.CODEX_VERSION:
        raise SystemExit('Wrong CLI version: ' + version)
    for args, expected in (
            (['--help'], ('danger-full-access', '--ask-for-approval', '--cd')),
            (['login', '--help'], ('--device-auth', 'status')),
            (['--cd', str(Path.cwd()), '--sandbox', 'danger-full-access',
              '--ask-for-approval', 'never', 'resume', '--help'], ('--last',))):
        help_text = subprocess.check_output([str(binary)] + args, text=True)
        for option in expected:
            if option not in help_text:
                raise SystemExit('Missing CLI option: ' + option)
    print('PASS: official ' + version + ', full-access flags, device login and resume parsing')


if __name__ == '__main__':
    main()
