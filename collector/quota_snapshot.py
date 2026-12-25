"""Compatibility for v2 readers. The scheduled writer is client/quotacheck.py."""
from quotacheck_engine import STATE, collect, encode

if __name__ == '__main__':
    import sys
    sys.stdout.buffer.write((STATE / 'latest.json').read_bytes())
