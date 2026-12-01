"""Mint a DEV JWT for the widget/demo. In production Grovator's own auth issues tokens.
Example: python -m scripts.mint_token --user s1"""
import argparse
import time

import jwt

from app.config import get_settings

ap = argparse.ArgumentParser()
ap.add_argument("--user", default="s1")
ap.add_argument("--org", default="org1")
ap.add_argument("--hours", type=int, default=12)
a = ap.parse_args()
s = get_settings()
claims = {"sub": a.user, "org_id": a.org, "exp": int(time.time()) + a.hours * 3600}
print(jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm))
