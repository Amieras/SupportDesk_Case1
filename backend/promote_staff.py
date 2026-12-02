"""Promote an existing, trusted account to the employee role.

Usage: python promote_staff.py staff@example.com
"""
import sys

import auth

if len(sys.argv) != 2:
    raise SystemExit(__doc__)

success, message = auth.promote_staff(sys.argv[1])
print(message)
if not success:
    raise SystemExit(1)
