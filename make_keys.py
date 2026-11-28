"""Generate premium keys to sell/give away. Run: python make_keys.py [count]"""
import sys
from premium import make_key

n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
for _ in range(n):
    print(make_key())
