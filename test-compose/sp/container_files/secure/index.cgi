#!/bin/sh
# Protected test page: dumps the request environment. After a successful SAML
# login the Agent exports the released attributes here, so the released mail
# value (kwhite@example.edu) appears in this output for the e2e to assert on.
echo "Content-Type: text/plain"
echo ""
echo "=== SP4 protected page -- request environment ==="
env | sort
