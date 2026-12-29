"""Usage collector for claude on hosts without Omarchy (see usage_native)."""

import sys
sys.dont_write_bytecode = True  # SwayShell revokes a module whose folder gains any file
import usage_native

if __name__ == '__main__':
    sys.exit(usage_native.main('claude'))
