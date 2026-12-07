#!/usr/bin/env python3
"""Compatible entry point for the persistent AI demo launcher."""
from camera_launcher import main
import sys
if __name__ == '__main__':
    sys.argv[1:] = ['start', '--mode', 'ai'] + sys.argv[1:]
    raise SystemExit(main())
