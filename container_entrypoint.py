"""Start TDW and, in debug mode, duplicate its container output to a host-mounted log."""
import json
from datetime import datetime, timezone
import os
from pathlib import Path
import runpy
import sys
import threading

ROOT = Path(__file__).resolve().parent


class Tee:
    def __init__(self, terminal, log, lock):
        self.terminal, self.log, self.lock = terminal, log, lock

    def write(self, value):
        with self.lock:
            self.terminal.write(value)
            self.log.write(value)
        return len(value)

    def flush(self):
        with self.lock:
            self.terminal.flush()
            self.log.flush()

    def isatty(self):
        return False


def container_log_path(config, started=None):
    started = started or datetime.now(timezone.utc).strftime(config['debug']['container_log_timestamp_format'])
    directory = Path(config['debug']['container_log_directory'])
    directory = directory if directory.is_absolute() else ROOT / directory
    if not directory.is_dir():
        raise RuntimeError(f'Configured container log directory does not exist: {directory}')
    destination = directory / config['debug']['container_log_filename_template'].format(started=started)
    if not destination.resolve().is_relative_to(directory.resolve()):
        raise RuntimeError('Configured container log filename escapes its directory.')
    return destination


def main():
    config_path = Path(os.environ.get('TDW_CONFIG', ROOT / 'config/tdw.conf.json')).resolve()
    config = json.loads(config_path.read_text(encoding='utf-8'))
    log = None
    if config['debug']['enabled'] is True:
        destination = container_log_path(config)
        log = destination.open('a', encoding='utf-8', buffering=1)
        lock = threading.RLock()
        sys.stdout = Tee(sys.__stdout__, log, lock)
        sys.stderr = Tee(sys.__stderr__, log, lock)
        print(f'TDW debug container log started: {destination}', flush=True)
    try:
        runpy.run_path(str(ROOT / 'server.py'), run_name='__main__')
    finally:
        if log is not None:
            log.flush(); log.close()


if __name__ == '__main__':
    main()
